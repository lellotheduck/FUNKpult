"""Ereignisse nach RadioBOSS: Einfügen in die Playlist, Positionen, Befehle, Gruppen, Ablauf."""
from datetime import datetime, timedelta

import pytest

from conftest import make_tone
from test_planner import Sim


@pytest.fixture()
def env(store, tmp_path):
    db, repo, settings = store
    from funkpult.core.media import read_metadata
    f = {k: make_tone(tmp_path / f"{k}.wav", d, 300 + 70 * i) for i, (k, d) in enumerate(
        [("A", 6.0), ("B", 3.0), ("C", 3.0), ("J", 1.0), ("K", 1.0), ("N", 1.0)])}
    pid = repo.main_playlist_id(settings)
    repo.add_items(pid, [repo.ensure_track(f[k])["id"] for k in "ABC"])
    for t in repo.db.query("SELECT id, path FROM tracks"):
        repo.update_track_meta(t["id"], read_metadata(t["path"]))
    settings.update({"playback.crossfade": 0.0, "silence.enabled": False, "playback.loop": False})
    return db, repo, settings, f, pid, tmp_path


def ev(repo, actions, trigger=None, group="", **rule):
    return repo.save_event({"name": rule.pop("name", "Ereignis"), "group_name": group,
                            "trigger": trigger or {"type": "schedule", "times": ["11:00"]},
                            "actions": actions, "insert_rule": rule})


def names(repo, pid):
    return [i["path"].rsplit("/", 1)[-1] + ("⏰" if (i["payload"] or {}).get("run") else "")
            for i in repo.items(pid)]


def test_scheduled_items_visible_then_removed(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], wait="after_track")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 58))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.0)
    assert names(repo, pid) == ["A.wav", "J.wav⏰", "B.wav", "C.wav"]      # in der Playlist sichtbar
    sim.advance(5.0)                                                    # A zu Ende, J gespielt, B läuft
    assert sim.playing == "B.wav"
    assert names(repo, pid) == ["A.wav", "B.wav", "C.wav"]              # nach dem Spielen entfernt
    h = repo.history()
    assert any(x["source"] == "event" and x["path_snapshot"].endswith("J.wav") for x in h)


def test_multiple_actions_and_positions(env):
    db, repo, settings, f, pid, tmp = env
    ev(repo, [{"type": "file", "path": f["J"]}, {"type": "file", "path": f["K"]}], position="end",
       wait="after_track", name="Ende")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.5)
    assert names(repo, pid) == ["A.wav", "B.wav", "C.wav", "J.wav⏰", "K.wav⏰"]


def test_after_scheduled_and_replace_scheduled(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], wait="after_track", name="Eins")
    ev(repo, [{"type": "file", "path": f["K"]}], wait="after_track", position="after_scheduled", name="Zwei",
       trigger={"type": "schedule", "times": ["11:00:01"]})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.0)
    assert names(repo, pid) == ["A.wav", "J.wav⏰", "K.wav⏰", "B.wav", "C.wav"]
    ev(repo, [{"type": "file", "path": f["N"]}], wait="after_track", position="replace_scheduled", name="Drei",
       trigger={"type": "schedule", "times": ["11:00:03"]})
    sim.advance(1.5)
    assert names(repo, pid) == ["A.wav", "N.wav⏰", "B.wav", "C.wav"]


def test_immediate_resume_next_and_timeout_delete(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], wait="immediate", resume="next", fade_out=0.5)
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.2)
    assert sim.playing == "J.wav"
    sim.advance(1.2)
    assert sim.playing == "B.wav"                                       # danach nächster Titel


def test_wait_timeout_delete(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], wait="after_track", max_wait_min=1, on_timeout="delete")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.5)
    assert "J.wav⏰" in names(repo, pid)
    sim.planner.waiting_since -= timedelta(minutes=2)
    sim.advance(0.5)
    assert "J.wav⏰" not in names(repo, pid) and sim.playing == "A.wav"
    assert repo.event_runs()[0]["status"] == "verworfen"


def test_end_at_start(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], wait="immediate", end_at_start=True, fade_out=0.5,
       trigger={"type": "schedule", "times": ["11:00:00"]})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 57))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(2.2)                                                    # 10:59:59.2 – J (1 s) läuft schon
    assert sim.playing == "J.wav"
    sim.advance(0.9)                                                    # J endet ~11:00:00
    assert sim.playing == "A.wav"


def test_folder_random_and_placeholders(env):
    db, repo, settings, f, pid, tmp = env
    news = tmp / "News"
    news.mkdir()
    make_tone(news / "news_20261202_11.wav", 0.5)
    make_tone(news / "news_20261202_10.wav", 0.5, 500)
    ev(repo, [{"type": "file", "path": str(news / "news_?yyyy?mm?dd_?hh.wav")}], wait="after_track")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.5)
    assert "news_20261202_11.wav⏰" in names(repo, pid)                 # Datei der aktuellen Stunde


def test_commands_groups_and_scheduler_switch(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "command", "command": "volume", "value": 40}], name="Leiser")
    ev(repo, [{"type": "file", "path": f["J"]}], group="Werbung", wait="after_track", name="Spot",
       trigger={"type": "schedule", "times": ["11:00:02"]})
    settings.update({"scheduler.disabled_groups": ["Werbung"]})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(4.0)
    assert settings.get("audio.volume") == 40                           # Befehl ausgeführt
    assert "J.wav⏰" not in names(repo, pid)                            # Gruppe ausgeschaltet
    assert repo.event_runs()[0]["status"] in ("ausgeführt",)
    settings.update({"scheduler.disabled_groups": [], "scheduler.enabled": False})
    ev(repo, [{"type": "file", "path": f["K"]}], wait="after_track", name="Aus",
       trigger={"type": "schedule", "times": ["11:00:05"]})
    sim.advance(3.0)
    assert "K.wav⏰" not in names(repo, pid)
    assert any(r["detail"] == "Zeitplan ausgeschaltet" for r in repo.event_runs())


def test_expiry_disables_event(env):
    db, repo, settings, f, pid, _ = env
    eid = ev(repo, [{"type": "file", "path": f["J"]}],
             trigger={"type": "schedule", "times": ["11:00"], "until": "2026-12-01", "expiry_action": "disable"})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 0, 0))
    sim.advance(0.2)
    assert repo.event(eid)["enabled"] is False


def test_skip_if_scheduled_pending(env):
    db, repo, settings, f, pid, _ = env
    ev(repo, [{"type": "file", "path": f["J"]}], wait="after_track", name="Eins")
    ev(repo, [{"type": "file", "path": f["K"]}], wait="after_track", skip_if_scheduled_pending=True, name="Zwei",
       trigger={"type": "schedule", "times": ["11:00:01"]})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.0)
    assert names(repo, pid) == ["A.wav", "J.wav⏰", "B.wav", "C.wav"]


# ------------------------------------------------------------------ Zeitmarken
def marker(repo, pid, position, time, mode, fade=0.5):
    return repo.add_items(pid, [None], position, kind="marker",
                          payloads=[{"time": time, "mode": mode, "fade_out": fade}])[0]


def test_hard_marker_jumps_at_time(env):
    db, repo, settings, f, pid, _ = env
    marker(repo, pid, 2, "11:00:02", "hard")                  # A B [hart 11:00:02] C
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(2.5)
    assert sim.playing == "A.wav"
    sim.advance(1.2)                                          # 11:00:02.7 – Fade + Sprung
    assert sim.playing == "C.wav" and "B.wav" not in sim.tracks


def test_soft_marker_waits_for_track_end(env):
    db, repo, settings, f, pid, _ = env
    marker(repo, pid, 2, "11:00:01", "soft")                  # A B [weich 11:00:01] C
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.0)
    assert sim.playing == "A.wav"                             # A läuft zu Ende
    sim.advance(3.5)
    assert sim.playing == "C.wav" and "B.wav" not in sim.tracks


def test_marker_reached_early_passes_and_fires_once(env):
    db, repo, settings, f, pid, _ = env
    items = repo.items(pid)
    repo.remove_items(pid, [items[0]["id"]])                  # B C
    marker(repo, pid, 1, "11:30:00", "hard")                  # B [hart 11:30] C
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 11, 0, 0))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.5)
    assert sim.playing == "C.wav"                             # zu früh: einfach weiter
    m = [i for i in repo.items(pid) if i["kind"] == "marker"][0]
    repo.update_item_payload(m["id"], {**m["payload"], "time": "11:00:00", "fired": "2026-12-02"})
    repo.bump("playlist")
    sim.planner.call(sim.planner.cmd_play, items[1]["id"])    # zurück auf B (vor der Marke)
    sim.advance(1.0)
    assert sim.playing == "B.wav"                             # heute schon ausgelöst -> kein Sprung
