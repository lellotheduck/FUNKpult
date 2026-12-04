"""Quellen mit Prioritätenliste (M13).

Quellen stehen in einer Liste (oben = Vorrang). Auf Sendung geht die **höchste Quelle, die eingeschaltet und
bereit ist**; umgeschaltet wird mit Überblendung.

- **Zeitplan-Ereignisse** (eingebaut): bereit, solange ein Ereignis eingeblendet wird oder spielt.
  Steht diese Quelle über einer Live-Quelle, unterbrechen z. B. die Nachrichten die Live-Sendung; steht sie
  darunter, warten fällige Ereignisse, bis die Live-Quelle endet.
- **Playlist (Automatik)** (eingebaut): immer bereit – die Rückfallebene.
- **Soundkarten-Eingang**: bereit bei Signal über der Schwelle (mit Ein-/Ausschaltverzögerung) oder dauerhaft
  („manuell“).
- **Stream-Relay** (MP3/AAC/Ogg-URL): bereit, solange Daten ankommen (oder bei Signal über der Schwelle).

Playlist und Zeitplan laufen über denselben Programm-Bus der Engine. Geht eine Live-Quelle auf Sendung, wird das
Programm ausgeblendet und angehalten; danach geht es an derselben Stelle weiter.

**Über das Programm legen** (Betriebsart `mode="over"`, z. B. Mikrofon über Musik): Eine solche Quelle nimmt nicht an
der Prioritätenliste teil. Ist sie an und bereit (z. B. Signal über der Schwelle), wird sie über das laufende
Programm gemischt und die Musik darunter um `duck_db` abgesenkt. Nach der Ausschaltverzögerung geht die Musik
wieder hoch – Playlist, Zeitplan und Zeitmarken laufen die ganze Zeit normal weiter.

Läuft im Planer-Thread (`tick()`), damit Ereignis-Zustände ohne Sperren gelesen werden können.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone

from funkpult.core.engine import LiveChannel

log = logging.getLogger("funkpult.sources")

LIVE_KINDS = ("input", "relay")
PROGRAM_KINDS = ("schedule", "playlist")
DEFAULTS = {
    "input": {"device": "", "channels": [1, 2], "ready_mode": "level", "threshold_db": -45.0, "on_delay_s": 0.5,
              "off_delay_s": 10.0, "fade_s": 2.0, "gain_db": 0.0, "mode": "replace", "duck_db": -12.0,
              "video_device": ""},
    "relay": {"url": "", "ready_mode": "connection", "threshold_db": -45.0, "on_delay_s": 2.0, "off_delay_s": 10.0,
              "fade_s": 2.0, "gain_db": 0.0, "buffer_s": 3.0, "mode": "replace", "duck_db": -12.0},
}
MODES = ("replace", "over")
OVER_FADE_S = 0.3      # Mikrofon über Musik: Mikrofon schnell auf, Musik geht mit 0,25 s runter
STALL_S = 3.0          # Relay: so lange keine Daten -> nicht bereit


def config_for(src: dict) -> dict:
    return {**DEFAULTS.get(src["kind"], {}), **(src.get("config") or {})}


class _Runtime:
    def __init__(self, src: dict):
        self.src = src
        self.cfg = config_for(src)
        self.channel: LiveChannel | None = None
        self.capture = None
        self.ready = False
        self.signal_since: float | None = None
        self.last_signal = 0.0
        self.level_db = -120.0
        self.error = ""
        self.last_eval = -1.0
        self.over_active = False           # nur mode="over": liegt gerade über dem Programm
        self.history_id: int | None = None
        self.history_started = 0.0

    @property
    def over(self) -> bool:
        return self.src["kind"] in LIVE_KINDS and self.cfg.get("mode") == "over"

    def key(self) -> tuple:
        c = self.cfg
        return (self.src["kind"], self.src["enabled"], c.get("device"), tuple(c.get("channels") or ()), c.get("url"),
                c.get("buffer_s"))

    def close(self) -> None:
        if self.capture is not None:
            try:
                self.capture.close()
            except Exception as e:      # Treiber/Prozess beim Schließen – nie den Planer stören
                log.debug("Quelle schließen: %s", e)
            self.capture = None


class SourceManager:
    def __init__(self, engine, repo, schedule_active=lambda: False, on_air_changed=None, capture_factory=None,
                 clock=None):
        self.engine = engine
        # Sendeuhr (gespielte Samples) für Ein-/Ausschaltverzögerungen – wie bei der Stille-Erkennung
        self.clock = clock or (lambda: engine.snapshot.frames / engine.sr)
        self.repo = repo
        self.schedule_active = schedule_active
        self.on_air_changed = on_air_changed or (lambda src: None)
        self.capture_factory = capture_factory or _default_capture
        self.runtimes: dict[str, _Runtime] = {}
        self.order: list[str] = []
        self.on_air = "playlist"
        self._rev = -1
        self._history_id: int | None = None
        self._history_started = 0.0
        self._last_retry = 0.0

    # ------------------------------------------------------------ Einrichten
    def sync(self, force: bool = False) -> None:
        if not force and self.repo.rev["sources"] == self._rev:
            return
        self._rev = self.repo.rev["sources"]
        sources = self.repo.sources()
        self.order = [s["id"] for s in sources]
        seen = set()
        for s in sources:
            seen.add(s["id"])
            rt = self.runtimes.get(s["id"])
            new = _Runtime(s)
            if rt is not None and rt.key() == new.key():
                was_over = rt.over
                rt.src, rt.cfg = s, new.cfg                # nur Name/Schwellen geändert: Gerät offen lassen
                if rt.channel is not None:
                    rt.channel.gain_lin = 10 ** (float(rt.cfg.get("gain_db", 0)) / 20)
                if was_over and not rt.over:
                    self._set_over(rt, False)
                continue
            if rt is not None:
                self._set_over(rt, False)
                rt.close()
            self.runtimes[s["id"]] = new
            if s["kind"] in LIVE_KINDS and s["enabled"]:
                self._open(new)
        for sid in list(self.runtimes):
            if sid not in seen:
                rt = self.runtimes.pop(sid)
                self._set_over(rt, False)
                rt.close()
        self._push_channels()

    def _open(self, rt: _Runtime) -> None:
        c = rt.cfg
        sr = self.engine.sr
        if rt.src["kind"] == "input":
            ch = LiveChannel(rt.src["id"], sr, target_s=0.12, max_s=0.5)
        else:
            buf = max(1.0, float(c.get("buffer_s", 3.0)))
            ch = LiveChannel(rt.src["id"], sr, target_s=buf, max_s=buf * 2.5)
        ch.gain_lin = 10 ** (float(c.get("gain_db", 0)) / 20)
        rt.channel = ch
        try:
            rt.capture = self.capture_factory(rt.src["kind"], ch, c)
            rt.error = ""
            log.info("Quelle geöffnet: %s", rt.src["name"])
        except Exception as e:
            rt.capture = None
            rt.error = str(e)
            log.error("Quelle '%s' nicht nutzbar: %s", rt.src["name"], e)

    def _push_channels(self) -> None:
        self.engine.set_live_channels([rt.channel for rt in self.runtimes.values() if rt.channel is not None])

    def close(self) -> None:
        for rt in self.runtimes.values():
            self._end_rt_history(rt)
            rt.close()
        self.runtimes.clear()

    # ------------------------------------------------------------ Bereitschaft
    def _update_ready(self, rt: _Runtime, now: float) -> None:
        kind = rt.src["kind"]
        if kind == "playlist":
            rt.ready = True
            return
        if kind == "schedule":
            rt.ready = bool(self.schedule_active())
            return
        ch = rt.channel
        if not rt.src["enabled"] or ch is None or rt.capture is None:
            rt.ready = False
            rt.signal_since = None
            return
        if now == rt.last_eval:          # seit dem letzten Takt kein Audioblock: Zustand beibehalten
            return
        rt.last_eval = now
        peak, ch.peak = ch.peak, 0.0
        rt.level_db = 20 * math.log10(peak) if peak > 1e-6 else -120.0
        c = rt.cfg
        has_signal = rt.level_db >= float(c.get("threshold_db", -45.0))
        if has_signal:
            rt.last_signal = now
            if rt.signal_since is None:
                rt.signal_since = now
        else:
            rt.signal_since = None
        alive = bool(getattr(rt.capture, "alive", True))
        if kind == "relay":
            flowing = (getattr(rt.capture, "connected", True) and time.monotonic() - ch.last_write < STALL_S
                       and ch.primed)
            if c.get("ready_mode") == "level":
                rt.ready = flowing and self._level_ready(rt, now)
            else:
                rt.ready = flowing
            rt.error = "" if flowing else (getattr(rt.capture, "error", "") or "verbindet …")
            return
        if not alive:
            rt.ready = False
            rt.error = getattr(rt.capture, "error", "") or rt.error or "Eingang ausgefallen"
            return
        rt.error = "öffnet …" if getattr(rt.capture, "opening", False) else ""
        if c.get("ready_mode") == "manual":
            rt.ready = True
        else:
            rt.ready = self._level_ready(rt, now)

    @staticmethod
    def _level_ready(rt: _Runtime, now: float) -> bool:
        c = rt.cfg
        if rt.ready:     # bleibt bereit, bis X Sekunden Stille
            return now - rt.last_signal < float(c.get("off_delay_s", 10.0))
        return rt.signal_since is not None and now - rt.signal_since >= float(c.get("on_delay_s", 0.5))

    # ---------------------------------------------------------------- Takt
    def tick(self) -> None:
        self.sync()
        now = self.clock()
        for rt in self.runtimes.values():
            self._update_ready(rt, now)
        mono = time.monotonic()
        if mono - self._last_retry > 15:      # ausgefallene Eingänge regelmäßig neu öffnen
            self._last_retry = mono
            for rt in self.runtimes.values():
                if rt.src["kind"] == "input" and rt.src["enabled"] and (
                        rt.capture is None or not getattr(rt.capture, "alive", True)) and \
                        not getattr(rt.capture, "opening", False):      # hängendes Öffnen nicht stapeln
                    rt.close()
                    self._open(rt)
                    self._push_channels()
        for rt in self.runtimes.values():
            if rt.over:
                want = bool(rt.src["enabled"] and rt.ready)
                if want != rt.over_active:
                    self._set_over(rt, want)
        winner = self.winner()
        if winner != self.on_air:
            self._switch(winner)

    def _set_over(self, rt: _Runtime, on: bool) -> None:
        """Quelle über das Programm legen bzw. wieder wegnehmen (Musik absenken / wieder hoch)."""
        if rt.over_active == on:
            return
        rt.over_active = on
        duck = 10 ** (min(0.0, float(rt.cfg.get("duck_db", -12.0))) / 20)
        self.engine.live_over(rt.src["id"], on, OVER_FADE_S, duck)
        log.info("%s: %s", rt.src["name"], "über dem Programm" if on else "wieder weg, Programm normal")
        if on:
            c = rt.cfg
            rt.history_started = time.monotonic()
            rt.history_id = self.repo.history_start(
                track=None, kind="live", source=rt.src["kind"], title=rt.src["name"] + " (über Musik)", artist="",
                path=c.get("url") or c.get("device") or "", event_id=None,
                aired_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
        else:
            self._end_rt_history(rt)

    def _end_rt_history(self, rt: _Runtime) -> None:
        if rt.history_id is not None:
            self.repo.history_end(rt.history_id, datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                                  int((time.monotonic() - rt.history_started) * 1000))
            rt.history_id = None

    def winner(self) -> str:
        for sid in self.order:
            rt = self.runtimes.get(sid)
            if rt is None or rt.over:
                continue
            if rt.src["kind"] in PROGRAM_KINDS:
                if rt.ready:
                    return "playlist" if rt.src["kind"] == "playlist" else sid
                continue
            if rt.src["enabled"] and rt.ready:
                return sid
        return "playlist"

    def schedule_preempts(self) -> bool:
        """Hat der Zeitplan Vorrang vor der Live-Quelle, die gerade sendet?"""
        if self.on_air not in self.runtimes or self.runtimes[self.on_air].src["kind"] not in LIVE_KINDS:
            return True
        sched = next((sid for sid in self.order if self.runtimes.get(sid) and
                      self.runtimes[sid].src["kind"] == "schedule"), None)
        return sched is not None and self.order.index(sched) < self.order.index(self.on_air)

    def _switch(self, winner: str) -> None:
        old = self.runtimes.get(self.on_air)
        new = self.runtimes.get(winner)
        live_new = new is not None and new.src["kind"] in LIVE_KINDS
        live_old = old is not None and old.src["kind"] in LIVE_KINDS
        fade = float((new.cfg if live_new else (old.cfg if live_old else {})).get("fade_s", 2.0))
        if live_new:
            self.engine.take_source(winner, fade)
        elif live_old:
            self.engine.take_source("", fade)
        self.on_air = winner
        if not (live_new or live_old):
            return                     # Zeitplan <-> Playlist: beides Programm, nichts umzuschalten
        log.info("Auf Sendung: %s (vorher %s)", new.src["name"] if new else winner, old.src["name"] if old else "-")
        self._end_history()
        if live_new:
            self._start_history(new)
        self.on_air_changed(new.src if new else None)

    def _start_history(self, rt: _Runtime) -> None:
        c = rt.cfg
        self._history_started = time.monotonic()
        self._history_id = self.repo.history_start(
            track=None, kind="live", source=rt.src["kind"], title=rt.src["name"], artist="",
            path=c.get("url") or c.get("device") or "", event_id=None,
            aired_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))

    def _end_history(self) -> None:
        if self._history_id is not None:
            self.repo.history_end(self._history_id, datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                                  int((time.monotonic() - self._history_started) * 1000))
            self._history_id = None

    # --------------------------------------------------------------- Status
    def status(self) -> dict:
        out = []
        for sid in self.order:
            rt = self.runtimes.get(sid)
            if rt is None:
                continue
            ch = rt.channel
            out.append({"id": sid, "name": rt.src["name"], "kind": rt.src["kind"], "enabled": rt.src["enabled"],
                        "ready": rt.ready, "on_air": sid == self.on_air or rt.over_active or (
                            rt.src["kind"] == "playlist" and self.on_air == "zeitplan"),
                        "mode": rt.cfg.get("mode", "replace") if rt.src["kind"] in LIVE_KINDS else None,
                        "over": rt.over_active,
                        "video_device": rt.cfg.get("video_device", "") if rt.src["kind"] == "input" else "",
                        "level_db": round(rt.level_db, 1) if rt.src["kind"] in LIVE_KINDS else None,
                        "buffer_s": round(ch.buffered_s(), 2) if ch else None,
                        "error": rt.error})
        return {"on_air": self.on_air, "sources": out}


def picture_sources(status: dict) -> list[dict]:
    """Quellen mit Bild-Gerät in Vorrang-Reihenfolge – für den Video-Stream."""
    return [{"id": s["id"], "name": s["name"], "device": s["video_device"], "enabled": s["enabled"],
             "on_air": s["on_air"]} for s in status.get("sources", []) if s.get("video_device")]


def _default_capture(kind: str, channel: LiveChannel, cfg: dict):
    from funkpult.core.sources import InputCapture, RelayCapture
    if kind == "input":
        return InputCapture(channel, cfg.get("device", ""), cfg.get("channels") or [1, 2])
    if not cfg.get("url"):
        raise ValueError("keine Stream-Adresse")
    return RelayCapture(channel, cfg["url"])
