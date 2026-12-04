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
import sys
import threading
import time
import traceback
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone

from funkpult import paths
from funkpult.core import media
from funkpult.core.engine import Deck, Engine, overlap_s
from funkpult.core.generator import Generator
from funkpult.core.sourcemgr import SourceManager
from funkpult.core.scheduler import (expired, next_fire, resolve_path, seconds_late, validate_insert_rule,
                                     validate_trigger)
from funkpult.core.sources import FileSource
from funkpult.data.db import now_iso

log = logging.getLogger("funkpult.planner")

MISSED_GRACE_S = 60          # verpasste Termine (z. B. Ruhezustand) nur innerhalb dieser Frist nachholen
PRELOAD_AHEAD_S = 15
SAFE_MODE_STARTS = 3         # so viele unsaubere Starts …
SAFE_MODE_WINDOW_S = 600     # … in diesem Zeitraum => sicherer Modus


class Run:
    """Eine Ausführung eines Ereignisses (Einfügen in die Playlist und Abspielen)."""

    def __init__(self, ev: dict, rule: dict, slot: datetime):
        self.ev, self.rule, self.slot = ev, rule, slot
        self.key = f"{ev['id']}@{slot.isoformat()}"
        self.item_ids: list[str] = []
        self.state = "waiting"          # waiting | fading | playing | done
        self.resume: tuple | None = None    # (item, position) – Playlist „pausiert“
        self.fire_at: datetime | None = None
        self.waiting_since: datetime = slot
        self.started = False
        self.play_at: datetime = slot      # bei „Ende zur Startzeit“ früher als slot


def volume_curve(v: int) -> float:
    return (max(0, min(100, v)) / 100.0) ** 1.6


def thread_stacks() -> str:
    """Wo steckt welcher Thread? Für die Fehlersuche, wenn der Planer hängt."""
    names = {t.ident: t.name for t in threading.enumerate()}
    out = []
    for ident, frame in sys._current_frames().items():
        out.append(f"--- {names.get(ident, ident)}\n" + "".join(traceback.format_stack(frame)[-8:]))
    return "\n".join(out)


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

        self.runs: list[Run] = []       # laufende Ereignis-Ausführungen
        self._soft_jump: str | None = None   # weiche Zeitmarke erreicht: nach dem Titel hinter sie springen
        self._consumed: set[str] = set()  # bereits gespielte geplante Einträge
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
        self._autofill_next = 0.0
        self.sources = SourceManager(engine, repo, schedule_active=self._schedule_active,
                                     on_air_changed=self._on_air_changed)
        from funkpult.core.cart import CartPlayer
        self.cart = CartPlayer(self)
        self._overlay_queue: list[tuple[str, float, dict, dict]] = []   # (Ausführung, Absenkung, Titel, Info)
        self._previews: dict[str, tuple[float, object]] = {}   # Generator-Vorschauen (token -> Ergebnis)

    # ============================================ Zustand der Ereignisse (abgeleitet)
    @property
    def mode(self) -> str:
        states = {r.state for r in self.runs}
        for st, m in (("fading", "fading"), ("playing", "event"), ("waiting", "waiting")):
            if st in states:
                return m
        return "idle"

    def _run_in(self, state: str) -> Run | None:
        return next((r for r in self.runs if r.state == state), None)

    @property
    def active_event(self):
        r = self._run_in("fading") or self._run_in("playing") or self._run_in("waiting")
        return (r.ev, r.slot) if r else None

    @property
    def waiting_since(self):
        r = self._run_in("waiting")
        return r.waiting_since if r else None

    @waiting_since.setter
    def waiting_since(self, value):
        r = self._run_in("waiting")
        if r is not None:
            r.waiting_since = value

    @property
    def resume(self):
        r = self._run_in("playing") or self._run_in("fading")
        return r.resume if r else None

    @property
    def live_on_air(self) -> bool:
        """Sendet gerade eine Live-Quelle (Soundkarte/Relay) statt Playlist bzw. Zeitplan?"""
        return bool(self.engine.snapshot.held) or self.sources.on_air not in ("playlist", "zeitplan")

    def _schedule_active(self) -> bool:
        """Zeitplan als Quelle „bereit“: ein Ereignis spielt (bzw. sein Start ist da). Die Ausblendphase davor
        zählt nicht – während einer Live-Quelle gibt es nichts auszublenden, das wäre nur Stille."""
        now = self.now()
        return any(r.state == "playing" or (r.state == "fading" and r.fire_at is not None and now >= r.fire_at)
                   for r in self.runs)

    def _on_air_changed(self, src: dict | None) -> None:
        if src is not None and src["kind"] in ("input", "relay"):
            self.message = f"Live auf Sendung: {src['name']} – Playlist angehalten"
            self.on_track({"display": src["name"], "source": "live"})
            return
        self.message = "Zurück zum Programm"
        cur = self.engine.snapshot.current
        self.on_track(cur if cur else None)
        w = self._run_in("waiting")
        if w is not None and w.rule.get("_live_wait"):
            self._go_now(w, self.now())        # während Live aufgelaufenes Ereignis jetzt spielen

    # ================================================================ Thread
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="planner", daemon=True)
        self._thread.start()

    def stop_thread(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self.sources.close()
        self.cart.close()

    def call(self, fn, *args, timeout: float = 10.0, **kw):
        """fn im Planer-Thread ausführen und Ergebnis zurückgeben (Fehler werden weitergereicht)."""
        if self._thread is None or threading.current_thread() is self._thread:
            return fn(*args, **kw)
        fut: Future = Future()
        self._calls.put((fut, fn, args, kw))
        try:
            return fut.result(timeout=timeout)
        except FutureTimeout:
            log.error("Planer antwortet nicht in %.0f s (%s). Stand aller Threads:\n%s", timeout,
                      getattr(fn, "__name__", fn), thread_stacks())
            raise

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
        try:
            self.sources.tick()
        except Exception:
            log.exception("Fehler in der Quellen-Verwaltung")
        try:
            self.cart.sync()
        except Exception:
            log.exception("Fehler in der Cart Wall")
        self._marker_tick()
        self._manage_preload()
        self._silence_tick()
        self._autofill_tick()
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
        if it["id"] in self._failed_items or it["id"] in self._consumed:
            return False
        if it["kind"] == "track_list":
            return True
        if it["kind"] in ("marker", "comment"):
            return False
        return it["kind"] == "track" and bool(it.get("path")) and it.get("status") in ("ok", None)

    def current_item_id(self) -> str | None:
        cur = self.engine.snapshot.current
        if cur and cur.get("source") == "playlist":
            return cur.get("item_id")
        return self.last_item_id

    @staticmethod
    def _block_end(items: list[dict], idx: int | None) -> int | None:
        """Index des letzten Eintrags im Container, zu dem items[idx] gehört (sonst idx selbst)."""
        if idx is None or idx < 0 or idx >= len(items):
            return idx
        cid = items[idx].get("container_id")
        while cid and idx + 1 < len(items) and items[idx + 1].get("container_id") == cid:
            idx += 1
        return idx

    def _block_continues(self, items: list[dict], idx: int) -> bool:
        """Folgt im selben Container noch ein spielbarer Eintrag?"""
        cid = items[idx].get("container_id") if 0 <= idx < len(items) else None
        j = idx + 1
        while cid and j < len(items) and items[j].get("container_id") == cid:
            if self._playable(items[j]):
                return True
            j += 1
        return False

    def next_playlist_item(self, after_item_id: str | None = None, skip_block: bool = False) -> dict | None:
        """Nächster spielbarer Eintrag. Container (S-2) werden nie zerteilt: Eine weiche Zeitmarke wartet, bis der
        Container zu Ende ist; skip_block=True („Weiter“) überspringt den Rest des laufenden Containers."""
        items = self.items()
        if not items:
            return None
        cur = after_item_id if after_item_id is not None else self.current_item_id()
        cur_idx = next((k for k, it in enumerate(items) if it["id"] == cur), -1)
        if skip_block and cur_idx >= 0:
            after = items[self._block_end(items, cur_idx)]["id"]
        elif after_item_id is None and self._soft_jump and not (cur_idx >= 0 and self._block_continues(items, cur_idx)):
            after = self._soft_jump            # weiche Zeitmarke: als Nächstes kommt der Titel hinter der Marke
        else:
            after = cur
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

    def _deck_for_track(self, track: dict, info: dict, start: float | None = None,
                        buffer_s: float = 8.0) -> Deck | None:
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
        src = FileSource(path, self.engine.sr, start, buffer_seconds=buffer_s)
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
                       no_xfade: bool = False, buffer_s: float = 8.0) -> Deck | None:
        t = self.repo.track_by_path(path) if path else None
        track = dict(t) if t else {"path": path, "duration_ms": duration_ms}
        if t:
            info.setdefault("track_id", t["id"])
        d = self._deck_for_track(track, info, start if start else None, buffer_s=buffer_s)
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
        pl = item.get("payload") or {}
        info = {"key": f"item:{item['id']}", "item_id": item["id"], "track_id": track.get("track_id") or track.get("id"),
                "path": track.get("path"), "title": track.get("title") or "", "artist": track.get("artist") or "",
                "source": "event" if pl.get("run") else "playlist", "kind": item["kind"]}
        if pl.get("run"):
            info.update(event_id=pl.get("event_id"), run=pl["run"], event_name=pl.get("event_name", ""),
                        scheduled=bool(pl.get("scheduled")))
        if item["kind"] == "track":
            info["track_id"] = item.get("track_id")
        d = self._deck_for_track(track, info, start if start else None)
        if d is None:
            self._failed_items.add(item["id"])
        elif pl.get("run"):
            d.no_xfade = True            # Ereignisse stehen sauber zwischen den Titeln
        return d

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
            self._consumed.discard(item_id)
        else:
            item = (self.next_playlist_item(self.last_item_id) if self.last_item_id
                    else next((i for i in items if self._playable(i)), None))
        self._cancel_runs(keep_waiting=True)
        self._soft_jump = None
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
        self._cancel_runs()
        self.engine.stop(0.3)
        self.on_track(None)
        return {"ok": True}

    def cmd_next(self) -> dict:
        w = self._run_in("waiting")
        if w is not None:                 # „Weiter“ während ein Ereignis wartet: Ereignis jetzt spielen
            self._go_now(w, self.now())
            return {"ok": True}
        self._cancel_runs(keep_waiting=True)
        nxt = self.next_playlist_item(skip_block=True)      # ein Container zählt wie ein Titel
        return {"ok": self.play_item(nxt)}

    def cmd_prev(self) -> dict:
        self._cancel_runs(keep_waiting=True)
        snap = self.engine.snapshot
        cur = snap.current
        if cur and cur.get("item_id") and snap.position > 3:
            item = next((i for i in self.items() if i["id"] == cur["item_id"]), None)
            return {"ok": self.play_item(item, fade_out=0.1)}
        return {"ok": self.play_item(self.prev_playlist_item(), fade_out=0.3)}

    def cmd_seek(self, seconds: float) -> dict:
        cur = self.engine.snapshot.current
        if not cur or not cur.get("item_id"):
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
        self._cancel_runs()
        self._start_event(ev, self.now(), manual=True, force_now=True)
        return {"ok": True}

    def cmd_dismiss_manual(self, event_id: str) -> dict:
        self.manual_queue = [m for m in self.manual_queue if m["event_id"] != event_id]
        return {"ok": True}

    # ============================================================ Ereignisse
    def _log_run(self, run: Run, status: str, detail: str = "") -> None:
        self.repo.log_event_run(run.ev["id"], run.slot.isoformat(), status, detail)

    def _cancel_runs(self, keep_waiting: bool = False) -> None:
        for r in list(self.runs):
            if keep_waiting and r.state == "waiting":
                continue
            if r.state in ("waiting", "fading"):
                self._remove_run_items(r, only_unplayed=True)
            self._log_run(r, "abgebrochen", "durch Bedienung")
            self.runs.remove(r)

    def _remove_run_items(self, run: Run, only_unplayed: bool = True) -> None:
        cur = (self.engine.snapshot.current or {}).get("item_id")
        ids = [i for i in run.item_ids if i != cur and (not only_unplayed or i not in self._consumed)]
        if ids:
            self._forget_items(ids)
            self.repo.remove_items(self.playlist_id, ids)

    def _forget_items(self, ids: list[str]) -> None:
        """last_item_id darf nicht auf gelöschte Einträge zeigen (sonst springt die Playlist an den Anfang)."""
        if self.last_item_id in ids:
            items = self.items()
            idx = next((k for k, it in enumerate(items) if it["id"] == self.last_item_id), None)
            prev = None
            if idx is not None:
                for j in range(idx - 1, -1, -1):
                    if items[j]["id"] not in ids:
                        prev = items[j]["id"]
                        break
            self.last_item_id = prev

    def scheduler_enabled(self) -> bool:
        if not self.settings.get("scheduler.enabled"):
            until = self.settings.get("scheduler.off_until")
            if until:
                try:
                    if self.now() >= datetime.fromisoformat(until):
                        self.settings.update({"scheduler.enabled": True, "scheduler.off_until": ""})
                        return True
                except ValueError:
                    pass
            return False
        return True

    def _event_active(self, ev: dict) -> bool:
        groups = self.settings.get("scheduler.disabled_groups") or []
        return ev["enabled"] and not (ev.get("group_name") and ev["group_name"] in groups)

    def _refresh_events(self) -> None:
        if self.repo.rev["events"] == self._events_rev and self.settings.revision == getattr(self, "_ev_settings_rev", -1):
            return
        self._events_rev = self.repo.rev["events"]
        self._ev_settings_rev = self.settings.revision
        today = self.now().date()
        events = []
        for ev in self.repo.events():
            try:
                if ev["enabled"] and expired(ev["trigger"], today):
                    act = validate_trigger(ev["trigger"]).get("expiry_action", "stop")
                    if act == "delete":
                        self.repo.delete_event(ev["id"], actor="zeitplan")
                        continue
                    if act == "disable":
                        self.repo.save_event({**ev, "enabled": False}, actor="zeitplan")
                        continue
            except ValueError:
                pass
            if self._event_active(ev):
                events.append(ev)
        self._events_rev = self.repo.rev["events"]
        self._events = events
        now = self.now()
        keep = {}
        for ev in self._events:
            try:
                validate_insert_rule(ev["insert_rule"])
                # nächster Termin nach JETZT: liegt er schon im Vorlauf (Fade/„Ende zur Startzeit“),
                # startet das Ereignis sofort (statt den Termin auszulassen)
                keep[ev["id"]] = next_fire(ev["trigger"], now)
            except ValueError as e:
                log.error("Ereignis '%s' ungültig: %s", ev.get("name"), e)
                keep[ev["id"]] = None
        self.next_fire = keep

    def _end_at_start_seconds(self, ev: dict, rule: dict, nf: datetime) -> float:
        """„Ende zur Startzeit“: Länge des (einen) Titels, um den früher gestartet wird."""
        if not rule["end_at_start"]:
            return 0.0
        tracks = self._resolve_actions(ev, rule, nf, dry=True)[0]
        if len(tracks) != 1:
            return 0.0
        t = tracks[0]
        dur = t.get("duration_ms")
        if dur is None and t.get("path"):
            dur = media.read_metadata(t["path"]).get("duration_ms")
        dur = ((t.get("cue_out_ms") or dur or 0) - (t.get("cue_in_ms") or 0)) / 1000.0
        return max(0.0, dur)

    def _lead_seconds(self, ev: dict, rule: dict, nf: datetime) -> float:
        """Vorlauf vor dem Termin (pro Termin zwischengespeichert – der Takt läuft 20× pro Sekunde)."""
        key = (ev["id"], nf, ev.get("updated_at"))
        cache = self.__dict__.setdefault("_lead_cache", {})
        if key not in cache:
            if len(cache) > 500:
                cache.clear()
            no_lead = _command_only(ev) or rule["overlay"]        # nichts auszublenden -> pünktlich
            cache[key] = 0.0 if no_lead else self._end_at_start_seconds(ev, rule, nf) + (
                rule["fade_out"] if rule["wait"] == "immediate" else 0.0)
        return cache[key]

    def _scheduler_tick(self) -> None:
        self._refresh_events()
        now = self.now()
        enabled = self.scheduler_enabled()
        for ev in self._events:
            nf = self.next_fire.get(ev["id"])
            if nf is None:
                continue
            rule = validate_insert_rule(ev["insert_rule"])
            if now < nf - timedelta(seconds=self._lead_seconds(ev, rule, nf)):
                continue
            self.next_fire[ev["id"]] = next_fire(ev["trigger"], nf)
            planned = nf.isoformat()
            if seconds_late(nf, now) > MISSED_GRACE_S:
                self.repo.log_event_run(ev["id"], planned, "verpasst", "Termin lag zu weit zurück")
                log.warning("Ereignis '%s' um %s verpasst", ev["name"], nf.strftime("%H:%M"))
            elif not enabled:
                self.repo.log_event_run(ev["id"], planned, "übersprungen", "Zeitplan ausgeschaltet")
            elif self.settings.get("playback.mode") == "manual":
                self.manual_queue.append({"event_id": ev["id"], "name": ev["name"], "planned_at": planned})
                self.repo.log_event_run(ev["id"], planned, "wartet auf Bedienung", "Modus manuell")
            elif rule["wait"] == "immediate" and not _command_only(ev) and not rule["overlay"] and (
                    self._run_in("fading")
                                                                             or self._run_in("playing")):
                self.repo.log_event_run(ev["id"], planned, "übersprungen", "anderes Ereignis läuft")
            else:
                early = self._end_at_start_seconds(ev, rule, nf)
                self._start_event(ev, nf, play_at=nf - timedelta(seconds=early) if early else None)

        # laufende Abläufe weiterführen
        for r in list(self.runs):
            if r.state == "fading" and r.fire_at is not None and now >= r.fire_at:
                self._play_run(r)
            elif r.state == "waiting" and r.rule["max_wait_min"] and \
                    (now - r.waiting_since).total_seconds() > r.rule["max_wait_min"] * 60 and \
                    not (self.live_on_air and r.rule["on_timeout"] != "delete"):
                if r.rule["on_timeout"] == "delete":
                    self._remove_run_items(r)
                    self._log_run(r, "verworfen", f"länger als {r.rule['max_wait_min']} Min. gewartet")
                    self.runs.remove(r)
                else:
                    self.message = f"Titel länger als {r.rule['max_wait_min']} Min. – „{r.ev['name']}“ wird jetzt eingeblendet"
                    log.info(self.message)
                    self._go_now(r, now)

    # --------------------------------------------------------- Zeitmarken
    @staticmethod
    def marker_due(item: dict, now: datetime) -> datetime | None:
        pl = item.get("payload") or {}
        try:
            h, m, *rest = [int(x) for x in str(pl.get("time", "")).split(":")]
            return now.replace(hour=h, minute=m, second=rest[0] if rest else 0, microsecond=0)
        except (ValueError, TypeError):
            return None

    def _marker_tick(self) -> None:
        """Zeitmarken: hart = zur Uhrzeit ausblenden und hinter die Marke springen,
        weich = laufenden Titel zu Ende spielen, dann hinter die Marke springen."""
        snap = self.engine.snapshot
        if snap.state != "playing" or snap.held or self._run_in("fading") or self._run_in("playing"):
            return
        items = self.items()
        cur = self.current_item_id()
        idx = next((k for k, it in enumerate(items) if it["id"] == cur), None)
        if idx is None:
            return
        now = self.now()
        today = now.date().isoformat()
        due = None
        for k in range(idx + 1, len(items)):
            it = items[k]
            if it["kind"] != "marker" or (it.get("payload") or {}).get("fired") == today:
                continue
            t = self.marker_due(it, now)
            if t is not None and now >= t:
                due = it                     # die letzte fällige Marke vor uns gewinnt
        if due is None:
            return
        pl = dict(due.get("payload") or {})
        self.repo.update_item_payload(due["id"], {**pl, "fired": today})
        self.repo.bump("playlist")
        target = self.next_playlist_item(due["id"])
        if pl.get("mode", "soft") == "hard":
            self._soft_jump = None
            fade = float(pl.get("fade_out", 2.0))
            self.message = f"Zeitmarke {pl.get('time', '')[:5]}: hart – springe weiter"
            if target is not None:
                self.play_item(target, fade_out=fade)
        else:
            self._soft_jump = due["id"]
            self.message = f"Zeitmarke {pl.get('time', '')[:5]}: nach diesem Titel geht es hinter der Marke weiter"

    # ---------------------------------------------------------- Aktionen
    def _resolve_actions(self, ev: dict, rule: dict, when: datetime, dry: bool = False) -> tuple[list[dict], list[dict]]:
        """Aktionen in Titel (zum Einfügen) und Befehle (sofort ausführen) auflösen."""
        tracks, commands = [], []

        def track_for(path):
            t = self.repo.track_by_path(path)
            if t:
                return dict(t)
            return {"path": path, "duration_ms": None} if dry else dict(self.repo.ensure_track(path))

        for a in ev.get("actions", []):
            typ = a.get("type", "file")
            try:
                if typ == "file":
                    p = resolve_path(a.get("path", ""), when)
                    t = track_for(p) if p else None
                    if t:
                        tracks.append(t)
                elif typ in ("folder_random", "folder_newest", "folder_oldest", "folder_first", "folder_all"):
                    files = media.expand_paths([a.get("path", "")]) if os.path.isdir(a.get("path", "")) else []
                    if not files:
                        continue
                    if typ == "folder_all":
                        if rule["shuffle"]:
                            random.shuffle(files)
                        chosen = files
                    elif typ == "folder_random":
                        recent = set(self.repo.recent_track_ids(20))
                        known = [(f, self.repo.track_by_path(f)) for f in files]
                        fresh = [f for f, t in known if not t or t["id"] not in recent] or files
                        chosen = [random.choice(fresh)]
                    elif typ == "folder_newest":
                        chosen = [max(files, key=os.path.getmtime)]
                    elif typ == "folder_oldest":
                        chosen = [min(files, key=os.path.getmtime)]
                    else:
                        chosen = [files[0]]
                    tracks += [t for t in (track_for(f) for f in chosen) if t]
                elif typ == "playlist":
                    paths = _read_m3u(a.get("path", ""))
                    if rule["shuffle"]:
                        random.shuffle(paths)
                    tracks += [t for t in (track_for(p) for p in paths if os.path.exists(p)) if t]
                elif typ == "track_list":
                    t = self._resolve_track_list({"id": "", "payload": a})
                    if t:
                        tracks.append(t)
                elif typ in ("command", "generate"):
                    commands.append(a)
            except OSError as e:
                log.warning("Aktion %s von '%s' nicht ausführbar: %s", typ, ev.get("name"), e)
        return tracks, commands

    def _run_command(self, cmd: dict) -> None:
        c, v = cmd.get("command", ""), cmd.get("value")
        if cmd.get("type") == "generate":
            try:
                r = self.cmd_generate(cmd.get("preset", ""), cmd.get("placement", "append"),
                                      cmd.get("target_minutes"), cmd.get("start") or None, actor="zeitplan")
                log.info("Zeitplan: Generator '%s' -> %d Titel", cmd.get("preset"), r["added"])
            except ValueError as e:
                self.message = f"Generator: {e}"
                log.warning("Zeitplan: Generator fehlgeschlagen: %s", e)
            return
        if c == "play":
            self.cmd_play()
        elif c == "stop":
            self.cmd_stop()
        elif c == "pause":
            if self.engine.snapshot.state == "playing":
                self.engine.pause(True)
        elif c == "next":
            self.cmd_next()
        elif c == "volume":
            self.settings.update({"audio.volume": int(v)}, actor="zeitplan")
        elif c == "scheduler_off":
            until = (self.now() + timedelta(minutes=int(v))).isoformat() if v else ""
            self.settings.update({"scheduler.enabled": False, "scheduler.off_until": until}, actor="zeitplan")
        elif c == "scheduler_on":
            self.settings.update({"scheduler.enabled": True, "scheduler.off_until": ""}, actor="zeitplan")
        elif c in ("event_enable", "event_disable"):
            for e in self.repo.events():
                if v in (e["id"], e["name"]):
                    self.repo.save_event({**e, "enabled": c == "event_enable"}, actor="zeitplan")
        elif c in ("group_enable", "group_disable"):
            groups = set(self.settings.get("scheduler.disabled_groups") or [])
            (groups.discard if c == "group_enable" else groups.add)(str(v))
            self.settings.update({"scheduler.disabled_groups": sorted(groups)}, actor="zeitplan")
        elif c in ("source_on", "source_off"):
            src = self.repo.source(str(v))
            if src is None:
                log.warning("Zeitplan: Quelle '%s' nicht gefunden", v)
            elif src["kind"] in ("input", "relay"):
                self.repo.set_source_enabled(src["id"], c == "source_on", actor="zeitplan")
        elif c == "clear_playlist":
            items = self.items()
            cur = (self.engine.snapshot.current or {}).get("item_id")
            idx = next((k for k, it in enumerate(items) if it["id"] == cur), None)
            if v == "up" and idx is not None:
                ids = [it["id"] for it in items[:idx]]
            elif v == "down" and idx is not None:
                ids = [it["id"] for it in items[idx + 1:]]
            else:
                ids = [it["id"] for it in items if it["id"] != cur]
            self._forget_items(ids)
            self.repo.remove_items(self.playlist_id, ids)
        else:
            log.warning("Unbekannter Zeitplan-Befehl: %s", c)

    # --------------------------------------------------------- Ausführung
    def _insert_index(self, rule: dict) -> tuple[int | None, list[str]]:
        """Einfügeposition (Index) und ggf. vorher zu löschende Einträge."""
        items = self.items()
        cur = (self.engine.snapshot.current or {}).get("item_id") or self.last_item_id
        idx = next((k for k, it in enumerate(items) if it["id"] == cur), None)
        # „nach dem laufenden Titel“ heißt bei einem Container: nach dem ganzen Container (S-2)
        after_cur = (self._block_end(items, idx) + 1) if idx is not None else 0
        pos = rule["position"]
        if pos == "end":
            return None, []
        if pos == "after_scheduled":
            j = after_cur
            while j < len(items) and (items[j].get("payload") or {}).get("run") and items[j]["id"] not in self._consumed:
                j += 1
            return j, []
        if pos == "replace_all":
            return None, [it["id"] for it in items if it["id"] != cur]
        if pos == "replace_scheduled":
            return after_cur, [it["id"] for it in items if (it.get("payload") or {}).get("run")
                               and it["id"] != cur and it["id"] not in self._consumed]
        return after_cur, []

    def _start_event(self, ev: dict, slot: datetime, manual: bool = False, force_now: bool = False,
                     play_at: datetime | None = None) -> None:
        rule = validate_insert_rule(ev["insert_rule"])
        run = Run(ev, rule, slot)
        if play_at is not None:
            run.play_at = play_at
        if _command_only(ev):
            # Befehle laufen immer sofort – unabhängig vom Wiedergabezustand (wie RadioBOSS)
            cmds = self._resolve_actions(ev, rule, slot)[1]
            for c in cmds:
                self._run_command(c)
            self._log_run(run, "ausgeführt", ", ".join(_cmd_name(c) for c in cmds))
            return
        snap = self.engine.snapshot
        if snap.state != "playing" and not manual and rule["skip_if_stopped"]:
            self._log_run(run, "übersprungen", "Wiedergabe gestoppt/pausiert")
            return
        if rule["skip_if_scheduled_pending"] and any(
                (it.get("payload") or {}).get("run") and it["id"] not in self._consumed for it in self.items()):
            self._log_run(run, "übersprungen", "geplante Titel stehen noch an")
            return
        tracks, commands = self._resolve_actions(ev, rule, slot)
        for c in commands:
            self._run_command(c)
        if rule["overlay"] and tracks:
            self._start_overlay(run, tracks)     # über die Musik legen – Playlist bleibt unberührt
            return
        if not tracks:
            if commands:
                self._log_run(run, "ausgeführt", ", ".join(_cmd_name(c) for c in commands))
            else:
                self._log_run(run, "fehler", "Datei fehlt")
                self.message = f"Ereignis '{ev['name']}': Datei fehlt"
            return
        live_wait = self.live_on_air and not self.sources.schedule_preempts() and not manual
        immediate = not live_wait and (force_now or rule["wait"] == "immediate" or snap.state != "playing")
        if live_wait:
            rule = dict(rule, _live_wait=True)
            run.rule = rule
        if immediate and rule["sweeper"] and snap.state == "playing":
            sw = self._pick_sweeper(rule["sweeper"])
            if sw:
                tracks.insert(0, sw)
        at, remove = self._insert_index(rule)
        if remove:
            self._forget_items(remove)
            self.repo.remove_items(self.playlist_id, remove)
            at, _ = self._insert_index({**rule, "position": "after_current"}) if at is not None else (None, [])
        payload = {"run": run.key, "event_id": ev["id"], "event_name": ev["name"], "scheduled": rule["as_scheduled"]}
        run.item_ids = self.repo.add_items(self.playlist_id, [t["id"] for t in tracks], at,
                                           payloads=[dict(payload) for _ in tracks])
        self.runs.append(run)
        if rule["send_name_as_title"]:
            self.on_track({"display": ev["name"], "source": "event"})
        if not immediate:
            run.state = "waiting"
            self._log_run(run, "wartet", "Live-Quelle auf Sendung" if live_wait else "nach laufendem Titel")
            return
        self._go_now(run, run.play_at, manual=manual)

    def _pick_sweeper(self, sw: dict) -> dict | None:
        files = media.expand_paths([sw["folder"]]) if os.path.isdir(sw["folder"]) else []
        rem = self.engine.snapshot.remaining
        cands = []
        for f in files:
            t = self.repo.track_by_path(f) or self.repo.ensure_track(f)
            dur = (t.get("duration_ms") or 0) / 1000.0
            if dur and dur <= sw["max_sec"] and (rem is None or dur <= rem + 2):
                cands.append(dict(t))
        return random.choice(cands) if cands else None

    def _go_now(self, run: Run, slot: datetime, manual: bool = False) -> None:
        """Sofort: laufenden Titel ausblenden (Fortsetzung merken), dann die Einträge spielen."""
        rule = run.rule
        snap = self.engine.snapshot
        fo = rule["fade_out"] if snap.state == "playing" and not snap.held else 0.0
        cur = snap.current
        run.resume = None
        if cur and cur.get("item_id") and not cur.get("run"):
            item = next((i for i in self.items() if i["id"] == cur["item_id"]), None)
            rem = snap.remaining
            if item is not None and rule["resume"] != "next" and not (rem is not None and rem <= fo + 2):
                run.resume = (item, 0.0 if rule["resume"] == "start" else snap.position)
        self.engine.stop(max(0.01, fo))
        run.state = "fading"
        now = self.now()
        run.fire_at = slot if (slot > now and not manual) else now + timedelta(seconds=fo)
        self._log_run(run, "blendet aus", f"Fortsetzung: {rule['resume']}")

    def _play_run(self, run: Run) -> None:
        first = next((i for i in self.items() if i["id"] in run.item_ids and i["id"] not in self._consumed), None)
        run.state = "playing"
        self.engine.set_hold(False)
        if first is None or not self.play_item(first, fade_out=0.05):
            self._log_run(run, "fehler", "Datei nicht abspielbar")
            self._finish_run(run)

    def _finish_run(self, run: Run, resume_now: bool = True) -> None:
        if run.state != "done":
            self._log_run(run, "gespielt", "")
        run.state = "done"
        if run in self.runs:
            self.runs.remove(run)
        res = run.resume
        if resume_now and res and res[0]:
            item, pos = res
            self.play_item(item, start=pos, fade_out=0.0, fade_in=(run.rule["fade_in"] if pos > 0 else 0.0))

    def _run_by_key(self, key: str | None) -> Run | None:
        return next((r for r in self.runs if r.key == key), None) if key else None

    def _run_last_item(self, run: Run) -> bool:
        """Läuft gerade der letzte noch offene Eintrag dieser Ausführung?"""
        open_ids = [i for i in run.item_ids if i not in self._consumed]
        return len(open_ids) == 0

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
            elif kind == "overlay_started":
                if deck.info.get("source") != "test":          # Testton gehört nicht ins Sendeprotokoll
                    self._history[deck.id] = self._history_for(deck, ts)
            elif kind == "overlay_closed":
                hid = self._history.pop(deck.id, None)
                if hid is not None:
                    self.repo.history_end(hid, now_iso(), int(deck.frames_played * 1000 / deck.sr))
                deck.source.close()
                self.cart.on_closed(deck)
                self._next_overlay(deck.info.get("overlay_run"))
            elif kind in ("closed", "discarded"):
                hid = self._history.pop(deck.id, None)
                if hid is not None:
                    self.repo.history_end(hid, now_iso(), int(deck.frames_played * 1000 / deck.sr))
                deck.source.close()
                iid = deck.info.get("item_id")
                if kind == "closed" and deck.info.get("scheduled") and iid in self._consumed:
                    cur = (self.engine.snapshot.current or {}).get("item_id")
                    if iid != cur:
                        self._forget_items([iid])
                        self.repo.remove_items(self.playlist_id, [iid])
                        self._consumed.discard(iid)

    def _on_started(self, deck: Deck, ts: float) -> None:
        info = deck.info
        run = self._run_by_key(info.get("run"))
        if run is not None:
            if run.state in ("waiting", "fading"):
                run.state = "playing"
            run.started = True
        for r in list(self.runs):           # ein Nicht-Ereignis-Titel startet: laufende Ausführungen sind fertig
            if r.state == "playing" and r is not run and r.started:
                self._finish_run(r, resume_now=False)
        if info.get("item_id") and self._soft_jump:
            ids = [i["id"] for i in self.items()]
            if info["item_id"] in ids and self._soft_jump in ids and ids.index(info["item_id"]) > ids.index(self._soft_jump):
                self._soft_jump = None
        if info.get("item_id"):
            self.last_item_id = info.get("item_id")
            self._failed_items.discard(info.get("item_id"))
            if info.get("run"):
                self._consumed.add(info["item_id"])
        self._history[deck.id] = self._history_for(deck, ts)
        self._silence_since = None
        if self.live_on_air:
            return                              # Streamtitel bleibt der Name der Live-Quelle
        try:
            self.on_track(info)
        except Exception:
            log.exception("Titel-Weitergabe fehlgeschlagen")

    def _history_for(self, deck: Deck, ts: float) -> int:
        info = deck.info
        track = self.repo.track(info["track_id"]) if info.get("track_id") else None
        return self.repo.history_start(
            track=track, kind=info.get("kind", "track"), source=info.get("source", "playlist"),
            title=info.get("title", ""), artist=info.get("artist", ""), path=info.get("path", ""),
            event_id=info.get("event_id"),
            aired_at=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds"))

    # ------------------------------------------------------------ Overlays
    def _start_overlay(self, run: Run, tracks: list[dict]) -> None:
        duck = 10 ** (run.rule["duck_db"] / 20.0) if run.rule["duck_db"] < 0 else 1.0
        for t in tracks:
            info = {"source": "event", "kind": "track", "event_id": run.ev["id"], "event_name": run.ev["name"],
                    "overlay_run": run.key, "title": t.get("title") or "", "artist": t.get("artist") or "",
                    "path": t["path"]}
            self._overlay_queue.append((run.key, duck, t, info))
        self._log_run(run, "gespielt", f"als Overlay ({len(tracks)} Datei(en))")
        self._next_overlay(run.key)

    def _next_overlay(self, run_key: str | None) -> None:
        if not run_key:
            return
        while True:
            k = next((i for i, q in enumerate(self._overlay_queue) if q[0] == run_key), None)
            if k is None:
                return
            _, duck, track, info = self._overlay_queue.pop(k)
            d = self._deck_for_path(track["path"], info)
            if d is not None:
                self.engine.overlay(d, duck=duck)
                return

    def cmd_testtone(self, seconds: float = 2.0) -> dict:
        import numpy as np
        from funkpult.core.engine import Deck
        seconds = max(0.2, min(10.0, seconds))
        n = int(seconds * self.engine.sr)
        t = np.arange(n) / self.engine.sr
        x = (0.125 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
        fade = min(n // 4, int(0.02 * self.engine.sr))
        x[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        x[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)

        class _Mem:                                    # Ton aus dem Speicher statt aus einer Datei
            def __init__(self, data):
                from funkpult.core.ringbuffer import AudioRing
                self.ring = AudioRing(len(data) + 1)
                self.ring.write(np.stack([data, data], axis=1))
                self.error = None
                self.decoder_done = True

            @property
            def finished(self):
                return self.ring.available() == 0

            def close(self):
                pass
        d = Deck(source=_Mem(x), info={"source": "test", "kind": "test", "title": "Testton 1 kHz", "path": ""},
                 sr=self.engine.sr, duration_s=seconds)
        self.engine.overlay(d, duck=0.25)
        return {"ok": True, "seconds": seconds}

    def cmd_cart_press(self, button_id: str) -> dict:
        return self.cart.press(button_id)

    def cmd_cart_stop(self) -> dict:
        return self.cart.stop_all()

    def _on_idle(self) -> None:
        playing = self._run_in("playing")
        waiting = self._run_in("waiting")
        if playing is not None and self._run_last_item(playing):
            self._finish_run(playing)                    # ggf. Fortsetzung an der gemerkten Stelle
        elif playing is not None:
            nxt = self.next_playlist_item(self.last_item_id)
            if nxt is None or not self.play_item(nxt, fade_out=0.0):
                self._finish_run(playing)
        elif waiting is not None:
            self._play_run(waiting)
        elif self._run_in("fading"):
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
        if self._run_in("fading") or snap.current is None or self.stop_after:
            if nd is not None:
                self.engine.preload(None)
            return
        want_key, make = None, None
        playing = self._run_by_key((snap.current or {}).get("run"))
        if playing is not None and playing.resume and self._run_last_item(playing):
            # letzter Ereignis-Titel läuft: danach an der gemerkten Stelle weiter (mit Einblenden)
            it, pos = playing.resume
            fade_in = playing.rule["fade_in"] if pos > 0 else 0.0
            want_key = f"resume:{it['id']}@{pos:.2f}"

            def make(it=it, pos=pos, fade_in=fade_in, key=want_key):
                d = self._deck_for_item(it, pos if pos > 0 else None)
                if d is not None:
                    d.info["key"] = key
                    if fade_in > 0:
                        d.gain = 0.0
                        d.fade(1.0, fade_in)
                return d
        else:
            it = self.next_playlist_item()
            if it is not None:
                want_key, make = f"item:{it['id']}", (lambda it=it: self._deck_for_item(it))
        have_key = nd.info.get("key") if nd is not None else None
        if want_key == have_key:
            return
        if want_key is None:
            if nd is not None:
                self.engine.preload(None)
            return
        rem = snap.remaining
        xf = float(self.settings.get("playback.crossfade"))
        if rem is None or rem < xf + PRELOAD_AHEAD_S or self._run_in("waiting"):
            deck = make()
            if deck is not None:
                self.engine.preload(deck)

    # ================================================================== Stille
    def _silence_tick(self) -> None:
        if not self.settings.get("silence.enabled"):
            self._silence_since = None
            return
        snap = self.engine.snapshot
        if snap.state != "playing" or snap.held:      # Live-Quellen überwacht die Quellen-Verwaltung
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
        self._cancel_runs()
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
    # ================================================================ Generator
    def timeline(self) -> tuple[list[tuple[dict, datetime]], datetime, int | None]:
        """Voraussichtliche Startzeiten der anstehenden Playlist-Titel (ohne Endlosschleife),
        Zeitpunkt am Ende der Playlist und Index des laufenden Eintrags."""
        from funkpult.data.repo import NO_XFADE_TYPES
        items = self.items()
        snap = self.engine.snapshot
        cur = self.current_item_id()
        idx = next((k for k, it in enumerate(items) if it["id"] == cur), None)
        t = self.now() + timedelta(seconds=(snap.remaining or 0.0) if snap.state == "playing" else 0.0)
        xf = float(self.settings.get("playback.crossfade"))
        out = []
        for it in items[(idx + 1) if idx is not None else 0:]:
            if not self._playable(it) or it["kind"] != "track":
                continue
            out.append(({"id": it["track_id"], "artist": it.get("artist"), "album": it.get("album"),
                         "title": it.get("title")}, t))
            secs = Generator.play_seconds(it)
            ov = 0.0 if it.get("file_type") in NO_XFADE_TYPES else overlap_s(secs, xf)
            t += timedelta(seconds=max(1.0, secs - ov))
        return out, t, idx

    def _parse_start(self, start: str | None, default: datetime) -> datetime:
        if not start:
            return default
        try:
            if len(start) <= 5:                                  # "HH:MM" -> nächstes Vorkommen
                h, m = (int(x) for x in start.split(":"))
                d = self.now().replace(hour=h, minute=m, second=0, microsecond=0)
                return d if d > self.now() - timedelta(minutes=1) else d + timedelta(days=1)
            d = datetime.fromisoformat(start)
            return d.astimezone().replace(tzinfo=None) if d.tzinfo else d
        except ValueError:
            raise ValueError(f"Startzeit '{start}' nicht lesbar (HH:MM oder ISO)") from None

    def cmd_generate(self, preset: str, placement: str = "append", target_minutes=None, start: str | None = None,
                     seed: int | None = None, dry: bool = False, token: str | None = None,
                     actor: str = "system") -> dict:
        """Generator laufen lassen und (außer bei dry=Vorschau) in die Sende-Playlist einfügen.
        placement: append (ans Ende), after_current (nach dem laufenden Titel), replace (alles danach ersetzen)."""
        if placement not in ("append", "after_current", "replace"):
            raise ValueError(f"Unbekannte Position: {placement}")
        planned, end_t, idx = self.timeline()
        snap = self.engine.snapshot
        after_cur = self.now() + timedelta(seconds=(snap.remaining or 0.0) if snap.state == "playing" else 0.0)
        items = self.items()
        at, remove = None, []
        if placement == "append":
            t0 = end_t
        else:
            at = (idx + 1) if idx is not None else 0
            t0 = after_cur
            if placement == "replace":
                remove = [it["id"] for it in items[at:]]
                planned = []
        gen = Generator(self.repo, crossfade_s=float(self.settings.get("playback.crossfade")), now_fn=self.now)
        mono = time.monotonic()
        self._previews = {k: v for k, v in self._previews.items() if mono - v[0] < 1800}
        if token:
            if token not in self._previews:
                raise ValueError("Vorschau ist abgelaufen – bitte neu erzeugen")
            res = self._previews.pop(token)[1]
            pname = res.preset_name
        else:
            p = self.repo.preset(preset)
            if not p:
                raise ValueError(f"Preset '{preset}' nicht gefunden")
            pname = p["name"]
            res = gen.generate(p, self._parse_start(start, t0), target_minutes, seed, planned, commit=False)
        out = {"preset": pname, "start": res.start.isoformat() if res.start else None,
               "duration_s": round(res.duration_s, 1), "log": res.log, "error": res.error, "added": 0,
               "items": [{"track_id": i["track"]["id"], "path": i["track"]["path"], "title": i["track"].get("title"),
                          "artist": i["track"].get("artist"), "duration_ms": i["track"].get("duration_ms"),
                          "at": i["at"].isoformat(), "category": i["category"], "relax": i["relax"]}
                         for i in res.items]}
        if dry:
            tok = os.urandom(8).hex()
            self._previews[tok] = (mono, res)
            out["token"] = tok
            return out
        if res.error or not res.items:
            return out
        if remove:
            self._forget_items(remove)
            self.repo.remove_items(self.playlist_id, remove)
        ids = self.repo.add_items(self.playlist_id, [i["track"]["id"] for i in res.items], at,
                                  payloads=[{"generated": pname} for _ in res.items])
        gen.commit(res)
        out["added"] = len(ids)
        self.repo.db.audit(actor, "generator.apply", "preset", pname,
                           {"placement": placement, "added": len(ids), "minutes": round(res.duration_s / 60)})
        log.info("Generator '%s': %d Titel (%s, %.0f min)", pname, len(ids), placement, res.duration_s / 60)
        return out

    def _autofill_tick(self) -> None:
        """Playlist automatisch nachfüllen, bevor sie leer läuft (nur in Automatik und während der Wiedergabe)."""
        mono = time.monotonic()
        if mono < self._autofill_next:
            return
        preset = self.settings.get("generator.autofill_preset")
        if not preset or self.settings.get("playback.mode") != "auto" or self.engine.snapshot.state != "playing":
            return
        self._autofill_next = mono + 5.0
        _, end_t, _ = self.timeline()
        if (end_t - self.now()).total_seconds() / 60.0 >= float(self.settings.get("generator.autofill_min")):
            return
        try:
            r = self.cmd_generate(preset, "append", float(self.settings.get("generator.autofill_amount_min")),
                                  actor="auto-nachfüllen")
        except ValueError as e:
            r = {"added": 0, "error": str(e)}
        if r["added"]:
            self._autofill_next = mono + 30.0
        else:
            self.message = f"Auto-Nachfüllen fehlgeschlagen: {r.get('error') or 'keine Titel'}"
            log.warning(self.message)
            self._autofill_next = mono + 300.0

    def status(self) -> dict:
        ae = self.active_event
        upcoming = []
        for ev in self._events:
            nf = self.next_fire.get(ev["id"])
            if nf:
                upcoming.append({"event_id": ev["id"], "name": ev["name"], "at": nf.isoformat(),
                                 "group": ev.get("group_name", "")})
        upcoming.sort(key=lambda x: x["at"])
        res = self.resume
        return {
            "mode": self.mode, "event": ae[0]["name"] if ae else None,
            "event_group": ae[0].get("group_name", "") if ae else None,
            "waiting_since": self.waiting_since.isoformat() if self.waiting_since else None,
            "resume": ({"item_id": res[0]["id"], "position": res[1]} if res and res[0] else None),
            "next_item_id": (self.next_playlist_item() or {}).get("id"),
            "last_item_id": self.last_item_id, "stop_after": self.stop_after,
            "manual_queue": list(self.manual_queue), "upcoming": upcoming[:20],
            "scheduler_enabled": self.scheduler_enabled(),
            "sources": self.sources.status(),
            "cart": self.cart.status(),
            "safe_mode": self.safe_mode, "message": self.message,
            "failed_items": sorted(self._failed_items),
        }


def _command_only(ev: dict) -> bool:
    """Ereignis ohne eigenes Audio (nur Befehle/Generator): läuft immer pünktlich, auch neben anderen Ereignissen."""
    return bool(ev.get("actions")) and all(a.get("type") in ("command", "generate") for a in ev["actions"])


def _cmd_name(c: dict) -> str:
    return f"Generator {c.get('preset_name') or ''}".strip() if c.get("type") == "generate" else c.get("command", "")


def _read_m3u(path: str) -> list[str]:
    base = os.path.dirname(path)
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            with open(path, encoding=enc) as f:
                lines = f.read().splitlines()
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            return []
    else:
        return []
    out = []
    for ln in lines:
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            out.append(ln if os.path.isabs(ln) else os.path.join(base, ln))
    return out
