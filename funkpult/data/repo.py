"""Zugriffsfunktionen für Titel, Playlists, Ereignisse, Protokoll und Streams."""

from __future__ import annotations

import json
import os
import threading
from typing import Any

from funkpult.data.db import Database, new_id, now_iso


def _loads(s: str | None, default):
    if not s:
        return default
    try:
        return json.loads(s)
    except ValueError:
        return default


class Repo:
    """Fachliche Datenzugriffe. Änderungszähler (revision) zeigen der Oberfläche, wann sie neu laden muss."""

    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.Lock()
        self.rev = {"playlist": 0, "events": 0, "streams": 0, "history": 0, "tracks": 0}

    def bump(self, key: str) -> None:
        with self._lock:
            self.rev[key] += 1

    # ================================================================ Titel
    def track_by_path(self, path: str) -> dict | None:
        return self.db.query_one("SELECT * FROM tracks WHERE path=?", (os.path.abspath(path),))

    def track(self, track_id: str) -> dict | None:
        return self.db.query_one("SELECT * FROM tracks WHERE id=?", (track_id,))

    def ensure_track(self, path: str, meta: dict | None = None) -> dict:
        """Titel zu einem Pfad holen oder anlegen."""
        path = os.path.abspath(path)
        t = self.track_by_path(path)
        if t:
            return t
        tid, ts = new_id(), now_iso()
        meta = meta or {}
        self.db.execute(
            "INSERT INTO tracks(id, path, title, artist, album, duration_ms, file_type, status, added_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (tid, path, meta.get("title", ""), meta.get("artist", ""), meta.get("album", ""),
             meta.get("duration_ms"), meta.get("file_type", "music"),
             "ok" if os.path.exists(path) else "missing", ts, ts))
        self.bump("tracks")
        return self.track(tid)

    def update_track_meta(self, track_id: str, meta: dict) -> None:
        fields = {k: meta[k] for k in ("title", "artist", "album", "duration_ms", "status", "content_hash")
                  if k in meta}
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE tracks SET {sets}, updated_at=? WHERE id=?",
                        (*fields.values(), now_iso(), track_id))
        self.bump("tracks")
        self.bump("playlist")

    def tracks_without_meta(self, limit: int = 200) -> list[dict]:
        return self.db.query("SELECT * FROM tracks WHERE duration_ms IS NULL AND status='ok' LIMIT ?", (limit,))

    def mark_played(self, track_id: str, ts: str) -> None:
        self.db.execute("UPDATE tracks SET play_count=play_count+1, last_played_at=? WHERE id=?", (ts, track_id))

    # ============================================================ Playlists
    def playlists(self) -> list[dict]:
        return self.db.query("SELECT * FROM playlists ORDER BY created_at")

    def create_playlist(self, name: str, kind: str = "normal") -> str:
        pid = new_id()
        self.db.execute("INSERT INTO playlists(id, name, kind, created_at) VALUES (?,?,?,?)",
                        (pid, name, kind, now_iso()))
        self.bump("playlist")
        return pid

    def main_playlist_id(self, settings) -> str:
        pid = settings.get("playback.active_playlist")
        if pid and self.db.query_one("SELECT id FROM playlists WHERE id=?", (pid,)):
            return pid
        rows = self.playlists()
        pid = rows[0]["id"] if rows else self.create_playlist("Hauptprogramm")
        settings.update({"playback.active_playlist": pid})
        return pid

    def items(self, playlist_id: str) -> list[dict]:
        rows = self.db.query(
            "SELECT i.id, i.position, i.kind, i.track_id, i.payload, t.path, t.title, t.artist, t.album,"
            " t.duration_ms, t.status, t.file_type"
            " FROM playlist_items i LEFT JOIN tracks t ON t.id=i.track_id"
            " WHERE i.playlist_id=? ORDER BY i.position", (playlist_id,))
        for r in rows:
            r["payload"] = _loads(r["payload"], {})
        return rows

    def item(self, item_id: str) -> dict | None:
        r = self.db.query_one(
            "SELECT i.id, i.playlist_id, i.position, i.kind, i.track_id, i.payload, t.path, t.title, t.artist,"
            " t.album, t.duration_ms, t.status, t.file_type"
            " FROM playlist_items i LEFT JOIN tracks t ON t.id=i.track_id WHERE i.id=?", (item_id,))
        if r:
            r["payload"] = _loads(r["payload"], {})
        return r

    def add_items(self, playlist_id: str, track_ids: list[str], position: int | None = None,
                  kind: str = "track", payloads: list[dict] | None = None) -> list[str]:
        """Titel einfügen (position None = am Ende). Reihenfolge der Liste bleibt erhalten."""
        ids = []
        with self.db.tx() as c:
            n = c.execute("SELECT COUNT(*) FROM playlist_items WHERE playlist_id=?", (playlist_id,)).fetchone()[0]
            pos = n if position is None else max(0, min(position, n))
            c.execute("UPDATE playlist_items SET position=position+? WHERE playlist_id=? AND position>=?",
                      (len(track_ids), playlist_id, pos))
            ts = now_iso()
            for k, tid in enumerate(track_ids):
                iid = new_id()
                payload = json.dumps((payloads or [{}] * len(track_ids))[k], ensure_ascii=False)
                c.execute("INSERT INTO playlist_items(id, playlist_id, position, kind, track_id, payload, created_at)"
                          " VALUES (?,?,?,?,?,?,?)", (iid, playlist_id, pos + k, kind, tid, payload, ts))
                ids.append(iid)
        self.bump("playlist")
        return ids

    def remove_items(self, playlist_id: str, item_ids: list[str]) -> None:
        with self.db.tx() as c:
            c.executemany("DELETE FROM playlist_items WHERE id=? AND playlist_id=?",
                          [(i, playlist_id) for i in item_ids])
            self._renumber(c, playlist_id)
        self.bump("playlist")

    def clear_playlist(self, playlist_id: str) -> None:
        self.db.execute("DELETE FROM playlist_items WHERE playlist_id=?", (playlist_id,))
        self.bump("playlist")

    def move_items(self, playlist_id: str, item_ids: list[str], to_position: int) -> None:
        """Ausgewählte Einträge (in ihrer Reihenfolge) an Position to_position verschieben."""
        with self.db.tx() as c:
            order = [r[0] for r in c.execute(
                "SELECT id FROM playlist_items WHERE playlist_id=? ORDER BY position", (playlist_id,))]
            moving = [i for i in order if i in set(item_ids)]
            rest = [i for i in order if i not in set(item_ids)]
            # Zielposition in der Restliste bestimmen
            before = order[:max(0, min(to_position, len(order)))]
            insert_at = len([i for i in before if i not in set(item_ids)])
            new_order = rest[:insert_at] + moving + rest[insert_at:]
            c.executemany("UPDATE playlist_items SET position=? WHERE id=?",
                          [(p, i) for p, i in enumerate(new_order)])
        self.bump("playlist")

    def shuffle_items(self, playlist_id: str, keep_first: str | None = None) -> None:
        import random
        with self.db.tx() as c:
            order = [r[0] for r in c.execute(
                "SELECT id FROM playlist_items WHERE playlist_id=? ORDER BY position", (playlist_id,))]
            head = [keep_first] if keep_first in order else []
            rest = [i for i in order if i not in head]
            random.shuffle(rest)
            c.executemany("UPDATE playlist_items SET position=? WHERE id=?",
                          [(p, i) for p, i in enumerate(head + rest)])
        self.bump("playlist")

    @staticmethod
    def _renumber(c, playlist_id: str) -> None:
        order = [r[0] for r in c.execute(
            "SELECT id FROM playlist_items WHERE playlist_id=? ORDER BY position", (playlist_id,))]
        c.executemany("UPDATE playlist_items SET position=? WHERE id=?", [(p, i) for p, i in enumerate(order)])

    # ============================================================ Ereignisse
    @staticmethod
    def _event_row(r: dict) -> dict:
        r = dict(r)
        r["enabled"] = bool(r["enabled"])
        for k, d in (("trigger", {}), ("actions", []), ("insert_rule", {})):
            r[k] = _loads(r[k], d)
        return r

    def events(self) -> list[dict]:
        return [self._event_row(r) for r in self.db.query("SELECT * FROM events ORDER BY created_at")]

    def event(self, event_id: str) -> dict | None:
        r = self.db.query_one("SELECT * FROM events WHERE id=?", (event_id,))
        return self._event_row(r) if r else None

    def save_event(self, ev: dict, actor: str = "system") -> str:
        eid = ev.get("id") or new_id()
        ts = now_iso()
        args = (ev.get("name", ""), 1 if ev.get("enabled", True) else 0, ev.get("group_name", ""),
                ev.get("color", ""), json.dumps(ev.get("trigger", {}), ensure_ascii=False),
                json.dumps(ev.get("actions", []), ensure_ascii=False),
                json.dumps(ev.get("insert_rule", {}), ensure_ascii=False))
        if self.db.query_one("SELECT id FROM events WHERE id=?", (eid,)):
            self.db.execute("UPDATE events SET name=?, enabled=?, group_name=?, color=?, trigger=?, actions=?,"
                            " insert_rule=?, updated_at=? WHERE id=?", (*args, ts, eid))
        else:
            self.db.execute("INSERT INTO events(name, enabled, group_name, color, trigger, actions, insert_rule,"
                            " created_at, updated_at, id) VALUES (?,?,?,?,?,?,?,?,?,?)", (*args, ts, ts, eid))
        self.db.audit(actor, "event.save", "event", eid, {"name": ev.get("name", "")})
        self.bump("events")
        return eid

    def delete_event(self, event_id: str, actor: str = "system") -> None:
        self.db.execute("DELETE FROM events WHERE id=?", (event_id,))
        self.db.audit(actor, "event.delete", "event", event_id)
        self.bump("events")

    def log_event_run(self, event_id: str, planned_at: str, status: str, detail: str = "") -> None:
        ts = now_iso()
        self.db.execute(
            "INSERT INTO event_runs(event_id, planned_at, started_at, status, detail) VALUES (?,?,?,?,?)"
            " ON CONFLICT(event_id, planned_at) DO UPDATE SET status=excluded.status, detail=excluded.detail,"
            " finished_at=?", (event_id, planned_at, ts, status, detail, ts))

    def event_runs(self, limit: int = 100) -> list[dict]:
        return self.db.query("SELECT * FROM event_runs ORDER BY id DESC LIMIT ?", (limit,))

    # ========================================================= Sendeprotokoll
    def history_start(self, *, track: dict | None, kind: str, source: str, title: str, artist: str,
                      path: str, event_id: str | None, aired_at: str) -> int:
        hid = self.db.execute(
            "INSERT INTO playback_history(aired_at, track_id, item_kind, title_snapshot, artist_snapshot,"
            " path_snapshot, source, event_id) VALUES (?,?,?,?,?,?,?,?)",
            (aired_at, track["id"] if track else None, kind, title, artist, path, source, event_id))
        if track:
            self.mark_played(track["id"], aired_at)
        self.bump("history")
        return hid

    def history_end(self, history_id: int, ended_at: str, played_ms: int) -> None:
        self.db.execute("UPDATE playback_history SET ended_at=?, played_ms=? WHERE id=? AND ended_at IS NULL",
                        (ended_at, played_ms, history_id))
        self.bump("history")

    def history(self, since: str | None = None, until: str | None = None, limit: int = 500) -> list[dict]:
        sql, args = "SELECT * FROM playback_history WHERE 1=1", []
        if since:
            sql += " AND aired_at>=?"
            args.append(since)
        if until:
            sql += " AND aired_at<?"
            args.append(until)
        sql += " ORDER BY aired_at DESC LIMIT ?"
        args.append(limit)
        return self.db.query(sql, args)

    # ================================================================ Streams
    STREAM_FIELDS = ("name", "enabled", "protocol", "host", "port", "mount", "username", "secret_ref", "codec",
                     "bitrate", "samplerate", "channels", "station_name", "genre", "description", "url", "public")

    def streams(self) -> list[dict]:
        rows = self.db.query("SELECT * FROM stream_outputs ORDER BY created_at")
        for r in rows:
            r["enabled"] = bool(r["enabled"])
            r["public"] = bool(r["public"])
        return rows

    def stream(self, sid: str) -> dict | None:
        rows = [s for s in self.streams() if s["id"] == sid]
        return rows[0] if rows else None

    def save_stream(self, data: dict, actor: str = "system") -> str:
        sid = data.get("id") or new_id()
        vals = {k: data[k] for k in self.STREAM_FIELDS if k in data}
        for b in ("enabled", "public"):
            if b in vals:
                vals[b] = 1 if vals[b] else 0
        if self.db.query_one("SELECT id FROM stream_outputs WHERE id=?", (sid,)):
            if vals:
                sets = ", ".join(f"{k}=?" for k in vals)
                self.db.execute(f"UPDATE stream_outputs SET {sets} WHERE id=?", (*vals.values(), sid))
        else:
            vals.setdefault("name", "Stream")
            cols = ", ".join(["id", "created_at", *vals.keys()])
            qs = ", ".join("?" * (2 + len(vals)))
            self.db.execute(f"INSERT INTO stream_outputs({cols}) VALUES ({qs})", (sid, now_iso(), *vals.values()))
        self.db.audit(actor, "stream.save", "stream", sid, {k: v for k, v in vals.items() if k != "secret_ref"})
        self.bump("streams")
        return sid

    def delete_stream(self, sid: str, actor: str = "system") -> None:
        self.db.execute("DELETE FROM stream_outputs WHERE id=?", (sid,))
        self.db.audit(actor, "stream.delete", "stream", sid)
        self.bump("streams")

    # ================================================================== Tokens
    def tokens(self) -> list[dict]:
        rows = self.db.query("SELECT id, name, scopes, created_at, last_used_at FROM api_tokens ORDER BY created_at")
        for r in rows:
            r["scopes"] = _loads(r["scopes"], [])
        return rows

    def add_token(self, name: str, token_hash: str, scopes: list[str]) -> str:
        tid = new_id()
        self.db.execute("INSERT INTO api_tokens(id, name, token_hash, scopes, created_at) VALUES (?,?,?,?,?)",
                        (tid, name, token_hash, json.dumps(scopes), now_iso()))
        return tid

    def token_by_hash(self, token_hash: str) -> dict | None:
        r = self.db.query_one("SELECT * FROM api_tokens WHERE token_hash=?", (token_hash,))
        if r:
            r["scopes"] = _loads(r["scopes"], [])
        return r

    def touch_token(self, tid: str) -> None:
        self.db.execute("UPDATE api_tokens SET last_used_at=? WHERE id=?", (now_iso(), tid))

    def delete_token(self, tid: str) -> None:
        self.db.execute("DELETE FROM api_tokens WHERE id=?", (tid,))
