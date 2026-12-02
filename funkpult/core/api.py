"""Steuer-Schnittstelle /api/v1 (M20).

Sicherheit (vermeidet die RadioBOSS-Schwachstelle S3):
- Token NUR im Header „Authorization: Bearer …“; Tokens in der URL werden abgelehnt.
- Rechte je Token: read, control, settings, admin.
- Standardmäßig nur auf 127.0.0.1; Netzwerkfreigabe ist eine Einstellung.
- Nach 10 Fehlversuchen in 60 s wird die Absender-IP 5 Minuten gesperrt.
- Kein Befehl zum Starten beliebiger Programme.
Jede Oberfläche (auch die eigene) nutzt dieselben Befehle.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets as pysecrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from funkpult import __version__, paths
from funkpult.core import logsetup, media, secrets
from funkpult.core.output import NO_DEVICE, list_input_devices, list_output_devices
from funkpult.core.scheduler import describe, validate_insert_rule, validate_trigger
from funkpult.core.streaming import CODECS, PROTOCOLS
from funkpult.data import backup
from funkpult.data.settings import SettingsError

log = logging.getLogger("funkpult.api")

SCOPES = ("read", "control", "settings", "admin")
SCOPE_ORDER = {s: i for i, s in enumerate(SCOPES)}   # höhere Rechte schließen niedrigere ein


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def load_or_create_local_token() -> str:
    p = paths.token_path()
    try:
        with open(p, encoding="utf-8") as f:
            t = f.read().strip()
            if len(t) >= 32:
                return t
    except OSError:
        pass
    t = pysecrets.token_hex(32)
    paths.atomic_write(p, t)
    os.chmod(p, 0o600)
    return t


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


class _Guard:
    """Fehlversuchssperre je IP."""

    def __init__(self):
        self.fails: dict[str, list[float]] = {}
        self.blocked: dict[str, float] = {}
        self.lock = threading.Lock()

    def check(self, ip: str) -> None:
        with self.lock:
            until = self.blocked.get(ip, 0)
            if until > time.time():
                raise ApiError(429, "GESPERRT", "Zu viele Fehlversuche – bitte später erneut versuchen")

    def fail(self, ip: str) -> None:
        with self.lock:
            now = time.time()
            lst = [t for t in self.fails.get(ip, []) if now - t < 60] + [now]
            self.fails[ip] = lst
            if len(lst) >= 10:
                self.blocked[ip] = now + 300
                log.warning("API: IP %s nach %d Fehlversuchen für 5 Minuten gesperrt", ip, len(lst))


# --------------------------------------------------------------------------
# Routen: (Methode, Muster, Recht, Funktion)
# --------------------------------------------------------------------------
ROUTES: list[tuple[str, re.Pattern, str | None, str]] = []


def route(method: str, pattern: str, scope: str | None):
    def deco(fn):
        ROUTES.append((method, re.compile("^/api/v1" + pattern + "$"), scope, fn.__name__))
        return fn
    return deco


class Handlers:
    def __init__(self, core):
        self.core = core

    @property
    def repo(self):
        return self.core.repo

    @property
    def planner(self):
        return self.core.planner

    def _pl(self, fn, *a, **kw):
        return self.planner.call(fn, *a, **kw)

    # ------------------------------------------------------------- System
    @route("GET", "/health", None)
    def health(self, req, body):
        return {"ok": True, "version": __version__}

    @route("GET", "/status", "read")
    def status(self, req, body):
        return self.core.status()

    @route("GET", "/devices", "read")
    def devices(self, req, body):
        return {"outputs": [{"name": NO_DEVICE}] + list_output_devices(), "inputs": list_input_devices()}

    @route("GET", "/log", "read")
    def log_tail(self, req, body):
        n = int(req.get("lines", ["300"])[0])
        return {"lines": [ln.rstrip("\n") for ln in logsetup.tail(n)]}

    @route("POST", "/system/backup", "admin")
    def system_backup(self, req, body):
        return {"file": backup.backup_now(self.core.db, "manuell")}

    @route("POST", "/system/restart", "admin")
    def system_restart(self, req, body):
        from funkpult.core.service import EXIT_RESTART
        threading.Timer(0.3, self.core.request_stop, args=(EXIT_RESTART,)).start()
        return {"ok": True, "detail": "Sendekern startet neu"}

    @route("POST", "/system/shutdown", "admin")
    def system_shutdown(self, req, body):
        threading.Timer(0.3, self.core.request_stop, args=(0,)).start()
        return {"ok": True}

    # ------------------------------------------------------------- Player
    @route("POST", "/player/play", "control")
    def player_play(self, req, body):
        return self._pl(self.planner.cmd_play, body.get("item_id"))

    @route("POST", "/player/pause", "control")
    def player_pause(self, req, body):
        return self._pl(self.planner.cmd_pause)

    @route("POST", "/player/stop", "control")
    def player_stop(self, req, body):
        return self._pl(self.planner.cmd_stop)

    @route("POST", "/player/next", "control")
    def player_next(self, req, body):
        return self._pl(self.planner.cmd_next)

    @route("POST", "/player/prev", "control")
    def player_prev(self, req, body):
        return self._pl(self.planner.cmd_prev)

    @route("POST", "/player/seek", "control")
    def player_seek(self, req, body):
        return self._pl(self.planner.cmd_seek, float(body.get("position", 0)))

    @route("POST", "/player/stop_after", "control")
    def player_stop_after(self, req, body):
        return self._pl(self.planner.cmd_stop_after, bool(body.get("enabled", True)))

    # ----------------------------------------------------------- Playlist
    def _item_out(self, it: dict) -> dict:
        return {"id": it["id"], "position": it["position"], "kind": it["kind"], "track_id": it.get("track_id"),
                "path": it.get("path"), "title": it.get("title") or "", "artist": it.get("artist") or "",
                "display": media.display_name(it.get("title") or "", it.get("artist") or "", it.get("path") or ""),
                "duration_ms": it.get("duration_ms"), "status": it.get("status"), "file_type": it.get("file_type")}

    @route("GET", "/playlist", "read")
    def playlist_get(self, req, body):
        pid = self.planner.playlist_id
        return {"playlist_id": pid, "rev": self.repo.rev["playlist"],
                "items": [self._item_out(i) for i in self.repo.items(pid)]}

    @route("POST", "/playlist/items", "control")
    def playlist_add(self, req, body):
        files = media.expand_paths(body.get("paths", []))
        if not files:
            raise ApiError(400, "KEINE_DATEIEN", "Keine unterstützten Audiodateien gefunden")
        tids = [self.repo.ensure_track(p)["id"] for p in files]
        ids = self.repo.add_items(self.planner.playlist_id, tids, body.get("position"))
        self.core.db.audit(req["_actor"], "playlist.add", "playlist", self.planner.playlist_id, {"count": len(ids)})
        return {"added": len(ids), "item_ids": ids}

    @route("DELETE", "/playlist/items", "control")
    def playlist_remove(self, req, body):
        self.repo.remove_items(self.planner.playlist_id, list(body.get("ids", [])))
        return {"ok": True}

    @route("POST", "/playlist/move", "control")
    def playlist_move(self, req, body):
        self.repo.move_items(self.planner.playlist_id, list(body.get("ids", [])), int(body.get("to", 0)))
        return {"ok": True}

    @route("POST", "/playlist/clear", "control")
    def playlist_clear(self, req, body):
        self.repo.clear_playlist(self.planner.playlist_id)
        self.core.db.audit(req["_actor"], "playlist.clear", "playlist", self.planner.playlist_id)
        return {"ok": True}

    @route("POST", "/playlist/shuffle", "control")
    def playlist_shuffle(self, req, body):
        cur = self.core.engine.snapshot.current
        self.repo.shuffle_items(self.planner.playlist_id, cur.get("item_id") if cur else None)
        return {"ok": True}

    # ------------------------------------------------------- Einstellungen
    @route("GET", "/settings", "read")
    def settings_get(self, req, body):
        from funkpult.data.settings import DEFAULTS
        return {"values": self.core.settings.all(), "rev": self.core.settings.revision,
                "descriptions": {k: v[2] for k, v in DEFAULTS.items()},
                "restart_required": ["audio.samplerate", "api.network_enabled", "api.port"]}

    @route("PATCH", "/settings", "settings")
    def settings_patch(self, req, body):
        try:
            changed = self.core.settings.update(body, actor=req["_actor"])
        except SettingsError as e:
            raise ApiError(400, "UNGUELTIG", str(e))
        return {"changed": changed}

    # ------------------------------------------------------------ Ereignisse
    def _event_out(self, ev: dict) -> dict:
        nf = self.planner.next_fire.get(ev["id"])
        if nf is None and ev.get("enabled"):
            # Planer hat ein gerade gespeichertes Ereignis evtl. noch nicht eingelesen
            from datetime import datetime
            from funkpult.core.scheduler import next_fire
            try:
                nf = next_fire(ev["trigger"], datetime.now())
            except ValueError:
                nf = None
        return {**ev, "description": describe(ev["trigger"]), "next_fire": nf.isoformat() if nf else None}

    @route("GET", "/events", "read")
    def events_get(self, req, body):
        return {"events": [self._event_out(e) for e in self.repo.events()], "rev": self.repo.rev["events"],
                "runs": self.repo.event_runs(50)}

    def _validate_event(self, body: dict, existing: dict | None = None) -> dict:
        ev = dict(existing or {})
        ev.update({k: body[k] for k in ("name", "enabled", "group_name", "color", "trigger", "actions", "insert_rule")
                   if k in body})
        try:
            ev["trigger"] = validate_trigger(ev.get("trigger", {}))
            ev["insert_rule"] = validate_insert_rule(ev.get("insert_rule", {}))
        except ValueError as e:
            raise ApiError(400, "UNGUELTIG", str(e))
        acts = ev.get("actions") or []
        if not acts or not all(a.get("type") == "file" and a.get("path") for a in acts):
            raise ApiError(400, "UNGUELTIG", "Mindestens eine Aktion vom Typ 'file' mit Pfad nötig")
        for a in acts:
            a["path"] = os.path.abspath(a["path"])
            self.repo.ensure_track(a["path"], {"file_type": "jingle"})
        ev["name"] = ev.get("name") or "Ereignis"
        return ev

    @route("POST", "/events", "settings")
    def events_post(self, req, body):
        eid = self.repo.save_event(self._validate_event(body), actor=req["_actor"])
        return {"id": eid}

    @route("PATCH", "/events/(?P<eid>[0-9a-f-]+)", "settings")
    def events_patch(self, req, body, eid):
        ev = self.repo.event(eid)
        if not ev:
            raise ApiError(404, "NICHT_GEFUNDEN", "Ereignis nicht gefunden")
        self.repo.save_event(self._validate_event(body, ev), actor=req["_actor"])
        return {"id": eid}

    @route("DELETE", "/events/(?P<eid>[0-9a-f-]+)", "settings")
    def events_delete(self, req, body, eid):
        self.repo.delete_event(eid, actor=req["_actor"])
        return {"ok": True}

    @route("POST", "/events/(?P<eid>[0-9a-f-]+)/run", "control")
    def events_run(self, req, body, eid):
        return self._pl(self.planner.cmd_run_event, eid)

    @route("POST", "/events/(?P<eid>[0-9a-f-]+)/dismiss", "control")
    def events_dismiss(self, req, body, eid):
        return self._pl(self.planner.cmd_dismiss_manual, eid)

    # --------------------------------------------------------------- Streams
    @route("GET", "/streams", "read")
    def streams_get(self, req, body):
        cfg = {s["id"]: {k: v for k, v in s.items() if k != "secret_ref"} | {"has_password": bool(s["secret_ref"])}
               for s in self.repo.streams()}
        return {"streams": [cfg[s["id"]] | {"status": s} for s in self.core.streams.status() if s["id"] in cfg],
                "codecs": list(CODECS), "protocols": list(PROTOCOLS), "secret_store": secrets.backend_name(),
                "rev": self.repo.rev["streams"]}

    def _stream_data(self, body: dict, sid: str | None) -> dict:
        data = {k: body[k] for k in self.repo.STREAM_FIELDS if k in body and k != "secret_ref"}
        if "protocol" in data and data["protocol"] not in PROTOCOLS:
            raise ApiError(400, "UNGUELTIG", f"protocol muss eines von {PROTOCOLS} sein")
        if "codec" in data and data["codec"] not in CODECS:
            raise ApiError(400, "UNGUELTIG", f"codec muss eines von {list(CODECS)} sein")
        for k in ("port", "bitrate", "samplerate", "channels"):
            if k in data:
                try:
                    data[k] = int(data[k])
                except (TypeError, ValueError):
                    raise ApiError(400, "UNGUELTIG", f"{k} muss eine Zahl sein")
        return data

    @route("POST", "/streams", "settings")
    def streams_post(self, req, body):
        data = self._stream_data(body, None)
        sid = self.repo.save_stream(data, actor=req["_actor"])
        if body.get("password"):
            self.repo.save_stream({"id": sid, "secret_ref": secrets.set_secret(f"stream-{sid}", body["password"])})
        return {"id": sid}

    @route("PATCH", "/streams/(?P<sid>[0-9a-f-]+)", "settings")
    def streams_patch(self, req, body, sid):
        if not self.repo.stream(sid):
            raise ApiError(404, "NICHT_GEFUNDEN", "Stream nicht gefunden")
        data = self._stream_data(body, sid)
        data["id"] = sid
        if body.get("password"):
            data["secret_ref"] = secrets.set_secret(f"stream-{sid}", body["password"])
        self.repo.save_stream(data, actor=req["_actor"])
        return {"id": sid}

    @route("DELETE", "/streams/(?P<sid>[0-9a-f-]+)", "settings")
    def streams_delete(self, req, body, sid):
        s = self.repo.stream(sid)
        if s and s.get("secret_ref"):
            secrets.delete_secret(s["secret_ref"])
        self.repo.delete_stream(sid, actor=req["_actor"])
        return {"ok": True}

    # --------------------------------------------------------- Protokoll
    @route("GET", "/history", "read")
    def history_get(self, req, body):
        return {"entries": self.repo.history(req.get("from", [None])[0], req.get("to", [None])[0],
                                             int(req.get("limit", ["500"])[0])),
                "rev": self.repo.rev["history"]}

    @route("GET", "/history.csv", "read")
    def history_csv(self, req, body):
        rows = self.repo.history(req.get("from", [None])[0], req.get("to", [None])[0],
                                 int(req.get("limit", ["100000"])[0]))
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Beginn (UTC)", "Ende (UTC)", "Dauer (s)", "Interpret", "Titel", "Datei", "Quelle"])
        for r in reversed(rows):
            w.writerow([r["aired_at"], r["ended_at"] or "", round((r["played_ms"] or 0) / 1000, 1),
                        r["artist_snapshot"], r["title_snapshot"], r["path_snapshot"], r["source"]])
        return ("text/csv; charset=utf-8", "﻿" + buf.getvalue())

    # ------------------------------------------------------------ Tokens
    @route("GET", "/tokens", "admin")
    def tokens_get(self, req, body):
        return {"tokens": self.repo.tokens(), "scopes": list(SCOPES)}

    @route("POST", "/tokens", "admin")
    def tokens_post(self, req, body):
        scopes = [s for s in body.get("scopes", ["read"]) if s in SCOPES]
        if not scopes:
            raise ApiError(400, "UNGUELTIG", f"scopes aus {SCOPES} wählen")
        token = "fp_" + pysecrets.token_urlsafe(32)
        tid = self.repo.add_token(body.get("name") or "Token", hash_token(token), scopes)
        self.core.db.audit(req["_actor"], "token.create", "token", tid, {"scopes": scopes})
        return {"id": tid, "token": token, "hinweis": "Token wird nur jetzt angezeigt"}

    @route("DELETE", "/tokens/(?P<tid>[0-9a-f-]+)", "admin")
    def tokens_delete(self, req, body, tid):
        self.repo.delete_token(tid)
        self.core.db.audit(req["_actor"], "token.delete", "token", tid)
        return {"ok": True}


class ApiServer:
    def __init__(self, core, port: int | None = None, host: str | None = None):
        self.core = core
        self.local_token = load_or_create_local_token()
        self.handlers = Handlers(core)
        self.guard = _Guard()
        net = bool(core.settings.get("api.network_enabled"))
        self.host = host or ("0.0.0.0" if net else "127.0.0.1")
        self.port = int(port if port is not None else core.settings.get("api.port"))
        api = self

        class Handler(BaseHTTPRequestHandler):
            server_version = f"Funkpult/{__version__}"
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                log.debug("%s %s", self.address_string(), fmt % args)

            def _send(self, status: int, payload, ctype="application/json; charset=utf-8"):
                body = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(
                    payload, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method: str):
                ip = self.client_address[0]
                try:
                    url = urllib.parse.urlparse(self.path)
                    query = urllib.parse.parse_qs(url.query)
                    if any(k.lower() in ("token", "pass", "password", "key", "api_key") for k in query):
                        raise ApiError(400, "TOKEN_IN_URL", "Zugangsdaten gehören in den Authorization-Header")
                    for m, pat, scope, fname in ROUTES:
                        if m != method:
                            continue
                        match = pat.match(url.path)
                        if not match:
                            continue
                        actor = api._authorize(self.headers.get("Authorization", ""), scope, ip)
                        length = int(self.headers.get("Content-Length") or 0)
                        if length > 2_000_000:
                            raise ApiError(413, "ZU_GROSS", "Anfrage zu groß")
                        raw = self.rfile.read(length) if length else b""
                        try:
                            body = json.loads(raw) if raw else {}
                        except ValueError:
                            raise ApiError(400, "JSON", "Ungültiges JSON")
                        if not isinstance(body, dict):
                            raise ApiError(400, "JSON", "JSON-Objekt erwartet")
                        query["_actor"] = actor
                        res = getattr(api.handlers, fname)(query, body, **match.groupdict())
                        if isinstance(res, tuple):
                            self._send(200, res[1], res[0])
                        else:
                            self._send(200, res)
                        return
                    raise ApiError(404, "NICHT_GEFUNDEN", f"Unbekannter Pfad: {method} {url.path}")
                except ApiError as e:
                    self._send(e.status, {"error": e.code, "detail": e.detail})
                except LookupError as e:
                    self._send(404, {"error": "NICHT_GEFUNDEN", "detail": str(e)})
                except TimeoutError:
                    self._send(503, {"error": "BESCHAEFTIGT", "detail": "Sendekern antwortet nicht rechtzeitig"})
                except Exception as e:
                    log.exception("API-Fehler bei %s %s", method, self.path)
                    self._send(500, {"error": "INTERN", "detail": str(e)})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PATCH(self):
                self._handle("PATCH")

            def do_DELETE(self):
                self._handle("DELETE")

        self.httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="api", daemon=True)

    def _authorize(self, header: str, scope: str | None, ip: str) -> str:
        if scope is None:
            return "anonym"
        self.guard.check(ip)
        if not header.startswith("Bearer "):
            self.guard.fail(ip)
            raise ApiError(401, "ANMELDUNG_NOETIG", "Authorization: Bearer <Token> fehlt")
        token = header[7:].strip()
        if hmac.compare_digest(token, self.local_token):
            return "oberflaeche"
        t = self.core.repo.token_by_hash(hash_token(token))
        if not t:
            self.guard.fail(ip)
            raise ApiError(401, "TOKEN_UNGUELTIG", "Token unbekannt")
        best = max((SCOPE_ORDER.get(s, -1) for s in t["scopes"]), default=-1)
        if best < SCOPE_ORDER[scope]:
            raise ApiError(403, "KEIN_RECHT", f"Token hat kein Recht '{scope}'")
        self.core.repo.touch_token(t["id"])
        return f"token:{t['name']}"

    def start(self) -> None:
        self._thread.start()
        # Port für die Oberfläche hinterlegen
        paths.atomic_write(os.path.join(paths.data_dir(), "core-port"), str(self.port))
        log.info("Schnittstelle aktiv auf %s:%d", self.host, self.port)

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
