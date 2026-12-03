"""Übernahme der Daten aus Funkpult 1.0.x (config.json).

Die alte Datei wird nur gelesen, nie verändert: Version 1.0.4 bleibt weiter nutzbar.
"""

from __future__ import annotations

import json
import logging
import os

from funkpult.data.db import Database, now_iso
from funkpult.data.repo import Repo
from funkpult.data.settings import Settings

log = logging.getLogger("funkpult.import")

# Bezeichnungen aus Version 1.0.x
V1_INTERVALS = {
    "alle 5 Minuten": 5, "alle 10 Minuten": 10, "alle 15 Minuten": 15, "alle 20 Minuten": 20,
    "alle 30 Minuten": 30, "stündlich": 60, "alle 2 Stunden": 120, "alle 3 Stunden": 180,
    "alle 4 Stunden": 240, "alle 6 Stunden": 360, "alle 12 Stunden": 720, "täglich": 1440,
}
V1_WHEN = {"genau zur Uhrzeit": "exact", "nach dem laufenden Titel": "after_track"}
V1_RESUME = {"Stelle": "position", "Titelanfang": "start", "nächster Titel": "next"}

DONE_KEY = "migration_v1"


def already_imported(db: Database) -> bool:
    return db.query_one("SELECT value FROM settings WHERE key=?", (DONE_KEY,)) is not None


def _mark_done(db: Database, report: dict) -> None:
    db.execute("INSERT OR REPLACE INTO settings(key, value, updated_at) VALUES (?,?,?)",
               (DONE_KEY, json.dumps(report, ensure_ascii=False), now_iso()))


def import_v1(db: Database, repo: Repo, settings: Settings, config_path: str) -> dict | None:
    """Liest config.json und legt Playlist, Ereignis und Einstellungen an. Gibt einen Bericht zurück."""
    if already_imported(db):
        return None
    if not os.path.exists(config_path):
        _mark_done(db, {"status": "keine alten Daten"})
        return None
    try:
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        log.error("Alte Einstellungen nicht lesbar (%s): %s", config_path, e)
        report = {"status": "fehler", "fehler": f"config.json nicht lesbar: {e}"}
        _mark_done(db, report)
        return report

    report: dict = {"status": "ok", "titel": 0, "fehlend": [], "ereignisse": 0, "einstellungen": []}

    # ---- Einstellungen ----------------------------------------------------
    mapping = {
        "device": "audio.device", "samplerate": "audio.samplerate", "volume": "audio.volume",
        "monitor": "audio.monitor_device", "monitor_volume": "audio.monitor_volume",
        "crossfade": "playback.crossfade", "loop": "playback.loop", "nowplaying_file": "nowplaying.file",
    }
    values = {}
    for old, new in mapping.items():
        if old in cfg and cfg[old] not in (None, ""):
            v = cfg[old]
            if old == "monitor" and v == "(aus)":
                v = ""
            if old == "device" and v == "(Standard-Ausgabegerät)":
                v = ""
            values[new] = v
    # einzeln übernehmen: ein unbrauchbarer Wert darf die übrigen Einstellungen nicht mitreißen
    taken, errors = [], []
    for key, v in values.items():
        try:
            settings.update({key: v}, actor="import-v1")
            taken.append(key)
        except ValueError as e:
            errors.append(str(e))
    report["einstellungen"] = sorted(taken)
    if errors:
        report["einstellungen_fehler"] = "; ".join(errors)

    # ---- Playlist (gleiche Reihenfolge) -----------------------------------
    pid = repo.main_playlist_id(settings)
    track_ids = []
    for path in cfg.get("playlist", []) or []:
        if not isinstance(path, str):
            continue
        t = repo.ensure_track(path)
        track_ids.append(t["id"])
        if t["status"] == "missing":
            report["fehlend"].append(path)
    if track_ids:
        repo.add_items(pid, track_ids)
    report["titel"] = len(track_ids)

    # ---- Jingle-Zeitplan -> Ereignis --------------------------------------
    j = cfg.get("jingle") or {}
    if j.get("file"):
        ev = {
            "name": "Stunden-Jingle",
            "group_name": "stundenjingle",
            "enabled": bool(j.get("enabled", True)),
            "trigger": {
                "type": "interval",
                "interval_min": V1_INTERVALS.get(j.get("interval", "stündlich"), 60),
                "minute": int(j.get("minute", 0) or 0),
                "from_hour": int(j.get("from", 0) or 0),
                "to_hour": int(j.get("to", 24) or 24),
            },
            "actions": [{"type": "file", "path": os.path.abspath(j["file"])}],
            "insert_rule": {
                "when": V1_WHEN.get(j.get("when", "genau zur Uhrzeit"), "exact"),
                "fade_out": float(j.get("fade_out", 3.0)),
                "fade_in": float(j.get("fade_in", 3.0)),
                "resume": V1_RESUME.get(j.get("resume", "Stelle"), "position"),
                "max_wait_min": int(j.get("max_wait", 15) or 0),
            },
        }
        repo.save_event(ev, actor="import-v1")
        repo.ensure_track(j["file"], {"file_type": "jingle"})
        report["ereignisse"] = 1
        if not os.path.exists(j["file"]):
            report["fehlend"].append(j["file"])

    _mark_done(db, report)
    db.audit("import-v1", "import", "config.json", "", report)
    log.info("Daten aus Version 1 übernommen: %s", report)
    return report
