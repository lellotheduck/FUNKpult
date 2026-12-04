"""Der Sendekern: verbindet Datenbank, Engine, Ausgabe, Streams, Planer und Schnittstelle.

Läuft als eigener Prozess ohne Oberfläche (unter macOS von launchd gestartet und überwacht).
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
import time

from funkpult import __version__, build_id, paths
from funkpult.core import media
from funkpult.core.engine import Engine
from funkpult.core.output import OutputManager, PreviewPlayer
from funkpult.core.planner import SAFE_MODE_STARTS, SAFE_MODE_WINDOW_S, Planner
from funkpult.core.streaming import StreamManager
from funkpult.data import backup
from funkpult.data.db import open_database
from funkpult.data.import_v1 import import_v1
from funkpult.data.repo import Repo
from funkpult.data.settings import Settings

log = logging.getLogger("funkpult.core")

EXIT_RESTART = 75     # launchd startet den Kern bei Exit != 0 neu (KeepAlive/SuccessfulExit=false)


def read_journal() -> dict | None:
    try:
        with open(paths.journal_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def check_crash_loop(journal: dict | None) -> str | None:
    """Unsaubere Starts zählen. Ab 3 in 10 Minuten: sicherer Modus (PDF 32.5)."""
    try:
        with open(paths.starts_path(), encoding="utf-8") as f:
            starts = json.load(f)
    except (OSError, ValueError):
        starts = []
    now = time.time()
    if journal is not None and not journal.get("clean", False):
        starts = [t for t in starts if now - t < SAFE_MODE_WINDOW_S] + [now]
    else:
        starts = []
    paths.atomic_write(paths.starts_path(), json.dumps(starts))
    if len(starts) >= SAFE_MODE_STARTS:
        return f"{len(starts)} unsaubere Starts in {SAFE_MODE_WINDOW_S // 60} Minuten"
    return None


class Core:
    def __init__(self, api_port: int | None = None, bind_host: str | None = None, device_override: str | None = None):
        self.started_at = time.time()
        log.info("Start: Datenbank öffnen")
        from funkpult.data.export import apply_pending_import
        try:
            self.restore_report = apply_pending_import()     # vorbereiteter ZIP-Import (S-9)
        except OSError as e:
            log.error("Vorbereiteter Import nicht übernehmbar: %s", e)
            self.restore_report = {"status": "fehler", "error": str(e)}
        self.db = open_database()
        self.repo = Repo(self.db)
        self.settings = Settings(self.db)
        self.import_report = import_v1(self.db, self.repo, self.settings, paths.legacy_config_path())
        if self.import_report:
            log.info("Übernahme aus Version 1: %s", self.import_report)
        try:
            backup.backup_if_due(self.db)
        except Exception:
            log.exception("Sicherung fehlgeschlagen")
        # Stunden-Jingle aus Vorabversionen als System-Ereignis kennzeichnen (nur in den Einstellungen sichtbar)
        self.db.execute("UPDATE events SET group_name='stundenjingle', name='Stunden-Jingle'"
                        " WHERE group_name='' AND name LIKE 'Stunden-Jingle%'")
        log.info("Start: Engine und Dienste anlegen")
        self.engine = Engine(int(self.settings.get("audio.samplerate")))
        self.output = OutputManager(self.engine)
        self.preview = PreviewPlayer(self.engine.sr)
        from funkpult.core.archive import ArchiveRecorder
        self.archive = ArchiveRecorder(self.settings, self.engine, self.output)
        from funkpult.core.auth import SessionStore
        self.sessions = SessionStore(lambda: self.settings.get("users.session_hours"))
        self.streams = StreamManager(self.repo, self.engine, self.output)
        self.planner = Planner(self.engine, self.repo, self.settings, on_track=self._on_track)
        from funkpult.core.analysis import AnalysisService
        from funkpult.core.library import LibraryService
        self.library = LibraryService(self.repo)
        self.analysis = AnalysisService(self.repo, self.planner)
        self.recover_message = ""
        self.safe_mode = None
        self._device_override = device_override
        self._stop = threading.Event()
        self.exit_code = 0
        self.build = build_id()
        self._api_port = api_port
        self._bind_host = bind_host
        self.api = None
        self._audio_rev = None
        self.nowplaying = ""
        from funkpult.core.webhook import NowPlayingWebhook
        self.webhook = NowPlayingWebhook(self.settings)
        from funkpult.core.video import VideoStreamer
        self._pic: list[dict] = []
        self._pic_at = 0.0
        self.video = VideoStreamer(self.settings, self.engine, self.output, picture_sources=self._picture_sources)

    # ------------------------------------------------------------------ Start
    def start(self) -> None:
        from funkpult.core.api import ApiServer

        log.info("Start: Journal lesen")
        journal = read_journal()
        self.safe_mode = check_crash_loop(journal)
        log.info("Start: Planer starten")
        # Reihenfolge: zuerst die Schnittstelle (Oberfläche kann sofort verbinden), dann Audio –
        # ein hängender Audiotreiber blockiert so nie den ganzen Kern
        self.planner.start()
        log.info("Start: Schnittstelle öffnen")
        self.api = ApiServer(self, port=self._api_port, host=self._bind_host)
        self.api.start()
        log.info("Start: Audio-Ausgang öffnen")
        self._apply_audio_settings(force=True)
        log.info("Start: Streams")
        self.streams.sync(force=True)
        self.recover_message = self.planner.call(self.planner.recover, journal, self.safe_mode)
        log.info("Sendekern %s gestartet (%s)", __version__, self.recover_message)
        self._prevent_sleep()
        self._hk_thread = threading.Thread(target=self._housekeeping, name="housekeeping", daemon=True)
        self._hk_thread.start()
        self.library.start()
        self.analysis.start()

    def run_forever(self) -> int:
        def on_signal(signum, frame):
            log.info("Signal %s – beende Sendekern", signum)
            self.request_stop(0)
        for s in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(s, on_signal)
            except ValueError:
                pass   # nicht im Hauptthread (Tests)
        while not self._stop.wait(0.5):
            pass
        self.shutdown()
        return self.exit_code

    def request_stop(self, code: int = 0) -> None:
        self.exit_code = code
        self._stop.set()

    def shutdown(self) -> None:
        log.info("Sendekern wird beendet")
        # Wartungsschleife zuerst anhalten – sie öffnet sonst Audio und Streams gleich wieder
        self._stop.set()
        hk = getattr(self, "_hk_thread", None)
        if hk is not None and hk is not threading.current_thread():
            hk.join(timeout=10)
        try:
            self.planner.call(self.planner.write_clean_journal)
        except Exception:
            log.exception("Journal beim Beenden")
        if self.api:
            self.api.stop()
        self.library.stop()
        self.analysis.stop()
        self.planner.stop_thread()
        self.streams.close()
        self.video.stop()
        self.archive.stop()
        self.preview.stop()
        self.output.close()
        self.webhook.close()
        self._write_nowplaying("")
        self.db.close()

    def _prevent_sleep(self) -> None:
        """macOS: Ruhezustand verhindern, solange der Kern läuft (Bildschirm darf ausgehen)."""
        if sys.platform != "darwin":
            return
        try:
            import subprocess
            subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            log.warning("Ruhezustand kann nicht verhindert werden: %s", e)

    # --------------------------------------------------------------- Laufend
    def _apply_audio_settings(self, force: bool = False) -> None:
        dev = self._device_override if self._device_override is not None else self.settings.get("audio.device")
        key = (dev, self.settings.get("audio.monitor_device"), self.settings.get("audio.monitor_volume"))
        if not force and key == self._audio_rev:
            return
        old = self._audio_rev
        self._audio_rev = key
        if force or old is None or old[0] != key[0]:
            self.output.open(dev)
        if force or old is None or old[1:] != key[1:]:
            self.output.set_monitor(key[1], (int(key[2]) / 100.0) ** 1.6)

    def _picture_sources(self) -> list[dict]:
        """Quellen mit Bild-Gerät (für den Video-Stream), höchstens alle 0,2 s neu gelesen."""
        now = time.monotonic()
        if now - self._pic_at > 0.2:
            self._pic_at = now
            try:
                from funkpult.core.sourcemgr import picture_sources
                self._pic = picture_sources(self.planner.sources.status())
            except RuntimeError:          # Quellen werden gerade im Planer-Thread umgebaut – nächstes Mal
                pass
        return self._pic

    def _prune_audit(self) -> None:
        """Änderungsprotokoll nach der Löschfrist aufräumen (Standard 1 Jahr) – Datensparsamkeit."""
        n = self.db.prune_audit(int(self.settings.get("audit.keep_days")))
        if n:
            log.info("Änderungsprotokoll: %d Einträge älter als %s Tage gelöscht", n, self.settings.get("audit.keep_days"))

    def _housekeeping(self) -> None:
        last_backup_check = time.time()
        last_prune = 0.0
        while not self._stop.wait(1.0):
            try:
                self.output.watch()
                self.preview.tick()
                self.archive.sync()
                self._apply_audio_settings()
                self.streams.sync()
                self.video.sync()
                if time.time() - last_prune > 86400:      # beim Start und dann täglich
                    last_prune = time.time()
                    self._prune_audit()
                if time.time() - last_backup_check > 3600:
                    last_backup_check = time.time()
                    backup.backup_if_due(self.db)
            except Exception:
                log.exception("Fehler in der Wartungsschleife")

    def _on_track(self, info: dict | None) -> None:
        text = ""
        if info:
            text = info.get("display") or media.display_name(info.get("title", ""), info.get("artist", ""),
                                                            info.get("path", ""))
        self.nowplaying = text
        self._write_nowplaying(text)
        self.streams.set_title(text)
        self.webhook.notify({**info, "display": text} if info else None)

    def _write_nowplaying(self, text: str) -> None:
        if not self.settings.get("nowplaying.enabled"):
            return
        path = self.settings.get("nowplaying.file") or paths.default_nowplaying_file()
        try:
            paths.atomic_write(path, text)
        except OSError as e:
            log.warning("Titel-Datei nicht schreibbar (%s): %s", path, e)

    # ----------------------------------------------------------------- Status
    def status(self) -> dict:
        snap = self.engine.snapshot
        return {
            "version": __version__, "build": self.build, "uptime_s": int(time.time() - self.started_at), "pid": os.getpid(),
            "player": {"state": snap.state, "current": snap.current, "position": snap.position,
                       "remaining": snap.remaining, "duration": snap.duration, "next": snap.next,
                       "levels": list(snap.levels), "underruns": snap.underruns, "held": snap.held,
                       "on_air": snap.on_air, "duck": round(snap.duck, 2),
                       "overlays": [{"title": o[0].get("display") or o[0].get("title"), "source": o[0].get("source"),
                                     "remaining": o[1], "button_id": o[0].get("button_id")} for o in snap.overlays]},
            "planner": self.planner.status(),
            "output": {"device": self.output.device_name, "status": self.output.status, "error": self.output.error,
                       "monitor": bool(self.output.monitor)},
            "streams": self.streams.status(),
            "webhook": self.webhook.status(),
            "video": self.video.status(),
            "nowplaying": self.nowplaying,
            "settings_rev": self.settings.revision,
            "rev": dict(self.repo.rev),
            "safe_mode": self.safe_mode,
            "recover": self.recover_message,
            "import_report": self.import_report,
            "ffmpeg": bool(media.FFMPEG),
            "library": {**self.library.progress, "analyzing": self.analysis.current,
                        "analyzed": self.analysis.done, "analysis_failed": self.analysis.failed},
            "limiter_db": round(self.engine.limiter_active, 1),
            "preview": self.preview.status(),
            "users_exist": self.repo.user_count() > 0,
            "archive": self.archive.status(),
            "restore_report": self.restore_report,
        }

    def start_preview(self, path: str, start: float = 0.0) -> dict:
        """Vorhören auf dem Mithör-Ausgang (sonst Standardgerät)."""
        if not os.path.exists(path):
            raise FileNotFoundError(f"Datei fehlt: {path}")
        dev = self.settings.get("audio.monitor_device") or ""
        vol = (int(self.settings.get("audio.monitor_volume")) / 100.0) ** 1.6
        self.preview.play(path, start, dev, vol, monitor=self.output.monitor)
        return self.preview.status()


def single_instance_lock():
    """Verhindert zwei Sendekerne auf demselben Datenordner."""
    import fcntl
    path = os.path.join(paths.data_dir(), "core.lock")
    fh = open(path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def run_core(argv: list[str] | None = None) -> int:
    from funkpult.core import logsetup

    argv = argv or []
    logsetup.setup("kern", console="--console" in argv)
    lock = single_instance_lock()
    if lock is None:
        log.error("Ein anderer Sendekern läuft bereits – beende mich")
        return 0
    import faulthandler
    diag = open(os.path.join(paths.log_dir(), "start-diagnose.log"), "a", encoding="utf-8")
    faulthandler.enable(file=diag)                      # Absturz: Stapel ins Diagnose-Log
    faulthandler.dump_traceback_later(20, file=diag)    # Start hängt > 20 s: Stapel aller Threads
    try:
        core = Core()
        core.start()
        faulthandler.cancel_dump_traceback_later()
        return core.run_forever()
    except Exception:
        log.exception("Sendekern abgestürzt")
        return 1
    finally:
        try:
            lock.close()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(run_core(sys.argv[1:]))
