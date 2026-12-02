"""Funkpult – Radioautomation für macOS."""

import os
import sys

__version__ = "2.0.0-dev"
APP_NAME = "Funkpult"


def build_id() -> str:
    """Kennung genau dieses Programmstands. Oberfläche und Sendekern vergleichen sie: Läuft nach einem Update
    noch der alte Kern, startet die Oberfläche ihn neu (sonst fehlen ihm neue Funktionen)."""
    try:
        from funkpult._build import BUILD    # vom Build-Workflow geschrieben
        if BUILD:
            return BUILD
    except ImportError:
        pass
    if getattr(sys, "frozen", False):
        try:
            return f"exe-{int(os.path.getmtime(sys.executable))}"
        except OSError:
            return ""
    root = os.path.dirname(os.path.abspath(__file__))
    newest = 0.0
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if f.endswith(".py"):
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(dirpath, f)))
                except OSError:
                    pass
    return f"src-{int(newest)}"
