"""Zugriffsfunktionen für Titel, Playlists, Ereignisse, Protokoll und Streams."""

from __future__ import annotations

import json
import os
import threading

from funkpult.data.db import Database, new_id, now_iso


FILE_TYPES = {
    "music": "Musik", "jingle": "Jingle", "station_id": "Station-ID", "sweeper": "Sweeper",
    "ad": "Werbung", "news": "Nachrichten", "other": "Sonstiges",
}
# Diese Typen werden nie überblendet (laufen sauber zwischen den Titeln)
NO_XFADE_TYPES = {"jingle", "station_id", "sweeper", "ad", "news"}

TRACK_FIELDS = ("title", "artist", "album", "duration_ms", "status", "content_hash", "file_type", "root_id", "daypart",
                "file_size", "mtime", "genre", "year", "composer", "isrc", "cue_in_ms", "cue_out_ms", "mix_ms",
                "loudness_lufs", "true_peak_db", "analyzed_at", "analysis_version", "analysis_error", "path",
                "tags_version")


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
        self.rev = {"playlist": 0, "events": 0, "streams": 0, "history": 0, "tracks": 0, "library": 0,
                    "generator": 0, "sources": 0, "cart": 0, "users": 0}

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
        fields = {k: meta[k] for k in TRACK_FIELDS if k in meta}
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE tracks SET {sets}, updated_at=? WHERE id=?",
                        (*fields.values(), now_iso(), track_id))
        self.bump("tracks")
        self.bump("playlist")

    def tracks_by_hash(self, content_hash: str) -> list[dict]:
        return self.db.query("SELECT * FROM tracks WHERE content_hash=?", (content_hash,))

    def search_tracks(self, q: str = "", file_type: str = "", root_id: str = "", status: str = "",
                      limit: int = 200, offset: int = 0, order: str = "artist") -> tuple[list[dict], int]:
        where, args = ["1=1"], []
        for word in (q or "").split():
            where.append("(title LIKE ? OR artist LIKE ? OR album LIKE ? OR path LIKE ? OR genre LIKE ?)")
            args += [f"%{word}%"] * 5
        if file_type:
            where.append("file_type=?")
            args.append(file_type)
        if root_id:
            where.append("root_id=?")
            args.append(root_id)
        if status:
            where.append("status=?")
            args.append(status)
        order_sql = {"artist": "artist COLLATE NOCASE, title COLLATE NOCASE",
                     "title": "title COLLATE NOCASE", "added": "added_at DESC",
                     "played": "last_played_at DESC", "plays": "play_count DESC"}.get(order, "artist")
        w = " AND ".join(where)
        total = self.db.query_one(f"SELECT COUNT(*) AS n FROM tracks WHERE {w}", args)["n"]
        rows = self.db.query(f"SELECT * FROM tracks WHERE {w} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                             [*args, int(limit), int(offset)])
        return rows, total

    def tracks_to_analyze(self, version: int, limit: int = 20, prefer_ids: list[str] | None = None) -> list[dict]:
        rows = []
        if prefer_ids:
            qs = ",".join("?" * len(prefer_ids))
            rows = self.db.query(f"SELECT * FROM tracks WHERE id IN ({qs}) AND status='ok' AND analysis_version<?"
                                 f" LIMIT ?", [*prefer_ids, version, limit])
        if len(rows) < limit:
            have = {r["id"] for r in rows}
            more = self.db.query("SELECT * FROM tracks WHERE status='ok' AND analysis_version<? LIMIT ?",
                                 (version, limit))
            rows += [r for r in more if r["id"] not in have][:limit - len(rows)]
        return rows

    def library_stats(self, version: int) -> dict:
        r = self.db.query_one(
            "SELECT COUNT(*) AS total, SUM(status='ok') AS ok, SUM(status='missing') AS missing,"
            " SUM(status='broken') AS broken, SUM(status='ok' AND analysis_version>=?) AS analyzed,"
            " SUM(COALESCE(duration_ms,0)) AS duration_ms FROM tracks", (version,))
        types = self.db.query("SELECT file_type, COUNT(*) AS n FROM tracks GROUP BY file_type")
        return {**{k: (v or 0) for k, v in r.items()}, "types": {t["file_type"]: t["n"] for t in types}}

    # ======================================================== Bibliotheksordner
    def roots(self) -> list[dict]:
        rows = self.db.query("SELECT r.*, (SELECT COUNT(*) FROM tracks t WHERE t.root_id=r.id) AS tracks"
                             " FROM library_roots r ORDER BY r.path")
        for r in rows:
            r["enabled"] = bool(r["enabled"])
        return rows

    def add_root(self, path: str, file_type: str = "music") -> str:
        path = os.path.abspath(path)
        r = self.db.query_one("SELECT id FROM library_roots WHERE path=?", (path,))
        if r:
            self.db.execute("UPDATE library_roots SET file_type=?, enabled=1 WHERE id=?", (file_type, r["id"]))
            rid = r["id"]
        else:
            rid = new_id()
            self.db.execute("INSERT INTO library_roots(id, path, file_type, created_at) VALUES (?,?,?,?)",
                            (rid, path, file_type, now_iso()))
        self.bump("library")
        return rid

    def update_root(self, rid: str, **fields) -> None:
        vals = {k: v for k, v in fields.items() if k in ("file_type", "enabled", "last_scan_at")}
        if "enabled" in vals:
            vals["enabled"] = 1 if vals["enabled"] else 0
        if vals:
            sets = ", ".join(f"{k}=?" for k in vals)
            self.db.execute(f"UPDATE library_roots SET {sets} WHERE id=?", (*vals.values(), rid))
            self.bump("library")

    def remove_root(self, rid: str) -> None:
        """Ordner aus der Bibliothek nehmen. Titel bleiben erhalten (Historie), verlieren nur die Zuordnung."""
        self.db.execute("UPDATE tracks SET root_id=NULL WHERE root_id=?", (rid,))
        self.db.execute("DELETE FROM library_roots WHERE id=?", (rid,))
        self.bump("library")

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

    ITEM_TRACK_COLS = ("t.path, t.title, t.artist, t.album, t.duration_ms, t.status, t.file_type, t.cue_in_ms,"
                       " t.cue_out_ms, t.mix_ms, t.loudness_lufs, t.true_peak_db")

    def items(self, playlist_id: str) -> list[dict]:
        rows = self.db.query(
            f"SELECT i.id, i.position, i.kind, i.track_id, i.payload, i.container_id, i.container_name,"
            f" {self.ITEM_TRACK_COLS}"
            " FROM playlist_items i LEFT JOIN tracks t ON t.id=i.track_id"
            " WHERE i.playlist_id=? ORDER BY i.position", (playlist_id,))
        for r in rows:
            r["payload"] = _loads(r["payload"], {})
        return rows

    def item(self, item_id: str) -> dict | None:
        r = self.db.query_one(
            f"SELECT i.id, i.playlist_id, i.position, i.kind, i.track_id, i.payload, i.container_id,"
            f" i.container_name, {self.ITEM_TRACK_COLS}"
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
            pos = self._outside_container(c, playlist_id, pos)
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

    def update_item_payload(self, item_id: str, payload: dict) -> None:
        self.db.execute("UPDATE playlist_items SET payload=? WHERE id=?", (json.dumps(payload, ensure_ascii=False),
                                                                          item_id))

    def recent_track_ids(self, n: int) -> list[str]:
        return [r["track_id"] for r in self.db.query(
            "SELECT track_id FROM playback_history WHERE track_id IS NOT NULL ORDER BY id DESC LIMIT ?", (n,))]

    def remove_items(self, playlist_id: str, item_ids: list[str]) -> None:
        with self.db.tx() as c:
            c.executemany("DELETE FROM playlist_items WHERE id=? AND playlist_id=?",
                          [(i, playlist_id) for i in item_ids])
            self._renumber(c, playlist_id)
            self._drop_single_containers(c, playlist_id)
        self.bump("playlist")

    def clear_playlist(self, playlist_id: str) -> None:
        self.db.execute("DELETE FROM playlist_items WHERE playlist_id=?", (playlist_id,))
        self.bump("playlist")

    def move_items(self, playlist_id: str, item_ids: list[str], to_position: int) -> None:
        """Ausgewählte Einträge (in ihrer Reihenfolge) an Position to_position verschieben."""
        with self.db.tx() as c:
            rows = c.execute("SELECT id, container_id FROM playlist_items WHERE playlist_id=? ORDER BY position",
                             (playlist_id,)).fetchall()
            order = [r[0] for r in rows]
            cont = {r[0]: r[1] for r in rows}
            # Container werden nur als Ganzes verschoben
            sel = set(item_ids)
            groups = {cont[i] for i in sel if cont.get(i)}
            sel |= {i for i in order if cont.get(i) in groups}
            moving = [i for i in order if i in sel]
            rest = [i for i in order if i not in sel]
            # Zielposition in der Restliste bestimmen – nie mitten in einen Container
            before = order[:max(0, min(to_position, len(order)))]
            insert_at = len([i for i in before if i not in sel])
            while 0 < insert_at < len(rest) and cont.get(rest[insert_at]) and \
                    cont.get(rest[insert_at]) == cont.get(rest[insert_at - 1]):
                insert_at += 1
            new_order = rest[:insert_at] + moving + rest[insert_at:]
            c.executemany("UPDATE playlist_items SET position=? WHERE id=?",
                          [(p, i) for p, i in enumerate(new_order)])
        self.bump("playlist")

    def shuffle_items(self, playlist_id: str, keep_first: str | None = None) -> None:
        import random
        with self.db.tx() as c:
            rows = c.execute("SELECT id, container_id FROM playlist_items WHERE playlist_id=? ORDER BY position",
                             (playlist_id,)).fetchall()
            # Einheiten: ein Container zählt als ein Eintrag und bleibt in sich unverändert
            units: list[list[str]] = []
            for iid, cid in rows:
                if cid and units and units[-1] and cid == units[-1][0][1]:
                    units[-1].append((iid, cid))
                else:
                    units.append([(iid, cid)])
            head = [u for u in units if any(i == keep_first for i, _ in u)]
            rest = [u for u in units if u not in head]
            random.shuffle(rest)
            order = [i for u in head + rest for i, _ in u]
            c.executemany("UPDATE playlist_items SET position=? WHERE id=?",
                          [(p, i) for p, i in enumerate(order)])
        self.bump("playlist")

    # ------------------------------------------------------------ Container (S-2)
    @staticmethod
    def _outside_container(c, playlist_id: str, pos: int) -> int:
        """Einfügeposition hinter den Container schieben, falls sie mitten in einem läge."""
        rows = c.execute("SELECT container_id FROM playlist_items WHERE playlist_id=? ORDER BY position",
                         (playlist_id,)).fetchall()
        while 0 < pos < len(rows) and rows[pos][0] and rows[pos][0] == rows[pos - 1][0]:
            pos += 1
        return pos

    @staticmethod
    def _drop_single_containers(c, playlist_id: str) -> None:
        c.execute("UPDATE playlist_items SET container_id=NULL, container_name='' WHERE playlist_id=? AND container_id"
                  " IN (SELECT container_id FROM playlist_items WHERE playlist_id=? AND container_id IS NOT NULL"
                  " GROUP BY container_id HAVING COUNT(*) < 2)", (playlist_id, playlist_id))

    def make_container(self, playlist_id: str, item_ids: list[str], name: str) -> str:
        """Einträge zu einem Container zusammenfassen. Sie rücken an die Stelle des ersten zusammen."""
        name = (name or "").strip() or "Container"
        with self.db.tx() as c:
            rows = c.execute("SELECT id, kind, container_id FROM playlist_items WHERE playlist_id=? ORDER BY position",
                             (playlist_id,)).fetchall()
            sel = [r for r in rows if r[0] in set(item_ids)]
            if len(sel) < 2:
                raise ValueError("Für einen Container mindestens zwei Einträge auswählen")
            if any(r[1] not in ("track", "track_list") for r in sel):
                raise ValueError("Zeitmarken und Kommentare können nicht in einen Container")
            ids = [r[0] for r in sel]
            first = next(k for k, r in enumerate(rows) if r[0] == ids[0])
            rest = [r[0] for r in rows if r[0] not in set(ids)]
            at = len([r for r in rows[:first] if r[0] not in set(ids)])
            order = rest[:at] + ids + rest[at:]
            c.executemany("UPDATE playlist_items SET position=? WHERE id=?", [(p, i) for p, i in enumerate(order)])
            cid = new_id()
            c.executemany("UPDATE playlist_items SET container_id=?, container_name=? WHERE id=?",
                          [(cid, name, i) for i in ids])
            self._drop_single_containers(c, playlist_id)      # Reste alter Container mit nur einem Eintrag
        self.bump("playlist")
        return cid

    def container_size(self, playlist_id: str, container_id: str) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM playlist_items WHERE playlist_id=? AND container_id=?",
                                 (playlist_id, container_id))["n"]

    def dissolve_container(self, playlist_id: str, container_id: str) -> int:
        n = self.container_size(playlist_id, container_id)
        self.db.execute("UPDATE playlist_items SET container_id=NULL, container_name='' WHERE playlist_id=? AND "
                        "container_id=?", (playlist_id, container_id))
        self.bump("playlist")
        return n

    def rename_container(self, playlist_id: str, container_id: str, name: str) -> int:
        n = self.container_size(playlist_id, container_id)
        self.db.execute("UPDATE playlist_items SET container_name=? WHERE playlist_id=? AND container_id=?",
                        ((name or "").strip() or "Container", playlist_id, container_id))
        self.bump("playlist")
        return n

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

    # ============================================================== Generator
    _CAT_JSON = {"source": {}, "filters": {}, "priority_rules": []}

    def _cat_row(self, r: dict) -> dict:
        r = dict(r)
        for k, d in self._CAT_JSON.items():
            r[k] = _loads(r[k], d)
        r["ignore_norepeat"] = bool(r["ignore_norepeat"])
        return r

    def categories(self) -> list[dict]:
        return [self._cat_row(r) for r in self.db.query("SELECT * FROM categories ORDER BY name COLLATE NOCASE")]

    def category(self, cid: str) -> dict | None:
        r = self.db.query_one("SELECT * FROM categories WHERE id=?", (cid,))
        return self._cat_row(r) if r else None

    def save_category(self, c: dict, actor: str = "system") -> str:
        cid = c.get("id") or new_id()
        ts = now_iso()
        vals = (c.get("name") or "Kategorie", json.dumps(c.get("source") or {}, ensure_ascii=False),
                json.dumps(c.get("filters") or {}, ensure_ascii=False), c.get("selection", "random"),
                int(c.get("series_position", 0)), int(c.get("base_priority", 50)),
                json.dumps(c.get("priority_rules") or [], ensure_ascii=False), 1 if c.get("ignore_norepeat") else 0)
        if self.db.query_one("SELECT id FROM categories WHERE id=?", (cid,)):
            self.db.execute("UPDATE categories SET name=?, source=?, filters=?, selection=?, series_position=?,"
                            " base_priority=?, priority_rules=?, ignore_norepeat=?, updated_at=? WHERE id=?",
                            (*vals, ts, cid))
        else:
            self.db.execute("INSERT INTO categories(name, source, filters, selection, series_position, base_priority,"
                            " priority_rules, ignore_norepeat, created_at, updated_at, id)"
                            " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (*vals, ts, ts, cid))
        self.db.audit(actor, "category.save", "category", cid, {"name": c.get("name")})
        self.bump("generator")
        return cid

    def delete_category(self, cid: str, actor: str = "system") -> None:
        self.db.execute("DELETE FROM categories WHERE id=?", (cid,))
        self.db.audit(actor, "category.delete", "category", cid)
        self.bump("generator")

    def set_series_position(self, cid: str, pos: int) -> None:
        self.db.execute("UPDATE categories SET series_position=? WHERE id=?", (int(pos), cid))

    def _preset_row(self, r: dict) -> dict:
        r = dict(r)
        r["rotation"] = _loads(r["rotation"], [])
        r["settings"] = _loads(r["settings"], {})
        return r

    def presets(self) -> list[dict]:
        return [self._preset_row(r) for r in self.db.query("SELECT * FROM presets ORDER BY name COLLATE NOCASE")]

    def preset(self, pid: str) -> dict | None:
        r = self.db.query_one("SELECT * FROM presets WHERE id=? OR name=?", (pid, pid))
        return self._preset_row(r) if r else None

    def save_preset(self, p: dict, actor: str = "system") -> str:
        pid = p.get("id") or new_id()
        ts = now_iso()
        vals = (p.get("name") or "Preset", json.dumps(p.get("rotation") or [], ensure_ascii=False),
                p.get("target_minutes"), json.dumps(p.get("settings") or {}, ensure_ascii=False))
        if self.db.query_one("SELECT id FROM presets WHERE id=?", (pid,)):
            self.db.execute("UPDATE presets SET name=?, rotation=?, target_minutes=?, settings=?, updated_at=?"
                            " WHERE id=?", (*vals, ts, pid))
        else:
            self.db.execute("INSERT INTO presets(name, rotation, target_minutes, settings, created_at, updated_at, id)"
                            " VALUES (?,?,?,?,?,?,?)", (*vals, ts, ts, pid))
        self.db.audit(actor, "preset.save", "preset", pid, {"name": p.get("name")})
        self.bump("generator")
        return pid

    def delete_preset(self, pid: str, actor: str = "system") -> None:
        self.db.execute("DELETE FROM presets WHERE id=?", (pid,))
        self.db.audit(actor, "preset.delete", "preset", pid)
        self.bump("generator")

    def history_since(self, since_iso: str) -> list[dict]:
        return self.db.query("SELECT h.track_id, h.aired_at, h.artist_snapshot, h.title_snapshot, t.album"
                             " FROM playback_history h LEFT JOIN tracks t ON t.id=h.track_id"
                             " WHERE h.aired_at>=? AND h.track_id IS NOT NULL ORDER BY h.aired_at", (since_iso,))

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

    # ================================================================ Quellen
    def _source_row(self, r: dict) -> dict:
        r = dict(r)
        r["config"] = _loads(r["config"], {})
        r["enabled"] = bool(r["enabled"])
        r["builtin"] = r["kind"] in ("schedule", "playlist")
        return r

    def sources(self) -> list[dict]:
        return [self._source_row(r) for r in self.db.query("SELECT * FROM sources ORDER BY position, created_at")]

    def source(self, sid: str) -> dict | None:
        r = self.db.query_one("SELECT * FROM sources WHERE id=? OR name=?", (sid, sid))
        return self._source_row(r) if r else None

    def save_source(self, src: dict, actor: str = "system") -> str:
        sid = src.get("id") or new_id()
        ts = now_iso()
        cfg = json.dumps(src.get("config") or {}, ensure_ascii=False)
        if self.db.query_one("SELECT id FROM sources WHERE id=?", (sid,)):
            self.db.execute("UPDATE sources SET name=?, enabled=?, config=?, updated_at=? WHERE id=?",
                            (src.get("name") or "Quelle", 1 if src.get("enabled", True) else 0, cfg, ts, sid))
        else:   # neue Quellen kommen nach oben (höchste Priorität) – Reihenfolge ist danach frei wählbar
            with self.db.tx() as c:
                c.execute("UPDATE sources SET position=position+1")
                c.execute("INSERT INTO sources(id, name, kind, position, enabled, config, created_at, updated_at)"
                          " VALUES (?,?,?,?,?,?,?,?)", (sid, src.get("name") or "Quelle", src["kind"], 0,
                                                        1 if src.get("enabled", True) else 0, cfg, ts, ts))
        self.db.audit(actor, "source.save", "source", sid, {"name": src.get("name"), "enabled": src.get("enabled")})
        self.bump("sources")
        return sid

    def set_source_enabled(self, sid: str, enabled: bool, actor: str = "system") -> None:
        self.db.execute("UPDATE sources SET enabled=?, updated_at=? WHERE id=?", (1 if enabled else 0, now_iso(), sid))
        self.db.audit(actor, "source.enable" if enabled else "source.disable", "source", sid)
        self.bump("sources")

    def order_sources(self, ids: list[str], actor: str = "system") -> None:
        known = [s["id"] for s in self.sources()]
        order = [i for i in ids if i in known] + [i for i in known if i not in ids]
        with self.db.tx() as c:
            c.executemany("UPDATE sources SET position=? WHERE id=?", [(k, i) for k, i in enumerate(order)])
        self.db.audit(actor, "source.order", "source", "", {"order": order})
        self.bump("sources")

    def delete_source(self, sid: str, actor: str = "system") -> None:
        self.db.execute("DELETE FROM sources WHERE id=? AND kind NOT IN ('schedule', 'playlist')", (sid,))
        self.db.audit(actor, "source.delete", "source", sid)
        self.bump("sources")

    # ============================================================== Cart Wall
    def cart_pages(self) -> list[dict]:
        pages = self.db.query("SELECT * FROM cart_pages ORDER BY position, name")
        buttons = self.db.query("SELECT * FROM cart_buttons ORDER BY slot")
        for p in pages:
            p["buttons"] = [b for b in buttons if b["page_id"] == p["id"]]
        return pages

    def cart_button(self, bid: str) -> dict | None:
        return self.db.query_one("SELECT * FROM cart_buttons WHERE id=?", (bid,))

    def save_cart_page(self, name: str, pid: str | None = None) -> str:
        if pid and self.db.query_one("SELECT id FROM cart_pages WHERE id=?", (pid,)):
            self.db.execute("UPDATE cart_pages SET name=? WHERE id=?", (name, pid))
        else:
            pid = pid or new_id()
            n = self.db.query_one("SELECT COALESCE(MAX(position), -1) + 1 AS n FROM cart_pages")["n"]
            self.db.execute("INSERT INTO cart_pages(id, name, position) VALUES (?,?,?)", (pid, name, n))
        self.bump("cart")
        return pid

    def delete_cart_page(self, pid: str) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM cart_buttons WHERE page_id=?", (pid,))
            c.execute("DELETE FROM cart_pages WHERE id=?", (pid,))
        self.bump("cart")

    def save_cart_button(self, b: dict) -> str:
        """Taste anlegen oder ersetzen (eindeutig je Seite und Platz)."""
        old = self.db.query_one("SELECT id FROM cart_buttons WHERE page_id=? AND slot=?", (b["page_id"], b["slot"]))
        bid = (old or {}).get("id") or b.get("id") or new_id()
        vals = (b["page_id"], int(b["slot"]), b.get("label", ""), b.get("track_id"), b["path"], b.get("color", ""),
                b.get("mode", "once"), float(b.get("duck_db", -12)), b.get("hotkey", ""))
        with self.db.tx() as c:
            c.execute("DELETE FROM cart_buttons WHERE id=?", (bid,))
            c.execute("INSERT INTO cart_buttons(page_id, slot, label, track_id, path, color, mode, duck_db, hotkey, id)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?)", (*vals, bid))
        self.bump("cart")
        return bid

    def delete_cart_button(self, bid: str) -> None:
        self.db.execute("DELETE FROM cart_buttons WHERE id=?", (bid,))
        self.bump("cart")

    # ================================================================ Benutzer
    _USER_COLS = "id, name, role, active, created_at, last_login_at"

    def users(self) -> list[dict]:
        rows = self.db.query(f"SELECT {self._USER_COLS} FROM users ORDER BY name COLLATE NOCASE")
        for r in rows:
            r["active"] = bool(r["active"])
        return rows

    def user(self, uid_or_name: str, with_hash: bool = False) -> dict | None:
        cols = "*" if with_hash else self._USER_COLS
        r = self.db.query_one(f"SELECT {cols} FROM users WHERE id=? OR name=? COLLATE NOCASE",
                              (uid_or_name, uid_or_name))
        if r:
            r["active"] = bool(r["active"])
        return r

    def user_count(self, active_only: bool = True) -> int:
        sql = "SELECT COUNT(*) AS n FROM users" + (" WHERE active=1" if active_only else "")
        return self.db.query_one(sql)["n"]

    def admin_count(self) -> int:
        return self.db.query_one("SELECT COUNT(*) AS n FROM users WHERE active=1 AND role='admin'")["n"]

    def add_user(self, name: str, role: str, pin_hash: str, actor: str = "system") -> str:
        uid = new_id()
        self.db.execute("INSERT INTO users(id, name, role, pin_hash, active, created_at) VALUES (?,?,?,?,1,?)",
                        (uid, name, role, pin_hash, now_iso()))
        self.db.audit(actor, "user.create", "user", uid, {"name": name, "role": role})
        self.bump("users")
        return uid

    def update_user(self, uid: str, fields: dict, actor: str = "system") -> None:
        allowed = {k: v for k, v in fields.items() if k in ("name", "role", "pin_hash", "active")}
        if not allowed:
            return
        if "active" in allowed:
            allowed["active"] = 1 if allowed["active"] else 0
        sets = ", ".join(f"{k}=?" for k in allowed)
        self.db.execute(f"UPDATE users SET {sets} WHERE id=?", (*allowed.values(), uid))
        self.db.audit(actor, "user.update", "user", uid,
                      {k: v for k, v in allowed.items() if k != "pin_hash"} | ({"pin": "geändert"}
                                                                               if "pin_hash" in allowed else {}))
        self.bump("users")

    def delete_user(self, uid: str, actor: str = "system") -> None:
        self.db.execute("DELETE FROM users WHERE id=?", (uid,))
        self.db.audit(actor, "user.delete", "user", uid)
        self.bump("users")

    def touch_login(self, uid: str) -> None:
        self.db.execute("UPDATE users SET last_login_at=? WHERE id=?", (now_iso(), uid))

    def audit_log(self, limit: int = 300, actor: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM audit_log", []
        if actor:
            sql += " WHERE actor=?"
            args.append(actor)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        rows = self.db.query(sql, args)
        for r in rows:
            r["detail"] = _loads(r.get("detail"), r.get("detail"))
        return rows
