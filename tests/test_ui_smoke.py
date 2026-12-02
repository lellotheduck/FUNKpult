import time

import pytest

from conftest import make_tone


def _tk_available():
    try:
        import tkinter as tk
        r = tk.Tk()
        r.destroy()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _tk_available(), reason="kein Bildschirm für Tk")


def pump(app, seconds):
    t0 = time.time()
    while time.time() - t0 < seconds:
        app.update()
        time.sleep(0.02)


def test_ui_shows_core_state_and_dialogs(data_dir, tmp_path):
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.ui import dialogs
    from funkpult.ui.app import App

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    app = None
    try:
        c = CoreClient(port=core.api.port)
        a = make_tone(tmp_path / "Eins.wav", 3.0)
        c.post("/playlist/items", {"paths": [a]})
        j = make_tone(tmp_path / "Jingle.wav", 0.5)
        c.post("/events", {"name": "Jingle", "trigger": {"interval_min": 60}, "actions": [{"type": "file", "path": j}]})
        app = App(client=c, start_core=False)
        c.post("/player/play")
        pump(app, 2.5)
        assert app.connected
        assert app.lbl_now.cget("text") == "Eins"
        assert len(app.tree.get_children()) == 1
        assert "playing" in app.tree.item(app.tree.get_children()[0], "tags")
        assert "Jingle" not in app.lbl_event.cget("text")      # kein Countdown in der Hauptansicht
        # Stunden-Jingle in den Einstellungen
        from funkpult.ui.settings_window import SettingsWindow
        w = SettingsWindow.open(app, c)
        f = w.hourly
        f.on.set(True)
        f._set_files([j])
        f.minute.set(30)
        assert f.save()
        evs = [e for e in c.get("/events")["events"] if e["group_name"] == "stundenjingle"]
        assert len(evs) == 1 and evs[0]["trigger"]["minute"] == 30 and evs[0]["enabled"]
        f.minute.set(0)
        f.load()                                               # Laden zeigt gespeicherten Stand
        assert f.minute.get() == 30
        w.destroy()
        # Zeitplan-Editor (Was/Wann/Wie) liefert gültige Daten
        from funkpult.ui.schedule import DayOverview, EventEditor, MarkerDialog
        ed = EventEditor(app, c, None, [])
        ed._add({"type": "file", "path": j})
        ed.v_name.set("Nachrichten")
        ed.v_times.set("")
        ed.v_hours.set("6-21")
        ed.v_minutes.set("0")
        ed.v_wd[5].set(True)
        ed.v_wait.set("after_track")
        ed._save()
        assert ed.result["trigger"]["hours"] == list(range(6, 22)) and ed.result["trigger"]["weekdays"] == [5]
        assert ed.result["insert_rule"]["wait"] == "after_track"
        c.post("/events", ed.result)
        pump(app, 1.0)
        assert any(app.schedule.tree.item(i, "values")[1] == "Nachrichten" for i in app.schedule.tree.get_children())
        assert not any("Stunden-Jingle" == app.schedule.tree.item(i, "values")[1]
                       for i in app.schedule.tree.get_children())
        ov = DayOverview(app, c)
        assert len(ov.tree.get_children()) >= 2
        ov.destroy()
        md = MarkerDialog(app)
        md.v_time.set("11:00")
        md.v_mode.set("hard")
        md._ok()
        assert md.result == {"kind": "marker", "time": "11:00", "mode": "hard", "fade_out": 2.0}
        s = dialogs.StreamDialog(app, None)
        s.v["host"].set("http://radio.example.org/")
        s._save()
        assert s.result["host"] == "radio.example.org" and s.result["protocol"] == "icecast"
        # Modus-Schalter
        app.btn_mode.event_generate("<Button-1>")
        pump(app, 1.5)
        assert c.get("/settings")["values"]["playback.mode"] == "manual"
        assert app.btn_mode.cget("text") == "MANUELL"
    finally:
        if app is not None:
            app._on_close()
        core.shutdown()


def test_ui_generator(data_dir, tmp_path):
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.ui.app import App
    from funkpult.ui.generator import (CategoryEditor, DaypartDialog, GenerateActionDialog, PresetEditor,
                                       describe_generate)

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    app = None
    try:
        c = CoreClient(port=core.api.port)
        for i in range(5):
            make_tone(tmp_path / f"s{i}.wav", 2.0, 300 + 60 * i)
        c.post("/library/roots", {"path": str(tmp_path), "file_type": "music"})
        t0 = time.time()
        while c.get("/library/stats")["stats"]["total"] < 5 and time.time() - t0 < 20:
            time.sleep(0.1)
        app = App(client=c, start_core=False)
        pump(app, 1.0)
        # Kategorie-Editor
        ce = CategoryEditor(app, None, {})
        ce.v_name.set("Musik")
        ce.vf["min_sec"].set("1")
        ce.r_val.set("Pop")
        ce._add_rule()
        ce._save()
        assert ce.result["source"] == {"kind": "type", "file_type": "music"} and ce.result["filters"] == {"min_sec": 1}
        assert ce.result["priority_rules"] == [{"field": "genre", "op": "=", "value": "Pop", "delta": 20}]
        cid = c.post("/generator/categories", ce.result)["id"]
        # Preset-Editor
        pe = PresetEditor(app, None, c.get("/generator")["categories"], c.get("/generator")["defaults"])
        pe.v_name.set("Tag")
        pe.v_target.set("")                                     # Rotation einmal durchlaufen
        pe.v_amount.set("3")
        pe._add()
        pe.v["artist_min"].set("0")
        pe.txt_rel.insert("1.0", "Prince, The Artist")
        pe._save()
        assert pe.result["rotation"][0] == {"category_id": cid, "amount": 3.0, "unit": "tracks", "only_once": False,
                                            "outro": False}
        assert pe.result["settings"]["artist_min"] == 0
        assert pe.result["settings"]["related_artists"] == [["Prince", "The Artist"]]
        c.post("/generator/presets", pe.result)
        pump(app, 1.0)
        tab = app.generator
        assert tab.cb_preset["values"] == ("Tag",) and tab.v_preset.get() == "Tag"
        tab.v_minutes.set("")
        tab.preview()
        pump(app, 1.5)
        assert len(tab.tree.get_children()) == 3 and str(tab.btn_apply.cget("state")) == "normal"
        tab.apply()
        pump(app, 1.5)
        assert len(c.get("/playlist")["items"]) == 3
        assert len(app.tree.get_children()) == 3
        tab.v_af.set("Tag")
        tab.save_autofill()
        pump(app, 1.0)
        assert c.get("/settings")["values"]["generator.autofill_preset"] == c.get("/generator")["presets"][0]["id"]
        # Sendezeiten-Raster
        dd = DaypartDialog(app, {"0": [6, 7]}, 1)
        assert dd.on[0][6] and not dd.on[0][8] and dd.on[1][3]
        dd._set_all(lambda d, h: d < 5)
        dd._save()
        assert dd.result["daypart"]["5"] == [] and len(dd.result["daypart"]["0"]) == 24
        # Zeitplan-Aktion
        ga = GenerateActionDialog(app, c.get("/generator")["presets"])
        ga.v_start.set("23:00")
        ga._save()
        assert ga.result["type"] == "generate" and ga.result["start"] == "23:00"
        assert "Tag" in describe_generate(ga.result)
        c.post("/events", {"name": "Morgen", "trigger": {"type": "schedule", "times": ["23:00"]},
                           "actions": [ga.result]})
        app.nb.select(app.tab_generator)
        pump(app, 0.5)
        tabs = [app.nb.tab(i, "text") for i in range(app.nb.index("end"))]
        assert tabs[:3] == ["Bibliothek", "Zeitplan", "Generator"]
    finally:
        if app is not None:
            app._on_close()
        core.shutdown()
