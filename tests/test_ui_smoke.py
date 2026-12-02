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
