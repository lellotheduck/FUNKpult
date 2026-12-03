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

from funkpult.core.ringbuffer import AudioRing

CHANNELS = 2
MAX_BLOCK = 8192
SHORT_XFADE_SHARE = 0.25      # kurze Titel (Jingles, Intros): höchstens ein Viertel überblenden


def overlap_s(duration: float | None, crossfade: float) -> float:
    """Wie lange der nächste Titel mit diesem überlappt.

    Normal: die eingestellte Überblendung. Bei kurzen Titeln höchstens ein Viertel der Länge –
    sonst startete z. B. bei 3 s Überblendung der Folgetitel sofort über einem 3-s-Jingle.
    """
    crossfade = max(0.0, crossfade)
    if not duration or duration <= 0:
        return crossfade                 # Länge unbekannt (Stream o. ä.)
    return min(crossfade, duration * SHORT_XFADE_SHARE)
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
    duck: float = 1.0              # nur Overlays: Programm darunter auf diesen Faktor absenken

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


class Ramp:
    """Lineare Verstärkungs-Hüllkurve (nur im Audio-Thread verändert)."""

    __slots__ = ("gain", "target", "step")

    def __init__(self, gain: float = 1.0):
        self.gain = gain
        self.target = gain
        self.step = 0.0

    def to(self, target: float, frames: int) -> None:
        self.target = float(target)
        self.step = (self.target - self.gain) / max(1, frames)

    def fill(self, n: int, out: np.ndarray, ramp: np.ndarray) -> np.ndarray:
        env = out[:n]
        if self.step == 0.0:
            env.fill(self.gain)
            return env
        np.multiply(ramp[:n], self.step, out=env)
        env += self.gain
        if self.step > 0:
            np.minimum(env, self.target, out=env)
        else:
            np.maximum(env, self.target, out=env)
        self.gain = float(env[n - 1])
        if self.gain == self.target:
            self.step = 0.0
        return env

    @property
    def silent(self) -> bool:
        return self.gain <= 0.0 and self.step == 0.0


class LiveChannel:
    """Live-Eingang (Soundkarte, Stream-Relay). Ein Erzeuger-Thread schreibt mit `write()` in den Ringpuffer,
    die Engine liest jeden Block – auch wenn der Kanal nicht auf Sendung ist (sonst veraltet der Puffer).

    Verschiedene Takte (Eingangsgerät, Ausgabegerät, Netz) laufen auseinander: Wird der Puffer zu voll, springt
    die Engine auf die Ziel-Latenz zurück; läuft er leer, wird bis zur Ziel-Latenz neu vorgepuffert."""

    def __init__(self, cid: str, samplerate: int, target_s: float = 0.2, max_s: float = 0.8, gain: float = 1.0):
        self.id = cid
        self.sr = samplerate
        self.ring = AudioRing(int(samplerate * (max_s * 2 + 1.0)), CHANNELS)
        self.target = int(target_s * samplerate)
        self.max = max(self.target + 1, int(max_s * samplerate))
        self.gain_lin = gain
        self.env = Ramp(0.0)
        # „über das Programm legen“ (Mikrofon über Musik): nur vom Audio-Thread gesetzt
        self.over = False
        self.duck = 1.0
        # vom Audio-Thread geschrieben, von anderen nur gelesen (bzw. peak zurückgesetzt)
        self.peak = 0.0
        self.primed = False
        self.underruns = 0
        self.skips = 0
        # vom Erzeuger geschrieben
        self.dropped = 0
        self.last_write = 0.0

    def write(self, data: np.ndarray) -> None:
        """Erzeuger-Seite: niemals blockieren – ist der Puffer voll, wird verworfen (Engine holt auf)."""
        n = self.ring.write(data)
        if n < len(data):
            self.dropped += len(data) - n
        self.last_write = time.monotonic()

    def buffered_s(self) -> float:
        return self.ring.available() / self.sr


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
    held: bool = False                # Programm (Playlist/Zeitplan) angehalten, weil eine Live-Quelle sendet
    on_air: str = ""                  # ID des Live-Kanals auf Sendung ("" = Programm)
    overlays: tuple = ()              # laufende Overlays (Cart, Overlay-Ereignisse): (info, Restzeit)
    duck: float = 1.0
    over: tuple = ()                  # Live-Kanäle, die gerade über dem Programm liegen (Mikrofon über Musik)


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
        # Programm-Bus (Playlist/Zeitplan), Live-Kanäle, Overlays
        self._prog = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._live = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._ovl = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._over_mix = np.zeros((MAX_BLOCK, CHANNELS), np.float32)
        self._prog_env = Ramp(1.0)
        self._prog_hold = False        # Live-Quelle hat übernommen: ausblenden, dann anhalten
        self._prog_frozen = False      # ausgeblendet und angehalten
        self._lives: tuple = ()
        self._on_air = ""
        self._overlays: list[Deck] = []
        self._duck = Ramp(1.0)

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

    def set_live_channels(self, channels) -> None:
        """Alle Live-Kanäle (auch nicht sendende) – die Engine liest sie fortlaufend."""
        self.cmds.append(("lives", tuple(channels)))

    def take_source(self, channel_id: str, fade: float = 2.0) -> None:
        """Live-Kanal auf Sendung nehmen ("" = zurück zum Programm). Programm wird angehalten bzw. fortgesetzt."""
        self.cmds.append(("source", channel_id, float(fade)))

    def live_over(self, channel_id: str, on: bool, fade: float = 0.3, duck: float = 0.25) -> None:
        """Live-Kanal über das Programm legen (on=True) bzw. wieder wegnehmen. Das Programm – samt einer Live-Quelle,
        die gerade sendet – wird währenddessen auf `duck` abgesenkt. Ersetzt nichts, hält nichts an."""
        self.cmds.append(("live_over", channel_id, bool(on), float(fade), float(duck)))

    def overlay(self, deck: Deck, duck: float = 1.0, fade_in: float = 0.0) -> None:
        """Über das laufende Programm legen; duck < 1 senkt alles darunter ab."""
        self.cmds.append(("overlay", deck, float(duck), float(fade_in)))

    def overlay_stop(self, deck_id: int | None = None, fade: float = 0.3) -> None:
        self.cmds.append(("overlay_stop", deck_id, float(fade)))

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
            elif op == "lives":
                self._lives = cmd[1]
                if self._on_air and not any(ch.id == self._on_air for ch in self._lives):
                    self._set_source("", 0.5)       # Kanal entfernt -> zurück zum Programm
            elif op == "live_over":
                _, cid, on, fade, duck = cmd
                for ch in self._lives:
                    if ch.id == cid:
                        ch.over = on or not ch.env.silent        # beim Ausblenden noch über dem Programm
                        ch.duck = max(0.0, min(1.0, duck))
                        ch.env.to(1.0 if on else 0.0, max(1, int(max(0.01, fade) * self.sr)))
            elif op == "source":
                self._set_source(cmd[1], cmd[2])
            elif op == "overlay":
                _, deck, duck, fade_in = cmd
                deck.duck = duck
                if fade_in > 0:
                    deck.gain = 0.0
                    deck.fade(1.0, fade_in)
                self._overlays.append(deck)
                self._emit("overlay_started", deck)
            elif op == "overlay_stop":
                for d in self._overlays:
                    if cmd[1] is None or d.id == cmd[1]:
                        d.fade(0.0, max(0.005, cmd[2]))

    def _set_source(self, channel_id: str, fade: float) -> None:
        frames = max(1, int(max(0.01, fade) * self.sr))
        self._on_air = channel_id
        for ch in self._lives:
            if ch.over:
                continue                         # liegt über dem Programm – bleibt, wie es ist
            ch.env.to(1.0 if ch.id == channel_id else 0.0, frames)
        if channel_id:
            self._prog_hold = True
            self._prog_env.to(0.0, frames)
        else:
            self._prog_hold = False
            self._prog_frozen = False
            self._prog_env.to(1.0, frames)
        self._emit("source", None, channel=channel_id)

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
        prog = self._prog[:frames]
        prog.fill(0.0)

        if not self._paused and not self._prog_frozen:
            self._process_program(prog, frames)
        if self._prog_hold and not self._prog_frozen and self._prog_env.silent:
            self._prog_frozen = True            # ausgeblendet: Playlist/Zeitplan bleiben stehen
        if self._prog_env.gain != 1.0 or self._prog_env.step != 0.0:
            prog *= self._prog_env.fill(frames, self._env, self._ramp)[:, None]
        mix[:] = prog

        over = self._over_mix[:frames]
        over_ids = ()
        if self._lives:
            over_ids = self._process_lives(mix, over, frames)

        # Absenkung: Overlays (Cart, Overlay-Ereignisse) und Live-Kanäle „über dem Programm“ senken alles
        # darunter ab – Programm und eine sendende Live-Quelle. Was darüber liegt, bleibt unberührt.
        duck = min((d.duck for d in self._overlays if not d.fading_out), default=1.0)
        for ch in self._lives:
            if ch.over and ch.env.target > 0.0 and ch.duck < duck:
                duck = ch.duck
        if duck != self._duck.target:
            self._duck.to(duck, int((0.25 if duck < self._duck.gain else 0.8) * self.sr))
        if self._duck.gain != 1.0 or self._duck.step != 0.0:
            mix *= self._duck.fill(frames, self._env, self._ramp)[:, None]
        if over_ids:
            mix += over

        ovl_info = ()
        if self._overlays:
            ovl_info = self._process_overlays(mix, frames)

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
            frames=self._frames, underruns=self._underruns,
            held=self._prog_hold, on_air=self._on_air, overlays=ovl_info, duck=self._duck.gain,
            over=over_ids)

    def _process_program(self, mix: np.ndarray, frames: int) -> None:
        cur = self._current
        # Crossfade-Zeitpunkt erreicht?
        if (cur is not None and self._next is not None and self._crossfade > 0 and not self._hold
                and not cur.fading_out and not cur.no_xfade and not self._next.no_xfade):
            rem = cur.remaining
            # Übergang beginnt am Ausklang (Mix-Punkt aus der Analyse) oder spätestens
            # „Crossfade“ Sekunden vor dem Ende – je nachdem, was früher kommt
            start_at = None
            if cur.duration_s is not None:
                start_at = cur.duration_s - overlap_s(cur.duration_s, self._crossfade)
                if cur.mix_s is not None and cur.mix_s >= cur.duration_s * (1 - SHORT_XFADE_SHARE * 2):
                    start_at = min(start_at, cur.mix_s)     # Ausklang aus der Analyse, aber nicht im ersten Drittel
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

    def _process_lives(self, mix: np.ndarray, over: np.ndarray, frames: int) -> tuple:
        """Live-Kanäle lesen. Kanäle „über dem Programm“ landen in `over` (wird nach der Absenkung addiert)."""
        tmp = self._live[:frames]
        over_ids = []
        over.fill(0.0)
        for ch in self._lives:
            ring = ch.ring
            av = ring.available()
            if not ch.primed:
                if av < ch.target:
                    ch.peak = max(ch.peak, 0.0)
                    if not ch.env.silent:
                        ch.env.fill(frames, self._env, self._ramp)   # Hüllkurve läuft weiter
                    continue
                ch.primed = True
            if av > ch.max:                        # Eingang läuft schneller: auf Ziel-Latenz zurück
                ring.skip(av - ch.target)
                ch.skips += 1
            k = ring.read_into(tmp, frames)
            if k < frames:
                tmp[k:] = 0.0
                ch.underruns += 1
                if ring.available() == 0:
                    ch.primed = False              # neu vorpuffern (z. B. Netz stockt)
            if ch.gain_lin != 1.0:
                tmp *= ch.gain_lin
            if k:
                p = float(np.abs(tmp[:k]).max())
                if p > ch.peak:
                    ch.peak = p
            if ch.env.silent:
                if ch.over and ch.env.target <= 0.0:
                    ch.over = False                # ausgeblendet: wieder normaler Kanal
                continue
            if ch.over:
                over += tmp * ch.env.fill(frames, self._env, self._ramp)[:, None]
                over_ids.append(ch.id)
            else:
                mix += tmp * ch.env.fill(frames, self._env, self._ramp)[:, None]
        return tuple(over_ids)

    def _process_overlays(self, mix: np.ndarray, frames: int) -> tuple:
        ovl = self._ovl[:frames]
        ovl.fill(0.0)
        info = []
        for d in list(self._overlays):
            self._mix_deck(d, ovl, 0, frames)
            if d.done or d.silent_dead:
                self._overlays.remove(d)
                self._emit("overlay_closed", d)
            else:
                info.append((d.info, d.remaining, d.id))
        mix += ovl
        return tuple(info)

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
