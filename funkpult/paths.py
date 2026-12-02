"""Speicherorte. Alles, was Funkpult dauerhaft ablegt, liegt in EINEM Datenordner (PDF S5)."""

from __future__ import annotations

import os
import sys

IS_MAC = sys.platform == "darwin"


def data_dir() -> str:
    """Datenordner; mit FUNKPULT_DATA_DIR überschreibbar (Tests, portabler Betrieb)."""
    override = os.environ.get("FUNKPULT_DATA_DIR")
    if override:
        path = override
    elif IS_MAC:
        path = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Funkpult")
    else:
        path = os.path.join(os.path.expanduser("~"), ".funkpult")
    os.makedirs(path, exist_ok=True)
    return path


def db_path() -> str:
    return os.path.join(data_dir(), "funkpult.db")


def journal_path() -> str:
    return os.path.join(data_dir(), "journal.json")


def starts_path() -> str:
    return os.path.join(data_dir(), "starts.json")


def token_path() -> str:
    return os.path.join(data_dir(), "local-token")


def log_dir() -> str:
    p = os.path.join(data_dir(), "logs")
    os.makedirs(p, exist_ok=True)
    return p


def backup_dir() -> str:
    p = os.path.join(data_dir(), "backups")
    os.makedirs(p, exist_ok=True)
    return p


def legacy_config_path() -> str:
    """config.json von Funkpult 1.0.x (lag im selben Ordner)."""
    return os.path.join(data_dir(), "config.json")


def default_nowplaying_file() -> str:
    if IS_MAC:
        return os.path.join(os.path.expanduser("~"), "Documents", "Funkpult", "nowplaying.txt")
    return os.path.join(data_dir(), "nowplaying.txt")


def atomic_write(path: str, text: str) -> None:
    """Datei so schreiben, dass sie bei Absturz nie halb geschrieben ist (C4)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
