"""Quellen mit Prioritätenliste (M13): Live-Eingang, Relay, Zeitplan vor/hinter Live, Protokoll."""
from datetime import datetime

import numpy as np

from test_events import env, ev, names  # noqa: F401  (Fixture)
from test_planner import SR, Sim


class FakeCapture:
    def __init__(self, kind, channel, cfg):
        self.kind, self.channel, self.cfg = kind, channel, cfg
        self.alive = True
        self.connected = True
        self.closed = False
        self.error = ""

    def close(self):
        self.closed = True


def feed(sim, sid, seconds, value=0.4):
    sim.planner.sources.sync()
    ch = sim.planner.sources.runtimes[sid].channel
    ch.write(np.full((int(seconds * SR), 2), value, np.float32))


def make(sim):
    sim.planner.sources.capture_factory = FakeCapture
    return sim


def add_live(repo, name="Studio", kind="input", **cfg):
    base = {"ready_mode": "level", "threshold_db": -30, "on_delay_s": 0.2, "off_delay_s": 1.0, "fade_s": 0.2}
    return repo.save_source({"name": name, "kind": kind, "config": {**base, **cfg}})


def advance_fed(sim, sid, seconds, value=0.4, step=0.1):
    for _ in range(int(seconds / step)):
        feed(sim, sid, step, value)
        sim.advance(step)


def until(sim, sid, hms, value=0.4):
    """Mit Live-Signal bis zur Uhrzeit (Sendeuhr) laufen."""
    from datetime import time as dtime
    target = dtime(*map(int, hms.split(":")))
    while sim.now().time() < target:
        advance_fed(sim, sid, 0.1, value)


def test_live_input_takes_over_and_returns(env):
    db, repo, settings, f, pid, _ = env
    sim = make(Sim(repo, settings))
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(1.0)
    sid = add_live(repo)
    sim.advance(0.2)
    pos = sim.engine.snapshot.position
    advance_fed(sim, sid, 0.1, value=0.001)          # nur Rauschen unter der Schwelle -> nicht bereit
    assert pl.sources.on_air == "playlist"
    advance_fed(sim, sid, 1.0)                        # Signal -> nach 0,2 s bereit -> Live
    assert pl.sources.on_air == sid and sim.engine.snapshot.held
    held_pos = sim.engine.snapshot.position
    advance_fed(sim, sid, 0.5)
    assert sim.engine.snapshot.position == held_pos  # Playlist steht
    assert held_pos < pos + 0.8
    st = pl.status()["sources"]
    assert st["on_air"] == sid and st["sources"][0]["level_db"] > -10
    advance_fed(sim, sid, 1.5, value=0.0)             # Stille > off_delay -> zurück zur Playlist
    assert pl.sources.on_air == "playlist"
    sim.advance(0.5)
    assert not sim.engine.snapshot.held and sim.engine.snapshot.position > held_pos
    h = [x for x in repo.history() if x["item_kind"] == "live"]
    assert len(h) == 1 and h[0]["title_snapshot"] == "Studio" and h[0]["ended_at"]


def test_mic_over_music_ducks_and_program_keeps_running(env):
    """C-5: Quelle „über das Programm legen“ – Musik läuft weiter, wird abgesenkt, Mikrofon liegt darüber."""
    db, repo, settings, f, pid, _ = env
    sim = make(Sim(repo, settings))
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(1.0)
    sid = add_live(repo, name="Mikro", mode="over", duck_db=-12)
    # eine zweite, normale Live-Quelle darunter darf davon nicht berührt werden
    sim.advance(0.2)
    pos = sim.engine.snapshot.position
    advance_fed(sim, sid, 1.0)                        # Sprache -> nach 0,2 s über der Musik
    snap = sim.engine.snapshot
    assert pl.sources.on_air == "playlist"            # nichts umgeschaltet
    assert not snap.held and snap.position > pos + 0.8   # Playlist läuft weiter
    assert snap.over == (sid,)
    assert abs(snap.duck - 10 ** (-12 / 20)) < 0.02  # Musik um 12 dB abgesenkt
    st = {x["id"]: x for x in pl.status()["sources"]["sources"]}
    assert st[sid]["on_air"] and st[sid]["over"] and st[sid]["mode"] == "over"
    assert st["playlist"]["on_air"]
    advance_fed(sim, sid, 1.6, value=0.0)             # Stille > off_delay -> Mikro weg, Musik wieder hoch
    sim.advance(1.2)
    snap = sim.engine.snapshot
    assert snap.over == () and snap.duck == 1.0
    h = [x for x in repo.history() if x["item_kind"] == "live"]
    assert len(h) == 1 and h[0]["title_snapshot"] == "Mikro (über Musik)" and h[0]["ended_at"]
    # Umstellen auf „ersetzt das Programm“ während es über der Musik liegt: sauber zurück
    advance_fed(sim, sid, 1.0)
    assert sim.engine.snapshot.over == (sid,)
    src = repo.source(sid)
    repo.save_source({**src, "config": {**src["config"], "mode": "replace"}})
    advance_fed(sim, sid, 0.6)
    assert pl.sources.on_air == sid and sim.engine.snapshot.held      # jetzt normale Live-Quelle
    assert sim.engine.snapshot.over == ()


def test_disabled_or_lower_priority_source_does_not_take_over(env):
    db, repo, settings, f, pid, _ = env
    sim = make(Sim(repo, settings))
    pl = sim.planner
    pl.call(pl.cmd_play)
    sid = add_live(repo, ready_mode="manual")
    sim.advance(0.3)
    advance_fed(sim, sid, 0.3)
    assert pl.sources.on_air == sid                   # manuell = sofort bereit
    repo.order_sources(["zeitplan", "playlist", sid])  # unter die Playlist geschoben -> nie auf Sendung
    advance_fed(sim, sid, 0.3)
    assert pl.sources.on_air == "playlist"
    repo.order_sources([sid])
    advance_fed(sim, sid, 0.3)
    assert pl.sources.on_air == sid
    repo.set_source_enabled(sid, False)                # ausgeschaltet: Gerät wird geschlossen
    sim.advance(0.3)
    assert pl.sources.on_air == "playlist" and sid not in [c.id for c in sim.engine._lives]


def test_relay_ready_while_data_flows(env, monkeypatch):
    db, repo, settings, f, pid, _ = env
    sim = make(Sim(repo, settings))
    pl = sim.planner
    pl.call(pl.cmd_play)
    sid = add_live(repo, "Nachrichten-Relay", kind="relay", url="http://example.org/news.mp3",
                   ready_mode="connection", buffer_s=1.0)
    sim.advance(0.2)
    assert pl.sources.on_air == "playlist"            # noch keine Daten
    advance_fed(sim, sid, 1.5)
    assert pl.sources.on_air == sid
    import funkpult.core.sourcemgr as sm
    monkeypatch.setattr(sm, "STALL_S", 0.0)          # Daten bleiben aus -> nicht mehr bereit
    sim.advance(0.3)
    assert pl.sources.on_air == "playlist"


def test_schedule_below_live_waits_then_plays(env):
    """Zeitplan unter Live: Ereignis wartet, bis die Live-Quelle endet, und kommt dann sofort."""
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], name="Nachrichten")
    sim = make(Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 52)))
    pl = sim.planner
    sid = add_live(repo, ready_mode="manual", fade_s=0.1)
    repo.order_sources([sid, "zeitplan", "playlist"])
    pl.call(pl.cmd_play)
    advance_fed(sim, sid, 1.0)
    assert pl.sources.on_air == sid
    advance_fed(sim, sid, 8.0)                         # 11:00 vergeht während Live
    runs = repo.event_runs(5)
    assert runs[0]["status"] == "wartet" and "Live" in runs[0]["detail"], [(r["status"], r["detail"]) for r in runs]
    repo.set_source_enabled(sid, False)
    sim.advance(0.5)
    assert pl.sources.on_air in ("playlist", "zeitplan") and not sim.engine.snapshot.held
    assert sim.playing == "J.wav"                      # direkt nach der Rückkehr


def test_schedule_above_live_interrupts(env):
    """Zeitplan über Live: Nachrichten unterbrechen die Live-Sendung, danach geht Live weiter."""
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], name="Nachrichten")
    sim = make(Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 52)))
    pl = sim.planner
    sid = add_live(repo, ready_mode="manual", fade_s=0.1)
    repo.order_sources(["zeitplan", sid, "playlist"])
    pl.call(pl.cmd_play)
    advance_fed(sim, sid, 1.0)
    assert pl.sources.on_air == sid
    until(sim, sid, "11:00:00")
    advance_fed(sim, sid, 0.3)
    assert pl.sources.on_air == "zeitplan" and not sim.engine.snapshot.held
    assert sim.playing == "J.wav"
    until(sim, sid, "11:00:02")                        # Jingle (1 s) vorbei -> wieder Live
    assert pl.sources.on_air == sid


def test_command_source_on_off(env):
    db, repo, settings, f, pid, _ = env
    sid = add_live(repo, ready_mode="manual")
    repo.set_source_enabled(sid, False)
    ev(repo, [{"type": "command", "command": "source_on", "value": "Studio"}], name="Live an")
    sim = make(Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59)))
    sim.advance(1.5)
    assert repo.source(sid)["enabled"] is True




def test_relay_capture_decodes_and_reconnects(tmp_path):
    """Echter ffmpeg-Relay-Empfang (lokale Datei statt URL): Daten kommen in Echtzeit, Ende -> neu verbinden."""
    import time
    from conftest import make_tone
    from funkpult.core.engine import LiveChannel
    from funkpult.core.sources import RelayCapture
    p = make_tone(tmp_path / "relay.mp3", 1.0)
    ch = LiveChannel("r", SR, target_s=0.2, max_s=2.0)
    cap = RelayCapture(ch, p)
    try:
        t0 = time.time()
        while ch.ring.available() < SR * 0.3 and time.time() - t0 < 10:
            time.sleep(0.05)
        assert ch.ring.available() >= SR * 0.3 and time.time() - t0 < 5
        while cap.connected and time.time() - t0 < 10:       # Datei zu Ende -> getrennt, Versuch läuft
            time.sleep(0.05)
        assert not cap.connected and cap.alive
    finally:
        cap.close()


def test_input_capture_opens_in_background(monkeypatch):
    """Ein hängendes Audiogerät (z. B. offene Mikrofon-Freigabe) darf den Planer nicht aufhalten."""
    import sys
    import threading
    import time
    import types

    from funkpult.core import sources as srcmod
    from funkpult.core.engine import LiveChannel

    release = threading.Event()
    streams = []

    class FakeStream:
        def __init__(self, **kw):
            release.wait(5)                   # Treiber hängt, bis wir ihn freigeben
            self.active = False
            self.closed = False
            streams.append(self)

        def start(self):
            self.active = True

        def stop(self):
            self.active = False

        def close(self):
            self.closed = True

    fake = types.SimpleNamespace(InputStream=FakeStream,
                                 query_devices=lambda *a, **k: {"max_input_channels": 2})
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr("funkpult.core.output.input_device_index", lambda name: None)
    ch = LiveChannel("mic", SR)
    t0 = time.monotonic()
    cap = srcmod.InputCapture(ch, "", [1, 2], open_timeout=0.3)
    assert time.monotonic() - t0 < 0.2                  # kehrt sofort zurück
    assert cap.opening and cap.alive
    time.sleep(0.4)
    assert not cap.alive and "öffnet nicht" in cap.error   # dauert zu lange -> als Fehler sichtbar
    release.set()
    for _ in range(100):
        if not cap.opening:
            break
        time.sleep(0.02)
    assert cap.alive and streams[0].active
    cap.close()
    assert streams[0].closed
    # Schließen, während noch geöffnet wird: Gerät wird danach sofort wieder freigegeben
    release.clear()
    cap2 = srcmod.InputCapture(ch, "", [1, 2])
    cap2.close()
    release.set()
    for _ in range(100):
        if not cap2.opening:
            break
        time.sleep(0.02)
    assert streams[1].closed and cap2.stream is None


def test_channel_choices_for_focusrite_and_dante():
    from funkpult.ui.sources import channel_choices, channel_label, parse_channels
    assert channel_choices(2) == ["1+2 (Stereo)", "1 (Mono)", "2 (Mono)"]             # z. B. Scarlett 2i2
    assert channel_choices(1) == ["1 (Mono)"]
    dante = channel_choices(64)                                                         # Dante Virtual Soundcard
    assert "63+64 (Stereo)" in dante and "17 (Mono)" in dante and len(dante) == 32 + 64
    assert parse_channels("3+4 (Stereo)") == [3, 4] and parse_channels("1 (Mono)") == [1]
    assert parse_channels("1, 2") == [1, 2] and parse_channels("") == []
    assert channel_label([5, 6]) == "5+6 (Stereo)" and channel_label([1]) == "1 (Mono)"


def test_device_rescan_api(core, client, monkeypatch):
    """„Neu suchen“: später angesteckte Soundkarte wird gefunden, ohne das Audio anzufassen; der Kern meldet,
    dass er sie erst nach einem Neustart öffnen kann."""
    from funkpult.core import output
    fresh = {"inputs": [{"index": 3, "name": "Scarlett 2i2 USB  [Core Audio]", "channels": 2}], "outputs": []}
    monkeypatch.setattr(output, "fresh_device_lists", lambda timeout=15.0: fresh)
    r = client.get("/devices/rescan")
    assert r["restart_needed"] is True and r["new"] == ["Scarlett 2i2 USB  [Core Audio]"]
    assert r["inputs"][0]["channels"] == 2 and r["error"] == ""

    def broken(timeout=15.0):
        raise RuntimeError("PortAudio kaputt")
    monkeypatch.setattr(output, "fresh_device_lists", broken)
    r = client.get("/devices/rescan")
    assert r["restart_needed"] is False and "PortAudio kaputt" in r["error"]


def test_fresh_device_lists_runs_separate_process():
    from funkpult.core.output import fresh_device_lists
    r = fresh_device_lists()
    assert isinstance(r["inputs"], list) and isinstance(r["outputs"], list)


from test_core_api import client, core  # noqa: E402,F401  (Fixtures)
