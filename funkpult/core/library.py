"""Musikbibliothek: Ordner einlesen und aktuell halten.

Titel-Identität unabhängig vom Pfad (PDF S4): Jeder Titel bekommt einen Fingerabdruck seiner
Audiodaten OHNE Tags (ffmpeg kopiert nur den Audiostrom in den Hash). Wird eine Datei umbenannt,
verschoben oder neu getaggt, erkennt Funkpult sie wieder – Abspielzähler, Sendeprotokoll und
Playlist-Einträge bleiben erhalten.
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import threading
import time

from funkpult.core import media
from funkpult.data.db import now_iso

log = logging.getLogger("funkpult.library")

TAGS_VERSION = 1      # erhöhen, wenn read_metadata neue Felder liefert -> einmaliges Nachlesen
TAG_FIELDS = ("title", "artist", "album", "genre", "year", "composer", "isrc")

SCAN_INTERVAL_S = 600      # regelmäßiger Abgleich (zusätzlich „Jetzt einlesen“)


def content_hash(path: str) -> str:
    """Fingerabdruck der Audiodaten (ohne Tags). Rückfall: Hash der ganzen Datei."""
    if media.FFMPEG:
        try:
            r = subprocess.run([media.FFMPEG, "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-c", "copy",
                                "-f", "hash", "-hash", "sha256", "-"], capture_output=True, text=True, timeout=300,
                               creationflags=media.NO_WINDOW)
            out = r.stdout.strip()
            if r.returncode == 0 and out.upper().startswith("SHA256="):
                return "a:" + out.split("=", 1)[1].lower()
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("Audio-Fingerabdruck fehlgeschlagen (%s): %s", path, e)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "f:" + h.hexdigest()


class LibraryService:
    """Liest Bibliotheksordner im Hintergrund ein (regelmäßig und auf Anforderung)."""

    def __init__(self, repo):
        self.repo = repo
        self.progress = {"running": False, "root": "", "checked": 0, "new": 0, "moved": 0, "changed": 0,
                         "missing": 0, "finished_at": None, "error": ""}
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_full = 0.0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="library", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Anhalten und auf den Thread warten – danach darf die Datenbank geschlossen werden."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def request_scan(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        self._stop.wait(3.0)          # Start der Sendung nicht ausbremsen
        while not self._stop.is_set():
            try:
                self.scan_all()
            except Exception as e:
                self.progress["error"] = str(e)
                log.exception("Bibliothek einlesen fehlgeschlagen")
            self._wake.wait(SCAN_INTERVAL_S)
            self._wake.clear()

    # --------------------------------------------------------------- Einlesen
    def scan_all(self) -> dict:
        p = self.progress
        p.update(running=True, checked=0, new=0, moved=0, changed=0, missing=0, error="")
        try:
            for root in self.repo.roots():
                if self._stop.is_set():
                    break
                if root["enabled"]:
                    self.scan_root(root)
        finally:
            p.update(running=False, root="", finished_at=now_iso())
            self.repo.bump("library")
        return dict(p)

    def scan_root(self, root: dict) -> None:
        p = self.progress
        p["root"] = root["path"]
        if not os.path.isdir(root["path"]):
            log.warning("Bibliotheksordner nicht erreichbar: %s", root["path"])
            p["error"] = f"Ordner nicht erreichbar: {root['path']}"
            return
        seen: set[str] = set()
        for path in media.expand_paths([root["path"]]):
            if self._stop.is_set():
                return
            seen.add(path)
            try:
                self._scan_file(path, root)
            except OSError as e:
                log.warning("Datei nicht lesbar (%s): %s", path, e)
            p["checked"] += 1
        # Titel dieses Ordners, die nicht mehr da sind
        for t in self.repo.db.query("SELECT id, path, status FROM tracks WHERE root_id=?", (root["id"],)):
            if t["path"] not in seen and not os.path.exists(t["path"]) and t["status"] != "missing":
                self.repo.update_track_meta(t["id"], {"status": "missing"})
                p["missing"] += 1
        self.repo.update_root(root["id"], last_scan_at=now_iso())

    def _scan_file(self, path: str, root: dict) -> None:
        st = os.stat(path)
        t = self.repo.track_by_path(path)
        if t and t["file_size"] == st.st_size and t["mtime"] and abs(t["mtime"] - st.st_mtime) < 1 \
                and t["content_hash"]:
            fix = {}
            if t["root_id"] != root["id"]:
                fix["root_id"] = root["id"]
            if t["status"] == "missing":
                fix["status"] = "ok"
            if (t["tags_version"] or 0) < TAGS_VERSION:      # einmalig nachlesen, nur leere Felder füllen
                meta = media.read_metadata(path)
                fix.update({k: meta[k] for k in TAG_FIELDS if meta.get(k) not in (None, "") and not t[k]})
                fix["tags_version"] = TAGS_VERSION
            if fix:
                self.repo.update_track_meta(t["id"], fix)
            return
        h = content_hash(path)
        meta = media.read_metadata(path)
        meta = {k: v for k, v in meta.items() if v not in (None, "")}
        common = {"content_hash": h, "file_size": st.st_size, "mtime": st.st_mtime, "root_id": root["id"],
                  "tags_version": TAGS_VERSION}
        if t:
            upd = {**meta, **common}
            if t["content_hash"] and t["content_hash"] != h:      # Audio wurde ersetzt -> neu analysieren
                upd["analysis_version"] = 0
                self.progress["changed"] += 1
            self.repo.update_track_meta(t["id"], upd)
            return
        # Neu – oder verschoben/umbenannt? (gleicher Fingerabdruck, alte Datei weg)
        for cand in self.repo.tracks_by_hash(h):
            if not os.path.exists(cand["path"]):
                log.info("Wiedererkannt: %s -> %s", cand["path"], path)
                self.repo.update_track_meta(cand["id"], {**meta, **common, "path": path, "status": "ok"})
                self.repo.bump("playlist")
                self.progress["moved"] += 1
                return
        t = self.repo.ensure_track(path, {**meta, "file_type": root["file_type"]})
        self.repo.update_track_meta(t["id"], {**meta, **common, "file_type": root["file_type"]})
        self.progress["new"] += 1


def relink_missing(repo, path: str) -> bool:
    """Einzelne Datei (z. B. per Ablagefeld hinzugefügt) mit einem fehlenden Titel gleichen Inhalts verbinden."""
    h = content_hash(path)
    for cand in repo.tracks_by_hash(h):
        if not os.path.exists(cand["path"]):
            repo.update_track_meta(cand["id"], {"path": os.path.abspath(path), "status": "ok"})
            return True
    return False


def wait_idle(svc: LibraryService, timeout: float = 30.0) -> bool:
    t0 = time.time()
    while svc.progress["running"] and time.time() - t0 < timeout:
        time.sleep(0.05)
    return not svc.progress["running"]
