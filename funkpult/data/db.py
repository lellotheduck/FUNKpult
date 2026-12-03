"""SQLite-Datenbank: Schema, versionierte Migrationen, Zugriff.

- WAL-Modus und Fremdschlüssel an (PDF 35.4).
- Vor jeder Schema-Migration einer bestehenden Datenbank wird gesichert (PDF 24.8).
- Zeiten als ISO-8601 in UTC, IDs als UUID-Text.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

log = logging.getLogger("funkpult.db")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return str(uuid.uuid4())


# --------------------------------------------------------------------------
# Migrationen: Index = Zielversion. Nur anhängen, nie ändern.
# --------------------------------------------------------------------------
MIGRATIONS: list[str] = [
    "",  # Version 0 = leer
    # ---- Version 1 (Funkpult 2.0, Etappe E1) ----
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE tracks (
        id TEXT PRIMARY KEY,
        path TEXT NOT NULL UNIQUE,
        content_hash TEXT,
        title TEXT NOT NULL DEFAULT '',
        artist TEXT NOT NULL DEFAULT '',
        album TEXT NOT NULL DEFAULT '',
        duration_ms INTEGER,
        file_type TEXT NOT NULL DEFAULT 'music',
        status TEXT NOT NULL DEFAULT 'ok',
        play_count INTEGER NOT NULL DEFAULT 0,
        last_played_at TEXT,
        added_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX tracks_hash ON tracks(content_hash);
    CREATE TABLE playlists (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'normal',
        created_at TEXT NOT NULL
    );
    CREATE TABLE playlist_items (
        id TEXT PRIMARY KEY,
        playlist_id TEXT NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        kind TEXT NOT NULL DEFAULT 'track',
        track_id TEXT REFERENCES tracks(id),
        payload TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    );
    CREATE INDEX playlist_items_pos ON playlist_items(playlist_id, position);
    CREATE TABLE events (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        group_name TEXT NOT NULL DEFAULT '',
        color TEXT NOT NULL DEFAULT '',
        trigger TEXT NOT NULL,
        actions TEXT NOT NULL,
        insert_rule TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE event_runs (
        id INTEGER PRIMARY KEY,
        event_id TEXT NOT NULL,
        planned_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        status TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        UNIQUE(event_id, planned_at)
    );
    CREATE TABLE playback_history (
        id INTEGER PRIMARY KEY,
        aired_at TEXT NOT NULL,
        ended_at TEXT,
        played_ms INTEGER,
        track_id TEXT,
        item_kind TEXT NOT NULL DEFAULT 'track',
        title_snapshot TEXT NOT NULL DEFAULT '',
        artist_snapshot TEXT NOT NULL DEFAULT '',
        path_snapshot TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'playlist',
        event_id TEXT
    );
    CREATE INDEX playback_history_aired ON playback_history(aired_at);
    CREATE TABLE stream_outputs (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,
        protocol TEXT NOT NULL DEFAULT 'icecast',
        host TEXT NOT NULL DEFAULT '',
        port INTEGER NOT NULL DEFAULT 8000,
        mount TEXT NOT NULL DEFAULT '/stream',
        username TEXT NOT NULL DEFAULT 'source',
        secret_ref TEXT NOT NULL DEFAULT '',
        codec TEXT NOT NULL DEFAULT 'mp3',
        bitrate INTEGER NOT NULL DEFAULT 128,
        samplerate INTEGER NOT NULL DEFAULT 44100,
        channels INTEGER NOT NULL DEFAULT 2,
        station_name TEXT NOT NULL DEFAULT '',
        genre TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '',
        public INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY,
        ts TEXT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        entity TEXT NOT NULL DEFAULT '',
        entity_id TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE api_tokens (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        scopes TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_used_at TEXT
    );
    """,
    # ---- Version 2 (Etappe E2: Musikbibliothek) ----
    """
    CREATE TABLE library_roots (
        id TEXT PRIMARY KEY,
        path TEXT NOT NULL UNIQUE,
        file_type TEXT NOT NULL DEFAULT 'music',
        enabled INTEGER NOT NULL DEFAULT 1,
        last_scan_at TEXT,
        created_at TEXT NOT NULL
    );
    ALTER TABLE tracks ADD COLUMN root_id TEXT;
    ALTER TABLE tracks ADD COLUMN file_size INTEGER;
    ALTER TABLE tracks ADD COLUMN mtime REAL;
    ALTER TABLE tracks ADD COLUMN genre TEXT NOT NULL DEFAULT '';
    ALTER TABLE tracks ADD COLUMN year INTEGER;
    ALTER TABLE tracks ADD COLUMN composer TEXT NOT NULL DEFAULT '';
    ALTER TABLE tracks ADD COLUMN isrc TEXT NOT NULL DEFAULT '';
    ALTER TABLE tracks ADD COLUMN cue_in_ms INTEGER;
    ALTER TABLE tracks ADD COLUMN cue_out_ms INTEGER;
    ALTER TABLE tracks ADD COLUMN mix_ms INTEGER;
    ALTER TABLE tracks ADD COLUMN loudness_lufs REAL;
    ALTER TABLE tracks ADD COLUMN true_peak_db REAL;
    ALTER TABLE tracks ADD COLUMN analyzed_at TEXT;
    ALTER TABLE tracks ADD COLUMN analysis_version INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE tracks ADD COLUMN analysis_error TEXT NOT NULL DEFAULT '';
    CREATE INDEX tracks_root ON tracks(root_id);
    CREATE INDEX tracks_type ON tracks(file_type);
    CREATE INDEX tracks_artist ON tracks(artist);
    """,
    # ---- Version 3 (Etappe E4: Generator) ----
    """
    CREATE TABLE categories (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT '{}',
        filters TEXT NOT NULL DEFAULT '{}',
        selection TEXT NOT NULL DEFAULT 'random',
        series_position INTEGER NOT NULL DEFAULT 0,
        base_priority INTEGER NOT NULL DEFAULT 50,
        priority_rules TEXT NOT NULL DEFAULT '[]',
        ignore_norepeat INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE presets (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        rotation TEXT NOT NULL DEFAULT '[]',
        target_minutes INTEGER,
        settings TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    ALTER TABLE tracks ADD COLUMN daypart TEXT NOT NULL DEFAULT '';
    """,
    # v4: Tags (Genre, Jahr, Komponist, ISRC) einmalig nachlesen – für Generator-Filter
    """
    ALTER TABLE tracks ADD COLUMN tags_version INTEGER NOT NULL DEFAULT 0;
    """,
    # v5: Quellen mit Prioritätenliste (M13) und Cart Wall (M14)
    """
    CREATE TABLE sources (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,                 -- schedule | playlist | input | relay
        position INTEGER NOT NULL,          -- 0 = höchste Priorität
        enabled INTEGER NOT NULL DEFAULT 1,
        config TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    INSERT INTO sources(id, name, kind, position, enabled, config, created_at, updated_at)
        VALUES ('zeitplan', 'Zeitplan-Ereignisse', 'schedule', 0, 1, '{}', datetime('now'), datetime('now')),
               ('playlist', 'Playlist (Automatik)', 'playlist', 1, 1, '{}', datetime('now'), datetime('now'));
    CREATE TABLE cart_pages (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        position INTEGER NOT NULL
    );
    INSERT INTO cart_pages(id, name, position) VALUES ('seite1', 'Seite 1', 0);
    CREATE TABLE cart_buttons (
        id TEXT PRIMARY KEY,
        page_id TEXT NOT NULL REFERENCES cart_pages(id) ON DELETE CASCADE,
        slot INTEGER NOT NULL,
        label TEXT NOT NULL DEFAULT '',
        track_id TEXT,
        path TEXT NOT NULL,
        color TEXT NOT NULL DEFAULT '',
        mode TEXT NOT NULL DEFAULT 'once',  -- once | loop
        duck_db REAL NOT NULL DEFAULT -12,  -- Musik darunter absenken (0 = nicht absenken)
        hotkey TEXT NOT NULL DEFAULT '',
        UNIQUE(page_id, slot)
    );
    """,
    # v6: Benutzer mit Rollen (M17)
    """
    CREATE TABLE users (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        role TEXT NOT NULL,                 -- admin | programm | moderation
        pin_hash TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        last_login_at TEXT
    );
    """,
    # v7: Container (S-2) – mehrere Playlist-Einträge als untrennbarer Block
    """
    ALTER TABLE playlist_items ADD COLUMN container_id TEXT;
    ALTER TABLE playlist_items ADD COLUMN container_name TEXT NOT NULL DEFAULT '';
    """,
]

SCHEMA_VERSION = len(MIGRATIONS) - 1


class Database:
    """Eine Verbindung, geschützt durch eine Sperre (wenige, kurze Zugriffe aus dem Kern).

    Der Audio-Thread greift NIE auf die Datenbank zu.
    """

    def __init__(self, path: str, backup_hook=None):
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self._migrate(backup_hook)

    # ---- Schema ----------------------------------------------------------
    def version(self) -> int:
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone()
        if row is None:
            return 0
        r = self.conn.execute("SELECT version FROM schema_version").fetchone()
        return int(r[0]) if r else 0

    def _migrate(self, backup_hook) -> None:
        current = self.version()
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"Die Datenbank stammt von einer neueren Funkpult-Version (Schema {current}, "
                f"diese Version kennt {SCHEMA_VERSION}). Bitte die neuere Version verwenden.")
        if current == SCHEMA_VERSION:
            return
        if current > 0 and backup_hook is not None:
            backup_hook(self, f"vor-migration-v{current}-auf-v{SCHEMA_VERSION}")
        with self._lock:
            for v in range(current + 1, SCHEMA_VERSION + 1):
                log.info("Datenbank-Migration auf Schema %d", v)
                # executescript schließt offene Transaktionen selbst ab, deshalb steht die
                # komplette Migration (inkl. Versionsnummer) in EINEM Skript mit BEGIN/COMMIT.
                script = (
                    "BEGIN;\n" + MIGRATIONS[v] +
                    "\nCREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);"
                    "\nDELETE FROM schema_version;"
                    f"\nINSERT INTO schema_version(version) VALUES ({int(v)});"
                    "\nCOMMIT;")
                try:
                    self.conn.executescript(script)
                except Exception:
                    if self.conn.in_transaction:
                        self.conn.execute("ROLLBACK")
                    raise

    # ---- Zugriff ---------------------------------------------------------
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, args: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def query_one(self, sql: str, args: tuple | list = ()) -> dict | None:
        with self._lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    def execute(self, sql: str, args: tuple | list = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self.conn.close()

    # ---- Prüfprotokoll -------------------------------------------------
    def prune_audit(self, keep_days: int) -> int:
        """Einträge im Änderungsprotokoll löschen, die älter als keep_days sind (0 = nie). Gibt die Anzahl zurück."""
        if keep_days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat(timespec="milliseconds")
        with self._lock:
            n = self.conn.execute("DELETE FROM audit_log WHERE ts < ?", (cutoff,)).rowcount
        return n

    def audit(self, actor: str, action: str, entity: str = "", entity_id: str = "", detail: Any = None):
        self.execute(
            "INSERT INTO audit_log(ts, actor, action, entity, entity_id, detail) VALUES (?,?,?,?,?,?)",
            (now_iso(), actor, action, entity, entity_id, json.dumps(detail or {}, ensure_ascii=False)))


def open_database(path: str | None = None) -> Database:
    from funkpult import paths
    from funkpult.data import backup

    p = path or paths.db_path()
    fresh = not os.path.exists(p)
    db = Database(p, backup_hook=backup.backup_now)
    if fresh:
        log.info("Neue Datenbank angelegt: %s", p)
    return db
