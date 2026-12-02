"""Sicherung der Datenbank (konsistent über die SQLite-Backup-Schnittstelle, auch bei laufender Sendung)."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from datetime import datetime

log = logging.getLogger("funkpult.backup")

KEEP_DAILY = 14


def backup_now(db, label: str = "taeglich") -> str:
    from funkpult import paths

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = os.path.join(paths.backup_dir(), f"funkpult-{stamp}-{label}.db")
    with db._lock:
        dst = sqlite3.connect(target)
        try:
            db.conn.backup(dst)
        finally:
            dst.close()
    log.info("Sicherung erstellt: %s", target)
    _prune()
    return target


def last_backup_age_hours() -> float | None:
    from funkpult import paths

    files = [f for f in os.listdir(paths.backup_dir()) if f.endswith(".db")]
    if not files:
        return None
    newest = max(os.path.getmtime(os.path.join(paths.backup_dir(), f)) for f in files)
    return (time.time() - newest) / 3600.0


def _prune() -> None:
    """Tägliche Sicherungen: nur die letzten 14 behalten. Migrationssicherungen bleiben."""
    from funkpult import paths

    d = paths.backup_dir()
    daily = sorted((f for f in os.listdir(d) if f.endswith("-taeglich.db")),
                   key=lambda f: os.path.getmtime(os.path.join(d, f)), reverse=True)
    for f in daily[KEEP_DAILY:]:
        try:
            os.remove(os.path.join(d, f))
        except OSError as e:
            log.warning("Alte Sicherung nicht löschbar: %s (%s)", f, e)


def backup_if_due(db) -> str | None:
    age = last_backup_age_hours()
    if age is None or age >= 24:
        return backup_now(db)
    return None
