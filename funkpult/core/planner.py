"""Planer: entscheidet, WAS gespielt wird (Playlist, Ereignisse, Wiederanlauf, Stille-Reaktion).

Läuft in einem eigenen Thread mit 20 Takten pro Sekunde. Alle Befehle von außen (Oberfläche,
Schnittstelle) werden über `call()` in diesem Thread ausgeführt – dadurch gibt es keinen
gleichzeitigen Zugriff auf den Planer-Zustand.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import random
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone

from funkpult import paths
from funkpult.core import media
from funkpult.core.engine import Deck, Engine
from funkpult.core.scheduler import next_fire, validate_insert_rule
from funkpult.core.sources import FileSource
from funkpult.data.db import now_iso

log = logging.getLogger("funkpult.planner")

MISSED_GRACE_S = 60          # verpasste Termine (z. B. Ruhezustand) nur innerhalb dieser Frist nachholen
PRELOAD_AHEAD_S = 15
SAFE_MODE_STARTS = 3         # so viele unsaubere Starts …
SAFE_MODE_WINDOW_S = 600     # … in diesem Zeitraum => sicherer Modus


def volume_curve(v: int) -> float:
    return (max(0, min(100, v)) / 100.0) ** 1.6


class Planner:
    TICK = 0.05

    def __init__(self, engine: Engine, repo, settings, now_fn=datetime.now, on_track=None):
        self.engine = engine
        self.repo = repo
        self.settings = settings
        self.now = now_fn
        self.on_track = on_track or (lambda info: None)
        self._calls: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self.mode = "idle"               # idle | waiting | fading | event
        self.active_event: tuple | None = None   # (event, slot)
        self.resume: tuple | None = None         # (item, position)
        self.waiting_since: datetime | None = None
        self.fire_at: datetime | None = None
        self.last_item_id: str | None = None
        self.stop_after = False
        self.manual_queue: list[dict] = []
        self.safe_mode: str | None = None
        self.message = ""

        self._history: dict[int, int] = {}       # deck.id -> playback_history.id
        self._failed_items: set[str] = set()
        self._items_cache: tuple = (None, -1, [])
        self._events_rev = -1
        self._events: list[dict] = []
        self.next_fire: dict[str, datetime | None] = {}
        self._settings_rev = -1
        self._silence_since: float | None = None
        self._silence_hits: list[float] = []
        self._last_journal = 0.0

    # ================================================================ Thread
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="planner", daemon=True)
        self._thread.start()

    def stop_thread(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def call(self, fn, *args, timeout: float = 10.0, **kw):
        """fn im Planer-Thread ausführen und Ergebnis zurückgeben (Fehler werden weitergereicht)."""
        if self._thread is None or threading.current_thread() is self._thread:
            return fn(*args, **kw)
        fut: Future = Future()
        self._calls.put((fut, fn, args, kw))
        return fut.result(timeout=timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            while True:
                try:
                    fut, fn, args, kw = self._calls.get_nowait()
                except queue.Empty:
                    break
                try:
                    fut.set_result(fn(*args, **kw))
                except Exception as e:  # an den Aufrufer weiterreichen
                    fut.set_exception(e)
            try:
                self.tick()
            except Exception:
                log.exception("Fehler im Planer-Takt")   # nie den Planer sterben lassen
            dt = time.monotonic() - t0
            self._stop.wait(max(0.0, self.TICK - dt))

    def tick(self) -> None:
        self._apply_settings()
        self._drain_engine_events()
        self._scheduler_tick()
        self._manage_preload()
        self._silence_tick()
        self._journal_tick()

    # ============================================================ Einstellungen
    def _apply_settings(self) -> None:
        if self.settings.revision == self._settings_rev:
            return
        self._settings_rev = self.settings.revision
        self.engine.set_crossfade(float(self.settings.get("playback.crossfade")))
        self.engine.set_volume(volume_curve(int(self.settings.get("audio.volume"))))
        self.engine.set_limiter(bool(self.settings.get("audio.limiter")))

    # ================================================================ Playlist
    @property
    def playlist_id(self) -> str:
        return self.repo.main_playlist_id(self.settings)

    def items(self) -> list[dict]:
        pid, rev, items = self._items_cache
        cur_pid = self.playlist_id
        if pid != cur_pid or rev != self.repo.rev["playlist"]:
            items = self.repo.items(cur_pid)
            self._items_cache = (cur_pid, self.repo.rev["playlist"], items)
        return items

    def _playable(self, it: dict) -> bool:
        if it["id"] in self._failed_items:
            return False
        if it["kind"] == "track_list":
            return True
        return it["kind"] == "track" and bool(it.get("path")) and it.get("status") in ("ok", None)

    def current_item_id(self) -> str | None:
        cur = self.engine.snapshot.current
        if cur and cur.get("source") == "playlist":
            return cur.get("item_id")
        return self.last_item_id

    def next_playlist_item(self, after_item_id: str | None = None) -> dict | None:
        items = self.items()
        if not items:
            return None
        after = after_item_id if after_item_id is not None else self.current_item_id()
        idx = next((k for k, it in enumerate(items) if it["id"] == after), -1)
        loop = bool(self.settings.get("playback.loop"))
        n = len(items)
        for step in range(1, n + 1):
            j = idx + step
            if j >= n:
                if not loop:
                    return None
                j %= n
            it = items[j]
            if self._playable(it):
                return it
            if j == idx:
                break
        return None

    def prev_playlist_item(self) -> dict | None:
        items = self.items()
        idx = next((k for k, it in enumerate(items) if it["id"] == self.current_item_id()), 0)
        for j in range(idx - 1, -1, -1):
            if self._playable(items[j]):
                return items[j]
        return items[0] if items and self._playable(items[0]) else None

    # ================================================================== Decks
    def _gain_for(self, track: dict) -> float:
        """Lautheitsangleichung (optional): Pegel auf Ziel-LUFS, ohne den True Peak über -1 dBTP zu heben."""
        if not self.settings.get("loudness.enabled"):
            return 1.0
        lufs = track.get("loudness_lufs")
        if lufs is None or lufs < -60:
            return 1.0
        ftype = track.get("file_type") or "music"
        if ftype != "music" and not self.settings.get("loudness.include_jingles"):
            return 1.0
        gain_db = float(self.settings.get("loudness.target_lufs")) - float(lufs)
        gain_db = min(gain_db, 10.0)                       # höchstens +10 dB anheben
        peak = track.get("true_peak_db")
        if peak is not None:
            gain_db = min(gain_db, -1.0 - float(peak))      # Spitzen nicht über -1 dBTP
        return 10 ** (gain_db / 20.0)

    def _deck_for_track(self, track: dict, info: dict, start: float | None = None) -> Deck | None:
        """Deck aus Titeldaten (inkl. Analyse). start=None: ab Cue-In."""
        path = track.get("path")
        if not path or not os.path.exists(path):
            log.warning("Datei fehlt: %s", path)
            if info.get("track_id"):
                self.repo.update_track_meta(info["track_id"], {"status": "missing"})
            return None
        duration_ms = track.get("duration_ms")
        if duration_ms is None:
            meta = media.read_metadata(path)
            duration_ms = meta.get("duration_ms")
            if info.get("track_id"):
                self.repo.update_track_meta(info["track_id"], {k: v for k, v in meta.items() if v not in (None, "")})
        cue_in = (track.get("cue_in_ms") or 0) / 1000.0
        cue_out = track.get("cue_out_ms")
        mix = track.get("mix_ms")
        if start is None:
            start = cue_in
        src = FileSource(path, self.engine.sr, start)
        src.wait_ready(1.5)
        info.setdefault("display", media.display_name(info.get("title", ""), info.get("artist", ""), path))
        info.setdefault("file_type", track.get("file_type") or "music")
        from funkpult.data.repo import NO_XFADE_TYPES
        end_s = (cue_out / 1000.0) if cue_out else ((duration_ms / 1000.0) if duration_ms else None)
        d = Deck(source=src, info=info, sr=self.engine.sr, start_s=start, duration_s=end_s,
                 mix_s=(mix / 1000.0) if mix else None,
                 no_xfade=(track.get("file_type") in NO_XFADE_TYPES) or info.get("source") == "event",
                 gain_lin=self._gain_for(track))
        d.duration_s_is_cue = bool(cue_out)
        return d

    def _deck_for_path(self, path: str, info: dict, start: float = 0.0, duration_ms=None,
                       no_xfade: bool = False) -> Deck | None:
        t = self.repo.track_by_path(path) if path else None
        track = dict(t) if t else {"path": path, "duration_ms": duration_ms}
        if t:
            info.setdefault("track_id", t["id"])
        d = self._deck_for_track(track, info, start if start else None)
        if d is not None and no_xfade:
            d.no_xfade = True
        return d

    def _resolve_track_list(self, item: dict) -> dict | None:
        """Platzhalter „Zufallstitel“: wählt einen Titel aus Ordner oder Dateityp (mit Wiederholungsschutz)."""
        pl = item.get("payload") or {}
        src, mode = pl.get("source", "type"), pl.get("mode", "random")
        if src == "folder":
            folder = os.path.abspath(pl.get("path", ""))
            cands = [t for t in self.repo.db.query(
                "SELECT * FROM tracks WHERE path LIKE ? AND status='ok' ORDER BY path", (folder + os.sep + "%",))]
            if not cands and os.path.isdir(folder):
                cands = [self.repo.ensure_track(p) for p in media.expand_paths([folder])]
        else:
            cands = self.repo.db.query("SELECT * FROM tracks WHERE file_type=? AND status='ok' ORDER BY path",
                                       (pl.get("file_type", "jingle"),))
        cands = [c for c in cands if os.path.exists(c["path"])]
        if not cands:
            return None
        if mode == "in_order":
            pos = int(pl.get("position", 0)) % len(cands)
            self.repo.update_item_payload(item["id"], {**pl, "position": pos + 1})
            return dict(cands[pos])
        recent = set(self.repo.recent_track_ids(max(1, min(len(cands) // 2, 50))))
        fresh = [c for c in cands if c["id"] not in recent] or cands
        return dict(random.choice(fresh))

    def _deck_for_item(self, item: dict, start: float | None = None) -> Deck | None:
        if item["kind"] == "track_list":
            track = self._resolve_track_list(item)
            if track is None:
                self.message = "Platzhalter: kein passender Titel gefunden"
                self._failed_items.add(item["id"])
                return None
        else:
            track = item
        info = {"key": f"item:{item['id']}", "item_id": item["id"], "track_id": track.get("track_id") or track.get("id"),
                "path": track.get("path"), "title": track.get("title") or "", "artist": track.get("artist") or "",
                "source": "playlist", "kind": item["kind"]}
        if item["kind"] == "track":
            info["track_id"] = item.get("track_id")
        d = self._deck_for_track(track, info, start if start else None)
        if d is None:
            self._failed_items.add(item["id"])
        return d

    def _deck_for_event(self, ev: dict) -> Deck | None:
        action = next((a for a in ev.get("actions", []) if a.get("type") == "file"), None)
        if not action:
            return None
        path = action.get("path", "")
        t = self.repo.track_by_path(path) if path else None
        info = {"key": f"event:{ev['id']}", "event_id": ev["id"], "track_id": t["id"] if t else None,
                "path": path, "title": (t or {}).get("title", ""), "artist": (t or {}).get("artist", ""),
                "source": "event", "kind": "track", "event_name": ev.get("name", "")}
        return self._deck_for_track(dict(t) if t else {"path": path}, info)

    def play_item(self, item: dict | None, start: float | None = None, fade_out: float | None = None,
                  fade_in: float = 0.0, _tries: int = 0) -> bool:
        if item is None:
            return False
        deck = self._deck_for_item(item, start)
        if deck is None:
            nxt = self.next_playlist_item(item["id"])
            if nxt is not None and _tries < 20:
                return self.play_item(nxt, 0.0, fade_out, 0.0, _tries + 1)
            self.message = "Kein abspielbarer Titel in der Playlist"
            return False
        if fade_out is None:
            xf = float(self.settings.get("playback.crossfade"))
            fade_out = min(xf, 2.0) if self.engine.snapshot.current else 0.0
        self.engine.play(deck, fade_out=fade_out, fade_in=fade_in)
        self.last_item_id = item["id"]
        return True

    # ============================================== Befehle (über call() aufrufen)
    def cmd_play(self, item_id: str | None = None) -> dict:
        snap = self.engine.snapshot
        if item_id is None and snap.state == "paused":
            self.engine.pause(False)
            return {"ok": True}
        if item_id is None and snap.state == "playing":
            return {"ok": True}
        items = self.items()
        if item_id is not None:
            item = next((i for i in items if i["id"] == item_id), None)
            if item is None:
                raise LookupError("Eintrag nicht gefunden")
        else:
            item = (self.next_playlist_item(self.last_item_id) if self.last_item_id
                    else next((i for i in items if self._playable(i)), None))
        self._cancel_event(keep_waiting=True)
        self._failed_items.discard(item["id"] if item else "")
        return {"ok": self.play_item(item)}

    def cmd_pause(self) -> dict:
        snap = self.engine.snapshot
        if snap.state == "playing":
            self.engine.pause(True)
        elif snap.state == "paused":
            self.engine.pause(False)
        return {"ok": True}

    def cmd_stop(self) -> dict:
        self._cancel_event()
        self.engine.stop(0.3)
        self.on_track(None)
        return {"ok": True}

    def cmd_next(self) -> dict:
        if self.mode == "waiting" and self.active_event:
            ev, _slot = self.active_event
            self.mode = "idle"
            self._start_event(ev, self.now(), force_exact=True)
            return {"ok": True}
        self._cancel_event(keep_waiting=True)
        nxt = self.next_playlist_item()
        return {"ok": self.play_item(nxt)}

    def cmd_prev(self) -> dict:
        self._cancel_event(keep_waiting=True)
        snap = self.engine.snapshot
        cur = snap.current
        if cur and cur.get("source") == "playlist" and snap.position > 3:
            item = next((i for i in self.items() if i["id"] == cur["item_id"]), None)
            return {"ok": self.play_item(item, fade_out=0.1)}
        return {"ok": self.play_item(self.prev_playlist_item(), fade_out=0.3)}

    def cmd_seek(self, seconds: float) -> dict:
        cur = self.engine.snapshot.current
        if not cur or cur.get("source") != "playlist":
            return {"ok": False}
        item = next((i for i in self.items() if i["id"] == cur["item_id"]), None)
        return {"ok": self.play_item(item, start=max(0.0, float(seconds)), fade_out=0.05, fade_in=0.05)}

    def cmd_stop_after(self, flag: bool) -> dict:
        self.stop_after = bool(flag)
        self.engine.set_hold(self.stop_after)
        if self.stop_after:
            self.engine.preload(None)
        return {"ok": True}

    def cmd_run_event(self, event_id: str) -> dict:
        ev = self.repo.event(event_id)
        if not ev:
            raise LookupError("Ereignis nicht gefunden")
        self.manual_queue = [m for m in self.manual_queue if m["event_id"] != event_id]
        if self.mode != "idle":
            self._cancel_event()
        self._start_event(ev, self.now(), manual=True, force_exact=True)
        return {"ok": True}

    def cmd_dismiss_manual(self, event_id: str) -> dict:
        self.manual_queue = [m for m in self.manual_queue if m["event_id"] != event_id]
        return {"ok": True}

    # ============================================================ Ereignisse
    def _cancel_event(self, keep_waiting: bool = False) -> None:
        if self.mode == "waiting" and keep_waiting:
            return
        if self.mode != "idle" and self.active_event:
            ev, slot = self.active_event
            self.repo.log_event_run(ev["id"], slot.isoformat(), "abgebrochen", "durch Bedienung")
        self.mode = "idle"
        self.active_event = None
        self.resume = None
        self.waiting_since = None
        self.fire_at = None

    def _refresh_events(self) -> None:
        if self.repo.rev["events"] == self._events_rev:
            return
        self._events_rev = self.repo.rev["events"]
        self._events = [e for e in self.repo.events() if e["enabled"]]
        now = self.now()
        keep = {}
        for ev in self._events:
            try:
                validate_insert_rule(ev["insert_rule"])
                # nächster Termin nach JETZT: liegt er schon im Fade-Fenster, startet das Ereignis
                # sofort mit entsprechend kürzerem Ausblenden (statt den Termin auszulassen)
                keep[ev["id"]] = next_fire(ev["trigger"], now)
            except ValueError as e:
                log.error("Ereignis '%s' ungültig: %s", ev.get("name"), e)
                keep[ev["id"]] = None
        self.next_fire = keep

    def _scheduler_tick(self) -> None:
        self._refresh_events()
        now = self.now()
        for ev in self._events:
            nf = self.next_fire.get(ev["id"])
            if nf is None:
                continue
            rule = validate_insert_rule(ev["insert_rule"])
            lead = rule["fade_out"] if rule["when"] == "exact" else 0.0
            if now < nf - timedelta(seconds=lead):
                continue
            self.next_fire[ev["id"]] = next_fire(ev["trigger"], nf)
            planned = nf.isoformat()
            if (now - nf).total_seconds() > MISSED_GRACE_S:
                self.repo.log_event_run(ev["id"], planned, "verpasst", "Termin lag zu weit zurück")
                log.warning("Ereignis '%s' um %s verpasst", ev["name"], nf.strftime("%H:%M"))
            elif self.settings.get("playback.mode") == "manual":
                self.manual_queue.append({"event_id": ev["id"], "name": ev["name"], "planned_at": planned})
                self.repo.log_event_run(ev["id"], planned, "wartet auf Bedienung", "Modus manuell")
            elif self.mode != "idle":
                self.repo.log_event_run(ev["id"], planned, "übersprungen", "anderes Ereignis läuft")
            else:
                self._start_event(ev, nf)

        # laufende Abläufe weiterführen
        if self.mode == "fading" and self.fire_at is not None and now >= self.fire_at:
            self._play_event_now()
        elif self.mode == "waiting" and self.active_event:
            ev, slot = self.active_event
            maxwait = validate_insert_rule(ev["insert_rule"])["max_wait_min"]
            if self.engine.snapshot.state == "stopped" and self.engine.next_deck is None:
                self._play_event_now(resume=(self.next_playlist_item(), 0.0))
            elif maxwait and (now - self.waiting_since).total_seconds() > maxwait * 60:
                self.message = f"Titel länger als {maxwait} Min. – Ereignis wird jetzt eingeblendet"
                log.info(self.message)
                self.mode = "idle"
                self._start_event(ev, now, force_exact=True, slot_for_log=slot)

    def _start_event(self, ev: dict, slot: datetime, manual: bool = False, force_exact: bool = False,
                     slot_for_log: datetime | None = None) -> None:
        rule = validate_insert_rule(ev["insert_rule"])
        log_slot = (slot_for_log or slot).isoformat()
        snap = self.engine.snapshot
        if snap.state != "playing" and not manual:
            self.repo.log_event_run(ev["id"], log_slot, "übersprungen", "Wiedergabe gestoppt/pausiert")
            return
        if self._deck_probe(ev) is False:
            self.repo.log_event_run(ev["id"], log_slot, "fehler", "Datei fehlt")
            self.message = f"Ereignis '{ev['name']}': Datei fehlt"
            return
        self.active_event = (ev, slot_for_log or slot)
        if rule["when"] == "after_track" and not force_exact and snap.state == "playing":
            self.mode = "waiting"
            self.waiting_since = slot
            self.repo.log_event_run(ev["id"], log_slot, "wartet", "nach laufendem Titel")
            return
        # exakt: laufenden Titel ausblenden, Fortsetzung merken
        fo = rule["fade_out"] if snap.state == "playing" else 0.0
        cur = snap.current
        if cur and cur.get("source") == "playlist":
            item = next((i for i in self.items() if i["id"] == cur.get("item_id")), None)
            rem = snap.remaining
            if item is None or rule["resume"] == "next" or (rem is not None and rem <= fo + 2):
                nxt = self.next_playlist_item(cur.get("item_id"))
                self.resume = (nxt, 0.0) if nxt else None
            elif rule["resume"] == "start":
                self.resume = (item, 0.0)
            else:
                self.resume = (item, snap.position)
        elif cur:
            nxt = self.next_playlist_item(self.last_item_id)
            self.resume = (nxt, 0.0) if nxt else None
        else:
            self.resume = None
        self.engine.stop(max(0.01, fo))
        self.mode = "fading"
        now = self.now()
        self.fire_at = slot if (slot > now and not manual) else now + timedelta(seconds=fo)
        self.repo.log_event_run(ev["id"], log_slot, "blendet aus", f"Fortsetzung: {rule['resume']}")

    def _deck_probe(self, ev: dict) -> bool:
        action = next((a for a in ev.get("actions", []) if a.get("type") == "file"), None)
        return bool(action and os.path.exists(action.get("path", "")))

    def _play_event_now(self, resume: tuple | None = None) -> None:
        if not self.active_event:
            self.mode = "idle"
            return
        ev, slot = self.active_event
        if resume is not None:
            self.resume = resume
        deck = self._deck_for_event(ev)
        if deck is None:
            self.repo.log_event_run(ev["id"], slot.isoformat(), "fehler", "Datei nicht abspielbar")
            self._finish_event()
            return
        self.mode = "event"
        self.engine.set_hold(False)
        self.engine.play(deck, fade_out=0.05, fade_in=0.0)

    def _finish_event(self) -> None:
        rule = validate_insert_rule(self.active_event[0]["insert_rule"]) if self.active_event else None
        if self.active_event:
            ev, slot = self.active_event
            self.repo.log_event_run(ev["id"], slot.isoformat(), "gespielt", "")
        res = self.resume
        self.mode, self.active_event, self.resume, self.fire_at, self.waiting_since = "idle", None, None, None, None
        if res and res[0]:
            item, pos = res
            self.play_item(item, start=pos, fade_out=0.0, fade_in=(rule["fade_in"] if (rule and pos > 0) else 0.0))
        else:
            self.on_track(None)

    # ====================================================== Engine-Ereignisse
    def _drain_engine_events(self) -> None:
        ev_q = self.engine.events
        while ev_q:
            try:
                kind, deck, ts, _extra = ev_q.popleft()
            except IndexError:
                break
            if kind == "started":
                self._on_started(deck, ts)
            elif kind == "ended":
                if deck.source.error and deck.frames_played == 0 and deck.info.get("item_id"):
                    self._failed_items.add(deck.info["item_id"])
                    if deck.info.get("track_id"):
                        self.repo.update_track_meta(deck.info["track_id"], {"status": "broken"})
                    log.error("Nicht abspielbar: %s (%s)", deck.info.get("path"), deck.source.error)
            elif kind == "idle":
                self._on_idle()
            elif kind in ("closed", "discarded"):
                hid = self._history.pop(deck.id, None)
                if hid is not None:
                    self.repo.history_end(hid, now_iso(), int(deck.frames_played * 1000 / deck.sr))
                deck.source.close()

    def _on_started(self, deck: Deck, ts: float) -> None:
        info = deck.info
        is_event = info.get("source") == "event"
        if is_event and self.mode == "waiting":
            self.mode = "event"
            ev_item = self.current_item_id()
            nxt = self.next_playlist_item(self.last_item_id or ev_item)
            self.resume = (nxt, 0.0) if nxt else None
        elif not is_event and self.mode == "event":
            ev, slot = self.active_event or (None, None)
            if ev:
                self.repo.log_event_run(ev["id"], slot.isoformat(), "gespielt", "")
            self.mode, self.active_event, self.resume = "idle", None, None
        if info.get("source") == "playlist":
            self.last_item_id = info.get("item_id")
            self._failed_items.discard(info.get("item_id"))
        track = self.repo.track(info["track_id"]) if info.get("track_id") else None
        self._history[deck.id] = self.repo.history_start(
            track=track, kind=info.get("kind", "track"), source=info.get("source", "playlist"),
            title=info.get("title", ""), artist=info.get("artist", ""), path=info.get("path", ""),
            event_id=info.get("event_id"),
            aired_at=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds"))
        self._silence_since = None
        try:
            self.on_track(info)
        except Exception:
            log.exception("Titel-Weitergabe fehlgeschlagen")

    def _on_idle(self) -> None:
        if self.mode == "event":
            self._finish_event()
        elif self.mode == "waiting" and self.active_event:
            self._play_event_now(resume=(self.next_playlist_item(self.last_item_id), 0.0))
        elif self.mode == "fading":
            pass
        elif self.stop_after:
            self.cmd_stop_after(False)
            self.on_track(None)
            self.message = "Gestoppt nach dem Titel"
        else:
            nxt = self.next_playlist_item(self.last_item_id)
            if nxt is None or not self.play_item(nxt, fade_out=0.0):
                self.on_track(None)
                self.message = "Playlist zu Ende"

    # ================================================================ Vorladen
    def _manage_preload(self) -> None:
        snap = self.engine.snapshot
        nd = self.engine.next_deck
        if self.mode == "fading" or snap.current is None or self.stop_after:
            if nd is not None:
                self.engine.preload(None)
            return
        want_key, make = None, None
        if self.mode == "waiting" and self.active_event:
            ev = self.active_event[0]
            want_key, make = f"event:{ev['id']}", (lambda: self._deck_for_event(ev))
        elif self.mode == "event":
            if self.resume and self.resume[0] and self.resume[1] == 0:
                it = self.resume[0]
                want_key, make = f"item:{it['id']}", (lambda: self._deck_for_item(it))
        else:
            it = self.next_playlist_item()
            if it is not None:
                want_key, make = f"item:{it['id']}", (lambda: self._deck_for_item(it))
        have_key = nd.info.get("key") if nd is not None else None
        if want_key == have_key:
            return
        if want_key is None:
            if nd is not None:
                self.engine.preload(None)
            return
        rem = snap.remaining
        xf = float(self.settings.get("playback.crossfade"))
        if rem is None or rem < xf + PRELOAD_AHEAD_S or self.mode == "waiting":
            deck = make()
            if deck is not None:
                self.engine.preload(deck)

    # ================================================================== Stille
    def _silence_tick(self) -> None:
        if not self.settings.get("silence.enabled"):
            self._silence_since = None
            return
        snap = self.engine.snapshot
        if snap.state != "playing":
            self._silence_since = None
            return
        thr = 10 ** (float(self.settings.get("silence.threshold_db")) / 20.0)
        now = snap.frames / self.engine.sr       # Sendeuhr (gespielte Samples), nicht Systemuhr
        if snap.rms >= thr:
            self._silence_since = None
            return
        if self._silence_since is None:
            self._silence_since = now
            return
        if now - self._silence_since < float(self.settings.get("silence.seconds")):
            return
        self._silence_since = None
        self._silence_hits = [t for t in self._silence_hits if now - t < 600] + [now]
        log.warning("Stille erkannt (%d. Mal in 10 Min.)", len(self._silence_hits))
        folder = self.settings.get("emergency.folder")
        if len(self._silence_hits) >= 3 and folder and os.path.isdir(folder):
            files = media.expand_paths([folder])
            if files:
                path = random.choice(files)
                info = {"key": f"emergency:{path}", "path": path, "source": "emergency", "kind": "track",
                        "title": "", "artist": ""}
                deck = self._deck_for_path(path, info)
                if deck:
                    self.message = "Stille: Notfall-Musik läuft"
                    self.engine.play(deck, fade_out=0.5)
                    return
        self.message = "Stille erkannt – nächster Titel"
        self._cancel_event()
        self.play_item(self.next_playlist_item(), fade_out=0.5)

    # ======================================================== Journal/Wiederanlauf
    def journal_state(self) -> dict:
        snap = self.engine.snapshot
        cur = snap.current or {}
        return {"version": 1, "ts": time.time(), "clean": False, "state": snap.state,
                "item_id": cur.get("item_id") if cur.get("source") == "playlist" else self.last_item_id,
                "position": snap.position if cur.get("source") == "playlist" else 0.0,
                "playlist_id": self.playlist_id}

    def _journal_tick(self) -> None:
        if time.monotonic() - self._last_journal < 1.0:
            return
        self._last_journal = time.monotonic()
        try:
            paths.atomic_write(paths.journal_path(), json.dumps(self.journal_state()))
        except OSError as e:
            log.error("Journal nicht schreibbar: %s", e)

    def write_clean_journal(self) -> None:
        st = self.journal_state()
        st["clean"] = True
        paths.atomic_write(paths.journal_path(), json.dumps(st))

    def recover(self, journal: dict | None, safe_mode_reason: str | None) -> str:
        """Nach dem Start: dort weitermachen, wo der Kern aufgehört hat."""
        self.safe_mode = safe_mode_reason
        if not journal or journal.get("clean"):
            if journal and journal.get("item_id"):
                self.last_item_id = journal["item_id"]
            return "normaler Start"
        if journal.get("state") not in ("playing", "paused"):
            self.last_item_id = journal.get("item_id")
            return "unsauber beendet, war gestoppt"
        item = next((i for i in self.items() if i["id"] == journal.get("item_id")), None)
        if safe_mode_reason:
            nxt = self.next_playlist_item(journal.get("item_id")) if item else None
            self.play_item(nxt or next((i for i in self.items() if self._playable(i)), None), fade_out=0.0)
            log.warning("Sicherer Modus: %s – betroffener Titel wird übersprungen", safe_mode_reason)
            return "sicherer Modus"
        if item is None:
            self.play_item(next((i for i in self.items() if self._playable(i)), None), fade_out=0.0)
            return "fortgesetzt (Titel nicht mehr vorhanden)"
        pos = max(0.0, float(journal.get("position", 0.0)) - 1.0)
        self.play_item(item, start=pos, fade_out=0.0, fade_in=1.0)
        log.info("Wiederanlauf: %s ab %.1f s", item.get("path"), pos)
        return "fortgesetzt"

    # ================================================================== Status
    def status(self) -> dict:
        evname = self.active_event[0]["name"] if self.active_event else None
        upcoming = []
        for ev in self._events:
            nf = self.next_fire.get(ev["id"])
            if nf:
                upcoming.append({"event_id": ev["id"], "name": ev["name"], "at": nf.isoformat()})
        upcoming.sort(key=lambda x: x["at"])
        return {
            "mode": self.mode, "event": evname,
            "waiting_since": self.waiting_since.isoformat() if self.waiting_since else None,
            "resume": ({"item_id": self.resume[0]["id"], "position": self.resume[1]}
                       if self.resume and self.resume[0] else None),
            "next_item_id": (self.next_playlist_item() or {}).get("id") if self.mode == "idle" else None,
            "last_item_id": self.last_item_id, "stop_after": self.stop_after,
            "manual_queue": list(self.manual_queue), "upcoming": upcoming[:10],
            "safe_mode": self.safe_mode, "message": self.message,
            "failed_items": sorted(self._failed_items),
        }
