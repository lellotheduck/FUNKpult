"""Export und Import des ganzen Senders als ZIP (S-9).

ZIP-Inhalt:
- `funkpult.db`  – konsistente Kopie der Datenbank (Playlist, Bibliothek, Zeitplan, Generator, Quellen, Cart,
                   Streams ohne Passwörter, Benutzer, Protokoll)
- `manifest.json` – Version, Schema, Zeitpunkt, Herkunft (Benutzerordner, Bibliotheksordner), Zählwerte
- `media/…`      – optional: Jingles, Cart-Tasten und Dateien aus dem Zeitplan (Musik bleibt draußen – sie liegt
                   auf dem Ziel-Mac in eigenen Ordnern und wird per Pfad-Umschreibung wiedergefunden)

Stream-Passwörter liegen im Schlüsselbund und werden bewusst NICHT exportiert.

Import: Die Datenbank wird vorbereitet (Pfade umschreiben, Medien auspacken) und als `import-pending.db`
abgelegt. Beim nächsten Start des Sendekerns wird die bisherige Datenbank gesichert und ersetzt – so wird nie
während der Sendung etwas ausgetauscht.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime

from funkpult import __version__, paths

log = logging.getLogger("funkpult.export")

PENDING = "import-pending.db"
# (Tabelle, Schlüssel, Spalte, JSON?) – überall, wo Dateipfade stehen können
PATH_COLUMNS = [
    ("tracks", "id", "path", False),
    ("library_roots", "id", "path", False),
    ("cart_buttons", "id", "path", False),
    ("events", "id", "actions", True),
    ("events", "id", "insert_rule", True),
    ("playlist_items", "id", "payload", True),
    ("categories", "id", "source", True),
    ("settings", "key", "value", True),
]


def _counts(conn) -> dict:
    out = {}
    for t in ("tracks", "playlist_items", "events", "categories", "presets", "sources", "cart_buttons", "users",
              "stream_outputs", "playback_history"):
        try:
            out[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        except sqlite3.Error:
            pass
    return out


def _media_paths(conn) -> list[str]:
    """Kleine Dateien, ohne die der Sender nicht vollständig wäre: Cart, Zeitplan, Jingles & Co."""
    found = set()
    for (p,) in conn.execute("SELECT path FROM cart_buttons"):
        found.add(p)
    for (a,) in conn.execute("SELECT actions FROM events"):
        try:
            for act in json.loads(a or "[]"):
                if act.get("type") == "file" and "?" not in act.get("path", ""):
                    found.add(act["path"])
        except (ValueError, AttributeError):
            pass
    for (p,) in conn.execute("SELECT path FROM tracks WHERE file_type NOT IN ('music') AND status='ok'"):
        found.add(p)
    return sorted(p for p in found if p and os.path.isfile(p))


def export_zip(db, target: str, include_media: bool = False) -> dict:
    from funkpult.data.db import SCHEMA_VERSION
    tmpdir = tempfile.mkdtemp(prefix="funkpult-export-")
    try:
        copy = os.path.join(tmpdir, "funkpult.db")
        with db._lock:
            dst = sqlite3.connect(copy)
            try:
                db.conn.backup(dst)
            finally:
                dst.close()
        conn = sqlite3.connect(copy)
        try:
            roots = [r[0] for r in conn.execute("SELECT path FROM library_roots")]
            counts = _counts(conn)
            media = _media_paths(conn) if include_media else []
        finally:
            conn.close()
        manifest = {"app": "Funkpult", "version": __version__, "schema": SCHEMA_VERSION,
                    "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "home": os.path.expanduser("~"), "library_roots": roots, "counts": counts,
                    "media": {}, "hinweis": "Stream-Passwörter sind nicht enthalten (Schlüsselbund)."}
        os.makedirs(os.path.dirname(os.path.abspath(target)) or ".", exist_ok=True)
        part = target + ".teil"
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy, "funkpult.db")
            for i, p in enumerate(media):
                name = f"media/{i:04d}_{os.path.basename(p)}"
                z.write(p, name, compress_type=zipfile.ZIP_STORED)     # Audio ist schon komprimiert
                manifest["media"][name] = p
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(part, target)
        log.info("Export: %s (%d Mediendateien)", target, len(media))
        return {"file": target, "size": os.path.getsize(target), "counts": counts, "media": len(media)}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


class ImportError_(Exception):
    pass


def inspect_zip(path: str) -> dict:
    from funkpult.data.db import SCHEMA_VERSION
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "manifest.json" not in names or "funkpult.db" not in names:
                raise ImportError_("Keine Funkpult-Sicherung (manifest.json/funkpult.db fehlt)")
            m = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, OSError, ValueError) as e:
        raise ImportError_(f"ZIP nicht lesbar: {e}") from None
    if m.get("app") != "Funkpult":
        raise ImportError_("Keine Funkpult-Sicherung")
    if int(m.get("schema", 0)) > SCHEMA_VERSION:
        raise ImportError_("Die Sicherung stammt aus einer neueren Funkpult-Version – bitte erst aktualisieren")
    home = os.path.expanduser("~")
    m["suggested_map"] = [[m["home"], home]] if m.get("home") and m["home"] != home else []
    m["missing_roots"] = [r for r in m.get("library_roots", []) if not os.path.isdir(_remap(r, m["suggested_map"]))]
    return m


def _remap(p: str, path_map: list) -> str:
    for old, new in path_map:
        old = old.rstrip("/")
        if old and (p == old or p.startswith(old + "/")):
            return new.rstrip("/") + p[len(old):]
    return p


def _remap_obj(o, path_map, exact):
    if isinstance(o, str):
        return exact.get(o) or _remap(o, path_map)
    if isinstance(o, list):
        return [_remap_obj(x, path_map, exact) for x in o]
    if isinstance(o, dict):
        return {k: _remap_obj(v, path_map, exact) for k, v in o.items()}
    return o


def remap_database(db_path: str, path_map: list, exact: dict | None = None) -> int:
    """Dateipfade in allen bekannten Spalten umschreiben (Präfixe, dazu exakte Zuordnungen)."""
    exact = exact or {}
    if not path_map and not exact:
        return 0
    conn = sqlite3.connect(db_path)
    changed = 0
    try:
        for table, key, col, is_json in PATH_COLUMNS:
            try:
                rows = conn.execute(f"SELECT {key}, {col} FROM {table}").fetchall()
            except sqlite3.Error:
                continue
            for k, v in rows:
                if v is None:
                    continue
                if is_json:
                    try:
                        obj = json.loads(v)
                    except ValueError:
                        continue
                    new_obj = _remap_obj(obj, path_map, exact)
                    if new_obj != obj:
                        conn.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?",
                                     (json.dumps(new_obj, ensure_ascii=False), k))
                        changed += 1
                else:
                    nv = exact.get(v) or _remap(v, path_map)
                    if nv != v:
                        conn.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?", (nv, k))
                        changed += 1
        conn.commit()
    finally:
        conn.close()
    return changed


def stage_import(zip_path: str, path_map: list | None = None, media_dir: str | None = None) -> dict:
    """Import vorbereiten. Wirksam beim nächsten Start des Sendekerns."""
    m = inspect_zip(zip_path)
    path_map = [list(x) for x in (path_map if path_map is not None else m["suggested_map"])]
    media_dir = media_dir or os.path.join(os.path.expanduser("~"), "Music", "Funkpult Import")
    pending = os.path.join(paths.data_dir(), PENDING)
    exact = {}
    restored = 0
    with zipfile.ZipFile(zip_path) as z:
        with z.open("funkpult.db") as src, open(pending + ".teil", "wb") as dst:
            shutil.copyfileobj(src, dst)
        for name, orig in (m.get("media") or {}).items():
            if os.path.exists(_remap(orig, path_map)):
                continue                                   # liegt schon am (umgeschriebenen) Ort
            target = os.path.join(media_dir, os.path.basename(name)[5:])
            os.makedirs(media_dir, exist_ok=True)
            with z.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            exact[orig] = target
            restored += 1
    changed = remap_database(pending + ".teil", path_map, exact)
    conn = sqlite3.connect(pending + ".teil")
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    if not ok:
        os.remove(pending + ".teil")
        raise ImportError_("Datenbank in der Sicherung ist beschädigt")
    os.replace(pending + ".teil", pending)
    with open(pending + ".json", "w", encoding="utf-8") as f:
        json.dump({"from": zip_path, "manifest_created": m.get("created_at"), "path_map": path_map,
                   "media_restored": restored, "paths_changed": changed}, f, ensure_ascii=False)
    log.info("Import vorbereitet: %s (%d Pfade umgeschrieben, %d Mediendateien)", zip_path, changed, restored)
    return {"pending": True, "paths_changed": changed, "media_restored": restored, "media_dir": media_dir,
            "path_map": path_map}


def apply_pending_import() -> dict | None:
    """Beim Start des Kerns, VOR dem Öffnen der Datenbank: vorbereiteten Import übernehmen."""
    pending = os.path.join(paths.data_dir(), PENDING)
    if not os.path.exists(pending):
        return None
    db_path = paths.db_path()
    info = {}
    try:
        with open(pending + ".json", encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        pass
    if os.path.exists(db_path):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        keep = os.path.join(paths.backup_dir(), f"funkpult-{stamp}-vor-import.db")
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(keep)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        info["backup"] = keep
    for suffix in ("-wal", "-shm"):
        try:
            os.remove(db_path + suffix)
        except FileNotFoundError:
            pass
    os.replace(pending, db_path)
    try:
        os.remove(pending + ".json")
    except OSError:
        pass
    log.warning("Import übernommen (vorherige Datenbank gesichert: %s)", info.get("backup"))
    info["status"] = "ok"
    return info
