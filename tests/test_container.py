"""Container (S-2): mehrere Playlist-Einträge als untrennbarer Block."""
from datetime import datetime

import pytest

from test_events import env, ev, marker, names  # noqa: F401  (Fixture)
from test_planner import Sim


def ids_by_name(repo, pid):
    return {i["path"].rsplit("/", 1)[-1][:-4]: i["id"] for i in repo.items(pid) if i.get("path")}


def add(repo, pid, f, key, position=None):
    return repo.add_items(pid, [repo.ensure_track(f[key])["id"]], position)[0]


def test_repo_container_stays_together(env):
    db, repo, settings, f, pid, _ = env
    add(repo, pid, f, "J")
    add(repo, pid, f, "K")                                           # A B C J K
    n = ids_by_name(repo, pid)
    cid = repo.make_container(pid, [n["A"], n["J"]], "Werbung")      # rückt zusammen: A J B C K
    assert names(repo, pid) == ["A.wav", "J.wav", "B.wav", "C.wav", "K.wav"]
    items = repo.items(pid)
    assert [i["container_id"] == cid for i in items] == [True, True, False, False, False]
    assert items[0]["container_name"] == "Werbung"
    add(repo, pid, f, "N", position=1)                               # mitten hinein -> dahinter
    assert names(repo, pid)[:3] == ["A.wav", "J.wav", "N.wav"]
    repo.move_items(pid, [n["J"]], 5)                                # ein Mitglied verschieben -> ganzer Block
    order = names(repo, pid)
    assert order.index("J.wav") == order.index("A.wav") + 1
    repo.move_items(pid, [n["K"]], 1)                                # Ziel mitten im Block -> dahinter
    order = names(repo, pid)
    assert order.index("J.wav") == order.index("A.wav") + 1
    for _ in range(5):                                               # Mischen lässt den Block heil
        repo.shuffle_items(pid)
        order = names(repo, pid)
        assert order.index("J.wav") == order.index("A.wav") + 1
    with pytest.raises(ValueError):
        repo.make_container(pid, [n["B"]], "zu wenig")
    m = marker(repo, pid, 0, "12:00:00", "soft")
    with pytest.raises(ValueError):
        repo.make_container(pid, [m, n["B"]], "mit Marke")
    repo.remove_items(pid, [n["J"]])                                 # nur noch ein Eintrag -> kein Container
    assert all(i["container_id"] is None for i in repo.items(pid))


def _ab_container_k(env):
    """Playlist: A [B C] K N – B und C bilden einen Container."""
    db, repo, settings, f, pid, _ = env
    add(repo, pid, f, "K")
    add(repo, pid, f, "N")
    n = ids_by_name(repo, pid)
    repo.make_container(pid, [n["B"], n["C"]], "Block")
    return n


def test_soft_marker_waits_for_whole_container(env):
    db, repo, settings, f, pid, _ = env
    n = _ab_container_k(env)
    marker(repo, pid, 4, "11:00:01", "soft")                         # A [B C] K [weich 11:00:01] N
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play, n["B"])
    sim.advance(3.5)
    assert sim.playing == "C.wav"                                    # Marke fällig, aber Container läuft weiter
    sim.advance(3.2)
    assert sim.playing == "N.wav" and "K.wav" not in sim.tracks      # danach hinter die Marke


def test_event_after_track_waits_for_container_end(env):
    db, repo, settings, f, pid, _ = env
    n = _ab_container_k(env)
    ev(repo, [{"type": "file", "path": f["J"]}], wait="after_track", name="Jingle")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play, n["B"])
    sim.advance(1.5)
    assert names(repo, pid) == ["A.wav", "B.wav", "C.wav", "J.wav⏰", "K.wav", "N.wav"]
    sim.advance(5.0)
    assert sim.tracks[-3:] == ["B.wav", "C.wav", "J.wav"]


def test_next_skips_whole_container(env):
    db, repo, settings, f, pid, _ = env
    n = _ab_container_k(env)
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 0, 0))
    sim.planner.call(sim.planner.cmd_play, n["B"])
    sim.advance(0.5)
    sim.planner.call(sim.planner.cmd_next)
    sim.advance(0.5)
    assert sim.playing == "K.wav" and "C.wav" not in sim.tracks


def test_container_api(core, client, tmp_path):
    from conftest import make_tone
    from funkpult.client import ClientError
    paths = [make_tone(tmp_path / f"{k}.wav", 0.5) for k in "xyz"]
    client.post("/playlist/items", {"paths": paths})
    items = client.get("/playlist")["items"]
    r = client.post("/playlist/containers", {"ids": [items[0]["id"], items[2]["id"]], "name": "Nachrichten"})
    items = client.get("/playlist")["items"]
    assert [i["container_name"] for i in items] == ["Nachrichten", "Nachrichten", ""]
    assert items[0]["container_id"] == r["container_id"] and items[1]["path"].endswith("z.wav")
    client.patch(f"/playlist/containers/{r['container_id']}", {"name": "News"})
    assert client.get("/playlist")["items"][0]["container_name"] == "News"
    client.delete(f"/playlist/containers/{r['container_id']}")
    assert all(i["container_id"] is None for i in client.get("/playlist")["items"])
    with pytest.raises(ClientError) as e:
        client.post("/playlist/containers", {"ids": [items[0]["id"]]})
    assert e.value.status == 400
    with pytest.raises(ClientError) as e:
        client.delete(f"/playlist/containers/{r['container_id']}")
    assert e.value.status == 404


from test_core_api import client, core  # noqa: E402,F401  (Fixtures)
