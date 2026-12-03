import os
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
    # harter Absturz: KEIN sauberes Journal (aber alle Threads anhalten – sonst laufen sie im Testlauf weiter)
    c1._stop.set()
    c1._hk_thread.join(timeout=10)
    c1.library.stop()
    c1.analysis.stop()
    c1.planner.stop_thread()
    c1.api.stop()
    c1.streams.close()
    c1.archive.stop()
    c1.preview.stop()
    c1.output.close()
    c1.webhook.close()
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


def test_library_api_end_to_end(core, client, tmp_path):
    from funkpult.client import ClientError
    lib = tmp_path / "Musik"
    lib.mkdir()
    make_tone(lib / "Eins.mp3", 1.0, 440)
    make_tone(lib / "Zwei.mp3", 1.0, 550)
    rid = client.post("/library/roots", {"path": str(lib), "file_type": "music"})["id"]
    assert wait_for(lambda: client.get("/library")["total"] == 2, 20)
    assert wait_for(lambda: client.get("/library/stats")["stats"]["analyzed"] == 2, 30)
    tr = client.get("/library?q=zwei")["tracks"]
    assert len(tr) == 1 and tr[0]["analyzed"] and tr[0]["loudness_lufs"] is not None
    client.patch(f"/library/tracks/{tr[0]['id']}", {"file_type": "jingle"})
    assert client.get("/library?type=jingle")["total"] == 1
    with pytest.raises(ClientError):
        client.patch(f"/library/tracks/{tr[0]['id']}", {"file_type": "quatsch"})
    # Playlist: Titel per ID, Kommentar, Zufalls-Platzhalter
    client.post("/playlist/items", {"track_ids": [tr[0]["id"]]})
    client.post("/playlist/items", {"kind": "comment", "text": "Hallo", "position": 0})
    client.post("/playlist/items", {"kind": "track_list", "source": "type", "file_type": "jingle"})
    items = client.get("/playlist")["items"]
    assert [i["kind"] for i in items] == ["comment", "track", "track_list"]
    assert items[0]["display"] == "💬 Hallo" and items[2]["display"].startswith("🎲")
    assert client.get("/library/roots")["roots"][0]["tracks"] == 2
    client.delete(f"/library/roots/{rid}")
    assert client.get("/library/roots")["roots"] == []


def test_api_starts_without_dns(monkeypatch, data_dir):
    """Start darf nicht von der Namensauflösung abhängen (offline-Mac)."""
    import socket
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core

    def slow(*a, **k):
        time.sleep(30)
        return "x"
    monkeypatch.setattr(socket, "getfqdn", slow)
    t0 = time.time()
    c = Core(api_port=0, device_override=NO_DEVICE)
    c.start()
    try:
        assert time.time() - t0 < 10
    finally:
        c.shutdown()


def test_schedule_api(core, client, tmp_path):
    from funkpult.client import ClientError
    j = make_tone(tmp_path / "News.wav", 2.0)
    e1 = client.post("/events", {"name": "Nachrichten", "group_name": "News",
                                 "trigger": {"type": "schedule", "hours": list(range(6, 22)), "minutes": [0]},
                                 "actions": [{"type": "file", "path": j}], "insert_rule": {"wait": "immediate"}})["id"]
    client.post("/events", {"name": "Kollision", "trigger": {"type": "schedule", "times": ["12:00"]},
                            "actions": [{"type": "file", "path": j}], "insert_rule": {"wait": "immediate"}})
    client.post("/events", {"name": "Lauter", "trigger": {"type": "schedule", "times": ["07:30"]},
                            "actions": [{"type": "command", "command": "volume", "value": 90}]})
    with pytest.raises(ClientError):
        client.post("/events", {"name": "x", "trigger": {"type": "schedule", "times": ["07:30"]},
                                "actions": [{"type": "command", "command": "rm -rf"}]})
    pv = client.get("/events/preview?date=2026-12-03")
    news = [r for r in pv["runs"] if r["name"] == "Nachrichten"]
    assert len(news) == 16 and abs(news[0]["duration_s"] - 2.0) < 0.1
    noon = [r for r in pv["runs"] if r["at"].endswith("12:00:00")]
    assert all(r["conflicts"] for r in noon) and pv["conflicts"] >= 1
    client.patch("/events/groups", {"name": "News", "enabled": False})
    assert client.get("/events/groups")["groups"] == [{"name": "News", "enabled": False}]
    assert not [r for r in client.get("/events/preview?date=2026-12-03")["runs"] if r["name"] == "Nachrichten"][0]["active"]
    st = client.put("/scheduler", {"enabled": False, "off_minutes": 30})
    assert st["enabled"] is False and st["off_until"]
    assert client.put("/scheduler", {"enabled": True})["enabled"] is True
    # Zeitmarke anlegen
    client.post("/playlist/items", {"kind": "marker", "time": "11:00", "mode": "hard"})
    it = client.get("/playlist")["items"][-1]
    assert it["kind"] == "marker" and it["payload"]["time"] == "11:00:00" and "harte" in it["display"]
    with pytest.raises(ClientError):
        client.post("/playlist/items", {"kind": "marker", "time": "26:00"})


def test_generator_api(core, client, tmp_path):
    from funkpult.client import ClientError
    for i in range(6):
        make_tone(tmp_path / f"g{i}.wav", 2.0, 300 + 50 * i)
    client.post("/library/roots", {"path": str(tmp_path), "file_type": "music"})
    assert wait_for(lambda: client.get("/library/stats")["stats"]["total"] == 6, 20)
    with pytest.raises(ClientError) as e:
        client.post("/generator/categories", {"name": "X", "source": {"kind": "folder", "path": "/gibt/es/nicht"}})
    assert e.value.status == 400
    cid = client.post("/generator/categories", {"name": "Musik", "source": {"kind": "type", "file_type": "music"},
                                                "priority_rules": [{"field": "year", "op": ">", "value": 2000,
                                                                    "delta": 10}]})["id"]
    info = client.get(f"/generator/categories/{cid}/tracks")
    assert info["total"] == 6
    with pytest.raises(ClientError):
        client.post("/generator/presets", {"name": "Leer", "rotation": [{"category_id": "nix", "amount": 1}]})
    pid = client.post("/generator/presets", {"name": "Tag", "rotation": [{"category_id": cid, "amount": 4}],
                                             "settings": {"artist_min": 0, "unbekannt": 1}})["id"]
    with pytest.raises(ClientError) as e:
        client.post("/generator/presets", {"name": "Tag", "rotation": []})
    assert e.value.status == 409
    g = client.get("/generator")
    assert g["presets"][0]["settings"] == {"artist_min": 0} and "artist_min" in g["defaults"]
    prev = client.post("/generator/preview", {"preset": pid, "seed": 1})
    assert len(prev["items"]) == 4 and client.get("/playlist")["items"] == []
    assert client.post("/generator/apply", {"token": prev["token"]})["added"] == 4
    assert len(client.get("/playlist")["items"]) == 4
    with pytest.raises(ClientError) as e:
        client.delete(f"/generator/categories/{cid}")          # noch im Preset benutzt
    assert e.value.status == 409
    # Zeitplan-Aktion „Generator“ und Sendezeiten eines Titels
    client.post("/events", {"name": "Gen", "trigger": {"type": "schedule", "times": ["03:00"]},
                            "actions": [{"type": "generate", "preset": "Tag"}]})
    with pytest.raises(ClientError):
        client.post("/events", {"name": "Gen", "trigger": {"type": "schedule", "times": ["03:00"]},
                                "actions": [{"type": "generate", "preset": "gibt es nicht"}]})
    tid = info["tracks"][0]["id"]
    with pytest.raises(ClientError):
        client.patch(f"/library/tracks/{tid}", {"daypart": {"0": [6, 7, 25]}})
    t = client.patch(f"/library/tracks/{tid}", {"daypart": {"0": [7, 6], "5": []}})["track"]
    assert t["daypart"] == {"0": [6, 7], "5": []}
    assert client.patch(f"/library/tracks/{tid}", {"daypart": None})["track"]["daypart"] is None
    client.patch("/settings", {"generator.autofill_preset": pid})
    client.delete(f"/generator/presets/{pid}")
    assert client.get("/settings")["values"]["generator.autofill_preset"] == ""


def test_ui_restarts_outdated_core(monkeypatch):
    """Nach einem Update: alter Kern läuft noch -> Oberfläche startet ihn einmal neu."""
    import queue
    import types
    from funkpult import build_id
    from funkpult.core import launcher
    from funkpult.ui.app import App
    calls = []

    class FakeClient:
        def __init__(self):
            self.build = "alt"

        def post(self, path, body=None):
            calls.append(path)
            self.build = build_id()           # neuer Kern läuft

        def get(self, path, timeout=None):
            return {"build": self.build}

    monkeypatch.setattr(launcher, "use_launchd", lambda: False)
    monkeypatch.setattr(launcher, "ensure_core", lambda c: True)
    monkeypatch.setattr("time.sleep", lambda s: None)
    fake = types.SimpleNamespace(client=FakeClient(), results=queue.Queue(), _closing=False)
    assert App._core_outdated(fake, {"build": "alt"}) is True
    assert calls == ["/system/restart"]
    assert App._core_outdated(fake, {"build": build_id()}) is False
    assert build_id() and build_id() == build_id()


def test_sources_cart_pfl_api(core, client, tmp_path):
    from funkpult.client import ClientError
    st = client.get("/sources")
    assert [x["id"] for x in st["sources"]] == ["zeitplan", "playlist"] and st["on_air"] == "playlist"
    with pytest.raises(ClientError) as e:
        client.post("/sources", {"name": "Relay", "kind": "relay", "config": {"url": "ftp://x"}})
    assert e.value.status == 400
    rid = client.post("/sources", {"name": "Nachrichten Relay", "kind": "relay",
                                   "config": {"url": "http://127.0.0.1:9/news.mp3", "unbekannt": 1}})["id"]
    src = next(x for x in client.get("/sources")["sources"] if x["id"] == rid)
    assert src["config"]["url"].endswith("news.mp3") and "unbekannt" not in src["config"]
    assert src["config"]["fade_s"] == 2.0                                   # Grundwerte ergänzt
    with pytest.raises(ClientError) as e:
        client.post("/sources", {"name": "Nachrichten Relay", "kind": "relay", "config": {"url": "http://a"}})
    assert e.value.status == 409
    client.post("/sources/Nachrichten%20Relay/off")                          # per Name schalten
    assert client.get("/sources")["sources"][0]["enabled"] is False
    client.put("/sources/order", {"ids": ["zeitplan", "playlist", rid]})
    assert [x["id"] for x in client.get("/sources")["sources"]] == ["zeitplan", "playlist", rid]
    with pytest.raises(ClientError):
        client.patch("/sources/playlist", {"enabled": False})
    with pytest.raises(ClientError):
        client.delete("/sources/zeitplan")
    client.delete(f"/sources/{rid}")
    # Cart Wall
    j = make_tone(tmp_path / "Tusch.wav", 0.8)
    with pytest.raises(ClientError):
        client.put("/cart/buttons", {"page_id": "seite1", "slot": 0, "path": "/gibt/es/nicht.wav"})
    bid = client.put("/cart/buttons", {"page_id": "seite1", "slot": 0, "path": j, "hotkey": "F1"})["id"]
    cart = client.get("/cart")
    assert cart["pages"][0]["buttons"][0]["label"] == "Tusch"
    assert client.post(f"/cart/buttons/{bid}/play")["playing"] is True
    assert wait_for(lambda: bid in client.get("/cart")["status"]["playing"])
    assert wait_for(lambda: client.get("/status")["player"]["overlays"] != [] or
                    bid not in client.get("/cart")["status"]["playing"])
    assert wait_for(lambda: any(h["source"] == "cart" for h in client.get("/history")["entries"]))
    p2 = client.post("/cart/pages", {"name": "Comedy"})["id"]
    client.delete(f"/cart/pages/{p2}")
    with pytest.raises(ClientError):
        client.delete("/cart/pages/seite1")                                  # letzte Seite bleibt
    # Vorhören: fehlende Datei -> 404
    with pytest.raises(ClientError) as e:
        client.post("/pfl", {"path": "/gibt/es/nicht.wav"})
    assert e.value.status == 404
    assert client.get("/status")["preview"]["playing"] is False


def test_users_roles_and_login(core, client):
    from funkpult.client import ClientError, CoreClient
    # ohne Benutzer: Oberfläche darf alles
    assert client.get("/auth/me")["users_exist"] is False
    with pytest.raises(ClientError) as e:
        client.post("/users", {"name": "Mo", "role": "moderation", "pin": "1234"})   # erster muss Admin sein
    assert e.value.status == 400
    with pytest.raises(ClientError):
        client.post("/users", {"name": "Chefin", "role": "admin", "pin": "12"})      # PIN zu kurz
    client.post("/users", {"name": "Chefin", "role": "admin", "pin": "4711"})
    # jetzt: ohne Anmeldung nur zusehen
    assert client.get("/status")["users_exist"] is True
    with pytest.raises(ClientError) as e:
        client.post("/player/play")
    assert e.value.status == 403 and e.value.code == "ANMELDEN"
    anon = CoreClient(port=core.api.port, token="")
    with pytest.raises(ClientError) as e:
        anon.post("/auth/login", {"name": "Chefin", "pin": "falsch"})
    assert e.value.status == 401
    tok = anon.post("/auth/login", {"name": "chefin", "pin": "4711"})["token"]         # Name ohne Groß/klein
    admin = CoreClient(port=core.api.port, token=tok)
    assert admin.get("/auth/me")["user"]["role"] == "admin"
    mid = admin.post("/users", {"name": "Mo", "role": "moderation", "pin": "1111"})["id"]
    admin.post("/users", {"name": "Pia", "role": "programm", "pin": "2222"})
    mo = CoreClient(port=core.api.port, token=anon.post("/auth/login", {"name": "Mo", "pin": "1111"})["token"])
    mo.post("/player/stop")                                    # Moderation darf steuern …
    with pytest.raises(ClientError) as e:
        mo.patch("/settings", {"playback.crossfade": 2})        # … aber nicht einstellen
    assert e.value.status == 403 and "Moderation" in e.value.detail
    pia = CoreClient(port=core.api.port, token=anon.post("/auth/login", {"name": "Pia", "pin": "2222"})["token"])
    pia.patch("/settings", {"playback.crossfade": 2})
    with pytest.raises(ClientError):
        pia.get("/users")                                       # Benutzerverwaltung nur Admin
    audit = admin.get("/audit?limit=50")["entries"]
    assert any(a["actor"] == "benutzer:Pia" and a["action"] == "settings.update" for a in audit)
    # gesperrt -> Sitzung sofort weg
    admin.patch(f"/users/{mid}", {"active": False})
    with pytest.raises(ClientError) as e:
        mo.post("/player/stop")
    assert e.value.status == 401
    # letzter Admin bleibt
    cid = next(u["id"] for u in admin.get("/users")["users"] if u["name"] == "Chefin")
    with pytest.raises(ClientError):
        admin.patch(f"/users/{cid}", {"role": "moderation"})
    with pytest.raises(ClientError):
        admin.delete(f"/users/{cid}")
    # eigene PIN ändern, abmelden
    admin.post("/auth/pin", {"old": "4711", "new": "9999"})
    with pytest.raises(ClientError):
        anon.post("/auth/login", {"name": "Chefin", "pin": "4711"})
    pia.post("/auth/logout")
    with pytest.raises(ClientError) as e:
        pia.get("/status")
    assert e.value.status == 401


def test_login_lockout(core, client):
    from funkpult.client import ClientError, CoreClient
    client.post("/users", {"name": "Chefin", "role": "admin", "pin": "4711"})
    anon = CoreClient(port=core.api.port, token="")
    for _ in range(5):
        with pytest.raises(ClientError):
            anon.post("/auth/login", {"name": "Chefin", "pin": "0000"})
    with pytest.raises(ClientError) as e:
        anon.post("/auth/login", {"name": "Chefin", "pin": "4711"})     # auch die richtige PIN: gesperrt
    assert e.value.status == 429


def test_reset_users_cli(data_dir, monkeypatch, capsys):
    import sys
    from funkpult.data.db import open_database
    db = open_database()
    db.execute("INSERT INTO users(id, name, role, pin_hash, created_at) VALUES ('u1','A','admin','x','now')")
    db.close()
    monkeypatch.setattr(sys, "argv", ["Funkpult", "--benutzer-zuruecksetzen"])
    import importlib.util
    spec = importlib.util.spec_from_file_location("fp_main", os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "Funkpult.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main() == 0 and "1 Benutzer gelöscht" in capsys.readouterr().out
    db = open_database()
    assert db.query_one("SELECT COUNT(*) AS n FROM users")["n"] == 0
    db.close()


def test_shutdown_stops_all_background_threads(data_dir):
    """Nach shutdown() darf kein Hintergrund-Thread des Kerns weiterlaufen (sonst arbeiten „Geister“ auf
    geschlossener Datenbank, öffnen Audio und Streams neu – im Testlauf stauten sie sich bis zum Hänger)."""
    import threading
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    before = set(threading.enumerate())
    c = Core(api_port=0, device_override=NO_DEVICE)
    c.start()
    time.sleep(0.5)
    c.shutdown()
    t0 = time.time()
    names = {"housekeeping", "analysis", "library", "webhook"}
    while time.time() - t0 < 5:
        left = [t.name for t in set(threading.enumerate()) - before if t.is_alive() and t.name in names]
        if not left:
            break
        time.sleep(0.05)
    assert left == []


def test_many_parallel_requests_do_not_stall(core, client):
    """Viele gleichzeitige Verbindungen (Oberfläche, Fernbedienung, Skripte): keine sekundenlangen
    TCP-Wiederholungen, weil die Warteschlange des Servers groß genug ist."""
    import threading
    from funkpult.client import CoreClient
    assert core.api.httpd.request_queue_size >= 64
    lat = []

    def one():
        t0 = time.monotonic()
        CoreClient(port=core.api.port).get("/status")
        lat.append(time.monotonic() - t0)
    ts = [threading.Thread(target=one) for _ in range(40)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(lat) == 40 and max(lat) < 3.0, f"langsamste Anfrage {max(lat):.1f} s"
