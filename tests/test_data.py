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
