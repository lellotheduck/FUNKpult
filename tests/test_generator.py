"""Generator nach PDF 9.9 (GEN-01 … GEN-08) und Interpreten-Erkennung."""
import json
from collections import Counter
from datetime import datetime, timedelta


from funkpult.core.generator import Generator, artist_keys, title_key

START = datetime(2026, 12, 3, 8, 0)


def lib(repo, tmp_path, n=500, artists=80, dur=200, genre_fn=None, ftype="music", prefix="t"):
    ids = []
    for i in range(n):
        p = tmp_path / f"{prefix}{i:04d}.mp3"
        p.write_bytes(b"")
        t = repo.ensure_track(str(p), {"title": f"Song {i}", "artist": f"Artist {i % artists}",
                                       "album": f"Album {i % (artists * 2)}", "duration_ms": dur * 1000,
                                       "file_type": ftype})
        extra = {"genre": genre_fn(i)} if genre_fn else {}
        repo.update_track_meta(t["id"], {"file_type": ftype, **extra})
        ids.append(t["id"])
    return ids


def preset(repo, rotation, target=None, **settings):
    return repo.preset(repo.save_preset({"name": f"P{len(repo.presets())}", "rotation": rotation,
                                         "target_minutes": target, "settings": settings}))


def cat(repo, **kw):
    return repo.save_category({"name": kw.pop("name", "Musik"), "source": kw.pop("source", {"kind": "type",
                                                                                         "file_type": "music"}), **kw})


def test_gen01_target_duration(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path)
    c = cat(repo)
    r = Generator(repo).generate(preset(repo, [{"category_id": c, "amount": 1}], target=480), START, seed=1)
    assert 480 * 60 <= r.duration_s <= 480 * 60 + 200          # 8 h ± ein Titel
    assert not r.error


def test_gen02_artist_separation(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path)
    c = cat(repo)
    r = Generator(repo).generate(preset(repo, [{"category_id": c, "amount": 1}], target=480, artist_min=60),
                                 START, seed=2)
    last = {}
    for it in r.items:
        a = it["track"]["artist"]
        if a in last:
            assert (it["at"] - last[a]).total_seconds() >= 60 * 60
        last[a] = it["at"]


def test_gen03_too_strict_relaxes_with_log(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path, n=20, artists=20)
    c = cat(repo)
    r = Generator(repo).generate(preset(repo, [{"category_id": c, "amount": 1}], target=480, track_min=24 * 60),
                                 START, seed=3)
    assert r.duration_s >= 480 * 60                             # Playlist trotzdem voll
    assert any("gelockert" in line for line in r.log)


def test_gen04_dayparting(store, tmp_path):
    db, repo, settings = store
    ids = lib(repo, tmp_path, n=50)
    night = ids[0]
    repo.update_track_meta(night, {"daypart": json.dumps({str(d): [20, 21, 22] for d in range(7)})})
    c = cat(repo)
    r = Generator(repo).generate(preset(repo, [{"category_id": c, "amount": 1}], target=600, track_min=0,
                                        artist_min=0, album_min=0, title_min=0), START, seed=4)
    assert all(it["track"]["id"] != night for it in r.items)  # 08:00–18:00: nie
    small = cat(repo, name="Klein", source={"kind": "tracks", "ids": [night, ids[1]]})
    r2 = Generator(repo).generate(preset(repo, [{"category_id": small, "amount": 1}], target=30, track_min=0,
                                         artist_min=0, album_min=0, title_min=0),
                                  START.replace(hour=20), seed=4)
    assert any(it["track"]["id"] == night for it in r2.items)   # 20–23 Uhr: kommt vor


def test_gen05_priority_ratio(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path, n=40, artists=40, genre_fn=lambda i: "A" if i % 2 == 0 else "B")
    c = cat(repo, base_priority=50, priority_rules=[{"field": "genre", "op": "=", "value": "A", "delta": 30},
                                                    {"field": "genre", "op": "=", "value": "B", "delta": -30}])
    p = preset(repo, [{"category_id": c, "amount": 1000}], track_min=0, artist_min=0, album_min=0, title_min=0,
               not_same_time_yesterday=False, aging_bonus=False)
    r = Generator(repo).generate(p, START, seed=5)
    genres = Counter(it["track"]["genre"] for it in r.items)
    assert 3.0 < genres["A"] / genres["B"] < 5.5                # etwa 4:1


def test_gen06_in_order_advances_each_generation(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path, n=5, prefix="folge")
    c = cat(repo, selection="in_order", name="Serie")
    p = preset(repo, [{"category_id": c, "amount": 1}])
    a = Generator(repo).generate(p, START)
    b = Generator(repo).generate(p, START)
    assert a.items[0]["track"]["path"].endswith("folge0000.mp3")
    assert b.items[0]["track"]["path"].endswith("folge0001.mp3")


def test_gen07_rotation_units_only_once_and_outro(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path, n=100)
    lib(repo, tmp_path, n=5, dur=10, ftype="jingle", prefix="id")
    m = cat(repo)
    j = cat(repo, name="IDs", source={"kind": "type", "file_type": "jingle"}, ignore_norepeat=True)
    rot = [{"category_id": j, "amount": 1, "only_once": True}, {"category_id": m, "amount": 10, "unit": "minutes"},
           {"category_id": j, "amount": 1}, {"category_id": m, "amount": 1, "outro": True}]
    r = Generator(repo).generate(preset(repo, rot, target=60), START, seed=7)
    cats = [it["category"] for it in r.items]
    assert cats[0] == "IDs" and cats[-1] == "Musik"           # „nur einmal“ vorn, Outro hinten
    # danach: 10 Min. Musik (= 3 Titel à 200 s), dann eine ID, usw.
    body = cats[1:-1]
    blocks = "".join("M" if c == "Musik" else "I" for c in body).split("I")
    assert all(b == "MMM" for b in blocks if b) and body.count("IDs") >= 4
    assert r.items[-1]["at"] - r.items[0]["at"] >= timedelta(minutes=60)


def test_gen08_seed_reproducible(store, tmp_path):
    db, repo, settings = store
    lib(repo, tmp_path)
    c = cat(repo)
    p = preset(repo, [{"category_id": c, "amount": 1}], target=120)
    a = [i["track"]["id"] for i in Generator(repo).generate(p, START, seed=42).items]
    b = [i["track"]["id"] for i in Generator(repo).generate(p, START, seed=42).items]
    c2 = [i["track"]["id"] for i in Generator(repo).generate(p, START, seed=43).items]
    assert a == b and a != c2


def test_history_and_planned_are_respected(store, tmp_path):
    db, repo, settings = store
    ids = lib(repo, tmp_path, n=30, artists=30)
    played = repo.track(ids[0])
    repo.history_start(track=played, kind="track", source="playlist", title=played["title"],
                       artist=played["artist"], path=played["path"], event_id=None,
                       aired_at=(START - timedelta(minutes=10)).astimezone().isoformat())
    planned = [(repo.track(ids[1]), START + timedelta(minutes=5))]
    c = cat(repo)
    r = Generator(repo).generate(preset(repo, [{"category_id": c, "amount": 1}], target=60), START, seed=9,
                                 planned=planned)
    got = [i["track"]["id"] for i in r.items]
    assert ids[0] not in got and ids[1] not in got           # gerade gelaufen / schon eingeplant


def test_artist_keys_and_related():
    assert artist_keys("Calvin Harris feat. Rihanna") == {"calvin harris", "rihanna"}
    assert artist_keys("A ft. B, C") == {"a", "b", "c"}
    assert artist_keys("The Beatles") == {"beatles"}
    assert artist_keys("Simon & Garfunkel") == {"simon garfunkel"}
    assert artist_keys("Simon & Garfunkel", split_ampersand=True) == {"simon", "garfunkel"}
    assert artist_keys("Beyoncé") == {"beyonce"}
    assert title_key("Song (Radio Edit)") == title_key("Song") == title_key("Song - Club Remix")


def test_feat_partner_is_blocked(store, tmp_path):
    db, repo, settings = store
    for i, a in enumerate(["Rihanna", "Calvin Harris feat. Rihanna", "Other 1", "Other 2", "Other 3"]):
        p = tmp_path / f"f{i}.mp3"
        p.write_bytes(b"")
        repo.ensure_track(str(p), {"title": f"S{i}", "artist": a, "duration_ms": 200000, "file_type": "music"})
    c = cat(repo)
    r = Generator(repo).generate(preset(repo, [{"category_id": c, "amount": 1}], target=20, artist_min=60,
                                        track_min=0), START, seed=1)
    arts = [i["track"]["artist"] for i in r.items[:5]]
    assert not ("Rihanna" in arts and "Calvin Harris feat. Rihanna" in arts and
                abs(arts.index("Rihanna") - arts.index("Calvin Harris feat. Rihanna")) < 3
                and not any("gelockert" in x for x in r.log))


def test_similar_spelling_is_same_artist_but_numbers_differ(store, tmp_path):
    db, repo, settings = store
    g = Generator(repo)
    g.generate({"name": "x", "rotation": []})                 # Grundeinstellungen laden
    g._groups, g._buckets, g._related, g._threshold = {}, __import__("collections").defaultdict(list), {}, 0.92
    assert g._group("herbert groenemeyer") == g._group("herbert gronemeyer")
    assert g._group("artist 1") != g._group("artist 10")
    assert g._group("abba") != g._group("abbas")


def test_speed_large_library(store, tmp_path):
    """24 h aus 3000 Titeln muss in wenigen Sekunden gehen (läuft im Planer-Takt bzw. per Schnittstelle)."""
    import time
    db, repo, settings = store
    with db.tx() as c:
        for i in range(3000):
            p = tmp_path / f"x{i}.mp3"
            p.write_bytes(b"")
            c.execute("INSERT INTO tracks(id, path, title, artist, album, duration_ms, file_type, status, added_at,"
                      " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (f"id{i}", str(p), f"Song {i}", f"Künstler {i % 400}", f"Album {i % 900}", 200000, "music",
                       "ok", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
    c = cat(repo)
    t0 = time.time()
    r = Generator(repo, crossfade_s=3).generate(preset(repo, [{"category_id": c, "amount": 1}], target=1440),
                                                START, seed=1)
    took = time.time() - t0
    assert r.duration_s >= 1440 * 60 and took < 10, f"{took:.1f} s"
