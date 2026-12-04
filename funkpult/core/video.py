"""Video-Stream: Bild und Ton an einen eigenen Server (RTMP/RTMPS, SRT falls ffmpeg es kann).

Der normale Radio-Stream (Icecast/Shoutcast) läuft unabhängig daneben weiter.

- **Ton** ist immer das Programm (derselbe Abzweig hinter der Engine wie Streams und Mitschnitt).
- **Bild** kommt von der Quelle, die gerade auf Sendung ist, wenn bei ihr ein Bild-Gerät eingetragen ist
  (z. B. ein Capture-Gerät hinter einem Dante-AV-Empfänger, das am Mac als Kamera erscheint).
  Ohne Bild-Quelle auf Sendung ist das Bild **schwarz**.
- Die Bilder werden an den Ton-Takt gekoppelt: pro `sr / fps` gesendeter Ton-Samples genau ein Bild. So laufen
  Bild und Ton auch über viele Stunden nicht auseinander, egal wie genau die Kamera ihre Bildrate einhält.
- Bild-Geräte liest je ein eigener ffmpeg-Prozess (AVFoundation) als Rohbilder; gesendet wird jeweils das neueste.
- „Testbild (Funkpult)“ ist ein eingebautes Bild-Gerät zum Ausprobieren ohne Kamera.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.parse

import numpy as np

from funkpult.core import secrets
from funkpult.core.media import FFMPEG, NO_WINDOW
from funkpult.core.ringbuffer import AudioRing

log = logging.getLogger("funkpult.video")

TEST_DEVICE = "Testbild (Funkpult)"
SIZES = ("1280x720", "1920x1080", "960x540", "640x360")
FPS_CHOICES = (25, 30, 50, 60)
STALE_S = 2.0               # so lange kein neues Bild vom Gerät -> schwarz
RETRY_S = 3.0               # Bild-Gerät weg: so oft neu versuchen
KEY_TIMEOUT_S = 10.0        # so lange darf der Schlüsselbund brauchen
CONNECT_TIMEOUT_S = 15.0    # so lange darf der Encoder brauchen, bis beim Server Daten ankommen
MAX_DELAY_MS = 1000         # Ton bzw. Bild höchstens 1 s verzögern
_CAPTURE_RATES = (None, 30, 25, 60, 50, 29.97, 59.94, 24)


class VideoError(Exception):
    pass


def parse_size(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{2,4})\s*[x×]\s*(\d{2,4})\s*", str(text or ""))
    if not m:
        raise VideoError(f"Bildgröße wie 1280x720 angeben, nicht {text!r}")
    w, h = int(m.group(1)), int(m.group(2))
    if w % 2 or h % 2 or not (160 <= w <= 3840 and 90 <= h <= 2160):
        raise VideoError("Bildgröße: gerade Zahlen zwischen 160x90 und 3840x2160")
    return w, h


def black_frame(w: int, h: int) -> bytes:
    """Schwarzes Bild in yuv420p (Y = 16, U = V = 128 – „Studio-Schwarz“)."""
    return bytes([16]) * (w * h) + bytes([128]) * (w * h // 2)


def frame_bytes(w: int, h: int) -> int:
    return w * h * 3 // 2


# ------------------------------------------------------------------ ffmpeg-Fähigkeiten
_caps: dict[str, set] = {}


def _ffmpeg_list(kind: str) -> set:
    """Namen aus `ffmpeg -encoders` bzw. `-protocols` (zwischengespeichert)."""
    if kind in _caps:
        return _caps[kind]
    names: set = set()
    if FFMPEG:
        try:
            out = subprocess.run([FFMPEG, "-hide_banner", f"-{kind}"], capture_output=True, text=True, timeout=10,
                                 stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
            for line in out.splitlines():
                parts = line.split()
                if kind == "encoders" and len(parts) >= 2 and len(parts[0]) == 6:
                    names.add(parts[1])
                elif kind == "protocols" and len(parts) == 1:
                    names.add(parts[0])
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("ffmpeg-Fähigkeiten nicht lesbar: %s", e)
    _caps[kind] = names
    return names


def pick_encoder(choice: str = "auto", avoid: set | None = None) -> str:
    enc = _ffmpeg_list("encoders") - (avoid or set())
    if choice in ("h264_videotoolbox", "libx264"):
        if choice in enc:
            return choice
        raise VideoError(f"ffmpeg kann {choice} nicht")
    if sys.platform == "darwin" and "h264_videotoolbox" in enc:
        return "h264_videotoolbox"          # Apple-Hardware: kaum Prozessorlast
    if "libx264" in enc:
        return "libx264"
    raise VideoError("ffmpeg hat keinen H.264-Encoder")


def check_url(url: str) -> str:
    """Ziel-Adresse prüfen. Gibt das ffmpeg-Ausgabeformat zurück (flv oder mpegts)."""
    u = (url or "").strip()
    scheme = u.split("://", 1)[0].lower() if "://" in u else ""
    if scheme in ("rtmp", "rtmps"):
        fmt = "flv"
    elif scheme == "srt":
        fmt = "mpegts"
    else:
        raise VideoError("Die Server-Adresse muss mit rtmp://, rtmps:// oder srt:// beginnen")
    if not urllib.parse.urlsplit(u).hostname:
        raise VideoError("In der Server-Adresse fehlt der Servername")
    protos = _ffmpeg_list("protocols")
    if protos and scheme not in protos:
        raise VideoError(f"Das eingebaute ffmpeg kann kein {scheme.upper()} – bitte RTMP verwenden")
    return fmt


def target_url(url: str, key: str) -> str:
    """Adresse + Stream-Schlüssel. RTMP: als letzter Pfadteil; SRT: als streamid."""
    u = url.strip()
    if not key:
        return u
    if u.lower().startswith("srt://"):
        return u + ("&" if "?" in u else "?") + "streamid=" + urllib.parse.quote(key, safe=":/=,")
    return u.rstrip("/") + "/" + key


def redact(url: str) -> str:
    """Adresse ohne Schlüssel/Passwort – für Status und Protokoll."""
    return re.sub(r"(streamid|passphrase)=[^&]*", r"\1=…", url)


# ------------------------------------------------------------------ Bild-Geräte
def list_video_devices(timeout: float = 10.0) -> list[str]:
    """Bild-Geräte des Macs (Kameras, Capture-Karten) plus das eingebaute Testbild."""
    names: list[str] = []
    if sys.platform == "darwin" and FFMPEG:
        try:
            err = subprocess.run([FFMPEG, "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                                 capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL).stderr
            names = parse_avfoundation_list(err)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("Bild-Geräte nicht lesbar: %s", e)
    return names + [TEST_DEVICE]


def parse_avfoundation_list(text: str) -> list[str]:
    out, in_video = [], False
    for line in text.splitlines():
        if "AVFoundation video devices" in line:
            in_video = True
            continue
        if "AVFoundation audio devices" in line:
            break
        m = re.search(r"\]\s*\[(\d+)\]\s*(.+?)\s*$", line)
        if in_video and m:
            name = m.group(2)
            if not name.startswith("Capture screen"):     # Bildschirm-Aufnahme braucht eine eigene Freigabe
                out.append(name)
    return out


def capture_input_args(device: str, rate) -> list[str]:
    if device == TEST_DEVICE:
        return ["-re", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25"]
    if sys.platform != "darwin":
        raise VideoError("Bild-Geräte gibt es nur unter macOS")
    return ["-f", "avfoundation", *(["-framerate", str(rate)] if rate else []), "-i", f"{device}:none"]


class VideoCapture:
    """Liest ein Bild-Gerät als Rohbilder (yuv420p, w×h) und hält immer das neueste Bild bereit."""

    def __init__(self, device: str, w: int, h: int, fps: int):
        self.device, self.w, self.h, self.fps = device, w, h, fps
        self.size = frame_bytes(w, h)
        self.latest: bytes | None = None
        self.latest_at = 0.0
        self.frames = 0
        self.error = ""
        self._proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._rate_idx = 0
        self._thread = threading.Thread(target=self._run, name=f"bild:{device}", daemon=True)
        self._thread.start()

    def frame(self) -> bytes | None:
        """Neuestes Bild oder None, wenn das Gerät gerade nichts liefert."""
        if self.latest is not None and time.monotonic() - self.latest_at < STALE_S:
            return self.latest
        return None

    def _cmd(self) -> list[str]:
        w, h = self.w, self.h
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
              f"fps={self.fps},format=yuv420p")
        return [FFMPEG, "-nostdin", "-hide_banner", "-v", "error",
                *capture_input_args(self.device, _CAPTURE_RATES[self._rate_idx]),
                "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"]

    def _run(self) -> None:
        while not self._stop.is_set():
            err_lines: list[str] = []
            try:
                if not FFMPEG:
                    raise VideoError("ffmpeg fehlt")
                self._proc = subprocess.Popen(self._cmd(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE, creationflags=NO_WINDOW)
            except (OSError, VideoError) as e:
                self.error = str(e)
                if self._stop.wait(RETRY_S):
                    break
                continue
            proc = self._proc

            def read_err():
                for raw in proc.stderr:
                    err_lines.append(raw.decode("utf-8", "replace").strip())
                    del err_lines[:-20]
            te = threading.Thread(target=read_err, daemon=True)
            te.start()
            got = 0
            try:
                while not self._stop.is_set():
                    buf = proc.stdout.read(self.size)
                    if not buf or len(buf) < self.size:
                        break
                    self.latest, self.latest_at = buf, time.monotonic()
                    self.frames += 1
                    got += 1
                    if got == 1:
                        self.error = ""
                        log.info("Bild-Gerät liefert: %s", self.device)
            finally:
                _kill(proc)
                te.join(timeout=2)
            if self._stop.is_set():
                break
            msg = " ".join(err_lines[-3:])
            if got == 0 and "framerate" in msg.lower() and self._rate_idx + 1 < len(_CAPTURE_RATES):
                self._rate_idx += 1          # Gerät mag diese Bildrate nicht – nächste probieren
                continue
            self.error = _explain_capture_error(msg) if got == 0 else "Bild-Gerät hat aufgehört zu liefern"
            log.warning("Bild-Gerät '%s': %s", self.device, msg or self.error)
            self._stop.wait(RETRY_S)

    def close(self) -> None:
        self._stop.set()
        if self._proc is not None:
            _kill(self._proc)
        self._thread.join(timeout=5)


def _explain_capture_error(msg: str) -> str:
    low = msg.lower()
    if "not authorized" in low or "permission" in low or "denied" in low:
        return ("Kein Zugriff auf die Kamera – Systemeinstellungen → Datenschutz & Sicherheit → Kamera → "
                "Funkpult erlauben")
    if "no such" in low or "not found" in low or "could not find" in low or "invalid device" in low:
        return "Bild-Gerät nicht gefunden – angeschlossen?"
    return msg[-200:] or "Bild-Gerät liefert kein Bild"


def _kill(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
        proc.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        pass


# ------------------------------------------------------------------ Video-Stream
class VideoStreamer:
    """Sendet Programm-Ton + Bild der Quelle auf Sendung an einen eigenen Server."""

    def __init__(self, settings, engine, output, picture_sources=lambda: [], secret_fn=None):
        """`picture_sources()` liefert die Quellen mit Bild-Gerät in Vorrang-Reihenfolge:
        [{"id", "name", "device", "enabled", "on_air"}]."""
        self.settings = settings
        self.engine = engine
        self.output = output
        self.picture_sources = picture_sources
        self.secret_fn = secret_fn or secrets.get_secret
        self._cfg = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.captures: dict[str, VideoCapture] = {}
        self.state = "aus"
        self.error = ""
        self.picture = ""
        self.encoder = ""
        self.connected_since: float | None = None
        self.bytes_sent = 0
        self.frames_sent = 0
        self.reconnects = 0
        self.ffmpeg_msg = ""
        self._keys: dict[str, str] = {}
        self._avoid: set = set()           # Encoder, die hier nichts geliefert haben (Rückfall bei „auto“)

    def config(self) -> tuple:
        s = self.settings
        return (bool(s.get("video.enabled")), (s.get("video.url") or "").strip(), s.get("video.key_ref") or "",
                s.get("video.size") or "1280x720", int(s.get("video.fps")), int(s.get("video.bitrate")),
                int(s.get("video.audio_bitrate")), s.get("video.encoder") or "auto",
                max(-MAX_DELAY_MS, min(MAX_DELAY_MS, int(s.get("video.audio_delay_ms")))))

    def sync(self) -> None:
        cfg = self.config()
        if cfg == self._cfg:
            return
        self.stop()
        self._cfg = cfg
        if cfg[0] and cfg[1]:
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(cfg,), name="video-stream", daemon=True)
            self._thread.start()
        else:
            self.state = "aus" if not cfg[0] else "unvollständig"

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        self.output.set_taps_for("video", [])
        self._close_captures()
        self.state, self.connected_since, self.picture = "aus", None, ""

    def _close_captures(self) -> None:
        for cap in self.captures.values():
            cap.close()
        self.captures.clear()

    # ------------------------------------------------------------ Bildwahl
    def _sync_captures(self, w: int, h: int, fps: int) -> None:
        wanted = {p["device"] for p in self.picture_sources() if p.get("enabled") and p.get("device")}
        for dev in list(self.captures):
            if dev not in wanted:
                self.captures.pop(dev).close()
        for dev in wanted:
            if dev not in self.captures:
                self.captures[dev] = VideoCapture(dev, w, h, fps)

    def current_picture(self) -> tuple[str, bytes | None]:
        """(Name der Quelle, Bild) – die erste Quelle auf Sendung mit Bild-Gerät, sonst ("", None) = schwarz."""
        for p in self.picture_sources():
            if p.get("on_air") and p.get("device"):
                cap = self.captures.get(p["device"])
                frame = cap.frame() if cap else None
                if frame is not None:
                    return p.get("name") or p["device"], frame
        return "", None

    # ------------------------------------------------------------ Ablauf
    def _encoder_cmd(self, cfg: tuple, video_fd: int) -> list[str]:
        _en, url, key_ref, size, fps, vbr, abr, enc_choice, _delay = cfg
        w, h = parse_size(size)
        fmt = check_url(url)
        enc = pick_encoder(enc_choice, self._avoid if enc_choice == "auto" else None)
        self.encoder = enc
        key = self._key(key_ref)
        gop = str(max(1, fps * 2))                    # alle 2 s ein Schlüsselbild (Vorgabe vieler Server)
        if enc == "h264_videotoolbox":
            venc = ["-c:v", "h264_videotoolbox", "-realtime", "1", "-allow_sw", "1", "-profile:v", "high"]
        else:
            venc = ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-profile:v", "high"]
        return [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-nostats", "-progress", "pipe:1",
                "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-r", str(fps),
                "-thread_queue_size", "64", "-i", f"pipe:{video_fd}",
                "-f", "f32le", "-ar", str(self.engine.sr), "-ac", "2", "-thread_queue_size", "64", "-i", "pipe:0",
                "-map", "0:v", "-map", "1:a",
                *venc, "-pix_fmt", "yuv420p", "-b:v", f"{vbr}k", "-maxrate", f"{vbr}k", "-bufsize", f"{vbr * 2}k",
                "-g", gop, "-keyint_min", gop,
                "-c:a", "aac", "-b:a", f"{abr}k", "-ar", "48000" if self.engine.sr == 48000 else "44100",
                "-f", fmt, *(["-flvflags", "no_duration_filesize"] if fmt == "flv" else []),
                target_url(url, key)]

    def _run(self, cfg: tuple) -> None:
        backoff = 2.0
        ring = AudioRing(self.engine.sr * 10)
        self.output.set_taps_for("video", [ring])
        try:
            while not self._stop.is_set():
                self.state, self.connected_since = "verbinde", None
                try:
                    err = self._session(cfg, ring)
                except VideoError as e:
                    err = str(e)
                if self.connected_since is None and re.search(r"videotoolbox|vt_|opening (output|encoder)|"
                                                              r"error initializing output", err or "", re.I):
                    self._fallback(cfg, f"meldet einen Fehler ({err[:80]})")
                if self._stop.is_set():
                    break
                self.state, self.error = "getrennt", err or "Verbindung beendet"
                log.warning("Video-Stream: %s – neuer Versuch in %.0f s", self.error, backoff)
                self.reconnects += 1
                if self._stop.wait(backoff):
                    break
                backoff = min(30.0, backoff * 2)
                if self.connected_since is None:
                    continue
                backoff = 2.0
        finally:
            self.output.set_taps_for("video", [])
            self._close_captures()
            self.state = "aus"

    def _session(self, cfg: tuple, ring: AudioRing) -> str:
        if not FFMPEG:
            raise VideoError("ffmpeg fehlt")
        _en, url, _k, size, fps, *_rest, delay_ms = cfg
        w, h = parse_size(size)
        if fps not in FPS_CHOICES:
            raise VideoError(f"Bildrate: {', '.join(map(str, FPS_CHOICES))}")
        black = black_frame(w, h)
        r_fd, w_fd = os.pipe()
        try:
            cmd = self._encoder_cmd(cfg, r_fd)
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    pass_fds=(r_fd,), creationflags=NO_WINDOW)
        except BaseException:
            os.close(r_fd)
            os.close(w_fd)
            raise
        os.close(r_fd)
        vpipe = os.fdopen(w_fd, "wb", buffering=0)
        err_lines: list[str] = []
        done = threading.Event()
        vq: queue.Queue = queue.Queue(maxsize=max(8, fps * 2))
        result = {"err": ""}

        def read_err():
            for raw in proc.stderr:
                err_lines.append(raw.decode("utf-8", "replace").strip())
                del err_lines[:-20]
                self.ffmpeg_msg = err_lines[-1][-200:]

        def read_progress():
            for raw in proc.stdout:
                k, _, v = raw.decode("utf-8", "replace").strip().partition("=")
                if k == "total_size" and v.isdigit() and int(v) > 0:
                    self.bytes_sent = int(v)
                    if self.connected_since is None:
                        self.connected_since, self.state, self.error = time.time(), "verbunden", ""
                        log.info("Video-Stream verbunden: %s (%s, %s)", redact(url), size, self.encoder)

        def writer(q: queue.Queue, pipe, what: str):
            """Je ein Schreiber für Bild und Ton: ffmpeg liest beide Eingänge unabhängig – wartet es z. B. beim
            Start auf das erste Bild, darf das Schreiben des Tons den Ablauf nicht blockieren."""
            try:
                while not done.is_set():
                    try:
                        data = q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    pipe.write(data)
            except (OSError, ValueError) as e:
                result["err"] = result["err"] or f"Encoder-Fehler ({what}): {e}"
            finally:
                done.set()

        aq: queue.Queue = queue.Queue(maxsize=300)       # ≈ 6 s Ton in 20-ms-Blöcken
        threads = [threading.Thread(target=read_err, daemon=True), threading.Thread(target=read_progress, daemon=True),
                   threading.Thread(target=writer, args=(vq, vpipe, "Bild"), daemon=True),
                   threading.Thread(target=writer, args=(aq, proc.stdin, "Ton"), daemon=True)]
        for t in threads:
            t.start()
        sr = self.engine.sr
        chunk = max(256, sr // 50)
        tmp = np.zeros((chunk, 2), np.float32)
        ring.skip(ring.available())                      # keinen alten Stau senden
        audio_frames = session_frames = 0
        # Lippensynchron: Ton verzögern = Stille vorweg nur im Ton; Bild verzögern = schwarze Bilder vorweg nur
        # im Bild. Danach laufen beide wieder im selben Takt, nur gegeneinander verschoben.
        lead = (-delay_ms) * fps // 1000 if delay_ms < 0 else 0
        last_cap_sync = 0.0
        started = time.monotonic()
        try:
            if delay_ms > 0:
                aq.put(np.zeros((sr * delay_ms // 1000, 2), np.float32).tobytes(), timeout=5)
            for _ in range(lead):
                vq.put(black, timeout=5)                 # passt immer: Warteschlange fasst 2 s, Versatz ≤ 1 s
            session_frames = lead
            while not done.is_set() and not self._stop.is_set():
                now = time.monotonic()
                if now - last_cap_sync > 1.0:
                    last_cap_sync = now
                    self._sync_captures(w, h, fps)
                if proc.poll() is not None:
                    break
                if self.connected_since is None and now - started > CONNECT_TIMEOUT_S and session_frames > fps * 5:
                    # Encoder bekommt Bild und Ton, liefert aber nichts aus (z. B. Apple-Hardware-Encoder in einer
                    # virtuellen Maschine) – bei „automatisch“ beim nächsten Versuch x264 nehmen
                    self._fallback(cfg, "liefert nichts")
                    raise VideoError(f"Encoder {self.encoder} liefert nach {CONNECT_TIMEOUT_S:.0f} s nichts aus"
                                     + (f" ({self.ffmpeg_msg})" if self.ffmpeg_msg else ""))
                n = ring.read_into(tmp, chunk)
                if n == 0:
                    if audio_frames == 0 and now - started > CONNECT_TIMEOUT_S:
                        raise VideoError(f"kein Ton vom Programm seit {CONNECT_TIMEOUT_S:.0f} s – ohne Ton entstehen "
                                         "keine Bilder (Ausgabe-Soundkarte läuft nicht?)")
                    time.sleep(0.01)
                    continue
                try:
                    aq.put(tmp[:n].tobytes(), timeout=5)
                except queue.Full:
                    raise VideoError("Encoder nimmt keinen Ton mehr an") from None
                audio_frames += n
                due = audio_frames * fps // sr + lead    # Bilder am Ton-Takt: genau fps pro Sekunde Ton
                if due > session_frames:
                    name, frame = self.current_picture()
                    self.picture = name
                    while session_frames < due:
                        try:
                            vq.put(frame or black, timeout=5)
                        except queue.Full:
                            raise VideoError("Encoder nimmt keine Bilder mehr an") from None
                        session_frames += 1
                        self.frames_sent += 1
        except (OSError, ValueError) as e:
            result["err"] = result["err"] or f"Encoder-Fehler: {e}"
        finally:
            done.set()
            for f in (proc.stdin, vpipe):
                try:
                    f.close()
                except OSError:
                    pass
            _kill(proc)
            for t in threads:
                t.join(timeout=3)
        msg = " ".join(err_lines[-3:])
        return _explain_stream_error(msg) if msg else result["err"] or "Encoder beendet"

    def _key(self, ref: str) -> str:
        """Stream-Schlüssel aus dem Schlüsselbund – mit Zeitgrenze: Fragt macOS erst um Erlaubnis (z. B. nach einem
        Update der App), würde der Zugriff sonst unbemerkt ewig warten. Einmal gelesen, wird er gemerkt."""
        if not ref:
            return ""
        if ref in self._keys:
            return self._keys[ref]
        box: dict = {}

        def read():
            try:
                box["v"] = self.secret_fn(ref)
            except Exception as e:          # Schlüsselbund kaputt/gesperrt
                box["e"] = e
        t = threading.Thread(target=read, name="schluesselbund", daemon=True)
        t.start()
        t.join(KEY_TIMEOUT_S)
        if "e" in box:
            raise VideoError(f"Stream-Schlüssel nicht lesbar: {box['e']}")
        if "v" not in box:
            raise VideoError("Schlüsselbund antwortet nicht – wartet macOS auf deine Erlaubnis? (Fenster „Funkpult "
                             "möchte auf den Schlüsselbund zugreifen“: „Immer erlauben“)")
        self._keys[ref] = box["v"]
        return box["v"]

    def _fallback(self, cfg: tuple, why: str) -> None:
        """Bei Encoder „automatisch“: Apple-Hardware-Encoder für diese Sitzung meiden, nächster Versuch mit x264."""
        if cfg[7] == "auto" and self.encoder == "h264_videotoolbox" and "h264_videotoolbox" not in self._avoid:
            self._avoid.add("h264_videotoolbox")
            log.warning("Video-Stream: Apple-Encoder %s – wechsle auf x264", why)

    def status(self) -> dict:
        en, url, key_ref, size, fps, vbr, abr, enc, delay = self.config()   # aktuelle Einstellungen, nicht die
        # des letzten Abgleichs (der kommt erst im nächsten Wartungstakt)
        caps = {d: {"error": c.error, "frames": c.frames, "live": c.frame() is not None}
                for d, c in self.captures.items()}
        return {"enabled": en, "url": redact(url), "key": bool(key_ref), "size": size, "fps": fps,
                "bitrate": vbr, "audio_bitrate": abr, "audio_delay_ms": delay, "encoder": self.encoder or enc, "state": self.state,
                "error": self.error, "connected_since": self.connected_since, "bytes_sent": self.bytes_sent,
                "reconnects": self.reconnects, "picture": self.picture or "schwarz", "devices": caps,
                "frames_sent": self.frames_sent, "ffmpeg_msg": self.ffmpeg_msg}


def _explain_stream_error(msg: str) -> str:
    low = msg.lower()
    if "connection refused" in low:
        return "Server lehnt die Verbindung ab – Adresse und Port prüfen"
    if "timed out" in low or "timeout" in low:
        return "Server antwortet nicht – Adresse prüfen, Netz erreichbar?"
    if "unauthorized" in low or "forbidden" in low or "401" in low or "403" in low:
        return "Server lehnt ab – Stream-Schlüssel prüfen"
    if "name or service not known" in low or "nodename nor servname" in low or "failed to resolve" in low:
        return "Servername nicht gefunden – Adresse prüfen"
    return msg[-200:]
