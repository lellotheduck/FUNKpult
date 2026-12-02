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
        assert len(app.ev_tree.get_children()) == 1
        assert "Jingle" in app.lbl_event.cget("text")
        # Dialoge lassen sich bauen und liefern gültige Daten
        d = dialogs.EventDialog(app, c.get("/events")["events"][0])
        d._save()
        assert d.result["trigger"]["interval_min"] == 60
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
