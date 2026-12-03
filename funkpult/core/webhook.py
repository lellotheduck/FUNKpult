"""Now-Playing per HTTP-Webhook (S-10) – zusätzlich zur Titel-Datei.

Bei jedem Titelwechsel (auch Live-Quelle, Ereignis, Stopp) wird der aktuelle Titel an eine Adresse geschickt:
- **POST** (Standard): JSON, z. B. `{"event": "track", "display": "Interpret – Titel", "title": …, "artist": …}`
- **GET**: Platzhalter in der Adresse werden ersetzt, z. B.
  `https://example.org/np?song={display}` – verfügbar: {display} {title} {artist} {source} {event}

Optional wird ein Token als `Authorization: Bearer …` mitgeschickt. Es liegt im Schlüsselbund, nie in der Datenbank.

Gesendet wird in einem eigenen Thread: Ein langsamer oder ausgefallener Server hält weder Planer noch Sendung auf.
Kommt ein neuer Titel, bevor der alte zugestellt ist, gewinnt der neue (keine Warteschlange veralteter Titel).
Fehlschläge werden bis zu 3-mal wiederholt und im Status angezeigt.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from funkpult import __version__

log = logging.getLogger("funkpult.webhook")

PLACEHOLDERS = ("display", "title", "artist", "source", "event")
TIMEOUT_S = 5.0
RETRIES = (1.0, 3.0)        # Wartezeit vor dem 2. und 3. Versuch


def payload_for(info: dict | None) -> dict:
    if not info:
        return {"event": "stop", "display": "", "title": "", "artist": "", "source": ""}
    src = info.get("source") or "playlist"
    event = "live" if src == "live" else "track"
    return {"event": event, "display": info.get("display") or _display(info), "title": info.get("title") or "",
            "artist": info.get("artist") or "", "source": src}


def _display(info: dict) -> str:
    from funkpult.core.media import display_name
    return display_name(info.get("title") or "", info.get("artist") or "", info.get("path") or "")


def validate_url(url: str) -> str:
    url = (url or "").strip()
    if url and not url.lower().startswith(("http://", "https://")):
        raise ValueError("Die Webhook-Adresse muss mit http:// oder https:// beginnen")
    return url


class NowPlayingWebhook:
    def __init__(self, settings, secret_fn=None, opener=None):
        from funkpult.core.secrets import get_secret
        self.settings = settings
        self.secret_fn = secret_fn or get_secret
        self.opener = opener or urllib.request.urlopen
        self._lock = threading.Lock()
        self._pending: dict | None = None
        self._last_key = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._gen = 0
        self.sent = 0
        self.failed = 0
        self.last_ok_at = ""
        self.last_error = ""
        self.last_display = ""
        self._thread = threading.Thread(target=self._run, name="webhook", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- Einstellungen
    def _cfg(self) -> tuple[bool, str, str, str]:
        s = self.settings
        return (bool(s.get("webhook.enabled")), (s.get("webhook.url") or "").strip(),
                (s.get("webhook.method") or "POST").upper(), s.get("webhook.token_ref") or "")

    # ---------------------------------------------------------------- Auslösen
    def notify(self, info: dict | None) -> None:
        """Vom Planer bei jedem Titelwechsel aufgerufen – kehrt sofort zurück."""
        enabled, url, _, _ = self._cfg()
        if not enabled or not url:
            return
        p = payload_for(info)
        key = (p["event"], p["display"], p["source"])
        with self._lock:
            if key == self._last_key:
                return                          # derselbe Titel noch einmal gemeldet (z. B. Live-Wechsel)
            self._last_key = key
            self._pending = p
            self._gen += 1
        self._wake.set()

    def test(self) -> dict:
        """Probe-Sendung (synchron) mit einem Beispieltitel – für den Knopf „Testen“."""
        enabled, url, method, ref = self._cfg()
        if not url:
            return {"ok": False, "error": "Keine Adresse eingetragen"}
        p = {"event": "test", "display": "Funkpult – Verbindungstest", "title": "Verbindungstest",
             "artist": "Funkpult", "source": "test"}
        try:
            code = self._send(url, method, ref, p)
        except Exception as e:      # alles melden, nichts verschlucken
            return {"ok": False, "error": _describe(e)}
        return {"ok": True, "status": code}

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=TIMEOUT_S + 1)

    # ---------------------------------------------------------------- Senden
    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(1.0)
            self._wake.clear()
            with self._lock:
                p, gen, self._pending = self._pending, self._gen, None
            if p is None:
                continue
            self._deliver(p, gen)

    def _deliver(self, p: dict, gen: int) -> None:
        for attempt in range(len(RETRIES) + 1):
            if self._stop.is_set():
                return
            enabled, url, method, ref = self._cfg()
            if not enabled or not url:
                return
            try:
                self._send(url, method, ref, {**p, "sent_at": _now()})
                self.sent += 1
                self.last_ok_at = _now()
                self.last_error = ""
                self.last_display = p["display"]
                return
            except Exception as e:
                self.last_error = _describe(e)
                log.warning("Webhook (Versuch %d): %s", attempt + 1, self.last_error)
            if attempt < len(RETRIES):
                if self._stop.wait(RETRIES[attempt]):
                    return
                with self._lock:
                    if self._gen != gen:            # inzwischen neuer Titel: der alte ist egal
                        return
        self.failed += 1

    def _send(self, url: str, method: str, token_ref: str, p: dict) -> int:
        headers = {"User-Agent": f"Funkpult/{__version__}"}
        token = self.secret_fn(token_ref) if token_ref else ""
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if method == "GET":
            target = url
            for k in PLACEHOLDERS:
                target = target.replace("{" + k + "}", urllib.parse.quote(str(p.get(k, "")), safe=""))
            req = urllib.request.Request(target, headers=headers, method="GET")
        else:
            body = json.dumps({**p, "app": "Funkpult"}, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with self.opener(req, timeout=TIMEOUT_S) as r:
            code = getattr(r, "status", 200)
            r.read(4096)
        if code >= 400:
            raise urllib.error.HTTPError(url, code, "Fehler", None, None)
        return code

    # ---------------------------------------------------------------- Status
    def status(self) -> dict:
        enabled, url, method, ref = self._cfg()
        return {"enabled": enabled, "url": url, "method": method, "token": bool(ref), "sent": self.sent,
                "failed": self.failed, "last_ok_at": self.last_ok_at, "last_error": self.last_error,
                "last_display": self.last_display}


def _describe(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        return f"Server antwortet mit Fehler {e.code}"
    if isinstance(e, urllib.error.URLError):
        return f"nicht erreichbar ({e.reason})"
    if isinstance(e, TimeoutError):
        return f"keine Antwort innerhalb von {TIMEOUT_S:.0f} s"
    return str(e) or e.__class__.__name__


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

