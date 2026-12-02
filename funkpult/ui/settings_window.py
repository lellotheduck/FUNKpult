"""Einstellungsfenster (⌘,). Abschnitt „Stunden-Jingle“ – auf Wunsch aus der Hauptansicht hierher verlegt."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from funkpult.client import ClientError
from funkpult.core.media import AUDIO_EXT
from funkpult.ui.dialogs import INTERVALS, RESUME, WHEN, _key, _label
from funkpult.ui.widgets import BG, DIM, F, label, make_dropzone

HOURLY_GROUP = "stundenjingle"


class HourlyJingleForm(tk.Frame):
    """Der Stunden-Jingle ist ein Ereignis der Gruppe „stundenjingle“; es wird nur hier bearbeitet."""

    def __init__(self, master, app, client):
        super().__init__(master, bg=BG, padx=14, pady=12)
        self.app, self.client = app, client
        self.event_id = None
        self.on = tk.BooleanVar(value=False)
        self.path = tk.StringVar()
        self.interval = tk.StringVar(value=_label(INTERVALS, 60))
        self.minute = tk.IntVar(value=0)
        self.from_h = tk.IntVar(value=0)
        self.to_h = tk.IntVar(value=24)
        self.when = tk.StringVar(value=_label(WHEN, "exact"))
        self.max_wait = tk.IntVar(value=15)
        self.fade_out = tk.DoubleVar(value=3.0)
        self.fade_in = tk.DoubleVar(value=3.0)
        self.resume = tk.StringVar(value=_label(RESUME, "position"))

        ttk.Checkbutton(self, text="Stunden-Jingle spielen", variable=self.on).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        r = 1
        self.zone = make_dropzone(app, self, "Datei hierher ziehen oder klicken", self._set_files, self._choose, 2)
        label(self, "Datei:").grid(row=r, column=0, sticky="nw", pady=3)
        self.zone.grid(row=r, column=1, columnspan=2, sticky="we", pady=3); r += 1

        def row(text, widget, hint=""):
            nonlocal r
            label(self, text).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
            widget.grid(row=r, column=1, sticky="w", pady=3)
            if hint:
                label(self, hint, fg=DIM, font=F(8)).grid(row=r, column=2, sticky="w", padx=6)
            r += 1

        row("Wie oft:", ttk.Combobox(self, textvariable=self.interval, state="readonly", width=20,
                                     values=[lab for _, lab in INTERVALS]))
        row("Zur Minute:", ttk.Spinbox(self, from_=0, to=59, textvariable=self.minute, width=6), "0 = volle Stunde")
        fr = tk.Frame(self, bg=BG)
        ttk.Spinbox(fr, from_=0, to=23, textvariable=self.from_h, width=5).pack(side="left")
        label(fr, " bis ").pack(side="left")
        ttk.Spinbox(fr, from_=1, to=24, textvariable=self.to_h, width=5).pack(side="left")
        label(fr, " Uhr").pack(side="left")
        row("Nur von:", fr)
        row("Zeitpunkt:", ttk.Combobox(self, textvariable=self.when, state="readonly", width=32,
                                       values=[lab for _, lab in WHEN]))
        row("Max. warten:", ttk.Spinbox(self, from_=0, to=240, textvariable=self.max_wait, width=6),
            "Min. (nur „nach dem Titel“, 0 = unbegrenzt)")
        row("Fade-Out davor:", ttk.Spinbox(self, from_=0, to=15, increment=0.5, textvariable=self.fade_out, width=6), "Sek.")
        row("Fade-In danach:", ttk.Spinbox(self, from_=0, to=15, increment=0.5, textvariable=self.fade_in, width=6), "Sek.")
        row("Danach weiter:", ttk.Combobox(self, textvariable=self.resume, state="readonly", width=24,
                                           values=[lab for _, lab in RESUME]))
        self.lbl_next = label(self, "", fg=DIM, font=F(9))
        self.lbl_next.grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0)); r += 1
        bar = tk.Frame(self, bg=BG)
        bar.grid(row=r, column=0, columnspan=3, sticky="we", pady=(10, 0))
        ttk.Button(bar, text="Speichern", command=self.save).pack(side="right")
        ttk.Button(bar, text="▶ Jetzt testen", command=self.test_now).pack(side="left")
        self.load()

    # ------------------------------------------------------------------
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

    def load(self):
        try:
            evs = self.client.get("/events")["events"]
        except ClientError as e:
            self.lbl_next.config(text=f"Sendekern nicht erreichbar: {e.detail}")
            return
        ev = next((e for e in evs if e.get("group_name") == HOURLY_GROUP), None)
        if not ev:
            self.lbl_next.config(text="Noch kein Stunden-Jingle eingerichtet.")
            return
        self.event_id = ev["id"]
        t, rule = ev["trigger"], ev["insert_rule"]
        self.on.set(ev["enabled"])
        self.path.set((ev.get("actions") or [{}])[0].get("path", ""))
        self.zone.label.config(text=self._zone_text())
        self.interval.set(_label(INTERVALS, t.get("interval_min", 60)))
        self.minute.set(t.get("minute", 0))
        self.from_h.set(t.get("from_hour", 0))
        self.to_h.set(t.get("to_hour", 24))
        self.when.set(_label(WHEN, rule.get("when", rule.get("wait") == "after_track" and "after_track" or "exact")))
        self.max_wait.set(rule.get("max_wait_min", 15))
        self.fade_out.set(rule.get("fade_out", 3.0))
        self.fade_in.set(rule.get("fade_in", 3.0))
        self.resume.set(_label(RESUME, rule.get("resume", "position")))
        nf = ev.get("next_fire")
        self.lbl_next.config(text=f"Nächster Termin: {nf[11:16]} Uhr" if nf and ev["enabled"] else "")

    def _data(self) -> dict | None:
        if not self.path.get():
            messagebox.showwarning("Funkpult", "Bitte eine Jingle-Datei wählen.", parent=self)
            return None
        try:
            return {
                "name": "Stunden-Jingle", "group_name": HOURLY_GROUP, "enabled": self.on.get(),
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
            return None

    def save(self) -> bool:
        data = self._data()
        if data is None:
            return False
        try:
            if self.event_id:
                self.client.patch(f"/events/{self.event_id}", data)
            else:
                self.event_id = self.client.post("/events", data)["id"]
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail, parent=self)
            return False
        self.load()
        self.app.set_status("Stunden-Jingle gespeichert")
        return True

    def test_now(self):
        if self.save() and self.event_id:
            try:
                self.client.post(f"/events/{self.event_id}/run")
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail, parent=self)


class SettingsWindow(tk.Toplevel):
    _instance = None

    @classmethod
    def open(cls, app, client):
        if cls._instance is not None and cls._instance.winfo_exists():
            cls._instance.lift()
            return cls._instance
        cls._instance = cls(app, client)
        return cls._instance

    def __init__(self, app, client):
        super().__init__(app)
        self.title("Einstellungen")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)
        self.hourly = HourlyJingleForm(nb, app, client)
        nb.add(self.hourly, text="Stunden-Jingle")
        self.bind("<Escape>", lambda e: self.destroy())
