"""Protokollierung in eine rotierende Logdatei (C11: Fehler nie still verschlucken)."""

from __future__ import annotations

import logging
import logging.handlers
import os

from funkpult import paths

LOG_NAME = "funkpult.log"


def setup(component: str = "kern", level: int = logging.INFO, console: bool = False) -> str:
    path = os.path.join(paths.log_dir(), LOG_NAME if component == "kern" else f"{component}.log")
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    fh = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=10, encoding="utf-8")
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if console:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    return path


def tail(lines: int = 200, component: str = "kern") -> list[str]:
    path = os.path.join(paths.log_dir(), LOG_NAME if component == "kern" else f"{component}.log")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readlines()[-max(1, min(lines, 5000)):]
    except OSError:
        return []
