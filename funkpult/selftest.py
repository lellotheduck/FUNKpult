"""Selbsttest der fertigen App (läuft im automatischen Build auf einem Mac).

Prüft alle Bausteine und einen kompletten Sendeablauf ohne Soundkarte:
Kern starten → Datei abspielen → an einen Test-Icecast senden → Sendeprotokoll → Datenübernahme.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time


def selftest(argv=None) -> int:
    tmp = tempfile.mkdtemp(prefix="funkpult-selftest-")
    os.environ["FUNKPULT_DATA_DIR"] = os.path.join(tmp, "daten")
    ok = True

    def check(name, cond, info=""):
        nonlocal ok
        print(f"[{'OK' if cond else 'FEHLER'}] {name} {info}", flush=True)
        ok = ok and bool(cond)

    def wait(cond, timeout=15.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if cond():
                    return True
            except Exception:
                pass
            time.sleep(0.1)
        return False

    # ---- Bausteine ---------------------------------------------------------
    import tkinter as tk
    check("Tk", tk.TkVersion >= 8.6, f"Version {tk.TkVersion}")
    try:
        from funkpult.ui.widgets import DND_FILES, BaseTk
        root = BaseTk()
        root.withdraw()
        if DND_FILES:
            lab = tk.Label(root)
            lab.drop_target_register(DND_FILES)
        root.update()
        root.destroy()
        check("Fenster und Drag & Drop", DND_FILES is not None)
    except Exception as e:
        check("Fenster und Drag & Drop", False, str(e))
    try:
        import sounddevice as sd
        check("PortAudio", True, sd.get_portaudio_version()[1])
    except Exception as e:
        check("PortAudio", False, str(e))
    from funkpult.core import media, secrets
    check("ffmpeg", media.FFMPEG is not None, str(media.FFMPEG))
    for codec, args in (("libmp3lame", ["-c:a", "libmp3lame", "-f", "mp3"]), ("aac", ["-c:a", "aac", "-f", "adts"]),
                        ("libopus", ["-c:a", "libopus", "-f", "ogg"]), ("libvorbis", ["-c:a", "libvorbis", "-f", "ogg"])):
        r = subprocess.run([media.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.5", *args, "-"],
                           capture_output=True)
        check(f"Encoder {codec}", r.returncode == 0 and len(r.stdout) > 500, f"{len(r.stdout)} Bytes")

    files = {}
    for ext, extra in ((".mp3", []), (".wav", []), (".m4a", ["-c:a", "aac"]), (".flac", []), (".ogg", ["-c:a", "libvorbis"])):
        f = os.path.join(tmp, "test" + ext)
        subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:duration=2", *extra, f])
        files[ext] = f
        meta = media.read_metadata(f)
        check(f"Datei lesen {ext}", meta["duration_ms"] and abs(meta["duration_ms"] - 2000) < 200,
              f"{meta['duration_ms']} ms")

    try:
        ref = secrets.set_secret("selftest", "geheim")
        got = secrets.get_secret(ref)
        secrets.delete_secret(ref)
        check("Passwortspeicher", got == "geheim", secrets.backend_name())
    except Exception as e:
        check("Passwortspeicher", False, str(e))

    # ---- Datenübernahme aus Version 1 ---------------------------------------
    os.makedirs(os.environ["FUNKPULT_DATA_DIR"], exist_ok=True)
    with open(os.path.join(os.environ["FUNKPULT_DATA_DIR"], "config.json"), "w", encoding="utf-8") as fh:
        json.dump({"playlist": [files[".mp3"], files[".wav"]], "crossfade": 0, "loop": False,
                   "jingle": {"file": files[".ogg"], "interval": "stündlich", "when": "nach dem laufenden Titel"}}, fh)

    # ---- Kompletter Sendeablauf -------------------------------------------
    from funkpult.client import CoreClient
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core
    from funkpult.devtools.fakeserver import FakeStreamServer

    srv = FakeStreamServer(password="pw")
    core = Core(api_port=0, device_override=NO_DEVICE)
    try:
        core.start()
        c = CoreClient(port=core.api.port)
        st = c.get("/status")
        rep = st.get("import_report") or {}
        check("Übernahme 1.0-Daten", rep.get("titel") == 2 and rep.get("ereignisse") == 1, str(rep))
        c.post("/streams", {"name": "Test", "enabled": True, "host": "127.0.0.1", "port": srv.port,
                            "mount": "/live", "password": "pw", "codec": "mp3"})
        check("Stream verbunden", wait(lambda: c.get("/streams")["streams"][0]["status"]["state"] == "verbunden"))
        c.post("/player/play")
        check("Wiedergabe startet", wait(lambda: c.get("/status")["player"]["state"] == "playing"))
        check("Daten kommen beim Server an", wait(lambda: srv.bytes_received > 20000), f"{srv.bytes_received} Bytes")
        check("Titel beim Server", wait(lambda: len(srv.titles) >= 1), str(srv.titles[:1]))
        check("Playlist läuft durch", wait(lambda: c.get("/status")["player"]["state"] == "stopped", 10))
        # Das Ende eines Titels wird kurz nach dem Stopp eingetragen – darauf warten
        done = wait(lambda: (lambda h: len(h) == 2 and all(x["ended_at"] for x in h))(c.get("/history")["entries"]), 5)
        hist = c.get("/history")["entries"]
        check("Sendeprotokoll", done, f"{len(hist)} Einträge, beendet: {sum(1 for x in hist if x['ended_at'])}")
        # Bibliothek: Ordner einlesen, Fingerabdruck, Analyse (Cue, Mix, Lautheit)
        libdir = os.path.join(tmp, "Bibliothek")
        os.makedirs(libdir)
        for ext in (".mp3", ".m4a", ".flac"):
            shutil.copy(files[ext], os.path.join(libdir, "lib" + ext))
        c.post("/library/roots", {"path": libdir, "file_type": "music"})
        check("Bibliothek eingelesen", wait(lambda: c.get("/library?q=lib")["total"] == 3, 30))
        check("Analyse abgeschlossen", wait(lambda: (lambda st: st["analyzed"] == st["ok"] == st["total"])(c.get("/library/stats")["stats"]), 60),
              str(c.get("/library/stats")["stats"]))
        tr = c.get("/library?q=lib")["tracks"]
        check("Analysewerte", tr and all(t["loudness_lufs"] is not None and t["cue_out_ms"] for t in tr),
              ", ".join(f"{os.path.basename(t['path'])}: {t['loudness_lufs']} LUFS" for t in tr))
        # Umbenannte Datei wird wiedererkannt
        first = next(t for t in tr if t["path"].endswith(".mp3"))
        os.rename(first["path"], os.path.join(libdir, "umbenannt.mp3"))
        c.post("/library/scan")
        check("Umbenennen erkannt", wait(lambda: any(
            t["id"] == first["id"] and t["path"].endswith("umbenannt.mp3") for t in c.get("/library?q=umbenannt")["tracks"]), 30))
        # Zeitplan: Befehls-Ereignis löst zur Uhrzeit aus, Datei-Ereignis wird eingefügt und gespielt
        from datetime import datetime as _dt, timedelta as _td
        at = (_dt.now() + _td(seconds=3)).strftime("%H:%M:%S")
        c.post("/events", {"name": "Selbsttest Lautstärke", "trigger": {"type": "schedule", "times": [at]},
                           "actions": [{"type": "command", "command": "volume", "value": 77}]})
        check("Zeitplan: Befehl zur Uhrzeit", wait(lambda: c.get("/settings")["values"]["audio.volume"] == 77, 10))
        eid = c.post("/events", {"name": "Selbsttest Jingle", "trigger": {"type": "schedule", "times": ["03:33"]},
                                 "actions": [{"type": "file", "path": files[".wav"]}]})["id"]
        c.post(f"/events/{eid}/run")
        check("Zeitplan: Ereignis gespielt", wait(lambda: any(
            h["source"] == "event" for h in c.get("/history")["entries"]), 10))
        pv = c.get("/events/preview")
        check("Tagesübersicht", any(r["name"] == "Selbsttest Lautstärke" for r in pv["runs"]))
        c.post("/playlist/items", {"kind": "marker", "time": "23:59", "mode": "soft"})
        check("Zeitmarke anlegen", c.get("/playlist")["items"][-1]["kind"] == "marker")
        # Generator: Kategorie + Preset, Vorschau, Übernehmen, Zeitplan-Aktion
        cid = c.post("/generator/categories", {"name": "Musik", "source": {"kind": "type", "file_type": "music"}})["id"]
        pid = c.post("/generator/presets", {"name": "Selbsttest", "rotation": [{"category_id": cid, "amount": 3}],
                                            "settings": {"artist_min": 0, "track_min": 0, "title_min": 0,
                                                         "album_min": 0}})["id"]
        prev = c.post("/generator/preview", {"preset": pid, "seed": 1})
        check("Generator: Vorschau", len(prev["items"]) == 3, "; ".join(prev["log"][:2]))
        def generated():
            return sum(1 for i in c.get("/playlist")["items"] if i.get("generated"))
        c.post("/generator/apply", {"token": prev["token"]})
        check("Generator: in die Playlist", generated() == 3)
        at = (_dt.now() + _td(seconds=3)).strftime("%H:%M:%S")
        c.post("/events", {"name": "Selbsttest Generator", "trigger": {"type": "schedule", "times": [at]},
                           "actions": [{"type": "generate", "preset": pid, "placement": "append"}]})
        check("Generator: per Zeitplan", wait(lambda: generated() == 6, 10),
              str([(r["status"], r["detail"]) for r in c.get("/events")["runs"][:1]]))
        # Quellen: Stream-Relay von einem lokalen Webserver übernimmt, danach zurück zur Playlist
        import functools
        import http.server
        import threading
        relay_file = os.path.join(tmp, "relay.mp3")
        subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=330:duration=20",
                        "-af", "volume=4", relay_file])
        class _Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=tmp))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            rid = c.post("/sources", {"name": "Selbsttest-Relay", "kind": "relay",
                                      "config": {"url": f"http://127.0.0.1:{httpd.server_address[1]}/relay.mp3",
                                                 "buffer_s": 1, "fade_s": 0.3}})["id"]
            check("Quelle: Relay geht auf Sendung", wait(
                lambda: c.get("/status")["planner"]["sources"]["on_air"] == rid, 20),
                str([(x["name"], x["error"]) for x in c.get("/status")["planner"]["sources"]["sources"]]))
            # Quellen-Verwaltung meldet sofort, die Engine übernimmt erst im nächsten Audioblock
            check("Quelle: Programm angehalten", wait(lambda: c.get("/status")["player"]["held"] is True, 5))
            c.post(f"/sources/{rid}/off")
            check("Quelle: zurück zur Playlist", wait(
                lambda: c.get("/status")["planner"]["sources"]["on_air"] == "playlist", 10))
            check("Quelle im Sendeprotokoll", any(h["item_kind"] == "live" and h["title_snapshot"] == "Selbsttest-Relay"
                                                  for h in c.get("/history")["entries"]))
            # Mikrofon über Musik: Quelle im Modus „über der Musik“ – Playlist läuft weiter, wird abgesenkt
            c.post("/playlist/items", {"paths": [files[".wav"]] * 4})
            c.post("/player/play")
            wait(lambda: c.get("/status")["player"]["state"] == "playing", 5)
            oid = c.post("/sources", {"name": "Selbsttest-Mikro", "kind": "relay",
                                      "config": {"url": f"http://127.0.0.1:{httpd.server_address[1]}/relay.mp3",
                                                 "buffer_s": 1, "fade_s": 0.3, "mode": "over", "duck_db": -12}})["id"]
            def over_on():
                srcs = c.get("/status")["planner"]["sources"]["sources"]
                return any(x["id"] == oid and x.get("over") for x in srcs)
            check("Über der Musik: Quelle läuft", wait(over_on, 20))
            wait(lambda: c.get("/status")["player"]["duck"] < 0.5, 5)        # Absenk-Blende abwarten
            st = c.get("/status")["player"]
            check("Über der Musik: Playlist läuft weiter, abgesenkt", st["state"] == "playing" and not st["held"]
                  and st["duck"] < 0.5, f"duck={st['duck']:.2f}")
            c.post(f"/sources/{oid}/off")
            check("Über der Musik: Musik wieder voll", wait(lambda: c.get("/status")["player"]["duck"] > 0.95, 10))
            c.post("/player/stop")
        finally:
            httpd.shutdown()
        # Container (S-2)
        its = [i for i in c.get("/playlist")["items"] if i["kind"] == "track"][:2]
        r = c.post("/playlist/containers", {"ids": [i["id"] for i in its], "name": "Selbsttest-Block"})
        check("Container anlegen", [i["container_name"] for i in c.get("/playlist")["items"]
                                    if i.get("container_id") == r["container_id"]] == ["Selbsttest-Block"] * 2)
        # Now-Playing-Webhook (S-10)
        hook_hits = []
        class _Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                hook_hits.append(self.rfile.read(n))
                self.send_response(204)
                self.end_headers()
            def log_message(self, *a):
                pass
        hsrv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Hook)
        threading.Thread(target=hsrv.serve_forever, daemon=True).start()
        try:
            c.patch("/settings", {"webhook.enabled": True, "webhook.url": f"http://127.0.0.1:{hsrv.server_address[1]}/np"})
            res = c.post("/nowplaying/webhook/test")
            check("Webhook: Titel kommt an", res.get("ok") and len(hook_hits) == 1, str(res))
            c.patch("/settings", {"webhook.enabled": False})
        finally:
            hsrv.shutdown()
        # Video-Stream (E8): Testbild lesen, Programm + Bild an einen lokalen RTMP-Empfänger senden
        from funkpult.core import video
        devs = video.list_video_devices()
        if sys.platform == "darwin":
            avf = subprocess.run([media.FFMPEG, "-hide_banner", "-devices"], capture_output=True, text=True).stdout
            check("Video: Bild-Geräte (AVFoundation)", "avfoundation" in avf and video.TEST_DEVICE in devs,
                  ", ".join(devs))
        cap = video.VideoCapture(video.TEST_DEVICE, 640, 360, 25)
        try:
            check("Video: Testbild wird gelesen", wait(lambda: cap.frames >= 10, 15), cap.error)
        finally:
            cap.close()
        import socket as _socket
        with _socket.socket() as _s:
            _s.bind(("127.0.0.1", 0))
            vport = _s.getsockname()[1]
        vfile = os.path.join(tmp, "video.flv")
        rx = subprocess.Popen([media.FFMPEG, "-v", "error", "-listen", "1", "-timeout", "30",
                               "-i", f"rtmp://127.0.0.1:{vport}/live", "-c", "copy", "-y", vfile],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(0.5)
            # ohne Schlüssel: ein Eintrag „video-stream“ aus einem früheren Lauf (anders signiert) würde macOS hier
            # nachfragen lassen – der Schlüsselbund selbst ist oben geprüft
            c.put("/video/key", {"key": ""})
            c.patch("/settings", {"video.enabled": True, "video.url": f"rtmp://127.0.0.1:{vport}/live",
                                  "video.size": "640x360", "video.bitrate": 800, "video.encoder": "auto"})
            ok_v = wait(lambda: c.get("/video")["state"] == "verbunden", 45)    # inkl. Rückfall auf x264
            vst = c.get("/video")
            check("Video-Stream verbunden", ok_v, f"{vst['encoder']} {vst['error']} | Bilder {vst['frames_sent']} | "
                                                  f"ffmpeg: {vst['ffmpeg_msg']} | Versuche {vst['reconnects']}")
            time.sleep(2)
            c.patch("/settings", {"video.enabled": False})
            wait(lambda: c.get("/video")["state"] == "aus", 10)
            rx.wait(timeout=15)
        except subprocess.TimeoutExpired:
            rx.kill()
        info = subprocess.run([media.FFMPEG, "-hide_banner", "-i", vfile], capture_output=True, text=True).stderr
        check("Video-Stream: Bild (H.264) und Ton (AAC) kommen an", "h264" in info and "aac" in info,
              " ".join(l.strip() for l in info.splitlines() if "Stream #" in l)[:200])
        # Fernbedienung im Browser (C-1)
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{core.api.port}/", timeout=5) as resp:
            page, csp = resp.read().decode("utf-8"), resp.headers.get("Content-Security-Policy", "")
        with urllib.request.urlopen(f"http://127.0.0.1:{core.api.port}/fern/app.js", timeout=5) as resp:
            js_ok = resp.status == 200 and b"/api/v1" in resp.read()
        check("Fernbedienung: Seite wird ausgeliefert", "Funkpult" in page and js_ok and "default-src 'none'" in csp)
        # Cart Wall
        bid = c.put("/cart/buttons", {"page_id": "seite1", "slot": 0, "path": files[".wav"], "label": "Test"})["id"]
        c.post(f"/cart/buttons/{bid}/play")
        check("Cart Wall: Taste spielt", wait(lambda: any(
            h["source"] == "cart" for h in c.get("/history")["entries"]), 10))
        # Mitschnitt (S-7)
        arch = os.path.join(tmp, "Mitschnitt")
        c.patch("/settings", {"archive.enabled": True, "archive.folder": arch, "archive.bitrate": 64})
        check("Mitschnitt läuft", wait(lambda: c.get("/status")["archive"]["recording"], 10),
              c.get("/status")["archive"].get("error", ""))
        c.patch("/settings", {"archive.enabled": False})
        check("Mitschnitt-Datei geschrieben", wait(lambda: any(
            f.endswith(".mp3") for _, _, fs in os.walk(arch) for f in fs), 10))
        # Export als ZIP (S-9)
        z = c.post("/system/export", {"path": os.path.join(tmp, "sender.zip"), "include_media": True})
        check("Sender als ZIP exportiert", os.path.exists(z["file"]) and z["media"] >= 1,
              f"{z['size'] // 1024} KB, {z['media']} Mediendateien")
        check("ZIP wieder einlesbar", c.post("/system/import/check", {"path": z["file"]})["app"] == "Funkpult")
        # Benutzer und Rollen (M17)
        from funkpult.client import ClientError
        c.post("/users", {"name": "Selbsttest", "role": "admin", "pin": "4711"})
        try:
            c.post("/player/stop")
            blocked = False
        except ClientError as e:
            blocked = e.status == 403
        check("Benutzer: ohne Anmeldung nur zusehen", blocked)
        tok = CoreClient(port=core.api.port, token="").post("/auth/login", {"name": "Selbsttest", "pin": "4711"})
        c.set_session(tok["token"], tok["user"])
        c.post("/player/stop")
        check("Benutzer: Anmeldung und Bedienung", any(a["actor"] == "benutzer:Selbsttest"
                                                       for a in c.get("/audit?limit=20")["entries"]))
    except Exception as e:
        check("Sendeablauf", False, repr(e))
    finally:
        core.shutdown()
        srv.close()

    print("SELFTEST", "BESTANDEN" if ok else "FEHLGESCHLAGEN", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(selftest(sys.argv[1:]))
