"""Audio-Engine des Sendekerns.

Echtzeit-Regeln (PDF Kap. 37, behebt C3):
- Der Audio-Thread (process) teilt KEINE Sperre mit anderen Threads.
- Andere Threads schicken Befehle über eine Warteschlange (deque, atomar unter dem GIL).
- Der Audio-Thread meldet Ereignisse über eine zweite Warteschlange zurück und veröffentlicht
  einen Zustands-Schnappschuss als unveränderliches Objekt.
- Mischpuffer werden einmal angelegt; Dateien und Prozesse werden außerhalb geöffnet/geschlossen.

Ablauf: Der Planer (eigener Thread) entscheidet, WAS als Nächstes kommt, und lädt es vor.
Die Engine entscheidet sample-genau, WANN übergeblendet wird.
"""

from __future__ import annotations

import collections
import itertools
import time
from dataclasses import dataclass, field

import numpy as np

CHANNELS = 2
MAX_BLOCK = 8192
_ids = itertools.count(1)


@dataclass
class Deck:
    """Ein laufender oder vorgeladener Eintrag (Datei-Quelle mit Lautstärke-Hüllkurve)."""

    source: object                 # FileSource (oder später andere Quellen mit .ring/.finished)
    info: dict                     # Titel, Pfad, Item-ID, Quelle … (nur lesen im Audio-Thread)
    sr: int
    start_s: float = 0.0
    duration_s: float | None = None   # Ende des hörbaren Teils (Cue-Out), sonst Dateilänge
    mix_s: float | None = None        # ab hier darf der nächste Titel starten (Ausklang)
    no_xfade: bool = False
    id: int = field(default_factory=lambda: next(_ids))
    frames_played: int = 0
    gain: float = 1.0
    target: float = 1.0
    step: float = 0.0
    fading_out: bool = False
    gain_lin: float = 1.0          # feste Verstärkung (später Lautheitsangleichung)

    @property
    def position(self) -> float:
        return self.start_s + self.frames_played / self.sr

    @property
    def remaining(self) -> float | None:
        if self.duration_s is None:
            return None
        return max(0.0, self.duration_s - self.position)

    def fade(self, target: float, seconds: float) -> None:
        frames = max(1, int(seconds * self.sr))
        self.target = float(target)
        self.step = (self.target - self.gain) / frames
        if self.target <= 0.0:
            self.fading_out = True

    def envelope(self, n: int, out: np.ndarray, ramp: np.ndarray) -> np.ndarray:
        env = out[:n]
        if self.step == 0.0:
            env.fill(self.gain)
        else:
            np.multiply(ramp[:n], self.step, out=env)
            env += self.gain
            if self.step > 0:
                np.minimum(env, self.target, out=env)
            else:
                np.maximum(env, self.target, out=env)
            self.gain = float(env[n - 1])
            if self.gain == self.target:
                self.step = 0.0
        if self.gain_lin != 1.0:
            env *= self.gain_lin
        return env

    @property
    def silent_dead(self) -> bool:
        return self.fading_out and self.gain <= 0.0

    def frames_left(self) -> int | None:
        if self.duration_s is None:
            return None
        return max(0, int(round((self.duration_s - self.start_s) * self.sr)) - self.frames_played)

    @property
    def done(self) -> bool:
        """Titel zu Ende: Datei fertig dekodiert ODER Cue-Out erreicht."""
        left = self.frames_left()
        return self.source.finished or (left is not None and left <= 0 and self.duration_s_is_cue)

    duration_s_is_cue: bool = False   # True, wenn duration_s aus der Analyse (Cue-Out) stammt


@dataclass(frozen=True)
class Snapshot:
    state: str = "stopped"            # playing | paused | stopped
    current: dict | None = None
    position: float = 0.0
    remaining: float | None = None
    duration: float | None = None
    next: dict | None = None
    levels: tuple = (0.0, 0.0)
    rms: float = 0.0
    hold: bool = False
    frames: int = 0
    underruns: int = 0


class Engine:
    def __init__(self, samplerate: int = 44100):
        self.sr = samplerate
        self.cmds: collections.deque = collections.deque()
        self.events: collections.deque = collections.deque(maxlen=10000)
        self.snapshot = Snapshot()
        self.taps: tuple = ()          # AudioRings für Encoder/Mithören (Tupel wird nur ersetzt)
        # nur im Audio-Thread verändert:
        self._decks: list[Deck] = []
        self._current: Deck | None = None
        self._next: Deck | None = None
        self._volume = 1.0
        self._crossfade = 3.0
        self._hold = False
        self._paused = False
        self._frames = 0
        self._underruns = 0
        self._mix = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._tmp = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._env = np.zeros(MAX_BLOCK, np.float32)
        self._ramp = np.arange(1, MAX_BLOCK + 1, dtype=np.float32)
        self._silence = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._limiter = True
        self._lim_gain = 1.0
        self._lim_env = np.zeros(MAX_BLOCK, np.float32)
        self.limiter_active = 0.0      # aktuelle Pegelreduktion in dB (Anzeige)

    # ================================================== Befehle (beliebiger Thread)
    def play(self, deck: Deck, fade_out: float = 0.4, fade_in: float = 0.0) -> None:
        self.cmds.append(("play", deck, fade_out, fade_in))

    def preload(self, deck: Deck | None) -> None:
        self.cmds.append(("preload", deck))

    def stop(self, fade: float = 0.3) -> None:
        self.cmds.append(("stop", fade))

    def pause(self, paused: bool) -> None:
        self.cmds.append(("pause", paused))

    def set_volume(self, linear: float) -> None:
        self.cmds.append(("volume", float(linear)))

    def set_crossfade(self, seconds: float) -> None:
        self.cmds.append(("crossfade", float(seconds)))

    def set_hold(self, hold: bool) -> None:
        """hold=True: am Titelende NICHT automatisch weiterschalten (Ereignisse, Stopp nach Titel)."""
        self.cmds.append(("hold", bool(hold)))

    def set_limiter(self, on: bool) -> None:
        self.cmds.append(("limiter", bool(on)))

    def set_taps(self, rings) -> None:
        self.taps = tuple(rings)

    # ====================================================== Audio-Thread
    def _emit(self, kind: str, deck: Deck | None = None, **extra) -> None:
        self.events.append((kind, deck, time.time(), extra))

    def _apply_commands(self) -> None:
        while self.cmds:
            try:
                cmd = self.cmds.popleft()
            except IndexError:
                break
            op = cmd[0]
            if op == "play":
                _, deck, fade_out, fade_in = cmd
                for d in self._decks:
                    d.fade(0.0, max(0.005, fade_out))
                if fade_in > 0:
                    deck.gain = 0.0
                    deck.fade(1.0, fade_in)
                self._decks.append(deck)
                self._current = deck
                self._paused = False
                if self._next is not None:
                    self._emit("discarded", self._next)
                    self._next = None
                self._emit("started", deck)
            elif op == "preload":
                if self._next is not None and self._next is not cmd[1]:
                    self._emit("discarded", self._next)
                self._next = cmd[1]
            elif op == "stop":
                for d in self._decks:
                    d.fade(0.0, max(0.005, cmd[1]))
                self._current = None
                self._paused = False
                if self._next is not None:
                    self._emit("discarded", self._next)
                    self._next = None
            elif op == "pause":
                self._paused = bool(cmd[1]) and self._current is not None
            elif op == "volume":
                self._volume = max(0.0, min(2.0, cmd[1]))
            elif op == "crossfade":
                self._crossfade = max(0.0, cmd[1])
            elif op == "hold":
                self._hold = cmd[1]
            elif op == "limiter":
                self._limiter = cmd[1]

    def _activate_next(self, fade: float) -> Deck | None:
        nd = self._next
        self._next = None
        if nd is None:
            return None
        if self._current is not None and fade > 0:
            self._current.fade(0.0, fade)
            nd.gain = 0.0
            nd.fade(1.0, min(fade, 1.0))     # neuer Titel kommt zügig, der alte klingt aus
        self._decks.append(nd)
        self._current = nd
        self._emit("started", nd)
        return nd

    def _mix_deck(self, deck: Deck, mix: np.ndarray, offset: int, n: int) -> int:
        if deck.duration_s_is_cue:
            left = deck.frames_left()
            if left is not None:
                n = min(n, left)
        k = deck.source.ring.read_into(self._tmp, n) if n > 0 else 0
        if k:
            env = deck.envelope(k, self._env, self._ramp)
            mix[offset:offset + k] += self._tmp[:k] * env[:, None]
            deck.frames_played += k
        return k

    def process(self, out: np.ndarray, frames: int) -> None:
        """Einen Block berechnen. Wird vom Gerätetakt oder vom Zeitgeber aufgerufen."""
        self._apply_commands()
        frames = min(frames, MAX_BLOCK)
        mix = self._mix[:frames]
        mix.fill(0.0)

        if not self._paused:
            cur = self._current
            # Crossfade-Zeitpunkt erreicht?
            if (cur is not None and self._next is not None and self._crossfade > 0 and not self._hold
                    and not cur.fading_out and not cur.no_xfade and not self._next.no_xfade):
                rem = cur.remaining
                # Übergang beginnt am Ausklang (Mix-Punkt aus der Analyse) oder spätestens
                # „Crossfade“ Sekunden vor dem Ende – je nachdem, was früher kommt
                start_at = None
                if cur.duration_s is not None:
                    start_at = cur.duration_s - self._crossfade
                    if cur.mix_s is not None:
                        start_at = min(start_at, cur.mix_s)
                if rem is not None and start_at is not None and cur.position >= start_at:
                    self._activate_next(max(0.05, rem))

            for deck in list(self._decks):
                k = self._mix_deck(deck, mix, 0, frames)
                if k < frames and deck is self._current and not deck.source.decoder_done:
                    self._underruns += 1
                if deck is self._current and deck.done:
                    self._emit("ended", deck)
                    nd = None if self._hold else self._activate_next(0.0)
                    if nd is not None and k < frames:
                        self._mix_deck(nd, mix, k, frames - k)   # lückenlos im selben Block
                    elif nd is None:
                        self._current = None
                        self._emit("idle", None)

            for deck in list(self._decks):
                if deck is not self._current and (deck.done or deck.silent_dead):
                    self._decks.remove(deck)
                    self._emit("closed", deck)
                elif deck is self._current and deck.silent_dead:
                    self._decks.remove(deck)
                    self._current = None
                    self._emit("closed", deck)

        if self._volume != 1.0:
            mix *= self._volume
        if self._limiter and frames:
            self._limit(mix, frames)
        np.clip(mix, -1.0, 1.0, out=mix)
        out[:frames] = mix
        for tap in self.taps:
            tap.write(mix)
        self._frames += frames

        peak_l = float(np.abs(mix[:, 0]).max()) if frames else 0.0
        peak_r = float(np.abs(mix[:, 1]).max()) if frames else 0.0
        rms = float(np.sqrt(np.mean(mix * mix))) if frames else 0.0
        cur = self._current
        nxt = self._next
        self.snapshot = Snapshot(
            state="paused" if self._paused else ("playing" if cur is not None else "stopped"),
            current=cur.info if cur else None,
            position=cur.position if cur else 0.0,
            remaining=cur.remaining if cur else None,
            duration=cur.duration_s if cur else None,
            next=nxt.info if nxt else None,
            levels=(peak_l, peak_r), rms=rms, hold=self._hold,
            frames=self._frames, underruns=self._underruns)

    def _limit(self, mix: np.ndarray, frames: int) -> None:
        """Schutz-Limiter: hält Spitzen unter -0,5 dBFS (schnell runter, langsam wieder hoch)."""
        ceiling = 0.944
        peak = float(np.abs(mix).max())
        want = 1.0 if peak <= ceiling else ceiling / peak
        cur = self._lim_gain
        if want < cur:
            target = want
        else:
            rel = min(1.0, frames / (0.3 * self.sr))
            target = cur + (want - cur) * rel
        if cur == 1.0 and target == 1.0:
            self.limiter_active = 0.0
            return
        env = self._lim_env[:frames]
        np.multiply(self._ramp[:frames], (target - cur) / frames, out=env)
        env += cur
        mix *= env[:, None]
        self._lim_gain = target
        self.limiter_active = 20 * np.log10(max(target, 1e-6))

    # Hilfen für Planer/Tests (lesen nur Schnappschuss-artige Werte)
    @property
    def current_deck(self) -> Deck | None:
        return self._current

    @property
    def next_deck(self) -> Deck | None:
        return self._next
