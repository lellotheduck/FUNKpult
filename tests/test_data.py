import json
import os
import sqlite3

import pytest


def test_schema_and_reopen(store, data_dir):
    db, repo, settings = store
    from funkpult.data.db import SCHEMA_VERSION, open_database
    assert db.version() == SCHEMA_VERSION
    db.close()
    db2 = open_database()  # zweites Öffnen: keine Migration, keine Fehler
    assert db2.version() == SCHEMA_VERSION
    db2.close()


def test_newer_schema_is_refused(data_dir):
    from funkpult.data.db import open_database
    db = open_database()
    db.execute("UPDATE schema_version SET version=999")
    db.close()
    with pytest.raises(RuntimeError, match="neueren Funkpult-Version"):
        open_database()


def test_settings_types_and_persistence(store):
    db, repo, settings = store
    assert settings.get("playback.crossfade") == 3.0
    settings.update({"playback.crossfade": "5", "playback.loop": "nein", "audio.volume": 150}, actor="test")
    assert settings.get("playback.crossfade") == 5.0
    assert settings.get("playback.loop") is False
    assert settings.get("audio.volume") == 100  # begrenzt
    from funkpult.data.settings import Settings, SettingsError
    assert Settings(db).get("playback.crossfade") == 5.0  # sofort gespeichert (C4)
    with pytest.raises(SettingsError):
        settings.update({"gibt.es.nicht": 1})
    with pytest.raises(SettingsError):
        settings.update({"playback.mode": "kaputt"})
    assert db.query("SELECT * FROM audit_log WHERE action='settings.update'")


def test_playlist_order_add_move_remove(store, tmp_path):
    db, repo, settings = store
    pid = repo.main_playlist_id(settings)
    tids = [repo.ensure_track(str(tmp_path / f"{n}.mp3"))["id"] for n in "abcde"]
    repo.add_items(pid, tids)
    names = lambda: [os.path.basename(i["path"])[0] for i in repo.items(pid)]  # noqa: E731
    assert names() == list("abcde")
    items = repo.items(pid)
    repo.move_items(pid, [items[3]["id"], items[4]["id"]], 1)
    assert names() == list("adebc")
    repo.add_items(pid, [tids[0]], position=0)
    assert names() == list("aadebc")
    repo.remove_items(pid, [repo.items(pid)[0]["id"]])
    assert names() == list("adebc")
    assert [i["position"] for i in repo.items(pid)] == [0, 1, 2, 3, 4]
    assert repo.items(pid)[0]["status"] == "missing"


def test_backup_is_consistent(store, data_dir):
    db, repo, settings = store
    from funkpult.data import backup
    settings.update({"playback.crossfade": 7})
    target = backup.backup_now(db)
    c = sqlite3.connect(target)
    assert json.loads(c.execute("SELECT value FROM settings WHERE key='playback.crossfade'").fetchone()[0]) == 7.0
    c.close()
    assert backup.backup_if_due(db) is None  # gerade gesichert


def test_import_v1(store, data_dir, tmp_path):
    db, repo, settings = store
    from funkpult.data.import_v1 import import_v1
    a, b = tmp_path / "eins.mp3", tmp_path / "zwei.mp3"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    jingle = tmp_path / "jingle.wav"
    jingle.write_bytes(b"x")
    cfg = {
        "device": "BlackHole 2ch  [Core Audio]", "samplerate": 48000, "volume": 80,
        "crossfade": 2.5, "loop": False, "nowplaying_file": "/tmp/np.txt",
        "monitor": "(aus)", "monitor_volume": 70,
        "playlist": [str(b), str(a), str(tmp_path / "fehlt.mp3")],
        "jingle": {"file": str(jingle), "enabled": True, "interval": "alle 30 Minuten", "minute": 5,
                   "from": 6, "to": 22, "fade_out": 4.0, "fade_in": 2.0, "resume": "nächster Titel",
                   "when": "nach dem laufenden Titel", "max_wait": 10},
    }
    p = data_dir / "config.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    before = p.read_bytes()

    report = import_v1(db, repo, settings, str(p))
    assert report["titel"] == 3
    assert report["fehlend"] == [str(tmp_path / "fehlt.mp3")]
    assert report["ereignisse"] == 1
    pid = repo.main_playlist_id(settings)
    assert [os.path.basename(i["path"]) for i in repo.items(pid)] == ["zwei.mp3", "eins.mp3", "fehlt.mp3"]
    assert settings.get("audio.samplerate") == 48000
    assert settings.get("playback.loop") is False
    assert settings.get("audio.monitor_device") == ""
    ev = repo.events()[0]
    assert ev["trigger"] == {"type": "interval", "interval_min": 30, "minute": 5, "from_hour": 6, "to_hour": 22}
    assert ev["insert_rule"]["when"] == "after_track"
    assert ev["insert_rule"]["resume"] == "next"
    assert ev["insert_rule"]["max_wait_min"] == 10
    assert p.read_bytes() == before            # alte Datei unverändert
    assert import_v1(db, repo, settings, str(p)) is None  # nur einmal


def test_import_v1_broken_file(store, data_dir):
    db, repo, settings = store
    from funkpult.data.import_v1 import import_v1
    p = data_dir / "config.json"
    p.write_text("{kaputt", encoding="utf-8")
    report = import_v1(db, repo, settings, str(p))
    assert report["status"] == "fehler"   # sichtbar statt stillschweigend leer (C4)


def test_migration_v1_to_v2_keeps_data_and_backs_up(data_dir, monkeypatch, tmp_path):
    import funkpult.data.db as dbmod
    from funkpult.data.repo import Repo
    from funkpult.data.settings import Settings
    full = list(dbmod.MIGRATIONS)
    monkeypatch.setattr(dbmod, "MIGRATIONS", full[:2])
    monkeypatch.setattr(dbmod, "SCHEMA_VERSION", 1)
    db = dbmod.open_database()
    repo, settings = Repo(db), Settings(db)
    pid = repo.main_playlist_id(settings)
    tid = repo.ensure_track(str(tmp_path / "alt.mp3"))["id"]
    # Stand v1 direkt anlegen (der heutige Repo-Code setzt das neueste Schema voraus)
    db.execute("INSERT INTO playlist_items(id, playlist_id, position, kind, track_id, payload, created_at)"
               " VALUES ('alt1', ?, 0, 'track', ?, '{}', '2026-01-01T00:00:00')", (pid, tid))
    db.close()
    monkeypatch.setattr(dbmod, "MIGRATIONS", full)
    monkeypatch.setattr(dbmod, "SCHEMA_VERSION", len(full) - 1)
    db2 = dbmod.open_database()
    assert db2.version() == len(full) - 1
    items = Repo(db2).items(pid)
    assert items[0]["path"].endswith("alt.mp3") and "cue_in_ms" in items[0]
    backups = os.listdir(os.path.join(str(data_dir), "backups"))
    assert any("vor-migration-v1-auf-v" in b for b in backups)
    db2.close()


def test_library_roots_and_search(store, tmp_path):
    db, repo, settings = store
    rid = repo.add_root(str(tmp_path), "jingle")
    t = repo.ensure_track(str(tmp_path / "x.mp3"), {"title": "Morgen", "artist": "Die Band"})
    repo.update_track_meta(t["id"], {"root_id": rid, "file_type": "jingle", "genre": "Pop"})
    rows, total = repo.search_tracks("band morgen")
    assert total == 1 and rows[0]["file_type"] == "jingle"
    assert repo.search_tracks("", file_type="music")[1] == 0
    assert repo.roots()[0]["tracks"] == 1
    repo.remove_root(rid)
    assert repo.track(t["id"])["root_id"] is None      # Titel und Historie bleiben


def test_categories_and_presets_crud(store):
    db, repo, settings = store
    r0 = repo.rev["generator"]
    cid = repo.save_category({"name": "Hits", "source": {"kind": "type", "file_type": "music"},
                              "filters": {"genre": "Pop"}, "priority_rules": [{"field": "year", "op": ">",
                                                                               "value": 2020, "delta": 20}]})
    c = repo.category(cid)
    assert c["filters"] == {"genre": "Pop"} and c["priority_rules"][0]["delta"] == 20
    repo.save_category({**c, "name": "Hits neu"})
    assert [x["name"] for x in repo.categories()] == ["Hits neu"]
    pid = repo.save_preset({"name": "Tag", "rotation": [{"category_id": cid, "amount": 2}], "target_minutes": 60})
    assert repo.preset("Tag")["id"] == pid and repo.preset(pid)["rotation"][0]["amount"] == 2
    repo.set_series_position(cid, 4)
    assert repo.category(cid)["series_position"] == 4
    repo.delete_preset(pid)
    repo.delete_category(cid)
    assert repo.presets() == [] and repo.categories() == []
    assert repo.rev["generator"] > r0


def test_sources_and_cart_crud(store, tmp_path):
    db, repo, settings = store
    assert [s["kind"] for s in repo.sources()] == ["schedule", "playlist"]       # Standard nach Migration
    sid = repo.save_source({"name": "Studio-Mikro", "kind": "input", "config": {"device": "X", "threshold_db": -40}})
    assert [s["id"] for s in repo.sources()][0] == sid                            # neue Quelle oben
    repo.order_sources(["zeitplan", sid])
    assert [s["id"] for s in repo.sources()] == ["zeitplan", sid, "playlist"]
    repo.set_source_enabled(sid, False)
    assert repo.source("Studio-Mikro")["enabled"] is False and repo.source(sid)["config"]["threshold_db"] == -40
    repo.delete_source("playlist")                                                 # eingebaute bleiben
    repo.delete_source(sid)
    assert [s["id"] for s in repo.sources()] == ["zeitplan", "playlist"]
    pages = repo.cart_pages()
    assert pages[0]["name"] == "Seite 1" and pages[0]["buttons"] == []
    b = repo.save_cart_button({"page_id": "seite1", "slot": 3, "label": "Hupe", "path": str(tmp_path / "h.wav")})
    b2 = repo.save_cart_button({"page_id": "seite1", "slot": 3, "label": "Tusch", "path": str(tmp_path / "t.wav")})
    assert b == b2 and repo.cart_button(b)["label"] == "Tusch" and len(repo.cart_pages()[0]["buttons"]) == 1
    p2 = repo.save_cart_page("Comedy")
    repo.save_cart_button({"page_id": p2, "slot": 0, "label": "Lacher", "path": "x.wav"})
    repo.delete_cart_page(p2)
    assert len(repo.cart_pages()) == 1 and len(db.query("SELECT * FROM cart_buttons")) == 1


def test_audit_log_retention(store):
    """Änderungsprotokoll: Einträge älter als die Löschfrist (Standard 365 Tage) werden entfernt."""
    from datetime import datetime, timedelta, timezone
    db, repo, settings = store
    assert settings.get("audit.keep_days") == 365
    old = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat(timespec="milliseconds")
    young = (datetime.now(timezone.utc) - timedelta(days=300)).isoformat(timespec="milliseconds")
    for ts, actor in ((old, "alt"), (young, "jung")):
        db.execute("INSERT INTO audit_log(ts, actor, action, entity, entity_id, detail) VALUES (?,?,?,?,?,?)",
                   (ts, actor, "auth.failed", "user", "", '{"ip": "192.168.1.9"}'))
    db.audit("jetzt", "test")
    assert db.prune_audit(0) == 0                                   # 0 = nie löschen
    assert db.prune_audit(365) == 1
    actors = {r["actor"] for r in db.query("SELECT actor FROM audit_log")}
    assert "alt" not in actors and {"jung", "jetzt"} <= actors
