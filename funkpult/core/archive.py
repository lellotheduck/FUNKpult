"""Mitschnitt des Programms (S-7): stündliche MP3-Dateien mit Löschfrist.

Aufgenommen wird genau das, was gesendet wird (nach Lautstärke und Limiter, inkl. Live-Quellen und Cart).
Ablage: <Ordner>/<JJJJ-MM-TT>/<JJJJ-MM-TT>_<HH>-00.mp3 – eine Datei pro angefangener Stunde.
Ältere Dateien als die Löschfrist werden einmal pro Stunde entfernt (nur Funkpult-Mitschnitte, nichts anderes).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime

import numpy as np

from funkpult.core.media import FFMPEG, NO_WINDOW
from funkpult.core.ringbuffer import AudioRing

log = logging.getLogger("funkpult.archive")

FILE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-00(_\d+)?\.mp3$")
MIN_FREE_MB = 500


def default_folder() -> str:
    return os.path.join(os.path.expanduser("~"), "Music", "Funkpult Mitschnitt")


def segment_path(folder: str, now: datetime) -> str:
    day = now.strftime("%Y-%m-%d")
    base = os.path.join(folder, day, f"{day}_{now:%H}-00.mp3")
    if not os.path.exists(base):
        return base
    k = 2
    while os.path.exists(base[:-4] + f"_{k}.mp3"):      # z. B. nach Neustart in derselben Stunde
        k += 1
    return base[:-4] + f"_{k}.mp3"


def prune(folder: str, keep_days: int, now: float | None = None, skip_day: str = "") -> int:
    """Mitschnitte älter als keep_days löschen. Gibt die Anzahl gelöschter Dateien zurück."""
    if keep_days <= 0 or not os.path.isdir(folder):
        return 0
    limit = (now or time.time()) - keep_days * 86400
    n = 0
    for day in os.listdir(folder):
        d = os.path.join(folder, day)
        if day == skip_day or not (os.path.isdir(d) and re.match(r"^\d{4}-\d{2}-\d{2}$", day)):
            continue
        for f in os.listdir(d):
            p = os.path.join(d, f)
            if FILE_RE.match(f) and os.path.getmtime(p) < limit:
                try:
                    os.remove(p)
                    n += 1
                except OSError as e:
                    log.warning("Mitschnitt nicht löschbar: %s (%s)", p, e)
        try:
            if not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass
    if n:
        log.info("Mitschnitt: %d alte Datei(en) gelöscht (älter als %d Tage)", n, keep_days)
    return n


class ArchiveRecorder:
    def __init__(self, settings, engine, output, now_fn=datetime.now):
        self.settings = settings
        self.engine = engine
        self.output = output
        self.now = now_fn
        self._cfg = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.file = ""
        self.error = ""
        self.bytes_in = 0

    def config(self) -> tuple:
        s = self.settings
        return (bool(s.get("archive.enabled")), s.get("archive.folder") or default_folder(),
                int(s.get("archive.bitrate")), int(s.get("archive.keep_days")))

    def sync(self) -> None:
        cfg = self.config()
        if cfg == self._cfg:
            return
        self.stop()
        self._cfg = cfg
        if cfg[0]:
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=cfg, name="mitschnitt", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        self.output.set_taps_for("archive", [])
        self.file = ""

    def _encoder(self, path: str, bitrate: int) -> subprocess.Popen:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cmd = [FFMPEG, "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(self.engine.sr), "-ac", "2", "-i", "-",
               "-c:a", "libmp3lame", "-b:a", f"{bitrate}k", "-f", "mp3", path]
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=NO_WINDOW)

    @staticmethod
    def _close(enc: subprocess.Popen | None) -> None:
        if enc is None:
            return
        try:
            enc.stdin.close()
            enc.wait(timeout=10)            # MP3 sauber abschließen
        except (OSError, subprocess.TimeoutExpired):
            enc.kill()

    def _run(self, enabled: bool, folder: str, bitrate: int, keep_days: int) -> None:
        if not FFMPEG:
            self.error = "ffmpeg fehlt"
            return
        ring = AudioRing(self.engine.sr * 10)
        self.output.set_taps_for("archive", [ring])
        chunk = self.engine.sr // 5
        buf = np.zeros((chunk, 2), np.float32)
        enc, hour, last_prune = None, None, 0.0
        try:
            while not self._stop.is_set():
                now = self.now()
                key = now.strftime("%Y-%m-%d %H")
                if key != hour:                                  # neue Stunde -> neue Datei
                    self._close(enc)
                    enc = None
                    hour = key
                    if time.time() - last_prune > 3000:            # vor der neuen Datei aufräumen
                        last_prune = time.time()
                        try:
                            prune(folder, keep_days, skip_day=now.strftime("%Y-%m-%d"))
                        except OSError as e:
                            log.warning("Mitschnitt aufräumen: %s", e)
                    try:
                        os.makedirs(folder, exist_ok=True)
                        free_mb = shutil.disk_usage(folder).free / 1e6
                        if free_mb < MIN_FREE_MB:
                            self.error = f"zu wenig Speicherplatz ({free_mb:.0f} MB frei)"
                            log.error("Mitschnitt pausiert: %s", self.error)
                        else:
                            self.file = segment_path(folder, now)
                            enc = self._encoder(self.file, bitrate)
                            self.error = ""
                            log.info("Mitschnitt: %s", self.file)
                    except OSError as e:
                        self.error = f"Ordner nicht beschreibbar: {e}"
                        log.error("Mitschnitt: %s", self.error)
                n = ring.read_into(buf, chunk)
                if n == 0:
                    self._stop.wait(0.05)
                    continue
                if enc is None:
                    continue                                   # Fehlerzustand: Audio verwerfen, später erneut
                try:
                    enc.stdin.write(buf[:n].tobytes())
                    self.bytes_in += n
                except (OSError, ValueError) as e:
                    err = enc.stderr.read().decode("utf-8", "replace")[-200:] if enc.stderr else ""
                    self.error = f"Kodieren fehlgeschlagen: {err or e}"
                    log.error("Mitschnitt: %s", self.error)
                    self._close(enc)
                    enc, hour = None, None                      # nächste Runde: neu öffnen
                    self._stop.wait(5)
        finally:
            self._close(enc)
            self.output.set_taps_for("archive", [])

    def status(self) -> dict:
        en, folder, bitrate, keep = self._cfg or self.config()
        return {"enabled": en, "folder": folder, "bitrate": bitrate, "keep_days": keep,
                "recording": bool(self._thread and self._thread.is_alive() and self.file and not self.error),
                "file": self.file, "error": self.error}
