import time
import urllib.request

import pytest

from conftest import make_tone


def wait_for(cond, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


@pytest.fixture()
def core(data_dir):
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    c = Core(api_port=0, device_override=NO_DEVICE)
    c.start()
    yield c
    c.shutdown()


@pytest.fixture()
def client(core):
    from funkpult.client import CoreClient
    return CoreClient(port=core.api.port)


def test_health_and_auth(core, client):
    from funkpult.client import ClientError, CoreClient
    assert client.get("/health")["ok"]
    bad = CoreClient(port=core.api.port, token="falsch")
    with pytest.raises(ClientError) as e:
        bad.get("/status")
    assert e.value.status == 401
    # Token in der URL wird grundsätzlich abgelehnt
    req = urllib.request.Request(f"http://127.0.0.1:{core.api.port}/api/v1/status?token=x")
    with pytest.raises(urllib.error.HTTPError) as e2:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req)
    assert e2.value.code == 400
    # Sperre nach Fehlversuchen
    for _ in range(10):
        with pytest.raises(ClientError):
            bad.get("/status")
    with pytest.raises(ClientError) as e3:
        bad.get("/status")
    assert e3.value.status == 429


def test_scoped_tokens(core, client):
    from funkpult.client import ClientError, CoreClient
    tok = client.post("/tokens", {"name": "Website", "scopes": ["read"]})["token"]
    ro = CoreClient(port=core.api.port, token=tok)
    assert ro.get("/status")["version"]
    with pytest.raises(ClientError) as e:
        ro.post("/player/play")
    assert e.value.status == 403
    tok2 = client.post("/tokens", {"name": "Steuerung", "scopes": ["settings"]})["token"]
    ctl = CoreClient(port=core.api.port, token=tok2)
    ctl.patch("/settings", {"playback.crossfade": 1.5})
    assert client.get("/settings")["values"]["playback.crossfade"] == 1.5
    assert any(a["action"] == "settings.update" for a in core.db.query("SELECT action FROM audit_log"))


def test_playlist_play_history_and_streaming(core, client, tmp_path):
    from funkpult.devtools.fakeserver import FakeStreamServer
    srv = FakeStreamServer(password="pw")
    try:
        a = make_tone(tmp_path / "Eins.wav", 1.2, 440)
        b = make_tone(tmp_path / "Zwei.wav", 1.2, 660)
        client.patch("/settings", {"playback.crossfade": 0, "playback.loop": False,
                                   "nowplaying.file": str(tmp_path / "np.txt")})
        assert client.post("/playlist/items", {"paths": [a, b]})["added"] == 2
        sid = client.post("/streams", {"name": "Test", "enabled": True, "host": "127.0.0.1",
                                       "port": srv.port, "mount": "/live", "password": "pw",
                                       "codec": "mp3"})["id"]
        s = client.get("/streams")["streams"][0]
        assert s["has_password"] and "pw" not in str(s)
        assert wait_for(lambda: client.get("/streams")["streams"][0]["status"]["state"] == "verbunden")
        client.post("/player/play")
        assert wait_for(lambda: client.get("/status")["player"]["state"] == "playing")
        assert wait_for(lambda: (tmp_path / "np.txt").read_text() == "Eins")
        assert wait_for(lambda: "Eins" in srv.titles)
        assert wait_for(lambda: client.get("/status")["player"]["state"] == "stopped", timeout=8)
        hist = client.get("/history")["entries"]
        assert [h["path_snapshot"].rsplit("/", 1)[-1] for h in reversed(hist)] == ["Eins.wav", "Zwei.wav"]
        assert srv.bytes_received > 10000
        csv = client.get("/history.csv", raw=True).decode("utf-8-sig")
        assert "Zwei.wav" in csv
        client.delete(f"/streams/{sid}")
    finally:
        srv.close()


def test_events_api_validation(core, client, tmp_path):
    from funkpult.client import ClientError
    j = make_tone(tmp_path / "J.wav", 0.5)
    with pytest.raises(ClientError) as e:
        client.post("/events", {"name": "x", "trigger": {"interval_min": 7}, "actions": [{"type": "file", "path": j}]})
    assert e.value.status == 400
    eid = client.post("/events", {"name": "Jingle", "trigger": {"interval_min": 60, "minute": 0},
                                  "actions": [{"type": "file", "path": j}],
                                  "insert_rule": {"when": "after_track"}})["id"]
    evs = client.get("/events")["events"]
    assert evs[0]["id"] == eid and evs[0]["next_fire"] and "stündlich" in evs[0]["description"]
    client.patch(f"/events/{eid}", {"enabled": False})
    assert client.get("/events")["events"][0]["enabled"] is False


def test_crash_loop_detection(data_dir):
    from funkpult.core.service import check_crash_loop
    unclean = {"clean": False}
    assert check_crash_loop(unclean) is None
    assert check_crash_loop(unclean) is None
    assert "unsaubere Starts" in check_crash_loop(unclean)
    assert check_crash_loop({"clean": True}) is None


def test_recovery_after_kill(data_dir, tmp_path):
    """Kern „stirbt“ mitten im Titel; der neue Kern macht an derselben Stelle weiter."""
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    a = make_tone(tmp_path / "Lang.wav", 8.0, 440)
    c1 = Core(api_port=0, device_override=NO_DEVICE)
    c1.start()
    cl = CoreClient(port=c1.api.port)
    cl.post("/playlist/items", {"paths": [a]})
    cl.post("/player/play")
    assert wait_for(lambda: cl.get("/status")["player"]["position"] > 2.5)
    time.sleep(1.2)                 # Journal wird jede Sekunde geschrieben
    # harter Absturz: KEIN sauberes Journal
    c1.planner.stop_thread()
    c1.api.stop()
    c1.streams.close()
    c1.output.close()
    c1.db.close()
    c2 = Core(api_port=0, device_override=NO_DEVICE)
    c2.start()
    try:
        cl2 = CoreClient(port=c2.api.port)
        st = cl2.get("/status")
        assert st["recover"] == "fortgesetzt"
        assert wait_for(lambda: cl2.get("/status")["player"]["state"] == "playing")
        assert 1.5 < cl2.get("/status")["player"]["position"] < 5.0
    finally:
        c2.shutdown()
