"""Fernbedienung im Browser (C-1): Auslieferung, Sicherheitsköpfe, Anmeldung gegen Durchprobieren."""
import shutil
import subprocess
import urllib.request

import pytest

from test_core_api import client, core  # noqa: F401  (Fixtures)


def get(core, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{core.api.port}{path}", timeout=5) as r:
        return r.status, dict(r.headers), r.read().decode("utf-8")


def test_page_served_with_strict_headers(core):
    for path in ("/", "/fern", "/fern/"):
        status, headers, body = get(core, path)
        assert status == 200 and headers["Content-Type"].startswith("text/html")
        assert "Funkpult Fernbedienung" in body and "/fern/app.js" in body
        csp = headers["Content-Security-Policy"]
        assert "default-src 'none'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
        assert headers["X-Frame-Options"] == "DENY" and headers["X-Content-Type-Options"] == "nosniff"
        assert "<script>" not in body and "style=" not in body              # nichts Inline (CSP)
    status, headers, js = get(core, "/fern/app.js")
    assert headers["Content-Type"].startswith("text/javascript") and "innerHTML" not in js
    status, headers, css = get(core, "/fern/app.css")
    assert headers["Content-Type"].startswith("text/css")


@pytest.mark.skipif(not shutil.which("node"), reason="node nicht installiert")
def test_app_js_is_valid_javascript(tmp_path):
    from funkpult.core.remote_page import APP_JS
    p = tmp_path / "app.js"
    p.write_text(APP_JS, encoding="utf-8")
    r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_health_tells_login_mode(core, client):
    from funkpult.client import CoreClient
    anon = CoreClient(port=core.api.port, token="")
    assert anon.get("/health")["users_exist"] is False
    client.post("/users", {"name": "Chefin", "role": "admin", "pin": "4711"})
    assert anon.get("/health")["users_exist"] is True


def test_login_lockout_escalates_and_ip_guard(core, client, monkeypatch):
    """Eine 4-stellige PIN darf sich übers Netzwerk nicht durchprobieren lassen."""

    from funkpult.client import ClientError, CoreClient
    from funkpult.core import auth
    client.post("/users", {"name": "Chefin", "role": "admin", "pin": "4711"})
    anon = CoreClient(port=core.api.port, token="")
    clock = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    for _ in range(5):
        with pytest.raises(ClientError):
            anon.post("/auth/login", {"name": "Chefin", "pin": "0000"})
    assert 55 < core.sessions.locked("Chefin") <= 60                # 1. Sperre: 1 Minute
    clock[0] += 61
    for _ in range(5):
        with pytest.raises(ClientError):
            anon.post("/auth/login", {"name": "chefin", "pin": "1111"})   # Groß/klein egal
    assert 115 < core.sessions.locked("Chefin") <= 120              # 2. Sperre: 2 Minuten
    clock[0] += 121
    r = anon.post("/auth/login", {"name": "Chefin", "pin": "4711"})
    assert r["token"].startswith("s_") and core.sessions.locked("Chefin") == 0
    # je Gerät (IP) im Netzwerk: viele Fehlversuche über verschiedene Namen -> Gerät gesperrt
    from funkpult.core.api import ApiError
    h, guard = core.api.handlers, core.api.guard
    for i in range(10):
        with pytest.raises(ApiError):
            h.auth_login({"_ip": "192.168.1.50", "_guard": guard}, {"name": f"x{i}", "pin": "0000"})
    with pytest.raises(ApiError) as e:
        h.auth_login({"_ip": "192.168.1.50", "_guard": guard}, {"name": "Chefin", "pin": "4711"})
    assert e.value.status == 429
    # ein anderes Gerät ist nicht betroffen
    assert h.auth_login({"_ip": "192.168.1.51", "_guard": guard}, {"name": "Chefin", "pin": "4711"})["token"]


def test_remote_url():
    from funkpult.core.remote_page import lan_ip, remote_url
    assert remote_url(8737, False) == "http://127.0.0.1:8737/"
    u = remote_url(8737, True)
    assert u.startswith("http://") and u.endswith(":8737/") and lan_ip() in u
