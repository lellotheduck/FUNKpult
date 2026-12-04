import os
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


def pump_until(app, cond, timeout=8.0):
    """UI laufen lassen, bis cond() erfüllt ist (langsame Build-Rechner)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.update()
        if cond():
            return True
        time.sleep(0.02)
    return False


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


def test_ui_sources_and_cart(data_dir, tmp_path, monkeypatch):
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.ui.app import App
    from funkpult.ui.cart import CartButtonDialog, CartWindow
    from funkpult.ui.sources import SourceEditor, SourcesDialog

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    app = None
    try:
        c = CoreClient(port=core.api.port)
        j = make_tone(tmp_path / "Hupe.wav", 0.6)
        app = App(client=c, start_core=False)
        assert pump_until(app, lambda: len(app.source_bar.chips) == 2 and
                          list(app.source_bar.chips.values())[1].cget("text").startswith("●"))
        chips = [w.cget("text") for w in app.source_bar.chips.values()]
        assert len(chips) == 2 and "Playlist" in chips[1] and chips[1].startswith("●")
        # Relay anlegen über den Editor
        ed = SourceEditor(app, c, {"kind": "relay", "name": "", "config": {}, "enabled": True})
        ed.v_name.set("Netz-News")
        ed.v_url.set("http://127.0.0.1:9/news.mp3")
        ed.v["buffer_s"].set("2")
        ed._save()
        assert ed.result["config"]["url"].endswith("news.mp3") and ed.result["config"]["buffer_s"] == 2.0
        c.post("/sources", ed.result)
        dlg = SourcesDialog.open(app)
        assert pump_until(app, lambda: len(dlg.tree.get_children()) == 3)
        assert dlg.tree.item(dlg.tree.get_children()[0], "values")[1] == "Netz-News"
        dlg.tree.selection_set(dlg.tree.get_children()[0])
        dlg.move(1)                                            # unter den Zeitplan
        assert [s["id"] for s in c.get("/sources")["sources"]][0] == "zeitplan"
        dlg.destroy()
        assert pump_until(app, lambda: len(app.source_bar.chips) == 3)
        # Soundkarten-Editor (Gerätelisten können leer sein)
        se = SourceEditor(app, c, {"kind": "input", "name": "", "config": {}, "enabled": True})
        se.v_ch.set("3")
        se._save()
        assert se.result["config"]["channels"] == [3] and se.result["config"]["device"] == ""
        # „Neu suchen“: später angesteckte Focusrite erscheint, Kanäle aus der Liste, Neustart wird angeboten
        from funkpult.core import output
        foc = "Scarlett 2i2 USB  [Core Audio]"
        monkeypatch.setattr(output, "fresh_device_lists",
                            lambda timeout=15.0: {"inputs": [{"index": 3, "name": foc, "channels": 2}], "outputs": []})
        se = SourceEditor(app, c, {"kind": "input", "name": "", "config": {}, "enabled": True})
        se.rescan()
        assert foc in se.cb_dev.cget("values") and "Neustart" in se.lbl_dev.cget("text")
        assert se.btn_restart.winfo_manager() == "grid"
        se.v_dev.set(foc)
        se._fill_channels()
        assert list(se.cb_ch.cget("values")) == ["1+2 (Stereo)", "1 (Mono)", "2 (Mono)"]
        se.v_ch.set("1 (Mono)")
        se._save()
        assert se.result["config"]["device"] == foc and se.result["config"]["channels"] == [1]
        # gespeichertes, gerade nicht angestecktes Gerät bleibt erhalten und wird angezeigt
        se = SourceEditor(app, c, {"kind": "input", "name": "Mikro", "enabled": True,
                                   "config": {"device": "Dante Virtual Soundcard  [Core Audio]", "channels": [9, 10]}})
        assert "nicht angeschlossen" in se.lbl_dev.cget("text") and se.v_ch.get() == "9+10 (Stereo)"
        # Bild-Gerät für den Video-Stream: Liste kommt im Hintergrund, Auswahl wird gespeichert
        assert pump_until(app, lambda: "Testbild (Funkpult)" in se.cb_video.cget("values"))
        assert se.v_video.get() == "(kein Bild)"
        se.v_video.set("Testbild (Funkpult)")
        se._save()
        assert se.result["config"]["channels"] == [9, 10]
        assert se.result["config"]["video_device"] == "Testbild (Funkpult)"
        # Cart Wall
        app.open_cart()
        assert pump_until(app, lambda: CartWindow._inst is not None and len(CartWindow._inst.tiles) == 24)
        w = CartWindow._inst
        assert len(w.tiles) == 24 and w.tiles[0].cget("text") == "＋"
        bd = CartButtonDialog(w, app, {"page_id": "seite1", "slot": 0, "label": "", "path": j, "color": "",
                                        "mode": "once", "duck_db": -12, "hotkey": "F2"})
        bd._save()
        w._put(bd.result)
        assert pump_until(app, lambda: w.tiles[0].cget("text").startswith("Hupe") and "[F2]" in w.tiles[0].cget("text"))
        w.press(0)
        assert pump_until(app, lambda: any(h["source"] == "cart" for h in c.get("/history")["entries"]) or
                          c.get("/cart")["status"]["playing"])
        # Tastenkürzel im Hauptfenster
        import types
        n0 = len([h for h in c.get("/history")["entries"] if h["source"] == "cart"])
        pump(app, 1.0)
        app.cart_hotkey(types.SimpleNamespace(keysym="F2", char=""))
        assert pump_until(app, lambda: len([h for h in c.get("/history")["entries"] if h["source"] == "cart"]) >= n0 + 1
                          or c.get("/cart")["status"]["playing"])
    finally:
        if app is not None:
            app._on_close()
        core.shutdown()


def test_ui_users_login(data_dir, tmp_path, monkeypatch):
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.ui import users as uu
    from funkpult.ui.app import App

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    app = None
    try:
        c = CoreClient(port=core.api.port)
        app = App(client=c, start_core=False)
        assert pump_until(app, lambda: "ohne Benutzer" in app.lbl_user.cget("text"))
        # ersten Benutzer anlegen (muss Admin sein)
        ed = uu.UserEditor(app, None, {"moderation": "Moderation", "programm": "Programmplanung", "admin": "Admin"},
                           first=True)
        ed.v_name.set("Chefin")
        ed.v_pin.set("4711")
        ed._save()
        assert ed.result == {"name": "Chefin", "role": "admin", "pin": "4711"}
        c.post("/users", ed.result)
        assert pump_until(app, lambda: "nur ansehen" in app.lbl_user.cget("text"))
        # Bedienen ohne Anmeldung -> Anmeldedialog erscheint automatisch
        shown = []
        monkeypatch.setattr(app, "login", lambda reason="": shown.append(reason))
        app.act("POST", "/player/stop")
        assert pump_until(app, lambda: bool(shown))
        assert "anmelden" in shown[0].lower()
        # Anmelden über den Dialog
        ld = uu.LoginDialog(app, c, ["Chefin"])
        ld.v_pin.set("0000")
        ld._save()
        assert ld.result is None and "falsch" in ld.lbl_err.cget("text")
        ld.v_pin.set("4711")
        ld._save()
        c.set_session(ld.result["token"], ld.result["user"])
        assert pump_until(app, lambda: "Chefin (Admin)" in app.lbl_user.cget("text"))
        app.act("POST", "/player/stop", ok="ok")
        pump(app, 1.0)
        dlg = uu.UsersDialog(app)
        assert len(dlg.tree.get_children()) == 1
        dlg.destroy()
        au = uu.AuditDialog(app)
        au.destroy()
        # automatisch abmelden
        app.settings["ui.autologout_min"] = 1
        app._last_input -= 120
        assert pump_until(app, lambda: c.session is None and "nur ansehen" in app.lbl_user.cget("text"))
    finally:
        if app is not None:
            app._on_close()
        core.shutdown()


def test_ui_wizard_and_export(data_dir, tmp_path, monkeypatch):
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.devtools.fakeserver import FakeStreamServer
    from funkpult.ui import wizard as wz
    from funkpult.ui.app import App

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    srv = FakeStreamServer(password="geheim")
    app = None
    opened = []
    try:
        c = CoreClient(port=core.api.port)
        monkeypatch.setattr(App, "open_wizard", lambda self: opened.append(True))
        app = App(client=c, start_core=False)
        assert pump_until(app, lambda: opened == [True])         # leere Installation -> Assistent
        w = wz.Wizard(app)
        w.next()
        w._tone()
        assert pump_until(app, lambda: "Testton" in w.lbl1.cget("text"))
        w.next()                                                # Musik
        monkeypatch.setattr(wz.filedialog, "askdirectory", lambda **k: str(tmp_path))
        make_tone(tmp_path / "a.wav", 0.5)
        w._add_root("music")
        assert pump_until(app, lambda: w.lst.size() == 1)
        w.next()                                                # Stream
        w.sv["host"].set("127.0.0.1")
        w.sv["port"].set(str(srv.port))
        w.sv["password"].set("falsch")
        w._test_stream()
        assert w.lbl3.cget("text").startswith("✗")
        w.sv["password"].set("geheim")
        w._test_stream()
        assert w.lbl3.cget("text").startswith("✓"), w.lbl3.cget("text")
        w._save_stream()
        assert len(c.get("/streams")["streams"]) == 1
        w.next()
        w.next()                                                # Fertig
        assert "Stream" in " ".join(w.done_notes)
        w.next()
        assert c.get("/settings")["values"]["ui.wizard_done"] is True
        assert not any(h["source"] == "test" for h in c.get("/history")["entries"])   # Testton nicht im Protokoll
        # Export über die Schnittstelle – erst, wenn der Ordner-Scan den Titel aufgenommen hat
        assert pump_until(app, lambda: c.get("/library")["total"] >= 1, timeout=15)
        r = c.post("/system/export", {"path": str(tmp_path / "s.zip"), "include_media": False})
        assert os.path.exists(r["file"]) and r["counts"]["tracks"] >= 1
        m = c.post("/system/import/check", {"path": r["file"]})
        assert m["app"] == "Funkpult" and m["suggested_map"] == []
    finally:
        if app is not None:
            app._on_close()
        srv.close()
        core.shutdown()


def test_ui_container_and_webhook(data_dir, tmp_path, monkeypatch):
    from tkinter import simpledialog

    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.ui.app import App
    from funkpult.ui.webhook import WebhookDialog
    from test_webhook import Hook

    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    hook = Hook()
    app = None
    try:
        c = CoreClient(port=core.api.port)
        c.post("/playlist/items", {"paths": [make_tone(tmp_path / f"{k}.wav", 0.5) for k in "abc"]})
        app = App(client=c, start_core=False)
        assert pump_until(app, lambda: len(app.tree.get_children()) == 3)
        kids = app.tree.get_children()
        app.tree.selection_set([kids[0], kids[1]])
        monkeypatch.setattr(simpledialog, "askstring", lambda *a, **k: "Nachrichten")
        app.container_action()
        assert pump_until(app, lambda: "Nachrichten" in app.tree.item(app.tree.get_children()[0], "values")[1])
        texts = [app.tree.item(k, "values")[1] for k in app.tree.get_children()]
        assert texts[0].startswith("┏ ▣ Nachrichten") and texts[1].startswith("┗ ") and not texts[2].startswith("┃")
        # Webhook einrichten und testen
        dlg = WebhookDialog(app, c, {"webhook.enabled": False}, {})
        dlg.v_on.set(True)
        dlg.v_url.set(hook.url + "/np")
        dlg._test()
        assert dlg.lbl_test.cget("text").startswith("✓"), dlg.lbl_test.cget("text")
        assert hook.requests[-1]["body"]["event"] == "test"
        dlg._save()
        assert c.get("/settings")["values"]["webhook.enabled"] is True
        assert pump_until(app, lambda: "wartet" in app.lbl_webhook.cget("text") or
                          "gesendet" in app.lbl_webhook.cget("text"))
        # Video-Stream einrichten (kein Server da -> Fehler bzw. „verbinde“ wird angezeigt)
        from funkpult.ui.video import VideoDialog
        vd = VideoDialog(app, c, {"video.enabled": False}, {})
        vd.v_on.set(True)
        vd.v_url.set("rtmp://127.0.0.1:9/live")
        vd.v_key.set("geheim")
        vd.v_size.set("640×360 (wenig Bandbreite)")
        vd._save()
        v = c.get("/settings")["values"]
        assert v["video.enabled"] is True and v["video.size"] == "640x360" and v["video.key_ref"]
        assert c.get("/video")["key"] is True
        assert pump_until(app, lambda: "rtmp://127.0.0.1:9/live" in app.lbl_video.cget("text"), timeout=15)
        assert "geheim" not in app.lbl_video.cget("text")
        vd = VideoDialog(app, c, v, c.get("/video"))
        assert vd.has_key and vd.v_size.get().startswith("640")
        vd.v_br.set("viel")
        vd._save()
        assert "ganze Zahlen" in vd.lbl_msg.cget("text")
        vd.v_delay.set("−80")
        vd.v_on.set(False)
        vd.v_br.set("2500")
        vd._save()
        assert pump_until(app, lambda: app.lbl_video.cget("text").startswith("Aus"), timeout=15)
        assert c.get("/settings")["values"]["video.audio_delay_ms"] == -80
        # Adresse der Fernbedienung im System-Tab
        assert pump_until(app, lambda: app.lbl_remote.cget("text").startswith("http://127.0.0.1:"))
    finally:
        if app is not None:
            app._on_close()
        hook.close()
        core.shutdown()
