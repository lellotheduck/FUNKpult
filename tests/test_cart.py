"""Cart Wall (M14) und Overlay-Ereignisse: über die Musik gelegt, Absenkung, Schleife, Protokoll."""
from datetime import datetime

from conftest import make_tone
from test_events import env, ev, names  # noqa: F401  (Fixture)
from test_planner import Sim


def test_cart_button_overlays_and_ducks(env):
    db, repo, settings, f, pid, tmp = env
    b = repo.save_cart_button({"page_id": "seite1", "slot": 0, "label": "Tusch", "path": f["J"], "duck_db": -12})
    sim = Sim(repo, settings)
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(0.5)
    assert pl.cart.status()["preloaded"] == 1                  # vorgeladen
    pos = sim.engine.snapshot.position
    pl.call(pl.cmd_cart_press, b)
    sim.advance(0.5)
    snap = sim.engine.snapshot
    assert snap.overlays and snap.duck < 0.3                   # -12 dB
    assert snap.current["path"].endswith("A.wav") and snap.position > pos + 0.4   # Musik läuft weiter
    assert b in pl.cart.status()["playing"]
    sim.advance(1.0)                                            # Jingle (1 s) zu Ende
    assert not sim.engine.snapshot.overlays and pl.cart.status()["playing"] == {}
    h = [x for x in repo.history() if x["source"] == "cart"]
    assert len(h) == 1 and h[0]["title_snapshot"] == "Tusch" and h[0]["ended_at"]
    assert names(repo, pid) == ["A.wav", "B.wav", "C.wav"]     # Playlist unberührt


def test_cart_loop_and_press_again_stops(env):
    db, repo, settings, f, pid, tmp = env
    b = repo.save_cart_button({"page_id": "seite1", "slot": 1, "label": "Bett", "path": f["K"], "mode": "loop",
                               "duck_db": 0})
    sim = Sim(repo, settings)
    pl = sim.planner
    pl.call(pl.cmd_cart_press, b)
    sim.advance(2.6)                                            # 1-s-Datei läuft in Schleife
    assert b in pl.cart.status()["playing"]
    assert len([x for x in repo.history() if x["source"] == "cart"]) >= 2
    assert sim.engine.snapshot.duck == 1.0                      # 0 dB = nicht absenken
    pl.call(pl.cmd_cart_press, b)                               # nochmal drücken = stopp
    sim.advance(0.6)
    assert pl.cart.status()["playing"] == {} and not sim.engine.snapshot.overlays


def test_overlay_event_plays_over_music(env):
    db, repo, settings, f, pid, tmp = env
    ev(repo, [{"type": "file", "path": f["J"]}, {"type": "file", "path": f["K"]}], name="Verkehr",
       overlay=True, duck_db=-20)
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 58))
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(2.5)
    snap = sim.engine.snapshot
    assert snap.current["path"].endswith("A.wav") and snap.overlays and snap.duck < 0.2
    assert names(repo, pid) == ["A.wav", "B.wav", "C.wav"]     # nichts eingefügt
    sim.advance(2.2)                                            # J, dann K nacheinander
    src = [x["path_snapshot"].rsplit("/", 1)[-1] for x in repo.history() if x["event_id"]]
    assert sorted(src) == ["J.wav", "K.wav"]
    sim.advance(1.0)
    assert not sim.engine.snapshot.overlays and sim.engine.snapshot.duck > 0.9
    assert repo.event_runs(1)[0]["status"] == "gespielt"
