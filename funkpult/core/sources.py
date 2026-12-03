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


# ====================================================================== Live-Eingänge
class InputCapture:
    """Soundkarten-Eingang -> LiveChannel. Mono-Eingänge werden auf beide Seiten gelegt.
    `channels`: 1-basierte Kanalnummern des Geräts, z. B. [1, 2] (Stereo) oder [3] (nur Kanal 3)."""

    def __init__(self, channel, device_name: str, channels: list[int] | None = None, blocksize: int = 512,
                 open_timeout: float = 10.0):
        self.channel = channel
        self.error = ""
        self.stream = None
        self.opening = True
        self._closed = False
        self._lock = threading.Lock()
        self._t0 = time.monotonic()
        self._open_timeout = open_timeout
        # Das Gerät wird in einem eigenen Thread geöffnet: CoreAudio kann dabei hängen (Mikrofon-Freigabe,
        # Bluetooth, Treiber). Der Planer-Thread, der die Quelle anlegt, darf davon nie aufgehalten werden.
        threading.Thread(target=self._open, args=(device_name, channels, blocksize), name="eingang-oeffnen",
                         daemon=True).start()

    def _open(self, device_name: str, channels: list[int] | None, blocksize: int) -> None:
        channel = self.channel
        try:
            import sounddevice as sd

            from funkpult.core.output import input_device_index
            idx = input_device_index(device_name)
            info = sd.query_devices(idx, "input") if idx is not None else sd.query_devices(kind="input")
            chans = [c for c in (channels or [1, 2]) if 1 <= c <= int(info["max_input_channels"])] or [1]
            n_open = max(chans)
            sel = [c - 1 for c in chans]

            def cb(indata, frames, time_info, status):
                x = indata[:, sel]
                if x.shape[1] == 1:
                    x = np.repeat(x, 2, axis=1)
                elif x.shape[1] > 2:
                    x = x[:, :2]
                channel.write(np.ascontiguousarray(x, dtype=np.float32))

            stream = sd.InputStream(samplerate=channel.sr, channels=n_open, dtype="float32", device=idx,
                                    blocksize=blocksize, latency="low", callback=cb)
            stream.start()
        except Exception as e:
            self.error = f"Eingang nicht nutzbar: {e}"
            log.error("Eingang '%s': %s", device_name or "Standard", e)
            self.opening = False
            return
        with self._lock:
            if self._closed:                   # inzwischen geschlossen worden
                _close_stream(stream)
                self.opening = False
                return
            self.stream = stream
            self.opening = False
        if time.monotonic() - self._t0 > 2.0:
            log.warning("Eingang '%s' brauchte %.1f s zum Öffnen", device_name or "Standard", time.monotonic() - self._t0)

    @property
    def alive(self) -> bool:
        if self.opening:                       # öffnet noch – gilt als lebendig, solange es nicht ewig dauert
            if time.monotonic() - self._t0 > self._open_timeout:
                self.error = "Eingang öffnet nicht (Mikrofon-Freigabe? Gerät belegt?)"
                return False
            return True
        return bool(self.stream is not None and self.stream.active)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            stream, self.stream = self.stream, None
        if stream is not None:
            _close_stream(stream)


def _close_stream(stream) -> None:
    try:
        stream.stop()
        stream.close()
    except Exception as e:
        log.debug("Eingang schließen: %s", e)


class RelayCapture:
    """Internet-Stream (MP3/AAC/Ogg-URL, auch Icecast/Shoutcast) -> LiveChannel.
    ffmpeg dekodiert; bricht die Verbindung ab, wird mit wachsendem Abstand (2 … 30 s) neu verbunden."""

    def __init__(self, channel, url: str):
        self.channel = channel
        self.url = url
        self.error = ""
        self.connected = False
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, name=f"relay:{url[-30:]}", daemon=True)
        self._thread.start()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def _run(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            got = self._once()
            if self._stop.is_set():
                break
            self.connected = False
            backoff = 2.0 if got else min(30.0, backoff * 2)
            log.warning("Relay %s getrennt (%s) – neuer Versuch in %.0f s", self.url, self.error or "Ende", backoff)
            self._stop.wait(backoff)

    def _once(self) -> bool:
        if not FFMPEG:
            self.error = "ffmpeg fehlt"
            return False
        # -re: in Echtzeit lesen – Live-Streams kommen ohnehin so, Dateien im Netz (z. B. Nachrichten als MP3)
        # würden sonst schneller als abgespielt geladen und den Puffer überlaufen lassen
        cmd = [FFMPEG, "-nostdin", "-v", "error", "-re", "-reconnect", "1", "-reconnect_streamed", "1",
               "-reconnect_delay_max", "5", "-rw_timeout", "10000000", "-i", self.url, "-vn",
               "-f", "f32le", "-ac", str(CHANNELS), "-ar", str(self.channel.sr), "-"]
        if not self.url.lower().startswith(("http://", "https://")):
            cmd = [FFMPEG, "-nostdin", "-v", "error", "-re", "-i", self.url, "-vn", "-f", "f32le", "-ac",
                   str(CHANNELS), "-ar", str(self.channel.sr), "-"]       # lokale Datei/Gerät (Tests)
        got = False
        try:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            frame_bytes = CHANNELS * 4
            rest = b""
            out = self._proc.stdout
            while not self._stop.is_set():
                data = out.read(1024 * frame_bytes)
                if not data:
                    break
                data = rest + data
                usable = len(data) - len(data) % frame_bytes
                rest = data[usable:]
                if usable:
                    self.channel.write(np.frombuffer(data[:usable], np.float32).reshape(-1, CHANNELS))
                    if not got:
                        got, self.connected, self.error = True, True, ""
                        log.info("Relay verbunden: %s", self.url)
            if not self._stop.is_set():
                try:
                    err = self._proc.stderr.read().decode("utf-8", "replace").strip()
                except (OSError, ValueError):
                    err = ""
                self.error = err[-200:] or ("Stream beendet" if got else "keine Verbindung")
        except OSError as e:
            self.error = str(e)
        finally:
            p = self._proc
            if p is not None:
                if p.poll() is None:
                    try:
                        p.kill()
                    except OSError:
                        pass
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                for pipe in (p.stdout, p.stderr):
                    try:
                        pipe and pipe.close()
                    except OSError:
                        pass
        return got

    def close(self) -> None:
        self._stop.set()
        p = self._proc
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
