"""Now-Playing per HTTP-Webhook (S-10)."""
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from test_core_api import client, core  # noqa: F401  (Fixtures)

from funkpult.core.webhook import NowPlayingWebhook, payload_for


class Hook:
    """Kleiner Test-Server: merkt sich alle Anfragen; Antwortcode und Verzögerung einstellbar."""

    def __init__(self):
        self.requests = []
        self.code = 200
        self.delay = 0.0
        outer = self

        class H(BaseHTTPRequestHandler):
            def _handle(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                if outer.delay:
                    time.sleep(outer.delay)
                outer.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                       "body": json.loads(body) if body else None})
                self.send_response(outer.code)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            do_GET = do_POST = _handle

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def wait(self, n, timeout=6.0):
        t0 = time.time()
        while time.time() - t0 < timeout and len(self.requests) < n:
            time.sleep(0.02)
        return len(self.requests) >= n

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class FakeSettings(dict):
    def get(self, k, d=None):
        return super().get(k, d)


@pytest.fixture()
def hook():
    h = Hook()
    yield h
    h.close()


def make(hook, **cfg):
    s = FakeSettings({"webhook.enabled": True, "webhook.url": hook.url + "/np", "webhook.method": "POST",
                      "webhook.token_ref": "", **cfg})
    return s, NowPlayingWebhook(s, secret_fn=lambda ref: "geheim-123" if ref == "keyring:webhook" else "")


def test_post_json_with_token_and_dedupe(hook):
    s, w = make(hook, **{"webhook.token_ref": "keyring:webhook"})
    try:
        w.notify({"title": "Song", "artist": "Band", "source": "playlist", "path": "/Users/x/Musik/a.mp3"})
        assert hook.wait(1)
        r = hook.requests[0]
        assert r["method"] == "POST" and r["path"] == "/np"
        assert r["headers"]["Authorization"] == "Bearer geheim-123"
        b = r["body"]
        assert b["event"] == "track" and b["display"] == "Band - Song" and b["title"] == "Song"
        assert "path" not in b                                   # keine lokalen Pfade nach außen
        w.notify({"title": "Song", "artist": "Band", "source": "playlist"})   # gleicher Titel -> nichts
        w.notify({"display": "Studio", "source": "live"})
        assert hook.wait(2)
        time.sleep(0.2)
        assert len(hook.requests) == 2 and hook.requests[1]["body"]["event"] == "live"
        w.notify(None)
        assert hook.wait(3) and hook.requests[2]["body"]["event"] == "stop"
        st = w.status()
        assert st["sent"] == 3 and st["last_error"] == "" and st["token"]
    finally:
        w.close()


def test_get_with_placeholders(hook):
    s, w = make(hook, **{"webhook.method": "GET", "webhook.url": hook.url + "/set?song={display}&src={source}"})
    try:
        w.notify({"display": "Ärzte & Co – Lied?", "source": "event"})
        assert hook.wait(1)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(hook.requests[0]["path"]).query)
        assert q["song"] == ["Ärzte & Co – Lied?"] and q["src"] == ["event"]
        assert "Authorization" not in hook.requests[0]["headers"]
    finally:
        w.close()


def test_disabled_sends_nothing(hook):
    s, w = make(hook, **{"webhook.enabled": False})
    try:
        w.notify({"display": "X"})
        time.sleep(0.3)
        assert hook.requests == []
    finally:
        w.close()


def test_server_error_retries_and_slow_server_never_blocks(hook, monkeypatch):
    monkeypatch.setattr("funkpult.core.webhook.RETRIES", (0.1, 0.1))
    hook.code = 500
    s, w = make(hook)
    try:
        w.notify({"display": "A"})
        assert hook.wait(3)
        time.sleep(0.2)
        st = w.status()
        assert st["failed"] == 1 and "500" in st["last_error"]
        hook.code = 200
        hook.delay = 1.0                       # langsamer Server
        t0 = time.monotonic()
        for i in range(20):                     # Titelwechsel kommen schneller, als der Server antwortet
            w.notify({"display": f"T{i}"})
        assert time.monotonic() - t0 < 0.1      # notify blockiert nie
        assert hook.wait(4, timeout=8)
        time.sleep(1.5)
        # veraltete Titel werden übersprungen: zuletzt kommt der neueste an, nicht alle 20
        assert hook.requests[-1]["body"]["display"] == "T19" and len(hook.requests) <= 6
        assert w.test()["ok"] is True
    finally:
        w.close()


def test_unreachable_reports_error():
    s = FakeSettings({"webhook.enabled": True, "webhook.url": "http://127.0.0.1:9/np", "webhook.method": "POST"})
    w = NowPlayingWebhook(s, secret_fn=lambda r: "")
    try:
        r = w.test()
        assert r["ok"] is False and "nicht erreichbar" in r["error"]
    finally:
        w.close()


def test_payload_for():
    assert payload_for(None)["event"] == "stop"
    assert payload_for({"title": "T", "artist": "", "source": "event"})["display"] == "T"


def test_webhook_api(core, client, hook):
    """Einstellungen prüfen, Token nur über eigenen Endpunkt, Test-Knopf, Titelwechsel kommt an."""
    from funkpult.client import ClientError
    with pytest.raises(ClientError) as e:
        client.patch("/settings", {"webhook.url": "ftp://x"})
    assert e.value.status == 400
    with pytest.raises(ClientError) as e:
        client.patch("/settings", {"webhook.method": "PUT"})
    assert e.value.status == 400
    with pytest.raises(ClientError) as e:
        client.patch("/settings", {"webhook.token_ref": "keyring:stream-1"})   # fremdes Geheimnis
    assert e.value.status == 400
    client.patch("/settings", {"webhook.url": hook.url + "/np", "webhook.enabled": True})
    assert client.put("/nowplaying/webhook/token", {"token": "abc"})["token"] is True
    r = client.post("/nowplaying/webhook/test")
    assert r["ok"] is True and hook.requests[-1]["body"]["event"] == "test"
    assert hook.requests[-1]["headers"]["Authorization"] == "Bearer abc"
    core._on_track({"title": "Neu", "artist": "Wer", "source": "playlist"})
    assert hook.wait(2)
    assert hook.requests[-1]["body"]["display"] == "Wer - Neu"
    st = client.get("/status")["webhook"]
    assert st["enabled"] and st["token"] and st["sent"] >= 1
    assert client.put("/nowplaying/webhook/token", {"token": ""})["token"] is False
