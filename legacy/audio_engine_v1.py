"""
Audio-Engine für Funkpult.

- Dekodiert Audiodateien in Hintergrund-Threads (ffmpeg, falls vorhanden,
  sonst libsndfile über das Paket "soundfile").
- Mischt bis zu mehrere "Decks" (für Crossfades) in einem einzigen,
  durchgehend laufenden Ausgabestream zusammen.
- Der Ausgabestream läuft immer weiter (auch bei Stopp -> Stille), damit
  ein Streaming-Programm wie BUTT eine stabile Quelle hat.
"""

from __future__ import annotations

import collections
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from itertools import count

import numpy as np

try:
    import soundfile as sf
except Exception:  # pragma: no cover
    sf = None

CHANNELS = 2
CHUNK_FRAMES = 4096


def _find_tool(name: str) -> str | None:
    """ffmpeg/ffprobe suchen – auch dort, wo Homebrew/MacPorts installieren.

    Unter macOS sehen per Doppelklick (Finder) gestartete Programme nur einen
    minimalen PATH ohne /opt/homebrew/bin, daher die Liste unten.
    """
    exe = name + (".exe" if sys.platform == "win32" else "")
    here = []
    if getattr(sys, "_MEIPASS", None):          # in .app/.exe mitgeliefert
        here.append(sys._MEIPASS)
    here.append(os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv else __file__)))
    for d in here:
        p = os.path.join(d, exe)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    found = shutil.which(name)
    if found:
        return found
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"):
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    if name == "ffmpeg":
        # mitgeliefertes ffmpeg aus dem Python-Paket "imageio-ffmpeg"
        # (fertige Programmdatei für macOS Intel/Apple Silicon, Windows, Linux)
        try:
            import imageio_ffmpeg  # type: ignore
            p = imageio_ffmpeg.get_ffmpeg_exe()
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
    return None


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
_uid = count(1)


# --------------------------------------------------------------------------
# Track
# --------------------------------------------------------------------------
@dataclass
class Track:
    path: str
    title: str = ""
    artist: str = ""
    duration: float | None = None
    uid: int = field(default_factory=lambda: next(_uid))
    no_xfade: bool = False      # z. B. Jingles: ohne Crossfade, direkt anschließen

    @property
    def display(self) -> str:
        if self.artist and self.title:
            return f"{self.artist} - {self.title}"
        if self.title:
            return self.title
        return os.path.splitext(os.path.basename(self.path))[0]


def read_metadata(track: Track) -> None:
    """Titel/Interpret/Dauer ermitteln (mutagen -> ffprobe -> soundfile)."""
    try:
        import mutagen  # type: ignore

        f = mutagen.File(track.path, easy=True)
        if f is not None:
            if getattr(f, "info", None) is not None and getattr(f.info, "length", 0):
                track.duration = float(f.info.length)
            tags = f.tags or {}
            for key in ("title", "artist"):
                try:
                    v = tags.get(key) or tags.get("Author" if key == "artist" else "Title")
                    if v:
                        setattr(track, key, str(v[0] if isinstance(v, list) else v).strip())
                except Exception:
                    pass
    except Exception:
        pass

    if track.duration is None and FFPROBE:
        try:
            out = subprocess.run(
                [FFPROBE, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", track.path],
                capture_output=True, text=True, timeout=15,
                creationflags=_NO_WINDOW,
            ).stdout.strip()
            track.duration = float(out)
        except Exception:
            pass

    if (track.duration is None or not track.title) and FFMPEG:
        # Dauer/Tags aus der ffmpeg-Ausgabe lesen ("Duration: 00:03:21.45", "title : …")
        try:
            import re
            err = subprocess.run([FFMPEG, "-hide_banner", "-i", track.path],
                                 capture_output=True, text=True, timeout=15,
                                 encoding="utf-8", errors="replace",
                                 creationflags=_NO_WINDOW).stderr
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
            if m and track.duration is None:
                h, mi, se = m.groups()
                track.duration = int(h) * 3600 + int(mi) * 60 + float(se)
            if not track.title:
                for key in ("title", "artist"):
                    m = re.search(rf"^\s*{key}\s*:\s*(.+)$", err, re.M | re.I)
                    if m:
                        setattr(track, key, m.group(1).strip())
        except Exception:
            pass

    if track.duration is None and sf is not None:
        try:
            info = sf.info(track.path)
            track.duration = info.frames / float(info.samplerate)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Decoder / Quellen
# --------------------------------------------------------------------------
class _LinearResampler:
    """Einfacher, kontinuierlicher (streamfähiger) linearer Resampler."""

    def __init__(self, in_sr: int, out_sr: int):
        self.ratio = in_sr / float(out_sr)
        self.pos = 0.0
        self.prev: np.ndarray | None = None

    def process(self, block: np.ndarray) -> np.ndarray:
        buf = block if self.prev is None else np.concatenate([self.prev, block])
        last = len(buf) - 1
        if last < 1:
            self.prev = buf
            return np.zeros((0, block.shape[1]), np.float32)
        n = int(np.ceil((last - self.pos) / self.ratio))
        if n <= 0:
            self.pos -= len(buf) - 1
            self.prev = buf[-1:]
            return np.zeros((0, block.shape[1]), np.float32)
        idx = self.pos + self.ratio * np.arange(n)
        idx = idx[idx < last]
        i0 = idx.astype(np.int64)
        frac = (idx - i0)[:, None].astype(np.float32)
        out = buf[i0] * (1.0 - frac) + buf[i0 + 1] * frac
        self.pos = (idx[-1] + self.ratio) - last if len(idx) else self.pos - last
        self.prev = buf[-1:]
        return out.astype(np.float32)


class Source:
    """Liest eine Datei in einem Thread und puffert die Samples."""

    def __init__(self, path: str, samplerate: int, start: float = 0.0):
        self.path = path
        self.sr = samplerate
        self.start = max(0.0, start)
        self._q: queue.Queue = queue.Queue(maxsize=48)  # ~4.5 s Puffer
        self._left = np.zeros((0, CHANNELS), np.float32)
        self._done = threading.Event()
        self._stop = threading.Event()
        self.error: str | None = None
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---- Thread ----------------------------------------------------------
    def _put(self, arr: np.ndarray) -> bool:
        while not self._stop.is_set():
            try:
                self._q.put(arr, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _run(self):
        try:
            if FFMPEG:
                self._run_ffmpeg()
            elif sf is not None:
                self._run_soundfile()
            else:
                raise RuntimeError("Weder ffmpeg noch soundfile verfügbar")
        except Exception as e:  # Datei defekt o. ä.
            self.error = str(e)
        finally:
            self._done.set()

    def _run_ffmpeg(self):
        cmd = [FFMPEG, "-nostdin", "-v", "error"]
        if self.start > 0:
            cmd += ["-ss", f"{self.start:.3f}"]
        cmd += ["-i", self.path, "-vn", "-f", "f32le", "-ac", str(CHANNELS),
                "-ar", str(self.sr), "-"]
        self._proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
        )
        bytes_per_chunk = CHUNK_FRAMES * CHANNELS * 4
        stdout = self._proc.stdout
        rest = b""
        while not self._stop.is_set():
            data = stdout.read(bytes_per_chunk)
            if not data:
                break
            data = rest + data
            usable = len(data) - (len(data) % (CHANNELS * 4))
            rest = data[usable:]
            if usable:
                arr = np.frombuffer(data[:usable], dtype=np.float32).reshape(-1, CHANNELS)
                if not self._put(arr.copy()):
                    break
        self._proc.wait(timeout=5) if not self._stop.is_set() else None
        if self._proc.returncode not in (0, None) and not self._stop.is_set():
            err = self._proc.stderr.read().decode("utf-8", "replace").strip()
            self.error = err or f"ffmpeg Fehlercode {self._proc.returncode}"

    def _run_soundfile(self):
        with sf.SoundFile(self.path) as f:
            if self.start > 0:
                f.seek(min(int(self.start * f.samplerate), max(0, f.frames - 1)))
            rs = _LinearResampler(f.samplerate, self.sr) if f.samplerate != self.sr else None
            while not self._stop.is_set():
                block = f.read(CHUNK_FRAMES, dtype="float32", always_2d=True)
                if len(block) == 0:
                    break
                if block.shape[1] == 1:
                    block = np.repeat(block, 2, axis=1)
                elif block.shape[1] > 2:
                    block = block[:, :2]
                if rs is not None:
                    block = rs.process(block)
                if len(block) and not self._put(np.ascontiguousarray(block)):
                    break

    # ---- Konsument (Audio-Callback) --------------------------------------
    def read(self, n: int) -> np.ndarray:
        """Bis zu n Frames liefern (ohne Blockieren). Weniger = Puffer leer."""
        parts = [self._left] if len(self._left) else []
        have = len(self._left)
        while have < n:
            try:
                arr = self._q.get_nowait()
            except queue.Empty:
                break
            parts.append(arr)
            have += len(arr)
        if not parts:
            return np.zeros((0, CHANNELS), np.float32)
        buf = parts[0] if len(parts) == 1 else np.concatenate(parts)
        self._left = buf[n:]
        return buf[:n]

    @property
    def finished(self) -> bool:
        return self._done.is_set() and self._q.empty() and len(self._left) == 0

    def wait_ready(self, timeout: float = 1.0) -> None:
        t0 = time.time()
        while self._q.qsize() < 2 and not self._done.is_set() and time.time() - t0 < timeout:
            time.sleep(0.01)

    def close(self):
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass


# --------------------------------------------------------------------------
# Deck = laufende Quelle mit Lautstärke-Hüllkurve
# --------------------------------------------------------------------------
class Deck:
    def __init__(self, track: Track, source: Source, samplerate: int, start: float = 0.0):
        self.track = track
        self.source = source
        self.sr = samplerate
        self.frames_played = int(start * samplerate)
        self.gain = 1.0
        self.target = 1.0
        self.step = 0.0
        self.fading_out = False
        self.activated = False

    def fade(self, target: float, seconds: float):
        self.target = target
        frames = max(1, int(seconds * self.sr))
        self.step = (target - self.gain) / frames
        if target <= 0.0:
            self.fading_out = True

    def envelope(self, n: int) -> np.ndarray:
        if self.step == 0.0:
            return np.full(n, self.gain, np.float32)
        env = self.gain + self.step * np.arange(1, n + 1, dtype=np.float32)
        if self.step > 0:
            env = np.minimum(env, self.target)
        else:
            env = np.maximum(env, self.target)
        self.gain = float(env[-1])
        if self.gain == self.target:
            self.step = 0.0
        return env

    @property
    def position(self) -> float:
        return self.frames_played / float(self.sr)

    @property
    def remaining(self) -> float | None:
        if self.track.duration is None:
            return None
        return max(0.0, self.track.duration - self.position)

    @property
    def dead(self) -> bool:
        return self.source.finished or (self.fading_out and self.gain <= 0.0)


# --------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------
class AudioEngine:
    def __init__(self):
        self.samplerate = 44100
        self.device = None
        self.blocksize = 1024
        self.volume = 1.0
        self.crossfade = 3.0
        self.paused = False
        self.stop_after_current = False

        self.decks: list[Deck] = []     # alle aktiven Decks
        self.current: Deck | None = None
        self.next_deck: Deck | None = None   # vorgeladen, noch nicht hörbar
        self.levels = [0.0, 0.0]
        self.events: queue.Queue = queue.Queue()
        self._lock = threading.RLock()
        self._stream = None
        # Mithör-Ausgang (z. B. Lautsprecher/Kopfhörer, während Hauptausgang -> BlackHole)
        self._mon_stream = None
        self._mon_device = None
        self._mon_buf: collections.deque = collections.deque()
        self._mon_left = np.zeros((0, CHANNELS), np.float32)
        self.monitor_volume = 1.0

    # ---- Stream ----------------------------------------------------------
    def open_stream(self, device=None, samplerate: int | None = None):
        import sounddevice as sd

        self.close_stream()
        if samplerate:
            self.samplerate = int(samplerate)
        self.device = device
        self._stream = sd.OutputStream(
            samplerate=self.samplerate, channels=CHANNELS, dtype="float32",
            device=device, blocksize=self.blocksize, latency="high",
            callback=self._callback,
        )
        self._stream.start()

    def open_monitor(self, device):
        """Zweiten Ausgang zum Mithören öffnen (device=None -> aus)."""
        import sounddevice as sd

        self.close_monitor()
        self._mon_device = device
        if device is None:
            return
        self._mon_buf.clear()
        self._mon_left = np.zeros((0, CHANNELS), np.float32)
        self._mon_stream = sd.OutputStream(
            samplerate=self.samplerate, channels=CHANNELS, dtype="float32",
            device=device, blocksize=self.blocksize, latency="high",
            callback=self._mon_callback,
        )
        self._mon_stream.start()

    def close_monitor(self):
        if self._mon_stream is not None:
            try:
                self._mon_stream.stop()
                self._mon_stream.close()
            except Exception:
                pass
            self._mon_stream = None

    def _mon_callback(self, outdata, frames, time_info, status):
        try:
            parts = [self._mon_left] if len(self._mon_left) else []
            have = len(self._mon_left)
            while have < frames and self._mon_buf:
                b = self._mon_buf.popleft()
                parts.append(b)
                have += len(b)
            if have < frames:
                parts.append(np.zeros((frames - have, CHANNELS), np.float32))
            buf = np.concatenate(parts) if len(parts) > 1 else parts[0]
            self._mon_left = buf[frames:]
            outdata[:] = buf[:frames] * self.monitor_volume
        except Exception:
            outdata.fill(0)

    def close_stream(self):
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    # ---- Steuerung -------------------------------------------------------
    def _make_deck(self, track: Track, start: float = 0.0) -> Deck:
        src = Source(track.path, self.samplerate, start)
        return Deck(track, src, self.samplerate, start)

    def play(self, track: Track, start: float = 0.0, fade_out: float = 0.4,
             fade_in: float | None = None):
        """Titel sofort starten. Laufendes wird über fade_out Sek. ausgeblendet,
        der neue Titel über fade_in Sek. eingeblendet."""
        deck = self._make_deck(track, start)
        deck.source.wait_ready(1.0)
        if deck.source.error and deck.source.finished:
            self.events.put(("error", track, deck.source.error))
        if fade_in is None:
            fade_in = 0.05 if (start > 0 or fade_out > 0) else 0.0
        with self._lock:
            for d in self.decks:
                d.fade(0.0, fade_out)
            if fade_in > 0:
                deck.gain = 0.0
                deck.fade(1.0, fade_in)
            deck.fading_out = False
            deck.activated = True
            self.decks.append(deck)
            self.current = deck
            self.paused = False
            self._drop_preload()
        self.events.put(("started", track))

    def preload(self, track: Track | None):
        """Nächsten Titel im Hintergrund vorbereiten (für Crossfade/Gapless)."""
        with self._lock:
            if self.next_deck is not None and track is not None \
                    and self.next_deck.track.uid == track.uid:
                return
            self._drop_preload()
            if track is not None:
                self.next_deck = self._make_deck(track)

    def _drop_preload(self):
        if self.next_deck is not None:
            self.next_deck.source.close()
            self.next_deck = None

    def stop(self, fade: float = 0.3, event: bool = True):
        """Alles ausblenden (fade Sek.) und stoppen. Der Ausgabestream läuft weiter."""
        with self._lock:
            for d in self.decks:
                d.fade(0.0, max(0.01, fade))
            self.current = None
            self._drop_preload()
            self.paused = False
        if event:
            self.events.put(("stopped", None))

    def toggle_pause(self):
        with self._lock:
            if self.current is not None:
                self.paused = not self.paused
        return self.paused

    def seek(self, seconds: float):
        with self._lock:
            cur = self.current
        if cur is None:
            return
        deck = self._make_deck(cur.track, seconds)
        deck.source.wait_ready(1.0)
        with self._lock:
            if self.current is not cur:
                deck.source.close()
                return
            for d in self.decks:
                d.fade(0.0, 0.05)
            deck.gain = 0.0
            deck.fade(1.0, 0.05)
            self.decks.append(deck)
            self.current = deck

    @property
    def position(self) -> float:
        c = self.current
        return c.position if c else 0.0

    @property
    def current_track(self) -> Track | None:
        c = self.current
        return c.track if c else None

    @property
    def preloaded_track(self) -> Track | None:
        n = self.next_deck
        return n.track if n else None

    # ---- Audio-Callback --------------------------------------------------
    def _activate_next(self, fade_in: float):
        """Vorgeladenes Deck hörbar machen (aus dem Callback heraus)."""
        nd = self.next_deck
        self.next_deck = None
        if nd is None:
            return None
        if self.current is not None and fade_in > 0:
            self.current.fade(0.0, fade_in)
            nd.gain = 0.0
            nd.fade(1.0, fade_in)
        nd.activated = True
        self.decks.append(nd)
        self.current = nd
        self.events.put(("started", nd.track))
        return nd

    def _callback(self, outdata, frames, time_info, status):
        try:
            self._mix(outdata, frames)
        except Exception as e:  # niemals den Stream abschießen
            outdata.fill(0)
            self.events.put(("error", None, f"Audio-Callback: {e}"))

    def _mix(self, outdata, frames):
        out = np.zeros((frames, CHANNELS), np.float32)
        with self._lock:
            if self.paused:
                outdata[:] = out
                self.levels = [0.0, 0.0]
                return

            cur = self.current
            # Crossfade-Zeitpunkt erreicht?
            if (cur is not None and self.next_deck is not None and self.crossfade > 0
                    and not self.stop_after_current and not cur.fading_out
                    and not cur.track.no_xfade and not self.next_deck.track.no_xfade):
                rem = cur.remaining
                if rem is not None and rem <= self.crossfade:
                    self._activate_next(max(0.05, rem))

            for deck in list(self.decks):
                chunk = deck.source.read(frames)
                k = len(chunk)
                if k:
                    out[:k] += chunk * deck.envelope(k)[:, None]
                    deck.frames_played += k

                # Titel zu Ende -> nahtlos (gapless) den nächsten anhängen
                if deck is self.current and deck.source.finished:
                    if deck.source.error:
                        self.events.put(("error", deck.track, deck.source.error))
                    if self.stop_after_current:
                        self.stop_after_current = False
                        self.current = None
                        self._drop_preload()
                        self.events.put(("stopped_after", deck.track))
                    else:
                        nd = self._activate_next(0.0)
                        if nd is not None:
                            rest = frames - k
                            if rest > 0:
                                c2 = nd.source.read(rest)
                                if len(c2):
                                    out[k:k + len(c2)] += c2 * nd.envelope(len(c2))[:, None]
                                    nd.frames_played += len(c2)
                        else:
                            self.current = None
                            self.events.put(("ended", deck.track))

            for deck in list(self.decks):
                if deck.dead and deck is not self.current:
                    deck.source.close()
                    self.decks.remove(deck)
                elif deck.dead and deck is self.current and deck.fading_out:
                    deck.source.close()
                    self.decks.remove(deck)
                    self.current = None

        out *= self.volume
        np.clip(out, -1.0, 1.0, out=out)
        outdata[:] = out
        if self._mon_stream is not None:
            self._mon_buf.append(out.copy())
            while len(self._mon_buf) > 8:   # Latenz begrenzen (Uhren-Drift)
                self._mon_buf.popleft()
        self.levels = [float(np.abs(out[:, 0]).max(initial=0.0)),
                       float(np.abs(out[:, 1]).max(initial=0.0))]

    def shutdown(self):
        with self._lock:
            for d in self.decks:
                d.source.close()
            self.decks.clear()
            self._drop_preload()
            self.current = None
        self.close_monitor()
        self.close_stream()
