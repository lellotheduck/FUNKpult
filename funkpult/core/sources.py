"""Audioquellen: Dateien werden in einem eigenen Thread dekodiert und in einen Ringpuffer geschrieben.

Der Audio-Thread liest nur aus dem Ringpuffer – nie von der Platte, nie aus einem Prozess.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time

import numpy as np

from funkpult.core.media import FFMPEG, NO_WINDOW
from funkpult.core.ringbuffer import AudioRing

log = logging.getLogger("funkpult.source")

CHANNELS = 2
CHUNK = 4096


class _LinearResampler:
    """Streamfähiger linearer Resampler (nur für den seltenen Fall ohne ffmpeg)."""

    def __init__(self, in_sr: int, out_sr: int):
        self.ratio = in_sr / float(out_sr)
        self.pos = 0.0
        self.prev = None

    def process(self, block: np.ndarray) -> np.ndarray:
        buf = block if self.prev is None else np.concatenate([self.prev, block])
        last = len(buf) - 1
        if last < 1:
            self.prev = buf
            return np.zeros((0, block.shape[1]), np.float32)
        n = int(np.ceil((last - self.pos) / self.ratio))
        idx = self.pos + self.ratio * np.arange(max(n, 0))
        idx = idx[idx < last]
        if not len(idx):
            self.pos -= last
            self.prev = buf[-1:]
            return np.zeros((0, block.shape[1]), np.float32)
        i0 = idx.astype(np.int64)
        frac = (idx - i0)[:, None].astype(np.float32)
        out = buf[i0] * (1.0 - frac) + buf[i0 + 1] * frac
        self.pos = (idx[-1] + self.ratio) - last
        self.prev = buf[-1:]
        return out.astype(np.float32)


class FileSource:
    """Dekodiert eine Datei ab `start` Sekunden in einen Ringpuffer (Standard 8 s)."""

    def __init__(self, path: str, samplerate: int, start: float = 0.0, buffer_seconds: float = 8.0):
        self.path = path
        self.sr = samplerate
        self.start = max(0.0, float(start))
        self.ring = AudioRing(int(buffer_seconds * samplerate), CHANNELS)
        self.error: str | None = None
        self._done = threading.Event()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self.decoded_frames = 0
        self._thread = threading.Thread(target=self._run, name=f"decode:{path[-30:]}", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- Thread
    def _push(self, arr: np.ndarray) -> bool:
        pos = 0
        while pos < len(arr):
            if self._stop.is_set():
                return False
            n = self.ring.write(arr[pos:])
            pos += n
            if n == 0:
                time.sleep(0.02)
        self.decoded_frames += len(arr)
        return True

    def _run(self):
        try:
            if FFMPEG:
                self._run_ffmpeg()
            else:
                self._run_soundfile()
        except Exception as e:
            self.error = str(e)
            log.warning("Dekodieren fehlgeschlagen (%s): %s", self.path, e)
        finally:
            p = self._proc
            if p is not None:          # Prozess immer abräumen (keine Zombies im Dauerbetrieb)
                if p.poll() is None:
                    try:
                        p.kill()
                    except OSError:
                        pass
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    log.warning("ffmpeg-Prozess reagiert nicht: %s", self.path)
                for pipe in (p.stdout, p.stderr):
                    try:
                        pipe and pipe.close()
                    except OSError:
                        pass
            self._done.set()

    def _run_ffmpeg(self):
        cmd = [FFMPEG, "-nostdin", "-v", "error"]
        if self.start > 0:
            cmd += ["-ss", f"{self.start:.3f}"]
        cmd += ["-i", self.path, "-vn", "-f", "f32le", "-ac", str(CHANNELS), "-ar", str(self.sr), "-"]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        frame_bytes = CHANNELS * 4
        rest = b""
        out = self._proc.stdout
        while not self._stop.is_set():
            data = out.read(CHUNK * frame_bytes)
            if not data:
                break
            data = rest + data
            usable = len(data) - len(data) % frame_bytes
            rest = data[usable:]
            if usable and not self._push(np.frombuffer(data[:usable], np.float32).reshape(-1, CHANNELS)):
                break
        if self._stop.is_set():
            return
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        if self._proc.returncode not in (0, None):
            err = self._proc.stderr.read().decode("utf-8", "replace").strip()
            self.error = err[-300:] or f"ffmpeg-Fehlercode {self._proc.returncode}"
        elif self.decoded_frames == 0:
            self.error = "Datei enthält keine abspielbaren Audiodaten"

    def _run_soundfile(self):
        import soundfile as sf
        with sf.SoundFile(self.path) as f:
            if self.start > 0:
                f.seek(min(int(self.start * f.samplerate), max(0, f.frames - 1)))
            rs = _LinearResampler(f.samplerate, self.sr) if f.samplerate != self.sr else None
            while not self._stop.is_set():
                block = f.read(CHUNK, dtype="float32", always_2d=True)
                if not len(block):
                    break
                if block.shape[1] == 1:
                    block = np.repeat(block, 2, axis=1)
                elif block.shape[1] > 2:
                    block = block[:, :2]
                if rs is not None:
                    block = rs.process(block)
                if len(block) and not self._push(np.ascontiguousarray(block)):
                    break

    # --------------------------------------------------------------- Abfragen
    @property
    def finished(self) -> bool:
        return self._done.is_set() and self.ring.available() == 0

    @property
    def decoder_done(self) -> bool:
        return self._done.is_set()

    def wait_ready(self, timeout: float = 2.0, min_seconds: float = 0.3) -> bool:
        """Warten, bis etwas Audio gepuffert ist (NICHT im Audio-Thread aufrufen)."""
        need = int(min_seconds * self.sr)
        t0 = time.monotonic()
        while self.ring.available() < need and not self._done.is_set():
            if time.monotonic() - t0 > timeout:
                return False
            time.sleep(0.01)
        return self.error is None or self.ring.available() > 0

    def close(self):
        self._stop.set()
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.kill()
            except OSError:
                pass
