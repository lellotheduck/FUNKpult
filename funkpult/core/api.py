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
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from funkpult import __version__, paths
from funkpult.core import auth, logsetup, media, secrets
from funkpult.core.output import NO_DEVICE, list_input_devices, list_output_devices
from funkpult.core.scheduler import describe, validate_insert_rule, validate_trigger
from funkpult.core.streaming import CODECS, PROTOCOLS
from funkpult.data import backup
from funkpult.data.settings import SettingsError

log = logging.getLogger("funkpult.api")
SLOW_REQUEST_S = 2.0

SCOPES = ("read", "control", "settings", "admin")
ACTION_TYPES = ("file", "folder_random", "folder_newest", "folder_oldest", "folder_first", "folder_all",
                "playlist", "track_list", "command", "generate")
COMMANDS = ("play", "stop", "pause", "next", "volume", "scheduler_on", "scheduler_off", "event_enable",
            "event_disable", "group_enable", "group_disable", "clear_playlist", "source_on", "source_off")
CATEGORY_SOURCES = ("all", "type", "folder", "root", "tracks")
PRIORITY_FIELDS = ("genre", "artist", "title", "album", "year", "play_count", "last_played_days", "added_days")
SCOPE_ORDER = {s: i for i, s in enumerate(SCOPES)}   # höhere Rechte schließen niedrigere ein


def _validate_daypart(v) -> str:
    """Sendezeiten eines Titels: {"0": [6, 7, …], …} (Wochentag 0 = Montag -> erlaubte Stunden) oder leer."""
    if v in (None, "", {}):
        return ""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            raise ApiError(400, "UNGUELTIG", "daypart ist kein gültiges JSON")
    if not isinstance(v, dict):
        raise ApiError(400, "UNGUELTIG", "daypart: {Wochentag: [Stunden]}")
    out = {}
    for d, hours in v.items():
        if str(d) not in {str(i) for i in range(7)} or not isinstance(hours, list) or \
                any(not isinstance(h, int) or not 0 <= h <= 23 for h in hours):
            raise ApiError(400, "UNGUELTIG", "daypart: Wochentage 0–6, Stunden 0–23")
        out[str(d)] = sorted(set(hours))
    if all(len(h) == 24 for h in out.values()) and len(out) == 7:
        return ""                                    # überall erlaubt = keine Einschränkung
    return json.dumps(out)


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
        # users_exist: die Fernbedienung im Browser wählt damit zwischen PIN- und Token-Anmeldung
        return {"ok": True, "version": __version__, "users_exist": self.repo.user_count() > 0}

    @route("GET", "/status", "read")
    def status(self, req, body):
        return self.core.status()

    @route("GET", "/devices", "read")
    def devices(self, req, body):
        return {"outputs": [{"name": NO_DEVICE}] + list_output_devices(), "inputs": list_input_devices()}

    @route("GET", "/devices/rescan", "read")
    def devices_rescan(self, req, body):
        """Neu angesteckte Geräte finden, ohne die Sendung zu unterbrechen. restart_needed: Der Kern kennt
        sie erst nach einem Neustart (PortAudio liest die Liste nur beim Start)."""
        from funkpult.core.output import fresh_device_lists
        try:
            fresh = fresh_device_lists()
        except Exception as e:      # Suche fehlgeschlagen: bekannte Liste zurückgeben, Fehler melden
            log.warning("Gerätesuche: %s", e)
            return {"inputs": list_input_devices(), "outputs": [{"name": NO_DEVICE}] + list_output_devices(),
                    "restart_needed": False, "new": [], "error": str(e)}
        known = {d["name"] for d in list_input_devices()} | {d["name"] for d in list_output_devices()}
        new = [d["name"] for d in fresh["inputs"] + fresh["outputs"] if d["name"] not in known]
        new = list(dict.fromkeys(new))
        return {"inputs": fresh["inputs"], "outputs": [{"name": NO_DEVICE}] + fresh["outputs"],
                "restart_needed": bool(new), "new": new, "error": ""}

    @route("GET", "/log", "read")
    def log_tail(self, req, body):
        n = int(req.get("lines", ["300"])[0])
        return {"lines": [ln.rstrip("\n") for ln in logsetup.tail(n)]}

    @route("POST", "/system/backup", "admin")
    def system_backup(self, req, body):
        return {"file": backup.backup_now(self.core.db, "manuell")}

    @route("POST", "/system/testtone", "control")
    def system_testtone(self, req, body):
        """Testton (1 kHz, -18 dBFS) über das Programm legen – zum Prüfen des Audio-Ausgangs."""
        return self._pl(self.planner.cmd_testtone, float(body.get("seconds") or 2.0))

    @route("POST", "/system/export", "admin")
    def system_export(self, req, body):
        """Ganzen Sender als ZIP sichern: {"path": ".../sender.zip", "include_media": true}."""
        from funkpult.data.export import export_zip
        path = str(body.get("path") or "").strip()
        if not path.lower().endswith(".zip"):
            raise ApiError(400, "UNGUELTIG", "path muss auf .zip enden")
        try:
            res = export_zip(self.core.db, os.path.abspath(os.path.expanduser(path)), bool(body.get("include_media")))
        except OSError as e:
            raise ApiError(409, "SPEICHERN", f"Export nicht möglich: {e}")
        self.core.db.audit(req["_actor"], "system.export", "", "", {"file": res["file"], "media": res["media"]})
        return res

    @route("POST", "/system/import/check", "admin")
    def system_import_check(self, req, body):
        from funkpult.data.export import ImportError_, inspect_zip
        try:
            return inspect_zip(str(body.get("path") or ""))
        except ImportError_ as e:
            raise ApiError(400, "UNGUELTIG", str(e))

    @route("POST", "/system/import", "admin")
    def system_import(self, req, body):
        """Import vorbereiten und Kern neu starten: {"path", "path_map": [[alt, neu]], "media_dir"}."""
        from funkpult.core.service import EXIT_RESTART
        from funkpult.data.export import ImportError_, stage_import
        pm = body.get("path_map")
        if pm is not None and (not isinstance(pm, list) or any(not isinstance(x, list) or len(x) != 2 for x in pm)):
            raise ApiError(400, "UNGUELTIG", "path_map: Liste von [alt, neu]")
        try:
            res = stage_import(str(body.get("path") or ""), pm, body.get("media_dir") or None)
        except ImportError_ as e:
            raise ApiError(400, "UNGUELTIG", str(e))
        self.core.db.audit(req["_actor"], "system.import", "", "", {"file": body.get("path")})
        if body.get("restart", True):
            threading.Timer(0.5, self.core.request_stop, args=(EXIT_RESTART,)).start()
        return {**res, "restart": bool(body.get("restart", True))}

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
        from funkpult.data.repo import FILE_TYPES
        pl = it.get("payload") or {}
        kind = it["kind"]
        if kind == "comment":
            display = "💬 " + (pl.get("text") or "")
        elif kind == "marker":
            display = f"⏱ {str(pl.get('time', ''))[:8]} – {'harte' if pl.get('mode') == 'hard' else 'weiche'} Zeitmarke"
        elif kind == "track_list":
            what = (FILE_TYPES.get(pl.get("file_type", ""), pl.get("file_type", "")) if pl.get("source") != "folder"
                    else os.path.basename(pl.get("path", "").rstrip("/")))
            display = f"🎲 {'Der Reihe nach' if pl.get('mode') == 'in_order' else 'Zufällig'}: {what}"
        else:
            display = media.display_name(it.get("title") or "", it.get("artist") or "", it.get("path") or "")
            if pl.get("run"):
                display = f"⏰ {display}  [{pl.get('event_name', 'Zeitplan')}]"
        cue_in, cue_out = it.get("cue_in_ms"), it.get("cue_out_ms")
        dur = (cue_out - (cue_in or 0)) if cue_out else it.get("duration_ms")
        return {"id": it["id"], "position": it["position"], "kind": kind, "track_id": it.get("track_id"),
                "path": it.get("path"), "title": it.get("title") or "", "artist": it.get("artist") or "",
                "display": display, "duration_ms": dur if kind == "track" else None, "status": it.get("status"),
                "file_type": it.get("file_type"), "payload": pl, "analyzed": it.get("cue_out_ms") is not None,
                "loudness_lufs": it.get("loudness_lufs"), "scheduled": bool(pl.get("run")),
                "generated": pl.get("generated") or "", "container_id": it.get("container_id") or None,
                "container_name": it.get("container_name") or ""}

    @route("GET", "/playlist", "read")
    def playlist_get(self, req, body):
        pid = self.planner.playlist_id
        return {"playlist_id": pid, "rev": self.repo.rev["playlist"],
                "items": [self._item_out(i) for i in self.repo.items(pid)]}

    def _position(self, pos):
        """Position: Zahl, None (= Ende) oder „next“ (= nach dem laufenden Titel)."""
        if pos == "next":
            cur = self.planner.current_item_id()
            idx = next((i["position"] for i in self.repo.items(self.planner.playlist_id) if i["id"] == cur), None)
            return (idx + 1) if idx is not None else 0
        return None if pos is None else int(pos)

    @route("POST", "/playlist/items", "control")
    def playlist_add(self, req, body):
        pid = self.planner.playlist_id
        pos = self._position(body.get("position"))
        kind = body.get("kind", "track")
        if kind == "marker":
            from funkpult.core.scheduler import TriggerError, _parse_time
            try:
                t = _parse_time(body.get("time", ""))
            except TriggerError as e:
                raise ApiError(400, "UNGUELTIG", str(e))
            if len(t) == 5:
                t += ":00"
            mode = body.get("mode", "soft")
            if mode not in ("hard", "soft"):
                raise ApiError(400, "UNGUELTIG", "mode muss 'hard' oder 'soft' sein")
            ids = self.repo.add_items(pid, [None], pos, kind="marker",
                                      payloads=[{"time": t, "mode": mode, "fade_out": float(body.get("fade_out", 2.0))}])
            return {"added": 1, "item_ids": ids}
        if kind == "comment":
            ids = self.repo.add_items(pid, [None], pos, kind="comment", payloads=[{"text": str(body.get("text", ""))}])
            return {"added": 1, "item_ids": ids}
        if kind == "track_list":
            src = body.get("source", "type")
            payload = {"source": src, "mode": body.get("mode", "random")}
            if src == "folder":
                if not os.path.isdir(body.get("path", "")):
                    raise ApiError(400, "UNGUELTIG", "Ordner nicht gefunden")
                payload["path"] = os.path.abspath(body["path"])
            else:
                from funkpult.data.repo import FILE_TYPES
                if body.get("file_type") not in FILE_TYPES:
                    raise ApiError(400, "UNGUELTIG", f"file_type aus {list(FILE_TYPES)} wählen")
                payload["file_type"] = body["file_type"]
            ids = self.repo.add_items(pid, [None], pos, kind="track_list", payloads=[payload])
            return {"added": 1, "item_ids": ids}
        tids = [t for t in body.get("track_ids", []) if self.repo.track(t)]
        if body.get("paths"):
            files = media.expand_paths(body.get("paths", []))
            tids += [self.repo.ensure_track(p)["id"] for p in files]
        if not tids:
            raise ApiError(400, "KEINE_DATEIEN", "Keine unterstützten Audiodateien gefunden")
        ids = self.repo.add_items(pid, tids, pos)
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

    # Container (S-2): mehrere Einträge als untrennbarer Block
    @route("POST", "/playlist/containers", "control")
    def container_make(self, req, body):
        try:
            cid = self.repo.make_container(self.planner.playlist_id, list(body.get("ids", [])),
                                           str(body.get("name", "")))
        except ValueError as e:
            raise ApiError(400, "UNGUELTIG", str(e))
        self.core.db.audit(req["_actor"], "playlist.container", "playlist", self.planner.playlist_id,
                           {"name": body.get("name", ""), "count": len(body.get("ids", []))})
        return {"container_id": cid}

    @route("PATCH", "/playlist/containers/(?P<cid>[0-9a-f-]+)", "control")
    def container_rename(self, req, body, cid):
        if not self.repo.rename_container(self.planner.playlist_id, cid, str(body.get("name", ""))):
            raise ApiError(404, "NICHT_GEFUNDEN", "Container nicht gefunden")
        return {"ok": True}

    @route("DELETE", "/playlist/containers/(?P<cid>[0-9a-f-]+)", "control")
    def container_dissolve(self, req, body, cid):
        if not self.repo.dissolve_container(self.planner.playlist_id, cid):
            raise ApiError(404, "NICHT_GEFUNDEN", "Container nicht gefunden")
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
        if "video.key_ref" in body:
            raise ApiError(400, "UNGUELTIG", "Der Stream-Schlüssel wird über /video/key gesetzt")
        if "webhook.token_ref" in body:
            # Verweise auf den Schlüsselbund setzt nur der Kern selbst – sonst ließe sich z. B. ein Stream-Passwort
            # als „Webhook-Token“ an eine fremde Adresse schicken
            raise ApiError(400, "UNGUELTIG", "Das Webhook-Token wird über /nowplaying/webhook/token gesetzt")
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
        if not acts:
            raise ApiError(400, "UNGUELTIG", "Mindestens eine Aktion angeben (Datei, Ordner, Playlist, Befehl …)")
        clean = []
        for a in acts:
            typ = a.get("type", "file")
            if typ not in ACTION_TYPES:
                raise ApiError(400, "UNGUELTIG", f"Aktionstyp unbekannt: {typ}")
            a = dict(a, type=typ)
            if typ in ("file", "playlist") or typ.startswith("folder_"):
                if not a.get("path"):
                    raise ApiError(400, "UNGUELTIG", f"Aktion {typ}: Pfad fehlt")
                a["path"] = os.path.abspath(a["path"])
                if typ.startswith("folder_") and not os.path.isdir(a["path"]):
                    raise ApiError(400, "UNGUELTIG", f"Ordner nicht gefunden: {a['path']}")
                if typ == "file" and "?" not in a["path"] and os.path.exists(a["path"]):
                    self.repo.ensure_track(a["path"], {"file_type": "jingle"})
            elif typ == "track_list":
                from funkpult.data.repo import FILE_TYPES
                if a.get("file_type") not in FILE_TYPES:
                    raise ApiError(400, "UNGUELTIG", "track_list braucht file_type")
                a.setdefault("source", "type")
            elif typ == "generate":
                if not self.repo.preset(a.get("preset", "")):
                    raise ApiError(400, "UNGUELTIG", "Aktion Generator: Preset nicht gefunden")
                if a.setdefault("placement", "append") not in ("append", "after_current", "replace"):
                    raise ApiError(400, "UNGUELTIG", "placement: append, after_current oder replace")
            elif typ == "command":
                if a.get("command") not in COMMANDS:
                    raise ApiError(400, "UNGUELTIG", f"Befehl unbekannt; erlaubt: {', '.join(COMMANDS)}")
            clean.append(a)
        ev["actions"] = clean
        ev["name"] = ev.get("name") or "Ereignis"
        return ev

    @route("GET", "/events/preview", "read")
    def events_preview(self, req, body):
        """Tagesübersicht: alle Termine eines Tages mit geschätzter Dauer und Konflikten."""
        from datetime import datetime, timedelta
        from funkpult.core.scheduler import occurrences
        day = req.get("date", [datetime.now().date().isoformat()])[0]
        try:
            start = datetime.fromisoformat(day[:10])
        except ValueError:
            raise ApiError(400, "UNGUELTIG", "date im Format JJJJ-MM-TT")
        end = start + timedelta(days=1)
        disabled = set(self.core.settings.get("scheduler.disabled_groups") or [])
        runs = []
        for ev in self.repo.events():
            try:
                occ = occurrences(ev["trigger"], start, end)
                rule = validate_insert_rule(ev["insert_rule"])
            except ValueError:
                continue
            tracks = []
            if occ:
                tracks = self.planner._resolve_actions(ev, rule, occ[0], dry=True)[0]
            dur = 0.0
            for t in tracks:
                ms = t.get("cue_out_ms") or t.get("duration_ms")
                if ms is None and t.get("path") and os.path.exists(t["path"]):
                    ms = media.read_metadata(t["path"]).get("duration_ms")   # noch nicht analysiert
                dur += ((ms or 0) - (t.get("cue_in_ms") or 0)) / 1000.0
            active = ev["enabled"] and ev.get("group_name", "") not in disabled
            for at in occ:
                runs.append({"event_id": ev["id"], "name": ev["name"], "group": ev.get("group_name", ""),
                             "color": ev.get("color", ""), "at": at.isoformat(), "duration_s": round(dur, 1),
                             "wait": rule["wait"], "active": active, "conflicts": []})
        runs.sort(key=lambda r: r["at"])
        act = [r for r in runs if r["active"] and r["wait"] == "immediate"]
        for i, a in enumerate(act):          # sofortige Ereignisse, die sich überschneiden
            a_end = datetime.fromisoformat(a["at"]) + timedelta(seconds=max(a["duration_s"], 1))
            for b in act[i + 1:]:
                if datetime.fromisoformat(b["at"]) < a_end:
                    a["conflicts"].append(b["name"])
                    b["conflicts"].append(a["name"])
        return {"date": day[:10], "runs": runs,
                "conflicts": sum(1 for r in runs if r["conflicts"]) // 2 + (sum(1 for r in runs if r["conflicts"]) % 2)}

    @route("PUT", "/scheduler", "control")
    def scheduler_put(self, req, body):
        from datetime import datetime, timedelta
        if body.get("enabled", True):
            self.core.settings.update({"scheduler.enabled": True, "scheduler.off_until": ""}, actor=req["_actor"])
        else:
            mins = int(body.get("off_minutes") or 0)
            until = (datetime.now() + timedelta(minutes=mins)).isoformat() if mins else ""
            self.core.settings.update({"scheduler.enabled": False, "scheduler.off_until": until}, actor=req["_actor"])
        return {"enabled": self.planner.scheduler_enabled(), "off_until": self.core.settings.get("scheduler.off_until")}

    @route("GET", "/events/groups", "read")
    def events_groups(self, req, body):
        disabled = set(self.core.settings.get("scheduler.disabled_groups") or [])
        names = sorted({e.get("group_name", "") for e in self.repo.events()} - {"", "stundenjingle"})
        return {"groups": [{"name": n, "enabled": n not in disabled} for n in names]}

    @route("PATCH", "/events/groups", "settings")
    def events_groups_patch(self, req, body):
        disabled = set(self.core.settings.get("scheduler.disabled_groups") or [])
        name = str(body.get("name", ""))
        (disabled.discard if body.get("enabled", True) else disabled.add)(name)
        self.core.settings.update({"scheduler.disabled_groups": sorted(disabled)}, actor=req["_actor"])
        return {"ok": True}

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

    # ------------------------------------------------------------- Bibliothek
    def _track_out(self, t: dict) -> dict:
        from funkpult.core.analysis import ANALYSIS_VERSION
        keys = ("id", "path", "title", "artist", "album", "genre", "year", "composer", "isrc", "duration_ms",
                "file_type", "status", "play_count", "last_played_at", "cue_in_ms", "cue_out_ms", "mix_ms",
                "loudness_lufs", "true_peak_db", "analysis_error", "root_id", "added_at")
        out = {k: t.get(k) for k in keys}
        try:
            out["daypart"] = json.loads(t["daypart"]) if t.get("daypart") else None
        except ValueError:
            out["daypart"] = None
        out["display"] = media.display_name(t.get("title") or "", t.get("artist") or "", t.get("path") or "")
        out["analyzed"] = (t.get("analysis_version") or 0) >= ANALYSIS_VERSION
        return out

    @route("GET", "/library", "read")
    def library_get(self, req, body):
        g = lambda k, d="": req.get(k, [d])[0]  # noqa: E731
        rows, total = self.repo.search_tracks(g("q"), g("type"), g("root"), g("status"),
                                              min(int(g("limit", "200")), 2000), int(g("offset", "0")),
                                              g("order", "artist"))
        return {"tracks": [self._track_out(t) for t in rows], "total": total, "rev": self.repo.rev["tracks"]}

    @route("GET", "/library/stats", "read")
    def library_stats(self, req, body):
        from funkpult.core.analysis import ANALYSIS_VERSION
        from funkpult.data.repo import FILE_TYPES
        return {"stats": self.repo.library_stats(ANALYSIS_VERSION), "file_types": FILE_TYPES,
                "progress": self.core.library.progress, "analyzing": self.core.analysis.current}

    _TRACK_EDIT = ("file_type", "title", "artist", "album", "genre", "year", "composer", "isrc",
                   "cue_in_ms", "cue_out_ms", "mix_ms")

    def _track_patch(self, body: dict) -> dict:
        from funkpult.data.repo import FILE_TYPES
        upd = {k: body[k] for k in self._TRACK_EDIT if k in body}
        if "daypart" in body:
            upd["daypart"] = _validate_daypart(body["daypart"])
        if "file_type" in upd and upd["file_type"] not in FILE_TYPES:
            raise ApiError(400, "UNGUELTIG", f"file_type aus {list(FILE_TYPES)} wählen")
        for k in ("year", "cue_in_ms", "cue_out_ms", "mix_ms"):
            if k in upd and upd[k] is not None:
                try:
                    upd[k] = int(upd[k])
                except (TypeError, ValueError):
                    raise ApiError(400, "UNGUELTIG", f"{k} muss eine Zahl sein")
        return upd

    @route("PATCH", "/library/tracks/(?P<tid>[0-9a-f-]+)", "settings")
    def library_track_patch(self, req, body, tid):
        if not self.repo.track(tid):
            raise ApiError(404, "NICHT_GEFUNDEN", "Titel nicht gefunden")
        self.repo.update_track_meta(tid, self._track_patch(body))
        return {"track": self._track_out(self.repo.track(tid))}

    @route("PATCH", "/library/tracks", "settings")
    def library_tracks_patch(self, req, body):
        upd = self._track_patch({k: v for k, v in body.items() if k != "ids"})
        for tid in body.get("ids", []):
            self.repo.update_track_meta(tid, upd)
        return {"changed": len(body.get("ids", []))}

    @route("POST", "/library/tracks/(?P<tid>[0-9a-f-]+)/analyze", "control")
    def library_track_analyze(self, req, body, tid):
        self.repo.update_track_meta(tid, {"analysis_version": 0, "status": "ok", "analysis_error": ""})
        return {"ok": True}

    @route("POST", "/library/scan", "control")
    def library_scan(self, req, body):
        self.core.library.request_scan()
        return {"ok": True}

    @route("GET", "/library/roots", "read")
    def library_roots(self, req, body):
        return {"roots": self.repo.roots()}

    @route("POST", "/library/roots", "settings")
    def library_roots_post(self, req, body):
        from funkpult.data.repo import FILE_TYPES
        path = body.get("path", "")
        if not os.path.isdir(path):
            raise ApiError(400, "UNGUELTIG", "Ordner nicht gefunden")
        ftype = body.get("file_type", "music")
        if ftype not in FILE_TYPES:
            raise ApiError(400, "UNGUELTIG", f"file_type aus {list(FILE_TYPES)} wählen")
        rid = self.repo.add_root(path, ftype)
        self.core.db.audit(req["_actor"], "library.root_add", "root", rid, {"path": path})
        self.core.library.request_scan()
        return {"id": rid}

    @route("PATCH", "/library/roots/(?P<rid>[0-9a-f-]+)", "settings")
    def library_roots_patch(self, req, body, rid):
        self.repo.update_root(rid, **{k: body[k] for k in ("file_type", "enabled") if k in body})
        if "file_type" in body and body.get("apply_to_tracks"):
            self.repo.db.execute("UPDATE tracks SET file_type=? WHERE root_id=?", (body["file_type"], rid))
            self.repo.bump("tracks")
        return {"ok": True}

    @route("DELETE", "/library/roots/(?P<rid>[0-9a-f-]+)", "settings")
    def library_roots_delete(self, req, body, rid):
        self.repo.remove_root(rid)
        self.core.db.audit(req["_actor"], "library.root_remove", "root", rid)
        return {"ok": True}

    # --------------------------------------------------------------- Streams
    # ---------------------------------------------------------------- Quellen
    @route("GET", "/sources", "read")
    def sources_get(self, req, body):
        from funkpult.core.sourcemgr import DEFAULTS
        st = self.planner.sources.status()
        live = {x["id"]: x for x in st["sources"]}
        out = []
        for src in self.repo.sources():
            out.append({**src, "config": {**DEFAULTS.get(src["kind"], {}), **src["config"]},
                        "status": live.get(src["id"], {})})
        return {"sources": out, "on_air": st["on_air"], "rev": self.repo.rev["sources"]}

    def _validate_source(self, body: dict, existing: dict | None = None) -> dict:
        from funkpult.core.sourcemgr import DEFAULTS
        src = dict(existing or {})
        if existing is None:
            if body.get("kind") not in ("input", "relay"):
                raise ApiError(400, "UNGUELTIG", "kind: input (Soundkarte) oder relay (Stream-URL)")
            src["kind"] = body["kind"]
        for k in ("name", "enabled"):
            if k in body:
                src[k] = body[k]
        if not str(src.get("name") or "").strip():
            raise ApiError(400, "UNGUELTIG", "Quelle braucht einen Namen")
        other = self.repo.source(src["name"])
        if other and other["id"] != src.get("id"):
            raise ApiError(409, "KONFLIKT", f"Eine Quelle „{src['name']}“ gibt es schon")
        cfg = {**(src.get("config") or {}), **(body.get("config") or {})}
        allowed = DEFAULTS.get(src["kind"], {})
        cfg = {k: v for k, v in cfg.items() if k in allowed}
        try:
            for k in ("threshold_db", "on_delay_s", "off_delay_s", "fade_s", "gain_db", "buffer_s", "duck_db"):
                if k in cfg:
                    cfg[k] = float(cfg[k])
        except (TypeError, ValueError):
            raise ApiError(400, "UNGUELTIG", "Schwellen, Zeiten und Pegel müssen Zahlen sein")
        if cfg.get("mode", "replace") not in ("replace", "over"):
            raise ApiError(400, "UNGUELTIG", "mode: replace (ersetzt das Programm) oder over (über das Programm legen)")
        if "duck_db" in cfg and not -40.0 <= cfg["duck_db"] <= 0.0:
            raise ApiError(400, "UNGUELTIG", "duck_db: −40 bis 0 dB")
        modes = ("level", "manual") if src["kind"] == "input" else ("connection", "level")
        if cfg.get("ready_mode", modes[0]) not in modes:
            raise ApiError(400, "UNGUELTIG", f"ready_mode: {' oder '.join(modes)}")
        if src["kind"] == "relay":
            url = str(cfg.get("url") or "").strip()
            if not url.lower().startswith(("http://", "https://")):
                raise ApiError(400, "UNGUELTIG", "Stream-Adresse muss mit http:// oder https:// beginnen")
            cfg["url"] = url
        if src["kind"] == "input":
            ch = cfg.get("channels") or [1, 2]
            if not isinstance(ch, list) or not 1 <= len(ch) <= 2 or any(not isinstance(c, int) or c < 1 for c in ch):
                raise ApiError(400, "UNGUELTIG", "channels: z. B. [1, 2] (Stereo) oder [3] (Mono)")
            cfg["channels"] = ch
            vd = cfg.get("video_device") or ""
            if not isinstance(vd, str) or len(vd) > 200:
                raise ApiError(400, "UNGUELTIG", "video_device: Name des Bild-Geräts oder leer")
            cfg["video_device"] = vd.strip()
        src["config"] = cfg
        src["enabled"] = bool(src.get("enabled", True))
        return src

    @route("POST", "/sources", "settings")
    def sources_post(self, req, body):
        return {"id": self.repo.save_source(self._validate_source(body), actor=req["_actor"])}

    @route("PATCH", "/sources/(?P<sid>[0-9a-z-]+)", "settings")
    def sources_patch(self, req, body, sid):
        src = self.repo.source(sid)
        if not src:
            raise ApiError(404, "NICHT_GEFUNDEN", "Quelle nicht gefunden")
        if src["builtin"]:
            if body.get("enabled") is False:
                raise ApiError(400, "UNGUELTIG", "Zeitplan und Playlist bleiben eingeschaltet – "
                                                 "ihren Vorrang regelt die Reihenfolge")
            return {"id": sid}
        return {"id": self.repo.save_source(self._validate_source(body, src), actor=req["_actor"])}

    @route("DELETE", "/sources/(?P<sid>[0-9a-z-]+)", "settings")
    def sources_delete(self, req, body, sid):
        src = self.repo.source(sid)
        if src and src["builtin"]:
            raise ApiError(400, "UNGUELTIG", "Zeitplan und Playlist können nicht gelöscht werden")
        self.repo.delete_source(sid, actor=req["_actor"])
        return {"ok": True}

    @route("PUT", "/sources/order", "control")
    def sources_order(self, req, body):
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids:
            raise ApiError(400, "UNGUELTIG", "ids: Liste der Quellen von oben (Vorrang) nach unten")
        self.repo.order_sources([str(i) for i in ids], actor=req["_actor"])
        return {"order": [s["id"] for s in self.repo.sources()]}

    @route("POST", "/sources/(?P<sid>[^/]+)/(?P<onoff>on|off)", "control")
    def sources_onoff(self, req, body, sid, onoff):
        """Externe Quellenwahl: Live-Eingang oder Relay ein-/ausschalten (ID oder Name, URL-kodiert)."""
        import urllib.parse
        src = self.repo.source(urllib.parse.unquote(sid))
        if not src:
            raise ApiError(404, "NICHT_GEFUNDEN", "Quelle nicht gefunden")
        if src["builtin"]:
            raise ApiError(400, "UNGUELTIG", "Zeitplan und Playlist sind immer eingeschaltet")
        self.repo.set_source_enabled(src["id"], onoff == "on", actor=req["_actor"])
        return {"id": src["id"], "enabled": onoff == "on"}

    # -------------------------------------------------------------- Cart Wall
    @route("GET", "/cart", "read")
    def cart_get(self, req, body):
        return {"pages": self.repo.cart_pages(), "status": self.planner.cart.status(), "rev": self.repo.rev["cart"]}

    @route("POST", "/cart/pages", "settings")
    def cart_page_post(self, req, body):
        name = str(body.get("name") or "").strip() or "Neue Seite"
        return {"id": self.repo.save_cart_page(name)}

    @route("PATCH", "/cart/pages/(?P<pid>[0-9a-z-]+)", "settings")
    def cart_page_patch(self, req, body, pid):
        name = str(body.get("name") or "").strip()
        if not name:
            raise ApiError(400, "UNGUELTIG", "Seite braucht einen Namen")
        return {"id": self.repo.save_cart_page(name, pid)}

    @route("DELETE", "/cart/pages/(?P<pid>[0-9a-z-]+)", "settings")
    def cart_page_delete(self, req, body, pid):
        if len(self.repo.cart_pages()) <= 1:
            raise ApiError(400, "UNGUELTIG", "Die letzte Seite bleibt")
        self.repo.delete_cart_page(pid)
        return {"ok": True}

    @route("PUT", "/cart/buttons", "settings")
    def cart_button_put(self, req, body):
        """Taste anlegen/ändern: {page_id, slot, path | track_id, label, color, mode, duck_db, hotkey}."""
        if body.get("page_id") not in {p["id"] for p in self.repo.cart_pages()}:
            raise ApiError(400, "UNGUELTIG", "Seite nicht gefunden")
        try:
            slot = int(body.get("slot"))
        except (TypeError, ValueError):
            raise ApiError(400, "UNGUELTIG", "slot muss eine Zahl sein")
        if not 0 <= slot < 48:
            raise ApiError(400, "UNGUELTIG", "slot 0–47")
        path = body.get("path") or ""
        track = self.repo.track(body["track_id"]) if body.get("track_id") else None
        if track:
            path = track["path"]
        if not path or not os.path.exists(path):
            raise ApiError(400, "UNGUELTIG", f"Datei nicht gefunden: {path}")
        track = track or self.repo.ensure_track(path, {"file_type": "jingle"})
        if body.get("mode", "once") not in ("once", "loop"):
            raise ApiError(400, "UNGUELTIG", "mode: once oder loop")
        try:
            duck = max(-40.0, min(0.0, float(body.get("duck_db", -12))))
        except (TypeError, ValueError):
            raise ApiError(400, "UNGUELTIG", "duck_db muss eine Zahl sein")
        label = str(body.get("label") or "").strip() or os.path.splitext(os.path.basename(path))[0]
        bid = self.repo.save_cart_button({"page_id": body["page_id"], "slot": slot, "label": label[:40],
                                          "track_id": track["id"], "path": os.path.abspath(path),
                                          "color": str(body.get("color") or ""), "mode": body.get("mode", "once"),
                                          "duck_db": duck, "hotkey": str(body.get("hotkey") or "")[:12]})
        return {"id": bid}

    @route("DELETE", "/cart/buttons/(?P<bid>[0-9a-z-]+)", "settings")
    def cart_button_delete(self, req, body, bid):
        self.repo.delete_cart_button(bid)
        return {"ok": True}

    @route("POST", "/cart/buttons/(?P<bid>[0-9a-z-]+)/play", "control")
    def cart_button_play(self, req, body, bid):
        """Taste drücken: starten bzw. (läuft schon) ausblenden."""
        return self._pl(self.planner.cmd_cart_press, bid)

    @route("POST", "/cart/stop", "control")
    def cart_stop(self, req, body):
        return self._pl(self.planner.cmd_cart_stop)

    # ---------------------------------------------------------------- Vorhören
    @route("POST", "/pfl", "control")
    def pfl_start(self, req, body):
        """Vorhören auf dem Mithör-Ausgang: {"track_id"} oder {"path"}, optional "start" in Sekunden."""
        path = body.get("path") or ""
        if body.get("track_id"):
            t = self.repo.track(body["track_id"])
            if not t:
                raise ApiError(404, "NICHT_GEFUNDEN", "Titel nicht gefunden")
            path = t["path"]
        try:
            return self.core.start_preview(path, float(body.get("start") or 0.0))
        except FileNotFoundError:
            raise
        except Exception as e:          # Gerät fehlt/belegt (PortAudio)
            raise ApiError(409, "GERAET", f"Vorhören nicht möglich: {e}")

    @route("DELETE", "/pfl", "control")
    def pfl_stop(self, req, body):
        self.core.preview.stop()
        return {"ok": True}

    # -------------------------------------------------------------- Generator
    @route("GET", "/generator", "read")
    def generator_get(self, req, body):
        from funkpult.core.generator import DEFAULT_SETTINGS, RELAX_LEVELS
        st = self.core.settings
        return {"categories": self.repo.categories(), "presets": self.repo.presets(),
                "defaults": DEFAULT_SETTINGS, "relax_levels": [n for n, _ in RELAX_LEVELS],
                "autofill": {"preset": st.get("generator.autofill_preset"), "min": st.get("generator.autofill_min"),
                             "amount_min": st.get("generator.autofill_amount_min")},
                "rev": self.repo.rev["generator"]}

    def _validate_category(self, body: dict, existing: dict | None = None) -> dict:
        c = dict(existing or {})
        c.update({k: body[k] for k in ("name", "source", "filters", "selection", "series_position", "base_priority",
                                       "priority_rules", "ignore_norepeat") if k in body})
        if not str(c.get("name") or "").strip():
            raise ApiError(400, "UNGUELTIG", "Kategorie braucht einen Namen")
        src = dict(c.get("source") or {"kind": "type", "file_type": "music"})
        kind = src.get("kind", "type")
        if kind not in CATEGORY_SOURCES:
            raise ApiError(400, "UNGUELTIG", f"source.kind aus {list(CATEGORY_SOURCES)} wählen")
        if kind == "folder":
            if not os.path.isdir(src.get("path", "")):
                raise ApiError(400, "UNGUELTIG", f"Ordner nicht gefunden: {src.get('path', '')}")
            src["path"] = os.path.abspath(src["path"])
        if kind == "type":
            from funkpult.data.repo import FILE_TYPES
            if src.setdefault("file_type", "music") not in FILE_TYPES:
                raise ApiError(400, "UNGUELTIG", f"file_type aus {list(FILE_TYPES)} wählen")
        c["source"] = src
        if c.setdefault("selection", "random") not in ("random", "in_order", "series"):
            raise ApiError(400, "UNGUELTIG", "selection: random, in_order oder series")
        try:
            c["base_priority"] = max(0, min(100, int(c.get("base_priority", 50))))
            rules = []
            for r in c.get("priority_rules") or []:
                if r.get("field") not in PRIORITY_FIELDS or r.get("op", "=") not in ("=", "!=", "<", "<=", ">", ">=",
                                                                                     "contains"):
                    raise ApiError(400, "UNGUELTIG", f"Prioritätsregel ungültig: {r}")
                rules.append({"field": r["field"], "op": r.get("op", "="), "value": r.get("value"),
                              "delta": int(r.get("delta", 0))})
            c["priority_rules"] = rules
        except (TypeError, ValueError):
            raise ApiError(400, "UNGUELTIG", "Priorität muss eine Zahl sein")
        c["filters"] = {k: v for k, v in (c.get("filters") or {}).items()
                        if k in ("genre", "artist", "year_min", "year_max", "min_sec", "max_sec") and v not in ("", None)}
        c["ignore_norepeat"] = bool(c.get("ignore_norepeat"))
        return c

    def _validate_preset(self, body: dict, existing: dict | None = None) -> dict:
        from funkpult.core.generator import DEFAULT_SETTINGS
        p = dict(existing or {})
        p.update({k: body[k] for k in ("name", "rotation", "target_minutes", "settings") if k in body})
        name = str(p.get("name") or "").strip()
        if not name:
            raise ApiError(400, "UNGUELTIG", "Preset braucht einen Namen")
        other = self.repo.preset(name)
        if other and other["id"] != p.get("id"):
            raise ApiError(409, "KONFLIKT", f"Ein Preset '{name}' gibt es schon")
        rot = []
        for r in p.get("rotation") or []:
            if not self.repo.category(r.get("category_id", "")):
                raise ApiError(400, "UNGUELTIG", "Rotation: Kategorie nicht gefunden")
            try:
                amount = float(r.get("amount", 1))
            except (TypeError, ValueError):
                raise ApiError(400, "UNGUELTIG", "Rotation: Menge muss eine Zahl sein")
            if amount <= 0 or r.get("unit", "tracks") not in ("tracks", "minutes"):
                raise ApiError(400, "UNGUELTIG", "Rotation: Menge > 0 und Einheit tracks/minutes")
            rot.append({"category_id": r["category_id"], "amount": amount, "unit": r.get("unit", "tracks"),
                        "only_once": bool(r.get("only_once")), "outro": bool(r.get("outro"))})
        st = {k: v for k, v in (p.get("settings") or {}).items() if k in DEFAULT_SETTINGS}
        tm = p.get("target_minutes")
        p.update(name=name, rotation=rot, settings=st,
                 target_minutes=(int(tm) if tm not in (None, "", 0) else None))
        return p

    @route("POST", "/generator/categories", "settings")
    def generator_cat_post(self, req, body):
        return {"id": self.repo.save_category(self._validate_category(body), actor=req["_actor"])}

    @route("PATCH", "/generator/categories/(?P<cid>[0-9a-f-]+)", "settings")
    def generator_cat_patch(self, req, body, cid):
        c = self.repo.category(cid)
        if not c:
            raise ApiError(404, "NICHT_GEFUNDEN", "Kategorie nicht gefunden")
        return {"id": self.repo.save_category(self._validate_category(body, c), actor=req["_actor"])}

    @route("DELETE", "/generator/categories/(?P<cid>[0-9a-f-]+)", "settings")
    def generator_cat_delete(self, req, body, cid):
        used = [p["name"] for p in self.repo.presets() if any(r["category_id"] == cid for r in p["rotation"])]
        if used:
            raise ApiError(409, "KONFLIKT", f"Kategorie wird noch benutzt in: {', '.join(used)}")
        self.repo.delete_category(cid, actor=req["_actor"])
        return {"ok": True}

    @route("GET", "/generator/categories/(?P<cid>[0-9a-f-]+)/tracks", "read")
    def generator_cat_tracks(self, req, body, cid):
        from funkpult.core.generator import DEFAULT_SETTINGS, Generator
        c = self.repo.category(cid)
        if not c:
            raise ApiError(404, "NICHT_GEFUNDEN", "Kategorie nicht gefunden")
        rows = Generator(self.repo).candidates(c, DEFAULT_SETTINGS)
        return {"total": len(rows), "minutes": round(sum(Generator.play_seconds(r) for r in rows) / 60),
                "artists": len({(r.get("artist") or "").lower() for r in rows}),
                "tracks": [self._track_out(r) for r in rows[:200]]}

    @route("POST", "/generator/presets", "settings")
    def generator_preset_post(self, req, body):
        return {"id": self.repo.save_preset(self._validate_preset(body), actor=req["_actor"])}

    @route("PATCH", "/generator/presets/(?P<pid>[0-9a-f-]+)", "settings")
    def generator_preset_patch(self, req, body, pid):
        p = self.repo.preset(pid)
        if not p:
            raise ApiError(404, "NICHT_GEFUNDEN", "Preset nicht gefunden")
        return {"id": self.repo.save_preset(self._validate_preset(body, p), actor=req["_actor"])}

    @route("DELETE", "/generator/presets/(?P<pid>[0-9a-f-]+)", "settings")
    def generator_preset_delete(self, req, body, pid):
        self.repo.delete_preset(pid, actor=req["_actor"])
        if self.core.settings.get("generator.autofill_preset") == pid:
            self.core.settings.update({"generator.autofill_preset": ""}, actor=req["_actor"])
        return {"ok": True}

    def _generate(self, req, body, dry):
        try:
            return self.planner.call(self.planner.cmd_generate, body.get("preset", ""),
                                     body.get("placement", "append"), body.get("target_minutes") or None,
                                     body.get("start") or None, body.get("seed"), dry=dry,
                                     token=body.get("token") or None, actor=req["_actor"], timeout=60)
        except ValueError as e:
            raise ApiError(400, "UNGUELTIG", str(e))

    @route("POST", "/generator/preview", "control")
    def generator_preview(self, req, body):
        return self._generate(req, body, True)

    @route("POST", "/generator/apply", "control")
    def generator_apply(self, req, body):
        return self._generate(req, body, False)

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

    @route("POST", "/streams/test", "settings")
    def streams_test(self, req, body):
        """Verbindung zum Server prüfen (anmelden und sofort wieder trennen) – ohne zu speichern.
        Mit "id" und ohne "password" wird das gespeicherte Passwort verwendet."""
        from funkpult.core.streaming import StreamError, connect_source
        cfg = {**(self.repo.stream(body["id"]) if body.get("id") else {}), **self._stream_data(body, None)}
        if not cfg.get("host") or not cfg.get("port"):
            raise ApiError(400, "UNGUELTIG", "Server und Port angeben")
        pw = body.get("password") or (secrets.get_secret(cfg["secret_ref"]) if cfg.get("secret_ref") else "")
        try:
            sock = connect_source(cfg, pw, timeout=8.0)
            sock.close()
        except (OSError, StreamError) as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "detail": "Verbindung klappt – Server nimmt den Stream an"}

    # ----------------------------------------------------- Now-Playing-Webhook
    @route("POST", "/nowplaying/webhook/test", "settings")
    def webhook_test(self, req, body):
        """Probe-Sendung an die eingetragene Adresse (ohne Wiederholung)."""
        return self.core.webhook.test()

    @route("PUT", "/nowplaying/webhook/token", "settings")
    def webhook_token(self, req, body):
        """Token für `Authorization: Bearer` im Schlüsselbund ablegen ("" = entfernen)."""
        token = str(body.get("token") or "").strip()
        old = self.core.settings.get("webhook.token_ref")
        if old:
            secrets.delete_secret(old)
        ref = secrets.set_secret("webhook", token) if token else ""
        self.core.settings.update({"webhook.token_ref": ref}, actor=req["_actor"])
        return {"token": bool(ref)}

    # ----------------------------------------------------------- Video-Stream
    @route("GET", "/video", "read")
    def video_status(self, req, body):
        return self.core.video.status()

    @route("PUT", "/video/key", "settings")
    def video_key(self, req, body):
        """Stream-Schlüssel für den Video-Server im Schlüsselbund ablegen ("" = entfernen)."""
        key = str(body.get("key") or "").strip()
        old = self.core.settings.get("video.key_ref")
        if old:
            secrets.delete_secret(old)
        ref = secrets.set_secret("video-stream", key) if key else ""
        self.core.settings.update({"video.key_ref": ref}, actor=req["_actor"])
        return {"key": bool(ref)}

    @route("GET", "/devices/video", "read")
    def devices_video(self, req, body):
        from funkpult.core.video import list_video_devices
        return {"devices": list_video_devices()}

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

    # ------------------------------------------------------- Benutzer (M17)
    def _user_out(self, u: dict) -> dict:
        label, scopes = auth.ROLES.get(u["role"], (u["role"], []))
        return {"id": u["id"], "name": u["name"], "role": u["role"], "role_label": label, "scopes": scopes,
                "active": u["active"], "created_at": u.get("created_at"), "last_login_at": u.get("last_login_at")}

    @route("POST", "/auth/login", None)
    def auth_login(self, req, body):
        name = str(body.get("name") or "").strip()
        pin = str(body.get("pin") or "")
        guard, ip = req.get("_guard"), req.get("_ip", "")
        if ip in ("127.0.0.1", "::1"):
            guard = None                     # auf dem Mac selbst: nur die Sperre je Name (sonst sperren sich
            #                                  zwei Leute am Studio-Mac gegenseitig aus)
        if guard is not None:
            guard.check(ip)                  # zusätzlich je Gerät (IP): viele Fehlversuche über alle Namen
        wait = self.core.sessions.locked(name)
        if wait > 0:
            raise ApiError(429, "GESPERRT", f"Zu viele Fehlversuche – bitte {int(wait) + 1} s warten")
        u = self.repo.user(name, with_hash=True) if name else None
        if not u or not u["active"] or not auth.verify_pin(pin, u["pin_hash"]):
            self.core.sessions.fail(name)
            if guard is not None:
                guard.fail(ip)
            self.core.db.audit(f"anmeldung:{name or '?'}", "auth.failed", "user", u["id"] if u else "",
                               {"ip": ip} if ip and ip not in ("127.0.0.1", "::1") else None)
            raise ApiError(401, "ANMELDUNG_FALSCH", "Name oder PIN falsch")
        self.core.sessions.ok(name)
        token = self.core.sessions.create(u)
        self.repo.touch_login(u["id"])
        self.core.db.audit(f"benutzer:{u['name']}", "auth.login", "user", u["id"])
        return {"token": token, "user": self._user_out(u),
                "session_hours": float(self.core.settings.get("users.session_hours"))}

    @route("POST", "/auth/logout", "read")
    def auth_logout(self, req, body):
        tok = req.get("_token") or ""
        if tok.startswith("s_"):
            self.core.sessions.revoke(tok)
            self.core.db.audit(req["_actor"], "auth.logout", "user", "")
        return {"ok": True}

    @route("GET", "/auth/me", "read")
    def auth_me(self, req, body):
        actor = req["_actor"]
        user = None
        if actor.startswith("benutzer:"):
            u = self.repo.user(actor.split(":", 1)[1])
            user = self._user_out(u) if u else None
        return {"user": user, "users_exist": self.repo.user_count() > 0, "actor": actor,
                "roles": {k: v[0] for k, v in auth.ROLES.items()},
                "names": [u["name"] for u in self.repo.users() if u["active"]]}

    @route("POST", "/auth/pin", "read")
    def auth_pin(self, req, body):
        """Eigene PIN ändern (angemeldete Benutzer)."""
        if not req["_actor"].startswith("benutzer:"):
            raise ApiError(400, "UNGUELTIG", "Nur für angemeldete Benutzer")
        u = self.repo.user(req["_actor"].split(":", 1)[1], with_hash=True)
        if not u or not auth.verify_pin(str(body.get("old") or ""), u["pin_hash"]):
            raise ApiError(403, "ANMELDUNG_FALSCH", "Bisherige PIN stimmt nicht")
        err = auth.check_pin_rules(str(body.get("new") or ""))
        if err:
            raise ApiError(400, "UNGUELTIG", err)
        self.repo.update_user(u["id"], {"pin_hash": auth.hash_pin(body["new"])}, actor=req["_actor"])
        return {"ok": True}

    @route("GET", "/users", "admin")
    def users_get(self, req, body):
        return {"users": [self._user_out(u) for u in self.repo.users()],
                "roles": {k: v[0] for k, v in auth.ROLES.items()}, "sessions": self.core.sessions.count()}

    @route("POST", "/users", "admin")
    def users_post(self, req, body):
        name = str(body.get("name") or "").strip()
        role = body.get("role", "moderation")
        if not name or len(name) > 40:
            raise ApiError(400, "UNGUELTIG", "Name fehlt (höchstens 40 Zeichen)")
        if role not in auth.ROLES:
            raise ApiError(400, "UNGUELTIG", f"role aus {list(auth.ROLES)} wählen")
        if self.repo.user_count(active_only=False) == 0 and role != "admin":
            raise ApiError(400, "UNGUELTIG", "Der erste Benutzer muss Admin sein – sonst kann niemand mehr "
                                             "Benutzer verwalten")
        err = auth.check_pin_rules(str(body.get("pin") or ""))
        if err:
            raise ApiError(400, "UNGUELTIG", err)
        if self.repo.user(name):
            raise ApiError(409, "KONFLIKT", f"Den Namen „{name}“ gibt es schon")
        uid = self.repo.add_user(name, role, auth.hash_pin(body["pin"]), actor=req["_actor"])
        return {"id": uid}

    def _guard_last_admin(self, u: dict, new_role: str | None, new_active: bool | None) -> None:
        if u["role"] != "admin" or not u["active"]:
            return
        demoted = (new_role is not None and new_role != "admin") or new_active is False
        if demoted and self.repo.admin_count() <= 1:
            raise ApiError(400, "UNGUELTIG", "Mindestens ein aktiver Admin muss bleiben")

    @route("PATCH", "/users/(?P<uid>[0-9a-f-]+)", "admin")
    def users_patch(self, req, body, uid):
        u = self.repo.user(uid)
        if not u:
            raise ApiError(404, "NICHT_GEFUNDEN", "Benutzer nicht gefunden")
        upd = {}
        if "name" in body:
            name = str(body["name"]).strip()
            other = self.repo.user(name)
            if not name or (other and other["id"] != uid):
                raise ApiError(409, "KONFLIKT", "Name fehlt oder ist schon vergeben")
            upd["name"] = name
        if "role" in body:
            if body["role"] not in auth.ROLES:
                raise ApiError(400, "UNGUELTIG", f"role aus {list(auth.ROLES)} wählen")
            upd["role"] = body["role"]
        if "active" in body:
            upd["active"] = bool(body["active"])
        if body.get("pin"):
            err = auth.check_pin_rules(str(body["pin"]))
            if err:
                raise ApiError(400, "UNGUELTIG", err)
            upd["pin_hash"] = auth.hash_pin(str(body["pin"]))
        self._guard_last_admin(u, upd.get("role"), upd.get("active"))
        self.repo.update_user(uid, upd, actor=req["_actor"])
        if upd.get("active") is False or "pin_hash" in upd:
            self.core.sessions.revoke_user(uid)       # gesperrt bzw. neue PIN: sofort abmelden
        return {"id": uid}

    @route("DELETE", "/users/(?P<uid>[0-9a-f-]+)", "admin")
    def users_delete(self, req, body, uid):
        u = self.repo.user(uid)
        if not u:
            raise ApiError(404, "NICHT_GEFUNDEN", "Benutzer nicht gefunden")
        others = self.repo.user_count(active_only=False) - 1
        if others > 0:
            self._guard_last_admin(u, None, False)
        self.repo.delete_user(uid, actor=req["_actor"])
        self.core.sessions.revoke_user(uid)
        return {"ok": True}

    @route("GET", "/audit", "admin")
    def audit_get(self, req, body):
        """Änderungsprotokoll: wer hat wann was geändert."""
        actor = req.get("actor", [None])[0]
        limit = min(2000, int(req.get("limit", ["300"])[0]))
        return {"entries": self.repo.audit_log(limit, actor)}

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


class _FastServer(ThreadingHTTPServer):
    """Wie ThreadingHTTPServer, aber ohne DNS-Abfrage beim Start.

    HTTPServer.server_bind ruft socket.getfqdn() auf. Ohne funktionierende Namensauflösung
    (offline, gestörtes Netz) blockiert das unter macOS bis zu 35 s – der Kern wäre so lange
    nicht erreichbar. Der Servername wird hier nicht gebraucht.
    """

    # Warteschlange für Verbindungsaufbau: Python-Standard ist 5. Oberfläche, Fernbedienung und externe
    # Programme öffnen mehrere Verbindungen zugleich; ist der Kern kurz ausgelastet, verwarf das Betriebs-
    # system weitere Versuche, und der Client wartete auf TCP-Wiederholungen (1 s, 3 s, … – gemessen:
    # 27 von 60 Anfragen über 1 s, mit 64 keine).
    request_queue_size = 64
    daemon_threads = True

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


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
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _static(self, path: str) -> bool:
                """Fernbedienung im Browser (C-1): feste Seiten ohne Zugangsdaten."""
                from funkpult.core import remote_page as rp
                pages = {"/": (rp.INDEX_HTML, "text/html; charset=utf-8"),
                         "/fern": (rp.INDEX_HTML, "text/html; charset=utf-8"),
                         "/fern/": (rp.INDEX_HTML, "text/html; charset=utf-8"),
                         "/fern/app.js": (rp.APP_JS, "text/javascript; charset=utf-8"),
                         "/fern/app.css": (rp.APP_CSS, "text/css; charset=utf-8")}
                if path not in pages:
                    return False
                text, ctype = pages[path]
                body = text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                for k, v in rp.SECURITY_HEADERS.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
                return True

            def _handle(self, method: str):
                t0 = time.monotonic()
                try:
                    self._handle_inner(method)
                finally:
                    dt = time.monotonic() - t0
                    if dt > SLOW_REQUEST_S:     # Diagnose: wer hält den Kern auf? (ohne Abfrageparameter)
                        log.warning("Langsame Anfrage %s %s: %.1f s", method, self.path.split("?")[0], dt)

            def _handle_inner(self, method: str):
                ip = self.client_address[0]
                try:
                    url = urllib.parse.urlparse(self.path)
                    if method == "GET" and not url.path.startswith("/api/") and self._static(url.path):
                        return
                    query = urllib.parse.parse_qs(url.query)
                    if any(k.lower() in ("token", "pass", "password", "key", "api_key") for k in query):
                        raise ApiError(400, "TOKEN_IN_URL", "Zugangsdaten gehören in den Authorization-Header")
                    for m, pat, scope, fname in ROUTES:
                        if m != method:
                            continue
                        match = pat.match(url.path)
                        if not match:
                            continue
                        auth_header = self.headers.get("Authorization", "")
                        actor = api._authorize(auth_header, scope, ip)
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
                        query["_ip"] = ip
                        query["_guard"] = api.guard
                        query["_token"] = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
                        res = getattr(api.handlers, fname)(query, body, **match.groupdict())
                        if isinstance(res, tuple):
                            self._send(200, res[1], res[0])
                        else:
                            self._send(200, res)
                        return
                    raise ApiError(404, "NICHT_GEFUNDEN", f"Unbekannter Pfad: {method} {url.path}")
                except ApiError as e:
                    self._send(e.status, {"error": e.code, "detail": e.detail})
                except (LookupError, FileNotFoundError) as e:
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

            def do_PUT(self):
                self._handle("PUT")

        self.httpd = _FastServer((self.host, self.port), Handler)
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
            # Oberfläche auf diesem Mac: ohne Benutzer alles, mit Benutzern nur zusehen (bedienen nach Anmeldung)
            if SCOPE_ORDER[scope] > SCOPE_ORDER["read"] and self.core.repo.user_count() > 0:
                raise ApiError(403, "ANMELDEN", "Bitte anmelden – ohne Anmeldung kann nur zugesehen werden")
            return "oberflaeche"
        if token.startswith("s_"):
            sess = self.core.sessions.get(token)
            user = self.core.repo.user(sess["user_id"]) if sess else None
            if not user or not user["active"]:
                self.guard.fail(ip)
                raise ApiError(401, "SITZUNG_ABGELAUFEN", "Anmeldung abgelaufen – bitte neu anmelden")
            if scope not in auth.ROLES.get(user["role"], ("", []))[1]:
                raise ApiError(403, "KEIN_RECHT", f"Die Rolle „{auth.ROLES[user['role']][0]}“ darf das nicht")
            return f"benutzer:{user['name']}"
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
