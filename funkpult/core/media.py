"""Werkzeuge rund um Audiodateien: ffmpeg finden, Metadaten lesen, unterstützte Formate."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys

log = logging.getLogger("funkpult.media")

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _find_tool(name: str) -> str | None:
    """ffmpeg/ffprobe finden: mitgeliefert (App), PATH, Homebrew/MacPorts, imageio-ffmpeg.

    Programme, die per Doppelklick im Finder starten, sehen /opt/homebrew/bin nicht im PATH.
    """
    exe = name + (".exe" if sys.platform == "win32" else "")
    here = []
    if getattr(sys, "_MEIPASS", None):
        here.append(sys._MEIPASS)
    here.append(os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else __file__)))
    for d in here:
        p = os.path.join(d, exe)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    found = shutil.which(name)
    if found:
        return found
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"):
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg  # type: ignore
            p = imageio_ffmpeg.get_ffmpeg_exe()
            if p and os.path.isfile(p):
                return p
        except Exception as e:  # Paket fehlt oder Binary nicht ausführbar
            log.debug("imageio-ffmpeg nicht nutzbar: %s", e)
    return None


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")

BASIC_EXT = {".mp3", ".wav", ".wave", ".flac", ".ogg", ".oga", ".opus", ".aif", ".aiff",
             ".aifc", ".w64", ".rf64", ".caf"}
FFMPEG_EXT = {".m4a", ".m4b", ".mp4", ".aac", ".alac", ".wma", ".asf", ".mp2", ".mpa",
              ".mpga", ".ac3", ".eac3", ".dts", ".amr", ".3gp", ".mka", ".webm", ".wv",
              ".ape", ".tta", ".mpc", ".spx", ".au", ".snd", ".dsf", ".dff", ".mov", ".mkv"}
AUDIO_EXT = BASIC_EXT | FFMPEG_EXT if FFMPEG else BASIC_EXT


def is_audio(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in AUDIO_EXT


def expand_paths(paths) -> list[str]:
    """Ordner rekursiv auflösen (alphabetisch), Reihenfolge der übergebenen Dateien beibehalten."""
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs.sort(key=str.lower)
                out += [os.path.join(root, f) for f in sorted(files, key=str.lower) if is_audio(f)]
        elif is_audio(p):
            out.append(os.path.abspath(p))
    return out


def read_metadata(path: str) -> dict:
    """Titel, Interpret, Album, Dauer (ms), dazu falls vorhanden Genre, Jahr, Komponist, ISRC.
    Fehlende Werte bleiben leer; Fehler werden protokolliert."""
    meta: dict = {"title": "", "artist": "", "album": "", "duration_ms": None}
    if not os.path.exists(path):
        meta["status"] = "missing"
        return meta
    meta["status"] = "ok"
    try:
        import mutagen  # type: ignore
        f = mutagen.File(path, easy=True)
        if f is not None:
            if getattr(f, "info", None) is not None and getattr(f.info, "length", 0):
                meta["duration_ms"] = int(float(f.info.length) * 1000)
            tags = f.tags or {}
            for key, alt in (("title", "Title"), ("artist", "Author"), ("album", "WM/AlbumTitle"),
                             ("genre", "WM/Genre"), ("date", "WM/Year"), ("composer", "WM/Composer"),
                             ("isrc", "WM/ISRC"), ("originaldate", "")):
                try:
                    v = tags.get(key) or (tags.get(alt) if alt else None)
                except Exception:
                    v = None
                if v:
                    meta[key] = str(v[0] if isinstance(v, list) else v).strip()
            for key in ("date", "originaldate"):            # Jahr aus „1985“ oder „1985-03-01“
                m = re.match(r"\s*(\d{4})", meta.pop(key, "") or "")
                if m and "year" not in meta:
                    meta["year"] = int(m.group(1))
    except Exception as e:
        log.debug("mutagen konnte %s nicht lesen: %s", path, e)

    if (meta["duration_ms"] is None or not meta["title"]) and FFMPEG:
        try:
            err = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True,
                                 timeout=20, encoding="utf-8", errors="replace",
                                 creationflags=NO_WINDOW).stderr
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
            if m and meta["duration_ms"] is None:
                h, mi, se = m.groups()
                meta["duration_ms"] = int((int(h) * 3600 + int(mi) * 60 + float(se)) * 1000)
            if not meta["title"]:
                for key in ("title", "artist", "album"):
                    m = re.search(rf"^\s*{key}\s*:\s*(.+)$", err, re.M | re.I)
                    if m:
                        meta[key] = m.group(1).strip()
            if "Invalid data found" in err or ("Stream #" not in err and "Audio:" not in err):
                meta["status"] = "broken"
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("ffmpeg konnte %s nicht prüfen: %s", path, e)

    if meta["duration_ms"] is None:
        try:
            import soundfile as sf
            info = sf.info(path)
            meta["duration_ms"] = int(info.frames / float(info.samplerate) * 1000)
            meta["status"] = "ok"
        except Exception as e:
            log.debug("soundfile konnte %s nicht lesen: %s", path, e)
    return meta


def display_name(title: str, artist: str, path: str) -> str:
    if artist and title:
        return f"{artist} - {title}"
    if title:
        return title
    return os.path.splitext(os.path.basename(path or ""))[0] or "—"
