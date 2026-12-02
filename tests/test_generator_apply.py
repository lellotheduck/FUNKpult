"""Generator in der Sende-Playlist: Vorschau/Übernehmen, Positionen, Zeitplan-Aktion, Auto-Nachfüllen, API."""
from datetime import datetime

import pytest

from conftest import make_tone
from test_events import env, ev, names  # noqa: F401  (Fixture)
from test_planner import Sim


def music(repo, tmp_path, n=8):
    from funkpult.core.media import read_metadata
    ids = []
    for i in range(n):
        p = make_tone(tmp_path / f"m{i}.wav", 2.0, 200 + 40 * i)
        t = repo.ensure_track(p, {"artist": f"Band {chr(65 + i)}", "title": f"Lied {i}"})
        repo.update_track_meta(t["id"], {**read_metadata(p), "artist": f"Band {chr(65 + i)}", "file_type": "music"})
        ids.append(t["id"])
    cid = repo.save_category({"name": "Musik", "source": {"kind": "folder", "path": str(tmp_path)},
                              "filters": {"min_sec": 1.5}})
    return ids, repo.save_preset({"name": "Tag", "rotation": [{"category_id": cid, "amount": 3}],
                                  "settings": {"artist_min": 0, "track_min": 1, "title_min": 0, "album_min": 0}})


def gen_names(repo, pid):
    return [("G" if (i["payload"] or {}).get("generated") else "") + i["path"].rsplit("/", 1)[-1][:-4]
            for i in repo.items(pid)]


def test_preview_then_apply_same_items(env):
    db, repo, settings, f, pid, tmp = env
    ids, preset = music(repo, tmp)
    sim = Sim(repo, settings)
    pl = sim.planner
    prev = pl.call(pl.cmd_generate, "Tag", dry=True, seed=3)
    assert len(prev["items"]) == 3 and prev["token"] and len(repo.items(pid)) == 3   # Vorschau ändert nichts
    out = pl.call(pl.cmd_generate, "", token=prev["token"])
    assert out["added"] == 3
    assert [i["track_id"] for i in repo.items(pid)[3:]] == [i["track_id"] for i in prev["items"]]
    with pytest.raises(ValueError, match="abgelaufen"):
        pl.call(pl.cmd_generate, "", token=prev["token"])                            # nur einmal verwendbar


def test_positions_after_current_and_replace(env):
    db, repo, settings, f, pid, tmp = env
    music(repo, tmp)
    sim = Sim(repo, settings)
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(1.0)                                    # A läuft
    pl.call(pl.cmd_generate, "Tag", "after_current", seed=1)
    n = gen_names(repo, pid)
    assert n[0] == "A" and all(x.startswith("G") for x in n[1:4]) and n[4:] == ["B", "C"]
    pl.call(pl.cmd_generate, "Tag", "replace", seed=2)
    n = gen_names(repo, pid)
    assert n[0] == "A" and len(n) == 4 and all(x.startswith("G") for x in n[1:])
    sim.advance(6.0)                                    # danach läuft Generiertes ganz normal
    assert sim.playing.startswith("m")


def test_generated_timeline_respects_planned_titles(env):
    db, repo, settings, f, pid, tmp = env
    ids, _ = music(repo, tmp, n=4)
    repo.save_preset({**repo.preset("Tag"), "settings": {"artist_min": 0, "track_min": 60, "title_min": 0,
                                                          "album_min": 0, "not_same_time_yesterday": False}})
    pl = Sim(repo, settings).planner
    pl.call(pl.cmd_generate, "Tag", seed=1)
    first = [i["track_id"] for i in repo.items(pid)[3:]]
    pl.call(pl.cmd_generate, "Tag", target_minutes=None, seed=1)
    second = [i["track_id"] for i in repo.items(pid)[6:]]
    assert set(first).isdisjoint(second[:1])            # schon eingeplante Titel werden nicht gleich wiederholt


def test_schedule_action_generate(env):
    db, repo, settings, f, pid, tmp = env
    music(repo, tmp)
    ev(repo, [{"type": "generate", "preset": "Tag", "placement": "append"}], name="Generator")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.advance(2.0)                                    # gestoppt – Generator läuft trotzdem (wie Befehle)
    assert sum(1 for x in gen_names(repo, pid) if x.startswith("G")) == 3
    assert repo.event_runs(5)[0]["status"] == "ausgeführt"


def test_autofill_when_playlist_runs_low(env):
    db, repo, settings, f, pid, tmp = env
    _, preset = music(repo, tmp)
    settings.update({"generator.autofill_preset": preset, "generator.autofill_min": 1,
                     "generator.autofill_amount_min": 1})
    sim = Sim(repo, settings)
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(0.5)
    assert len(repo.items(pid)) > 3                     # A+B+C = 12 s < 1 min -> nachgefüllt
    added = len(repo.items(pid))
    sim.advance(2.0)
    assert len(repo.items(pid)) == added                # nicht sofort wieder (Abstand)
    settings.update({"playback.mode": "manual"})
    pl._autofill_next = 0
    sim.advance(0.5)
    assert len(repo.items(pid)) == added                # im Modus Manuell nie



def test_generate_event_runs_while_other_event_plays(env):
    """Generator-/Befehls-Ereignisse spielen kein Audio -> werden nicht von laufenden Ereignissen blockiert."""
    db, repo, settings, f, pid, tmp = env
    music(repo, tmp)
    ev(repo, [{"type": "file", "path": f["A"]}], name="Lang", trigger={"type": "schedule", "times": ["11:00"]})
    ev(repo, [{"type": "generate", "preset": "Tag"}], name="Gen", trigger={"type": "schedule", "times": ["11:00:02"]})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 58))
    pl = sim.planner
    pl.call(pl.cmd_play)
    sim.advance(5.0)
    runs = {(r["event_id"], r["status"]) for r in repo.event_runs(10)}
    gen_id = next(e["id"] for e in repo.events() if e["name"] == "Gen")
    assert (gen_id, "ausgeführt") in runs
    assert sum(1 for x in gen_names(repo, pid) if x.startswith("G")) == 3
