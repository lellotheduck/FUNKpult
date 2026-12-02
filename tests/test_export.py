"""Export/Import des Senders als ZIP (S-9): Umzug auf einen anderen Mac mit anderem Benutzerordner."""
import json
import os
import zipfile

import pytest

from conftest import make_tone


def test_export_import_roundtrip_with_path_remap(store, data_dir, tmp_path, monkeypatch):
    db, repo, settings = store
    from funkpult.data import export as ex
    old_home = tmp_path / "Users" / "alt"
    music = old_home / "Music"
    music.mkdir(parents=True)
    song = make_tone(music / "lied.wav", 0.5)
    (tmp_path / "jingles").mkdir()
    jingle = make_tone(tmp_path / "jingles" / "id.wav", 0.3)
    pid = repo.main_playlist_id(settings)
    repo.add_items(pid, [repo.ensure_track(song)["id"]])
    repo.add_root(str(music), "music")
    repo.save_cart_button({"page_id": "seite1", "slot": 0, "label": "ID", "path": jingle})
    repo.save_event({"name": "News", "trigger": {"type": "schedule", "times": ["12:00"]},
                     "actions": [{"type": "folder_random", "path": str(music)}], "insert_rule": {}})
    settings.update({"emergency.folder": str(music)})
    monkeypatch.setenv("HOME", str(old_home))
    out = ex.export_zip(db, str(tmp_path / "sender.zip"), include_media=True)
    assert out["media"] == 1 and out["counts"]["tracks"] == 1 and out["counts"]["cart_buttons"] == 1
    with zipfile.ZipFile(out["file"]) as z:
        m = json.loads(z.read("manifest.json"))
        assert m["home"] == str(old_home) and any(n.startswith("media/") for n in z.namelist())

    # „Neuer Mac“: anderer Benutzerordner, Musik dort kopiert, Jingle-Ordner existiert nicht
    new_home = tmp_path / "Users" / "neu"
    (new_home / "Music").mkdir(parents=True)
    os.rename(song, new_home / "Music" / "lied.wav")
    os.remove(jingle)
    monkeypatch.setenv("HOME", str(new_home))
    info = ex.inspect_zip(out["file"])
    assert info["suggested_map"] == [[str(old_home), str(new_home)]] and info["missing_roots"] == []
    res = ex.stage_import(out["file"], media_dir=str(tmp_path / "wiederhergestellt"))
    assert res["media_restored"] == 1 and res["paths_changed"] >= 4
    assert os.path.exists(os.path.join(data_dir, ex.PENDING))
    db.close()
    rep = ex.apply_pending_import()
    assert rep["status"] == "ok" and os.path.exists(rep["backup"])
    from funkpult.data.db import open_database
    from funkpult.data.repo import Repo
    from funkpult.data.settings import Settings
    db2 = open_database()
    r2, s2 = Repo(db2), Settings(db2)
    items = r2.items(r2.main_playlist_id(s2))
    assert items[0]["path"] == str(new_home / "Music" / "lied.wav") and os.path.exists(items[0]["path"])
    assert r2.roots()[0]["path"] == str(new_home / "Music")
    assert r2.events()[0]["actions"][0]["path"] == str(new_home / "Music")
    assert s2.get("emergency.folder") == str(new_home / "Music")
    cart = r2.cart_pages()[0]["buttons"][0]["path"]
    assert cart.startswith(str(tmp_path / "wiederhergestellt")) and os.path.exists(cart)
    db2.close()


def test_import_rejects_foreign_or_newer(store, tmp_path):
    from funkpult.data import export as ex
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("hallo.txt", "x")
    with pytest.raises(ex.ImportError_, match="Keine Funkpult"):
        ex.inspect_zip(str(bad))
    newer = tmp_path / "n.zip"
    with zipfile.ZipFile(newer, "w") as z:
        z.writestr("funkpult.db", b"")
        z.writestr("manifest.json", json.dumps({"app": "Funkpult", "schema": 999}))
    with pytest.raises(ex.ImportError_, match="neueren"):
        ex.inspect_zip(str(newer))
