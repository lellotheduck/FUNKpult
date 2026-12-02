"""Erststart-Assistent (S-8): Ausgabe mit Testton, Musikordner, Stream mit Verbindungstest, Benutzer.

Erscheint beim ersten Start einer leeren Installation (keine Titel, keine Streams, keine übernommenen Daten)
und jederzeit über „Datei → Einrichtungsassistent…“. Jeder Schritt lässt sich überspringen.
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, ttk

from funkpult.client import ClientError
from funkpult.core.output import NO_DEVICE
from funkpult.ui.widgets import BG, BG2, DIM, ERR, FG, OK, F, label

STEPS = ["Willkommen", "Audio-Ausgang", "Musik", "Stream", "Benutzer", "Fertig"]


class Wizard(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app, self.client = app, app.client
        self.title("Funkpult einrichten")
        self.configure(bg=BG, padx=18, pady=14)
        self.transient(app)
        self.geometry("640x470")
        self.step = 0
        self.done_notes: list[str] = []
        self.head = tk.Frame(self, bg=BG)
        self.head.pack(fill="x")
        self.body = tk.Frame(self, bg=BG)
        self.body.pack(fill="both", expand=True, pady=10)
        nav = tk.Frame(self, bg=BG)
        nav.pack(fill="x")
        ttk.Button(nav, text="Assistent beenden", command=self.finish).pack(side="left")
        self.btn_next = ttk.Button(nav, text="Weiter ›", command=self.next)
        self.btn_next.pack(side="right")
        self.btn_back = ttk.Button(nav, text="‹ Zurück", command=self.back)
        self.btn_back.pack(side="right", padx=6)
        self.protocol("WM_DELETE_WINDOW", self.finish)
        self.show()

    # ------------------------------------------------------------ Gerüst
    def show(self):
        for w in self.head.winfo_children() + self.body.winfo_children():
            w.destroy()
        for i, name in enumerate(STEPS):
            on = i == self.step
            tk.Label(self.head, text=f"{i + 1}. {name}", bg="#3b5375" if on else BG2, fg=FG if on else DIM,
                     font=F(9, "bold"), padx=8, pady=3).pack(side="left", padx=(0, 3))
        getattr(self, f"_step{self.step}")(self.body)
        self.btn_back.config(state="normal" if self.step > 0 else "disabled")
        self.btn_next.config(text="Fertig" if self.step == len(STEPS) - 1 else "Weiter ›")

    def next(self):
        if self.step == len(STEPS) - 1:
            self.finish()
            return
        self.step += 1
        self.show()

    def back(self):
        self.step = max(0, self.step - 1)
        self.show()

    def finish(self):
        try:
            self.client.patch("/settings", {"ui.wizard_done": True})
        except ClientError:
            pass
        self.destroy()

    def _text(self, parent, text, **kw):
        label(parent, text, font=F(10), justify="left", wraplength=590, **kw).pack(anchor="w", pady=(0, 8))

    def _status(self, parent):
        lb = label(parent, "", fg=DIM, font=F(9), justify="left", wraplength=590)
        lb.pack(anchor="w", pady=(8, 0))
        return lb

    def _call(self, method, path, body=None, timeout=15):
        return self.client.request(method, path, body if body is not None else {}, timeout=timeout)

    # ------------------------------------------------------------ Schritte
    def _step0(self, p):
        label(p, "Willkommen bei Funkpult", font=F(16, "bold")).pack(anchor="w", pady=(0, 10))
        self._text(p, "In wenigen Schritten ist dein Sender bereit:\n\n"
                      "  1. Audio-Ausgang wählen und mit einem Testton prüfen\n"
                      "  2. Musikordner (und Jingles) hinzufügen\n"
                      "  3. Stream zu deinem Icecast/Shoutcast-Server einrichten und testen\n"
                      "  4. Optional: Benutzer anlegen, wenn mehrere Personen bedienen\n\n"
                      "Jeder Schritt lässt sich überspringen und später in den Tabs ändern. "
                      "Den Assistenten findest du jederzeit unter „Datei → Einrichtungsassistent…“.")

    def _step1(self, p):
        self._text(p, "Worüber soll Funkpult hörbar sein? Für reines Streaming ohne Lautsprecher: "
                      f"„{NO_DEVICE}“. Der Stream läuft in jedem Fall.")
        try:
            outs = [d["name"] for d in self._call("GET", "/devices", None)["outputs"]]
        except ClientError:
            outs = [NO_DEVICE]
        cur = (self.app.settings or {}).get("audio.device") or "(Standard-Ausgabegerät)"
        self.v_dev = tk.StringVar(value=cur)
        ttk.Combobox(p, textvariable=self.v_dev, state="readonly", width=52,
                     values=["(Standard-Ausgabegerät)"] + [o for o in outs]).pack(anchor="w")
        row = tk.Frame(p, bg=BG)
        row.pack(anchor="w", pady=8)
        ttk.Button(row, text="Übernehmen", command=self._set_device).pack(side="left")
        ttk.Button(row, text="🔊 Testton (2 s)", command=self._tone).pack(side="left", padx=6)
        self.lbl1 = self._status(p)

    def _set_device(self):
        dev = self.v_dev.get()
        try:
            self._call("PATCH", "/settings", {"audio.device": "" if dev.startswith("(Standard") else dev})
            self.lbl1.config(text="Gespeichert. Jetzt den Testton abspielen – ist er zu hören?", fg=OK)
            self.done_notes.append(f"Audio-Ausgang: {dev}")
        except ClientError as e:
            self.lbl1.config(text=e.detail or e.code, fg=ERR)

    def _tone(self):
        try:
            self._call("POST", "/system/testtone", {"seconds": 2})
            self.lbl1.config(text="Testton läuft (1 kHz). Nichts zu hören? Gerät und Lautstärke am Mac prüfen.",
                             fg=OK)
        except ClientError as e:
            self.lbl1.config(text=e.detail or e.code, fg=ERR)

    def _step2(self, p):
        self._text(p, "Wähle die Ordner mit deiner Musik. Funkpult liest sie samt Unterordnern ein, erkennt Titel am "
                      "Klang wieder und analysiert sie im Hintergrund. Jingles, Station-IDs usw. am besten in eigene "
                      "Ordner legen und hier mit dem passenden Typ hinzufügen.")
        row = tk.Frame(p, bg=BG)
        row.pack(anchor="w")
        ttk.Button(row, text="+ Musikordner…", command=lambda: self._add_root("music")).pack(side="left")
        ttk.Button(row, text="+ Jingle-Ordner…", command=lambda: self._add_root("jingle")).pack(side="left", padx=6)
        ttk.Button(row, text="+ Station-ID-Ordner…", command=lambda: self._add_root("station_id")).pack(side="left")
        self.lst = tk.Listbox(p, height=6, bg=BG2, fg=FG, highlightthickness=0, borderwidth=0)
        self.lst.pack(fill="x", pady=8)
        self.lbl2 = self._status(p)
        self._load_roots()

    def _load_roots(self):
        try:
            roots = self._call("GET", "/library/roots", None)["roots"]
        except ClientError:
            roots = []
        self.lst.delete(0, "end")
        for r in roots:
            self.lst.insert("end", f"{r['path']}  ({r.get('file_type')}, {r.get('tracks', 0)} Titel)")

    def _add_root(self, ftype):
        d = filedialog.askdirectory(parent=self)
        if not d:
            return
        try:
            self._call("POST", "/library/roots", {"path": d, "file_type": ftype})
            self.lbl2.config(text=f"Hinzugefügt: {d} – wird jetzt eingelesen.", fg=OK)
            self.done_notes.append(f"Ordner: {os.path.basename(d)} ({ftype})")
        except ClientError as e:
            self.lbl2.config(text=e.detail or e.code, fg=ERR)
        self.after(1500, self._load_roots)

    def _step3(self, p):
        self._text(p, "Zugangsdaten deines Servers (bekommst du vom Hoster). Funkpult sendet direkt – BUTT wird nicht "
                      "mehr gebraucht. Das Passwort landet im macOS-Schlüsselbund.")
        g = tk.Frame(p, bg=BG)
        g.pack(anchor="w")
        self.sv = {k: tk.StringVar(value=v) for k, v in (("protocol", "icecast"), ("host", ""), ("port", "8000"),
                                                         ("mount", "/stream"), ("password", ""),
                                                         ("bitrate", "128"), ("name", "Hauptstream"))}
        rows = [("Server-Typ:", ttk.Combobox(g, textvariable=self.sv["protocol"], state="readonly", width=14,
                                             values=["icecast", "shoutcast1", "shoutcast2"])),
                ("Server:", ttk.Entry(g, textvariable=self.sv["host"], width=30)),
                ("Port:", ttk.Entry(g, textvariable=self.sv["port"], width=8)),
                ("Mount / Stream-ID:", ttk.Entry(g, textvariable=self.sv["mount"], width=20)),
                ("Passwort:", ttk.Entry(g, textvariable=self.sv["password"], show="•", width=20)),
                ("Bitrate (kbit/s):", ttk.Combobox(g, textvariable=self.sv["bitrate"], width=6,
                                                   values=["64", "96", "128", "192", "256", "320"]))]
        for i, (t, w) in enumerate(rows):
            label(g, t).grid(row=i, column=0, sticky="w", pady=2, padx=(0, 8))
            w.grid(row=i, column=1, sticky="w")
        row = tk.Frame(p, bg=BG)
        row.pack(anchor="w", pady=8)
        ttk.Button(row, text="Verbindung testen", command=self._test_stream).pack(side="left")
        ttk.Button(row, text="Stream anlegen", command=self._save_stream).pack(side="left", padx=6)
        self.lbl3 = self._status(p)

    def _stream_body(self):
        b = {k: v.get().strip() for k, v in self.sv.items()}
        b["port"], b["bitrate"] = int(b["port"] or 8000), int(b["bitrate"] or 128)
        b["codec"] = "mp3"
        return b

    def _test_stream(self):
        try:
            r = self._call("POST", "/streams/test", self._stream_body(), timeout=20)
        except (ClientError, ValueError) as e:
            self.lbl3.config(text=str(getattr(e, "detail", e)), fg=ERR)
            return
        self.lbl3.config(text=("✓ " + r["detail"]) if r["ok"] else f"✗ {r['error']}", fg=OK if r["ok"] else ERR)

    def _save_stream(self):
        try:
            body = {**self._stream_body(), "enabled": True}
            self._call("POST", "/streams", body)
            self.lbl3.config(text="Stream angelegt und eingeschaltet – Status im Tab „Streams“.", fg=OK)
            self.done_notes.append(f"Stream: {body['host']}:{body['port']}{body['mount']}")
        except (ClientError, ValueError) as e:
            self.lbl3.config(text=str(getattr(e, "detail", e)), fg=ERR)

    def _step4(self, p):
        self._text(p, "Bedienen mehrere Personen den Sender? Dann lege jetzt einen Admin an. Danach kann ohne Anmeldung "
                      "nur noch zugesehen werden; weitere Personen (Moderation, Programmplanung) legst du unter "
                      "„Benutzer → Benutzer verwalten…“ an. Bedienst du allein: einfach überspringen.")
        g = tk.Frame(p, bg=BG)
        g.pack(anchor="w")
        self.v_uname, self.v_upin = tk.StringVar(), tk.StringVar()
        label(g, "Name:").grid(row=0, column=0, sticky="w", pady=2, padx=(0, 8))
        ttk.Entry(g, textvariable=self.v_uname, width=24).grid(row=0, column=1, sticky="w")
        label(g, "PIN:").grid(row=1, column=0, sticky="w", pady=2, padx=(0, 8))
        ttk.Entry(g, textvariable=self.v_upin, show="•", width=24).grid(row=1, column=1, sticky="w")
        ttk.Button(p, text="Admin anlegen", command=self._add_admin).pack(anchor="w", pady=8)
        self.lbl4 = self._status(p)

    def _add_admin(self):
        try:
            self._call("POST", "/users", {"name": self.v_uname.get().strip(), "role": "admin",
                                          "pin": self.v_upin.get()})
            r = self.client.post("/auth/login", {"name": self.v_uname.get().strip(), "pin": self.v_upin.get()})
            self.client.set_session(r["token"], r["user"])
            self.lbl4.config(text=f"„{r['user']['name']}“ angelegt und angemeldet.", fg=OK)
            self.done_notes.append(f"Admin: {r['user']['name']}")
        except ClientError as e:
            self.lbl4.config(text=e.detail or e.code, fg=ERR)

    def _step5(self, p):
        label(p, "Geschafft!", font=F(16, "bold")).pack(anchor="w", pady=(0, 10))
        self._text(p, ("Eingerichtet:\n  • " + "\n  • ".join(self.done_notes)) if self.done_notes
                   else "Nichts geändert – alles lässt sich später in den Tabs einstellen.")
        self._text(p, "Nächste Schritte:\n"
                      "  • Titel aus dem Tab „Bibliothek“ in die Playlist ziehen oder mit dem „Generator“ füllen\n"
                      "  • Nachrichten, Jingles & Co. im Tab „Zeitplan“ planen\n"
                      "  • ▶ Play drücken – Funkpult sendet auch weiter, wenn dieses Fenster zu ist", fg=DIM)


def should_show(status: dict, settings: dict, playlist_len: int = 0) -> bool:
    """Nur bei einer wirklich leeren Installation von selbst zeigen."""
    if not settings or settings.get("ui.wizard_done") or playlist_len:
        return False
    rep = status.get("import_report") or {}
    lib = status.get("library") or {}
    return (not rep.get("titel")) and not status.get("streams") and not lib.get("checked") and \
        not status.get("users_exist")
