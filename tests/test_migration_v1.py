"""Phase 5: Übernahme aus Funkpult 1.0.x von Anfang bis Ende.

Eine config.json, wie sie 1.0.4 schreibt (funkpult.py `_save_config` auf main), liegt im Datenordner.
Der neue Kern startet zum ersten Mal, legt die Datenbank mit allen Migrationen an, übernimmt Playlist,
Einstellungen und den Stunden-Jingle – und sendet.
"""
import json
import time

from conftest import make_tone


def wait_for(cond, timeout=8.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_v1_config_to_running_core(data_dir, tmp_path):
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.data.db import SCHEMA_VERSION
    from funkpult.ui.wizard import should_show

    music = [make_tone(tmp_path / f"{n}.wav", 2.0, f) for n, f in (("Erster Song", 440), ("Zweiter Song", 550))]
    jingle = make_tone(tmp_path / "Stationsjingle.wav", 1.0, 880)
    cfg = {                                       # genau die Schlüssel von 1.0.4
        "device": "(Standard-Ausgabegerät)",
        "samplerate": 44100,
        "volume": 85.0,                           # DoubleVar in 1.0.x
        "crossfade": 1.5,
        "loop": True,
        "nowplaying_file": str(tmp_path / "np.txt"),
        "monitor": "(aus)",
        "jingle": {"file": jingle, "enabled": True, "interval": "stündlich", "minute": 0, "from": 6, "to": 22,
                   "fade_out": 3.0, "fade_in": 3.0, "resume": "Stelle", "when": "genau zur Uhrzeit",
                   "max_wait": 15},
        "monitor_volume": 70.0,
        "geometry": "1100x760+40+40",
        "playlist": music + [str(tmp_path / "gelöscht.mp3")],
    }
    cfg_path = data_dir / "config.json"
    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    original = cfg_path.read_bytes()

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    try:
        c = CoreClient(port=core.api.port)
        st = c.get("/status")
        rep = st["import_report"]
        assert rep["status"] == "ok" and rep["titel"] == 3 and rep["ereignisse"] == 1
        assert rep["fehlend"] == [str(tmp_path / "gelöscht.mp3")] and "einstellungen_fehler" not in rep
        assert core.db.version() == SCHEMA_VERSION

        s = c.get("/settings")["values"]
        assert s["audio.volume"] == 85 and s["audio.monitor_volume"] == 70 and s["playback.crossfade"] == 1.5
        assert s["audio.device"] == "" and s["audio.monitor_device"] == "" and s["playback.loop"] is True
        assert s["nowplaying.file"] == str(tmp_path / "np.txt")

        items = c.get("/playlist")["items"]
        assert [i["display"] for i in items] == ["Erster Song", "Zweiter Song", "gelöscht"]
        assert items[2]["status"] == "missing"

        ev = c.get("/events")["events"]
        assert len(ev) == 1 and ev[0]["name"] == "Stunden-Jingle" and ev[0]["enabled"]
        assert ev[0]["trigger"] == {"type": "interval", "interval_min": 60, "minute": 0, "from_hour": 6, "to_hour": 22}
        assert ev[0]["actions"][0]["path"] == jingle

        # sendet: erster Titel läuft, Titel-Datei wird geschrieben, Sendeprotokoll füllt sich
        c.post("/player/play")
        assert wait_for(lambda: (c.get("/status")["player"]["current"] or {}).get("display") == "Erster Song")
        assert wait_for(lambda: (tmp_path / "np.txt").exists()
                        and "Erster Song" in (tmp_path / "np.txt").read_text(encoding="utf-8"))
        assert wait_for(lambda: any(h["path_snapshot"] == music[0] for h in c.get("/history")["entries"]))

        # der Assistent drängt sich nach einer Übernahme nicht auf
        assert not should_show(st, s, len(items))
        assert cfg_path.read_bytes() == original        # 1.0.x bleibt unverändert nutzbar
    finally:
        core.shutdown()

    # zweiter Start: nichts doppelt übernommen
    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    try:
        c = CoreClient(port=core.api.port)
        assert c.get("/status")["import_report"] is None
        assert len(c.get("/playlist")["items"]) == 3 and len(c.get("/events")["events"]) == 1
    finally:
        core.shutdown()


def test_v1_bad_value_does_not_drop_other_settings(store, data_dir):
    db, repo, settings = store
    from funkpult.data.import_v1 import import_v1
    p = data_dir / "config.json"
    p.write_text(json.dumps({"samplerate": "viel", "volume": 60, "crossfade": 2}), encoding="utf-8")
    rep = import_v1(db, repo, settings, str(p))
    assert "audio.samplerate" in rep["einstellungen_fehler"]
    assert settings.get("audio.volume") == 60 and settings.get("playback.crossfade") == 2.0
