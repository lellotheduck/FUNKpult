import os
import shutil
import subprocess

from conftest import make_tone


def _retag(path, title):
    """Gleiche Audiodaten, anderer Tag (neue Datei über ffmpeg, Audio wird nur kopiert)."""
    from funkpult.core.media import FFMPEG
    tmp = path + ".tmp.mp3"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", path, "-c", "copy", "-metadata", f"title={title}", tmp],
                   check=True)
    os.replace(tmp, path)


def test_hash_ignores_tags(tmp_path):
    from funkpult.core.library import content_hash
    a = make_tone(tmp_path / "a.mp3", 1.0)
    h1 = content_hash(a)
    _retag(a, "Ganz anderer Titel")
    assert content_hash(a) == h1 and h1.startswith("a:")
    b = make_tone(tmp_path / "b.mp3", 1.0, freq=550)
    assert content_hash(b) != h1


def test_scan_new_moved_missing(store, tmp_path):
    db, repo, settings = store
    from funkpult.core.library import LibraryService
    lib = tmp_path / "Musik"
    (lib / "Rock").mkdir(parents=True)
    a = make_tone(lib / "Rock" / "eins.mp3", 1.0, 440)
    make_tone(lib / "zwei.mp3", 1.0, 660)
    rid = repo.add_root(str(lib), "music")
    svc = LibraryService(repo)
    p = svc.scan_all()
    assert p["new"] == 2 and p["checked"] == 2
    t = repo.track_by_path(a)
    assert t["content_hash"] and t["root_id"] == rid and t["duration_ms"]
    # Abspielzähler + Playlist hängen an der ID
    pid = repo.main_playlist_id(settings)
    repo.add_items(pid, [t["id"]])
    repo.mark_played(t["id"], "2026-12-02T10:00:00+00:00")
    # Umbenennen + in anderen Ordner verschieben + neu taggen
    (lib / "Pop").mkdir()
    newp = str(lib / "Pop" / "umbenannt.mp3")
    shutil.move(a, newp)
    _retag(newp, "Neuer Tag")
    p = svc.scan_all()
    assert p["moved"] == 1 and p["new"] == 0
    t2 = repo.track(t["id"])
    assert t2["path"] == newp and t2["play_count"] == 1 and t2["status"] == "ok"
    assert repo.items(pid)[0]["path"] == newp
    # Löschen -> fehlend
    os.remove(newp)
    p = svc.scan_all()
    assert p["missing"] == 1 and repo.track(t["id"])["status"] == "missing"
    # unverändert: kein erneutes Hashen
    p = svc.scan_all()
    assert p["new"] == 0 and p["checked"] == 1


def test_scan_type_from_folder(store, tmp_path):
    db, repo, settings = store
    from funkpult.core.library import LibraryService
    j = tmp_path / "Jingles"
    j.mkdir()
    make_tone(j / "id.wav", 0.5)
    repo.add_root(str(j), "jingle")
    LibraryService(repo).scan_all()
    rows, total = repo.search_tracks(file_type="jingle")
    assert total == 1


def test_tags_genre_year_and_one_time_refresh(store, tmp_path):
    """Genre/Jahr werden gelesen; Bestände aus E2 werden einmalig nachgelesen, ohne Änderungen zu überschreiben."""
    db, repo, settings = store
    from funkpult.core.library import TAGS_VERSION, LibraryService
    from funkpult.core.media import FFMPEG, read_metadata
    a = make_tone(tmp_path / "a.wav", 1.0)
    p = str(tmp_path / "a.mp3")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", a, "-metadata", "genre=Schlager", "-metadata",
                    "date=1987-05-01", "-metadata", "composer=Ralph", "-metadata", "title=Tag-Titel", p], check=True)
    os.remove(a)
    m = read_metadata(p)
    assert m["genre"] == "Schlager" and m["year"] == 1987 and m["composer"] == "Ralph"
    rid = repo.add_root(str(tmp_path), "music")
    svc = LibraryService(repo)
    svc.scan_all()
    t = repo.track_by_path(p)
    assert t["genre"] == "Schlager" and t["tags_version"] == TAGS_VERSION
    # Zustand wie nach E2: Tags fehlen, Titel von Hand geändert
    repo.update_track_meta(t["id"], {"genre": "", "year": None, "title": "Von Hand", "tags_version": 0})
    svc.scan_all()
    t = repo.track(t["id"])
    assert t["genre"] == "Schlager" and t["year"] == 1987 and t["title"] == "Von Hand"
    assert t["tags_version"] == TAGS_VERSION and t["root_id"] == rid
