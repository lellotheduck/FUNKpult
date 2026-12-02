"""Dialoge: Ereignis bearbeiten, Stream bearbeiten, Token anlegen."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from funkpult.core.media import AUDIO_EXT
from funkpult.ui.widgets import BG, DIM, F, apply_style, label, make_dropzone

INTERVALS = [(5, "alle 5 Minuten"), (10, "alle 10 Minuten"), (15, "alle 15 Minuten"), (20, "alle 20 Minuten"),
             (30, "alle 30 Minuten"), (60, "stündlich"), (120, "alle 2 Stunden"), (180, "alle 3 Stunden"),
             (240, "alle 4 Stunden"), (360, "alle 6 Stunden"), (720, "alle 12 Stunden"), (1440, "täglich")]
WHEN = [("exact", "genau zur Uhrzeit (mit Fade-Out)"), ("after_track", "nach dem laufenden Titel")]
RESUME = [("position", "an der Stelle weiter"), ("start", "Titel von vorn"), ("next", "nächster Titel")]


def _key(options, label_text):
    return next((k for k, lab in options if lab == label_text), options[0][0])


def _label(options, key):
    return next((lab for k, lab in options if k == key), options[0][1])


class _Dialog(tk.Toplevel):
    def __init__(self, master, title):
        super().__init__(master)
        self.title(title)
        self.configure(bg=BG, padx=16, pady=14)
        self.transient(master)
        self.resizable(False, False)
        self.result = None
        self.bind("<Escape>", lambda e: self.destroy())

    def _row(self, r, text, widget, hint=""):
        label(self, text).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
        widget.grid(row=r, column=1, sticky="we", pady=3)
        if hint:
            label(self, hint, fg=DIM, font=F(8)).grid(row=r, column=2, sticky="w", padx=6)

    def _buttons(self, r):
        fr = tk.Frame(self, bg=BG)
        fr.grid(row=r, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(fr, text="Abbrechen", command=self.destroy).pack(side="right")
        ttk.Button(fr, text="Speichern", command=self._save).pack(side="right", padx=6)

    def show(self):
        self.grab_set()
        self.wait_window()
        return self.result


class EventDialog(_Dialog):
    def __init__(self, master, ev: dict | None = None):
        super().__init__(master, "Ereignis bearbeiten" if ev else "Neues Ereignis")
        ev = ev or {}
        trig = ev.get("trigger", {})
        rule = ev.get("insert_rule", {})
        acts = ev.get("actions") or [{}]
        self.path = tk.StringVar(value=acts[0].get("path", ""))
        self.name = tk.StringVar(value=ev.get("name", "Stunden-Jingle"))
        self.enabled = tk.BooleanVar(value=ev.get("enabled", True))
        self.interval = tk.StringVar(value=_label(INTERVALS, trig.get("interval_min", 60)))
        self.minute = tk.IntVar(value=trig.get("minute", 0))
        self.from_h = tk.IntVar(value=trig.get("from_hour", 0))
        self.to_h = tk.IntVar(value=trig.get("to_hour", 24))
        self.when = tk.StringVar(value=_label(WHEN, rule.get("when", "exact")))
        self.max_wait = tk.IntVar(value=rule.get("max_wait_min", 15))
        self.fade_out = tk.DoubleVar(value=rule.get("fade_out", 3.0))
        self.fade_in = tk.DoubleVar(value=rule.get("fade_in", 3.0))
        self.resume = tk.StringVar(value=_label(RESUME, rule.get("resume", "position")))

        r = 0
        self._row(r, "Name:", ttk.Entry(self, textvariable=self.name, width=34)); r += 1
        self.zone = make_dropzone(master, self, self._zone_text(), self._set_files, self._choose, height=2)
        label(self, "Datei:").grid(row=r, column=0, sticky="nw", pady=3)
        self.zone.grid(row=r, column=1, columnspan=2, sticky="we", pady=3); r += 1
        self._row(r, "Wie oft:", ttk.Combobox(self, textvariable=self.interval, state="readonly", width=20,
                                              values=[lab for _, lab in INTERVALS])); r += 1
        self._row(r, "Zur Minute:", ttk.Spinbox(self, from_=0, to=59, textvariable=self.minute, width=6),
                  "0 = volle Stunde"); r += 1
        fr = tk.Frame(self, bg=BG)
        ttk.Spinbox(fr, from_=0, to=23, textvariable=self.from_h, width=5).pack(side="left")
        label(fr, " bis ").pack(side="left")
        ttk.Spinbox(fr, from_=1, to=24, textvariable=self.to_h, width=5).pack(side="left")
        label(fr, " Uhr").pack(side="left")
        self._row(r, "Nur von:", fr); r += 1
        self._row(r, "Zeitpunkt:", ttk.Combobox(self, textvariable=self.when, state="readonly", width=30,
                                                values=[lab for _, lab in WHEN])); r += 1
        self._row(r, "Max. warten:", ttk.Spinbox(self, from_=0, to=240, textvariable=self.max_wait, width=6),
                  "Min. (0 = unbegrenzt)"); r += 1
        self._row(r, "Fade-Out davor:", ttk.Spinbox(self, from_=0, to=15, increment=0.5,
                                                    textvariable=self.fade_out, width=6), "Sek."); r += 1
        self._row(r, "Fade-In danach:", ttk.Spinbox(self, from_=0, to=15, increment=0.5,
                                                    textvariable=self.fade_in, width=6), "Sek."); r += 1
        self._row(r, "Danach weiter:", ttk.Combobox(self, textvariable=self.resume, state="readonly", width=22,
                                                    values=[lab for _, lab in RESUME])); r += 1
        ttk.Checkbutton(self, text="Ereignis aktiv", variable=self.enabled).grid(row=r, column=1, sticky="w"); r += 1
        self._buttons(r)

    def _zone_text(self):
        p = self.path.get()
        return f"♪ {os.path.basename(p)}" if p else "Datei hierher ziehen oder klicken"

    def _set_files(self, files):
        audio = [f for f in files if os.path.splitext(f)[1].lower() in AUDIO_EXT]
        if audio:
            self.path.set(audio[0])
            self.zone.label.config(text=self._zone_text())

    def _choose(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXT))
        p = filedialog.askopenfilename(parent=self, filetypes=[("Audiodateien", exts), ("Alle Dateien", "*.*")])
        if p:
            self._set_files([p])

    def _save(self):
        if not self.path.get():
            messagebox.showwarning("Funkpult", "Bitte eine Datei wählen.", parent=self)
            return
        try:
            self.result = {
                "name": self.name.get().strip() or "Ereignis", "enabled": self.enabled.get(),
                "trigger": {"type": "interval", "interval_min": _key(INTERVALS, self.interval.get()),
                            "minute": int(self.minute.get()), "from_hour": int(self.from_h.get()),
                            "to_hour": int(self.to_h.get())},
                "actions": [{"type": "file", "path": self.path.get()}],
                "insert_rule": {"when": _key(WHEN, self.when.get()), "fade_out": float(self.fade_out.get()),
                                "fade_in": float(self.fade_in.get()), "resume": _key(RESUME, self.resume.get()),
                                "max_wait_min": int(self.max_wait.get())},
            }
        except (tk.TclError, ValueError):
            messagebox.showwarning("Funkpult", "Bitte nur Zahlen in die Zahlenfelder eintragen.", parent=self)
            return
        self.destroy()


class StreamDialog(_Dialog):
    PROTOS = [("icecast", "Icecast"), ("shoutcast1", "Shoutcast v1"), ("shoutcast2", "Shoutcast v2")]
    CODECS = [("mp3", "MP3"), ("aac", "AAC"), ("opus", "Opus"), ("ogg", "Ogg Vorbis")]

    def __init__(self, master, s: dict | None = None):
        super().__init__(master, "Stream bearbeiten" if s else "Neuer Stream")
        s = s or {}
        self.v = {
            "name": tk.StringVar(value=s.get("name", "Mein Stream")),
            "protocol": tk.StringVar(value=_label(self.PROTOS, s.get("protocol", "icecast"))),
            "host": tk.StringVar(value=s.get("host", "")),
            "port": tk.IntVar(value=s.get("port", 8000)),
            "mount": tk.StringVar(value=s.get("mount", "/stream")),
            "username": tk.StringVar(value=s.get("username", "source")),
            "password": tk.StringVar(value=""),
            "codec": tk.StringVar(value=_label(self.CODECS, s.get("codec", "mp3"))),
            "bitrate": tk.IntVar(value=s.get("bitrate", 128)),
            "samplerate": tk.IntVar(value=s.get("samplerate", 44100)),
            "channels": tk.IntVar(value=s.get("channels", 2)),
            "station_name": tk.StringVar(value=s.get("station_name", "")),
            "genre": tk.StringVar(value=s.get("genre", "")),
            "description": tk.StringVar(value=s.get("description", "")),
            "url": tk.StringVar(value=s.get("url", "")),
            "public": tk.BooleanVar(value=s.get("public", False)),
            "enabled": tk.BooleanVar(value=s.get("enabled", True)),
        }
        has_pw = s.get("has_password")
        v = self.v
        r = 0
        rows = [
            ("Name:", ttk.Entry(self, textvariable=v["name"], width=30), ""),
            ("Server-Typ:", ttk.Combobox(self, textvariable=v["protocol"], state="readonly", width=16,
                                         values=[lab for _, lab in self.PROTOS]), ""),
            ("Server (Host):", ttk.Entry(self, textvariable=v["host"], width=30), "ohne http://"),
            ("Port:", ttk.Spinbox(self, from_=1, to=65535, textvariable=v["port"], width=8), ""),
            ("Mount / Stream-ID:", ttk.Entry(self, textvariable=v["mount"], width=20),
             "Icecast: /stream · Shoutcast v2: 1"),
            ("Benutzer:", ttk.Entry(self, textvariable=v["username"], width=20), "Icecast meist „source“"),
            ("Passwort:", ttk.Entry(self, textvariable=v["password"], width=20, show="•"),
             "gespeichert – leer lassen = unverändert" if has_pw else "wird im Schlüsselbund gespeichert"),
            ("Format:", ttk.Combobox(self, textvariable=v["codec"], state="readonly", width=12,
                                     values=[lab for _, lab in self.CODECS]), ""),
            ("Bitrate:", ttk.Combobox(self, textvariable=v["bitrate"], width=8,
                                      values=[32, 48, 64, 96, 128, 160, 192, 256, 320]), "kbit/s"),
            ("Samplerate:", ttk.Combobox(self, textvariable=v["samplerate"], state="readonly", width=8,
                                         values=[22050, 32000, 44100, 48000]), "Hz"),
            ("Kanäle:", ttk.Combobox(self, textvariable=v["channels"], state="readonly", width=4,
                                     values=[1, 2]), "1 = Mono"),
            ("Sendername:", ttk.Entry(self, textvariable=v["station_name"], width=30), ""),
            ("Genre:", ttk.Entry(self, textvariable=v["genre"], width=30), ""),
            ("Beschreibung:", ttk.Entry(self, textvariable=v["description"], width=30), ""),
            ("Webseite:", ttk.Entry(self, textvariable=v["url"], width=30), ""),
        ]
        for text, w, hint in rows:
            self._row(r, text, w, hint)
            r += 1
        ttk.Checkbutton(self, text="In Verzeichnissen öffentlich listen", variable=v["public"]).grid(
            row=r, column=1, sticky="w"); r += 1
        ttk.Checkbutton(self, text="Stream aktiv (sofort senden)", variable=v["enabled"]).grid(
            row=r, column=1, sticky="w"); r += 1
        self._buttons(r)

    def _save(self):
        v = self.v
        try:
            res = {k: var.get() for k, var in v.items() if k != "password"}
            res["protocol"] = _key(self.PROTOS, res["protocol"])
            res["codec"] = _key(self.CODECS, res["codec"])
            for k in ("port", "bitrate", "samplerate", "channels"):
                res[k] = int(res[k])
        except (tk.TclError, ValueError):
            messagebox.showwarning("Funkpult", "Bitte Port und Bitrate als Zahlen eintragen.", parent=self)
            return
        res["host"] = res["host"].strip().replace("http://", "").replace("https://", "").rstrip("/")
        if not res["host"]:
            messagebox.showwarning("Funkpult", "Bitte den Server (Host) eintragen.", parent=self)
            return
        if v["password"].get():
            res["password"] = v["password"].get()
        self.result = res
        self.destroy()


class TokenDialog(_Dialog):
    SCOPES = [("read", "nur lesen (Status, Playlist, Protokoll)"), ("control", "steuern (Play/Stop, Playlist)"),
              ("settings", "Einstellungen ändern (inkl. Steuern)"), ("admin", "Verwaltung (alles)")]

    def __init__(self, master):
        super().__init__(master, "Zugang für externe Steuerung")
        self.name = tk.StringVar(value="Externe Steuerung")
        self.scope = tk.StringVar(value=self.SCOPES[2][1])
        self._row(0, "Name:", ttk.Entry(self, textvariable=self.name, width=30))
        self._row(1, "Rechte:", ttk.Combobox(self, textvariable=self.scope, state="readonly", width=36,
                                             values=[lab for _, lab in self.SCOPES]))
        self._buttons(2)

    def _save(self):
        self.result = {"name": self.name.get().strip() or "Token", "scopes": [_key(self.SCOPES, self.scope.get())]}
        self.destroy()


def show_token(master, token: str, port: int):
    d = _Dialog(master, "Neuer Zugang")
    label(d, "Dieser Schlüssel wird nur JETZT angezeigt. Bitte sicher aufbewahren:", font=F(10, "bold")).grid(
        row=0, column=0, columnspan=3, sticky="w")
    e = ttk.Entry(d, width=60)
    e.insert(0, token)
    e.grid(row=1, column=0, columnspan=3, sticky="we", pady=6)
    ex = (f"Beispiel:\ncurl -H \"Authorization: Bearer {token[:10]}…\" http://<Mac-Adresse>:{port}/api/v1/status")
    label(d, ex, fg=DIM, font=F(9), justify="left").grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Button(d, text="Kopieren", command=lambda: (d.clipboard_clear(), d.clipboard_append(token))).grid(
        row=3, column=0, sticky="w", pady=(10, 0))
    ttk.Button(d, text="Schließen", command=d.destroy).grid(row=3, column=2, sticky="e", pady=(10, 0))
    d.grab_set()
    d.wait_window()


__all__ = ["EventDialog", "StreamDialog", "TokenDialog", "show_token", "apply_style"]


FILE_TYPES = [("music", "Musik"), ("jingle", "Jingle"), ("station_id", "Station-ID"), ("sweeper", "Sweeper"),
              ("ad", "Werbung"), ("news", "Nachrichten"), ("other", "Sonstiges")]


class TrackListDialog(_Dialog):
    """Zufallstitel-Platzhalter: beim Abspielen wird ein Titel aus Dateityp oder Ordner gewählt."""

    def __init__(self, master):
        super().__init__(master, "Zufallstitel einfügen")
        self.source = tk.StringVar(value="type")
        self.ftype = tk.StringVar(value="Jingle")
        self.folder = tk.StringVar(value="")
        self.mode = tk.StringVar(value="zufällig (ohne Wiederholung)")
        ttk.Radiobutton(self, text="aus Dateityp:", value="type", variable=self.source).grid(row=0, column=0, sticky="w")
        ttk.Combobox(self, textvariable=self.ftype, state="readonly", width=18,
                     values=[lab for _, lab in FILE_TYPES]).grid(row=0, column=1, sticky="w", pady=3)
        ttk.Radiobutton(self, text="aus Ordner:", value="folder", variable=self.source).grid(row=1, column=0, sticky="w")
        fr = tk.Frame(self, bg=BG)
        ttk.Entry(fr, textvariable=self.folder, width=26).pack(side="left")
        ttk.Button(fr, text="…", width=3, style="Small.TButton", command=self._pick).pack(side="left", padx=4)
        fr.grid(row=1, column=1, sticky="w", pady=3)
        self._row(2, "Auswahl:", ttk.Combobox(self, textvariable=self.mode, state="readonly", width=26,
                                              values=["zufällig (ohne Wiederholung)", "der Reihe nach"]))
        label(self, "Bei jedem Abspielen wird neu gewählt – ideal für Jingles und Station-IDs.",
              fg=DIM, font=F(8)).grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._buttons(4)

    def _pick(self):
        d = filedialog.askdirectory(parent=self)
        if d:
            self.folder.set(d)
            self.source.set("folder")

    def _save(self):
        if self.source.get() == "folder" and not os.path.isdir(self.folder.get()):
            messagebox.showwarning("Funkpult", "Bitte einen Ordner wählen.", parent=self)
            return
        self.result = {"kind": "track_list", "source": self.source.get(),
                       "file_type": _key(FILE_TYPES, self.ftype.get()), "path": self.folder.get(),
                       "mode": "in_order" if self.mode.get() == "der Reihe nach" else "random"}
        self.destroy()


class RootsDialog(tk.Toplevel):
    """Bibliotheksordner verwalten. Arbeitet direkt über den Client."""

    def __init__(self, master, client, on_change=None):
        super().__init__(master)
        self.title("Bibliotheksordner")
        self.configure(bg=BG, padx=14, pady=12)
        self.transient(master)
        self.client = client
        self.on_change = on_change or (lambda: None)
        label(self, "Funkpult liest diese Ordner (mit Unterordnern) ein und hält sie aktuell. "
                    "Der Typ gilt für neu gefundene Dateien.", fg=DIM, font=F(9), wraplength=520,
              justify="left").pack(anchor="w")
        from funkpult.ui.widgets import scrolled_tree
        self.tree = scrolled_tree(self, ("path", "type", "count", "scan"), ("Ordner", "Typ", "Titel", "Zuletzt"),
                                  (300, 90, 50, 110), height=6)
        self.tree.frame.pack(fill="both", expand=True, pady=6)
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x")
        self.ftype = tk.StringVar(value="Musik")
        ttk.Button(bar, text="Ordner hinzufügen…", command=self._add).pack(side="left")
        label(bar, " als ").pack(side="left")
        ttk.Combobox(bar, textvariable=self.ftype, state="readonly", width=12,
                     values=[lab for _, lab in FILE_TYPES]).pack(side="left")
        ttk.Button(bar, text="Entfernen", command=self._remove).pack(side="left", padx=6)
        ttk.Button(bar, text="Jetzt einlesen", command=self._scan).pack(side="left")
        ttk.Button(bar, text="Schließen", command=self.destroy).pack(side="right")
        self._load()

    def _load(self):
        from datetime import datetime
        self.tree.delete(*self.tree.get_children())
        try:
            roots = self.client.get("/library/roots")["roots"]
        except Exception as e:
            messagebox.showerror("Funkpult", str(e), parent=self)
            return
        for r in roots:
            scan = (datetime.fromisoformat(r["last_scan_at"]).astimezone().strftime("%d.%m. %H:%M")
                    if r.get("last_scan_at") else "—")
            self.tree.insert("", "end", iid=r["id"], values=(r["path"], _label(FILE_TYPES, r["file_type"]),
                                                             r["tracks"], scan))

    def _add(self):
        d = filedialog.askdirectory(parent=self, title="Musikordner wählen")
        if not d:
            return
        try:
            self.client.post("/library/roots", {"path": d, "file_type": _key(FILE_TYPES, self.ftype.get())})
        except Exception as e:
            messagebox.showerror("Funkpult", str(e), parent=self)
        self._load()
        self.on_change()

    def _remove(self):
        s = self.tree.selection()
        if s and messagebox.askyesno("Funkpult", "Ordner aus der Bibliothek nehmen? Die Dateien bleiben auf der "
                                                 "Platte, Playlist und Protokoll bleiben erhalten.", parent=self):
            self.client.delete(f"/library/roots/{s[0]}")
            self._load()
            self.on_change()

    def _scan(self):
        self.client.post("/library/scan")
        self.on_change()
