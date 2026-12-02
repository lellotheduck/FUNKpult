"""Zeitplan wie RadioBOSS: Ereignisliste, Ereignis-Editor (Was/Wann/Wie), Tagesübersicht, Zeitmarken."""

from __future__ import annotations

import os
import re
import tkinter as tk
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox, simpledialog, ttk

from funkpult.client import ClientError
from funkpult.core import scheduler as sch
from funkpult.core.media import AUDIO_EXT
from funkpult.ui.dialogs import FILE_TYPES, INTERVALS, _key, _label
from funkpult.ui.widgets import (BG, BG2, DIM, ERR, FG, OK, WARN, F, fmt_time, label, make_dropzone,
                                 scrolled_tree)

HOURLY_GROUP = "stundenjingle"
COLORS = [("", "keine"), ("#e57373", "Rot"), ("#81c784", "Grün"), ("#64b5f6", "Blau"), ("#ffb74d", "Orange"),
          ("#ba68c8", "Lila"), ("#90a4ae", "Grau")]
POSITIONS = [("after_current", "nach dem laufenden Titel"), ("after_scheduled", "nach den geplanten Titeln"),
             ("end", "ans Ende der Playlist"), ("replace_scheduled", "geplante Titel ersetzen"),
             ("replace_all", "Playlist ersetzen")]
RESUMES = [("position", "Playlist an der Stelle fortsetzen"), ("start", "unterbrochenen Titel von vorn"),
           ("next", "mit dem nächsten Titel weiter")]
TIMEOUTS = [("play_now", "dann sofort spielen (Fade)"), ("delete", "dann verwerfen")]
EXPIRY = [("stop", "keine weiteren Starts"), ("disable", "Ereignis deaktivieren"), ("delete", "Ereignis löschen")]
COMMANDS = [("play", "Wiedergabe starten", None), ("stop", "Stopp", None), ("pause", "Pause", None),
            ("next", "Nächster Titel", None), ("volume", "Lautstärke setzen", "Lautstärke 0–100:"),
            ("scheduler_off", "Zeitplan aus", "Für wie viele Minuten? (0 = dauerhaft)"),
            ("scheduler_on", "Zeitplan an", None),
            ("event_enable", "Ereignis einschalten", "Name des Ereignisses:"),
            ("event_disable", "Ereignis ausschalten", "Name des Ereignisses:"),
            ("group_enable", "Gruppe einschalten", "Name der Gruppe:"),
            ("group_disable", "Gruppe ausschalten", "Name der Gruppe:"),
            ("clear_playlist", "Playlist leeren", "„all“, „up“ (oberhalb) oder „down“ (unterhalb):"),
            ("source_on", "Quelle einschalten (Live/Relay)", "Name der Quelle:"),
            ("source_off", "Quelle ausschalten (Live/Relay)", "Name der Quelle:")]
FOLDER_MODES = [("folder_random", "zufällige Datei"), ("folder_newest", "neueste Datei"),
                ("folder_oldest", "älteste Datei"), ("folder_first", "erste Datei (alphabetisch)"),
                ("folder_all", "alle Dateien")]


WD_LONG = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]


def de_short(d: datetime) -> str:
    """„Mi 02.12. 12:00“ – unabhängig von der Spracheinstellung des Systems."""
    return f"{sch.WEEKDAYS[d.weekday()]} {d:%d.%m. %H:%M}"


def describe_action(a: dict) -> str:
    t = a.get("type")
    if t == "file":
        return f"♪ {os.path.basename(a.get('path', ''))}"
    if t and t.startswith("folder_"):
        return f"📁 {_label([(k, v) for k, v in FOLDER_MODES], t)} aus {os.path.basename(a.get('path', '').rstrip('/'))}"
    if t == "playlist":
        return f"☰ Playlist {os.path.basename(a.get('path', ''))}"
    if t == "track_list":
        return f"🎲 zufällig: {_label(FILE_TYPES, a.get('file_type', 'jingle'))}"
    if t == "generate":
        from funkpult.ui.generator import describe_generate
        return describe_generate(a)
    if t == "command":
        lab = next((lab for k, lab, _q in COMMANDS if k == a.get("command")), a.get("command"))
        return f"⚙ {lab}" + (f" ({a['value']})" if a.get("value") not in (None, "") else "")
    return str(a)


def _ints(text: str, lo: int, hi: int) -> list[int]:
    """„6-21, 23“ -> [6..21, 23]"""
    out = set()
    for part in re.split(r"[,\s;]+", text.strip()):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    bad = [x for x in out if not lo <= x <= hi]
    if bad:
        raise ValueError(f"{bad[0]} liegt außerhalb {lo}–{hi}")
    return sorted(out)


def _date_in(text: str) -> str | None:
    text = text.strip()
    if not text:
        return None
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if m:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    return date.fromisoformat(text).isoformat()


def _date_out(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y") if iso else ""


class EventEditor(tk.Toplevel):
    def __init__(self, app, client, ev: dict | None, groups: list[str]):
        super().__init__(app)
        self.app, self.client = app, client
        self.title("Ereignis bearbeiten" if ev else "Neues Ereignis")
        self.configure(bg=BG)
        self.transient(app)
        self.result = None
        ev = ev or {"trigger": {"type": "schedule", "times": ["12:00"]}, "insert_rule": {}, "actions": [],
                    "enabled": True, "name": "Neues Ereignis"}
        self.actions = [dict(a) for a in ev.get("actions", [])]
        trig = ev.get("trigger", {})
        rule = sch.validate_insert_rule(ev.get("insert_rule", {}))
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        self.p_what, self.p_when, self.p_how = (tk.Frame(nb, bg=BG, padx=12, pady=10) for _ in range(3))
        nb.add(self.p_what, text="Was")
        nb.add(self.p_when, text="Wann")
        nb.add(self.p_how, text="Wie")
        self._build_what(ev, groups)
        self._build_when(trig)
        self._build_how(rule, ev)
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=10, pady=10)
        self.lbl_err = label(bar, "", fg=ERR, font=F(9))
        self.lbl_err.pack(side="left")
        ttk.Button(bar, text="Abbrechen", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Speichern", command=self._save).pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self._update_preview()

    # --------------------------------------------------------------- Was
    def _build_what(self, ev, groups):
        p = self.p_what
        self.v_name = tk.StringVar(value=ev.get("name", ""))
        self.v_group = tk.StringVar(value=ev.get("group_name", ""))
        self.v_color = tk.StringVar(value=_label(COLORS, ev.get("color", "")))
        self.v_on = tk.BooleanVar(value=ev.get("enabled", True))
        g = tk.Frame(p, bg=BG)
        g.pack(fill="x")
        label(g, "Name:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=self.v_name, width=34).grid(row=0, column=1, sticky="w")
        label(g, "Gruppe:").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Combobox(g, textvariable=self.v_group, values=groups, width=20).grid(row=1, column=1, sticky="w")
        label(g, "Farbe:").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Combobox(g, textvariable=self.v_color, values=[lab for _, lab in COLORS], state="readonly",
                     width=10).grid(row=2, column=1, sticky="w")
        ttk.Checkbutton(g, text="Ereignis aktiv", variable=self.v_on).grid(row=3, column=1, sticky="w")
        label(p, "Aktionen (werden der Reihe nach ausgeführt bzw. eingefügt):", fg=DIM).pack(anchor="w", pady=(8, 2))
        self.lst = tk.Listbox(p, height=6, bg=BG2, fg=FG, highlightthickness=0, borderwidth=0, width=60)
        self.lst.pack(fill="x")
        bar = tk.Frame(p, bg=BG)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="+ Datei", style="Small.TButton", command=self._add_file).pack(side="left")
        mb = ttk.Menubutton(bar, text="+ Ordner ▾", style="Small.TButton")
        m = tk.Menu(mb, tearoff=0)
        for k, lab in FOLDER_MODES:
            m.add_command(label=lab, command=lambda k=k: self._add_folder(k))
        mb["menu"] = m
        mb.pack(side="left", padx=3)
        ttk.Button(bar, text="+ M3U", style="Small.TButton", command=self._add_m3u).pack(side="left")
        mb2 = ttk.Menubutton(bar, text="+ Zufall ▾", style="Small.TButton")
        m2 = tk.Menu(mb2, tearoff=0)
        for k, lab in FILE_TYPES:
            m2.add_command(label=lab, command=lambda k=k: self._add({"type": "track_list", "file_type": k,
                                                                     "source": "type"}))
        mb2["menu"] = m2
        mb2.pack(side="left", padx=3)
        mb3 = ttk.Menubutton(bar, text="+ Befehl ▾", style="Small.TButton")
        m3 = tk.Menu(mb3, tearoff=0)
        for k, lab, q in COMMANDS:
            m3.add_command(label=lab, command=lambda k=k, q=q: self._add_command(k, q))
        mb3["menu"] = m3
        mb3.pack(side="left")
        ttk.Button(bar, text="+ Generator", style="Small.TButton", command=self._add_generate).pack(side="left",
                                                                                                padx=3)
        ttk.Button(bar, text="Platzhalter…", style="Small.TButton", command=self._add_pattern).pack(side="left")
        ttk.Button(bar, text="Entfernen", style="Small.TButton", command=self._remove).pack(side="left")
        zone = make_dropzone(self.app, p, "Audiodateien hierher ziehen", self._drop, self._add_file, height=1)
        zone.pack(fill="x", pady=(4, 0))
        label(p, "Platzhalter im Dateinamen: ?yyyy ?mm ?dd ?hh ?nn ?wd ?wk ?any, Verschiebung z. B. ?+1d – "
                 "Beispiel: News/news_?yyyy?mm?dd_?hh.mp3", fg=DIM, font=F(8), wraplength=520,
              justify="left").pack(anchor="w", pady=(4, 0))
        self._refresh_actions()

    def _refresh_actions(self):
        self.lst.delete(0, "end")
        for a in self.actions:
            self.lst.insert("end", describe_action(a))

    def _add(self, a):
        self.actions.append(a)
        self._refresh_actions()
        self._update_preview()

    def _drop(self, files):
        for f in files:
            if os.path.splitext(f)[1].lower() in AUDIO_EXT:
                self._add({"type": "file", "path": f})

    def _add_file(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXT))
        for p in filedialog.askopenfilenames(parent=self, filetypes=[("Audiodateien", exts), ("Alle", "*.*")]):
            self._add({"type": "file", "path": p})

    def _add_folder(self, mode):
        d = filedialog.askdirectory(parent=self)
        if d:
            self._add({"type": mode, "path": d})

    def _add_m3u(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Playlist", "*.m3u *.m3u8")])
        if p:
            self._add({"type": "playlist", "path": p})

    def _add_pattern(self):
        p = simpledialog.askstring("Datei mit Platzhaltern", "Pfad, z. B. /Users/…/News/news_?yyyy?mm?dd_?hh.mp3",
                                   parent=self)
        if p:
            self._add({"type": "file", "path": p.strip()})

    def _add_generate(self):
        from funkpult.ui.generator import GenerateActionDialog
        try:
            presets = self.client.get("/generator", timeout=5)["presets"]
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            return
        r = GenerateActionDialog(self, presets).show()
        if r:
            self._add(r)

    def _add_command(self, cmd, question):
        a = {"type": "command", "command": cmd}
        if question:
            v = simpledialog.askstring("Befehl", question, parent=self)
            if v is None:
                return
            a["value"] = int(v) if v.strip().isdigit() else v.strip()
        self._add(a)

    def _remove(self):
        for i in reversed(self.lst.curselection()):
            del self.actions[i]
        self._refresh_actions()
        self._update_preview()

    # -------------------------------------------------------------- Wann
    def _build_when(self, trig):
        p = self.p_when
        self.v_type = tk.StringVar(value=trig.get("type", "schedule"))
        top = tk.Frame(p, bg=BG)
        top.pack(fill="x")
        ttk.Radiobutton(top, text="Termine (wie RadioBOSS)", value="schedule", variable=self.v_type,
                        command=self._switch_type).pack(side="left")
        ttk.Radiobutton(top, text="Intervall", value="interval", variable=self.v_type,
                        command=self._switch_type).pack(side="left", padx=10)
        # Termine
        f = self.f_sched = tk.Frame(p, bg=BG)
        t = trig if trig.get("type", "schedule") == "schedule" else {}
        self.v_date = tk.StringVar(value=_date_out(t.get("date")))
        self.v_once = tk.BooleanVar(value=t.get("once", False))
        self.v_year = tk.BooleanVar(value=t.get("every_year", False))
        self.v_times = tk.StringVar(value=", ".join(x[:8] if x.endswith(":00") is False else x[:5]
                                                    for x in t.get("times", [])))
        self.v_hours = tk.StringVar(value=sch._ranges(t.get("hours", [])).replace("–", "-"))
        self.v_minutes = tk.StringVar(value=", ".join(str(m) for m in t.get("minutes", [])))
        self.v_wd = [tk.BooleanVar(value=i in t.get("weekdays", [])) for i in range(7)]
        self.v_weeks = {w: tk.BooleanVar(value=w in t.get("weeks", [])) for w in (1, 2, 3, 4, 5, -1)}
        self.v_rep = tk.IntVar(value=t.get("repeat_every_min", 0))
        self.v_repmax = tk.IntVar(value=t.get("repeat_max", 0))
        self.v_until = tk.StringVar(value=_date_out(t.get("until")))
        self.v_exp = tk.StringVar(value=_label(EXPIRY, t.get("expiry_action", "stop")))
        r = 0

        def row(text, w, hint=""):
            nonlocal r
            label(f, text).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            w.grid(row=r, column=1, sticky="w")
            if hint:
                label(f, hint, fg=DIM, font=F(8)).grid(row=r, column=2, sticky="w", padx=6)
            r += 1
        fr = tk.Frame(f, bg=BG)
        ttk.Entry(fr, textvariable=self.v_date, width=12).pack(side="left")
        ttk.Checkbutton(fr, text="einmalig", variable=self.v_once).pack(side="left", padx=6)
        ttk.Checkbutton(fr, text="jährlich", variable=self.v_year).pack(side="left")
        row("Datum:", fr, "TT.MM.JJJJ – leer = ab sofort")
        row("Uhrzeiten:", ttk.Entry(f, textvariable=self.v_times, width=34), "z. B. 06:00, 18:30")
        fr2 = tk.Frame(f, bg=BG)
        ttk.Entry(fr2, textvariable=self.v_hours, width=12).pack(side="left")
        label(fr2, "  Minuten").pack(side="left")
        ttk.Entry(fr2, textvariable=self.v_minutes, width=12).pack(side="left", padx=4)
        row("oder Stunden:", fr2, "z. B. 6-21 und 0, 30")
        fr3 = tk.Frame(f, bg=BG)
        for i, n in enumerate(sch.WEEKDAYS):
            ttk.Checkbutton(fr3, text=n, variable=self.v_wd[i], command=self._update_preview).pack(side="left")
        row("Wochentage:", fr3, "keiner = täglich")
        fr4 = tk.Frame(f, bg=BG)
        for w, n in sch.WEEK_LABELS.items():
            ttk.Checkbutton(fr4, text=n, variable=self.v_weeks[w], command=self._update_preview).pack(side="left")
        row("Wochen im Monat:", fr4, "keine = jede Woche")
        fr5 = tk.Frame(f, bg=BG)
        label(fr5, "alle").pack(side="left")
        ttk.Spinbox(fr5, from_=0, to=720, textvariable=self.v_rep, width=5).pack(side="left", padx=3)
        label(fr5, "Min., höchstens").pack(side="left")
        ttk.Spinbox(fr5, from_=0, to=500, textvariable=self.v_repmax, width=5).pack(side="left", padx=3)
        label(fr5, "×").pack(side="left")
        row("Wiederholen:", fr5, "0 = aus / unbegrenzt")
        fr6 = tk.Frame(f, bg=BG)
        ttk.Entry(fr6, textvariable=self.v_until, width=12).pack(side="left")
        ttk.Combobox(fr6, textvariable=self.v_exp, values=[lab for _, lab in EXPIRY], state="readonly",
                     width=22).pack(side="left", padx=6)
        row("Ablauf am:", fr6)
        # Intervall
        g = self.f_int = tk.Frame(p, bg=BG)
        ti = trig if trig.get("type") == "interval" else {}
        self.v_int = tk.StringVar(value=_label(INTERVALS, ti.get("interval_min", 60)))
        self.v_imin = tk.IntVar(value=ti.get("minute", 0))
        self.v_ifrom = tk.IntVar(value=ti.get("from_hour", 0))
        self.v_ito = tk.IntVar(value=ti.get("to_hour", 24))
        ttk.Combobox(g, textvariable=self.v_int, values=[lab for _, lab in INTERVALS], state="readonly",
                     width=18).grid(row=0, column=0, sticky="w", pady=3)
        label(g, " zur Minute ").grid(row=0, column=1)
        ttk.Spinbox(g, from_=0, to=59, textvariable=self.v_imin, width=5).grid(row=0, column=2)
        label(g, " von ").grid(row=0, column=3)
        ttk.Spinbox(g, from_=0, to=23, textvariable=self.v_ifrom, width=4).grid(row=0, column=4)
        label(g, " bis ").grid(row=0, column=5)
        ttk.Spinbox(g, from_=1, to=24, textvariable=self.v_ito, width=4).grid(row=0, column=6)
        label(g, " Uhr").grid(row=0, column=7)
        self.lbl_prev = label(p, "", fg=OK, font=F(9), justify="left", wraplength=540, anchor="w")
        self.lbl_prev.pack(side="bottom", fill="x", pady=(8, 0))
        for v in (self.v_date, self.v_times, self.v_hours, self.v_minutes, self.v_until, self.v_int):
            v.trace_add("write", lambda *a: self._update_preview())
        for v in (self.v_once, self.v_year, self.v_rep, self.v_repmax, self.v_imin, self.v_ifrom, self.v_ito):
            v.trace_add("write", lambda *a: self._update_preview())
        self._switch_type()

    def _switch_type(self):
        if self.v_type.get() == "schedule":
            self.f_int.pack_forget()
            self.f_sched.pack(fill="x", pady=(8, 0))
        else:
            self.f_sched.pack_forget()
            self.f_int.pack(fill="x", pady=(8, 0))
        self._update_preview()

    def _trigger(self) -> dict:
        if self.v_type.get() == "interval":
            return {"type": "interval", "interval_min": _key(INTERVALS, self.v_int.get()),
                    "minute": int(self.v_imin.get()), "from_hour": int(self.v_ifrom.get()),
                    "to_hour": int(self.v_ito.get())}
        times = [x for x in re.split(r"[,\s;]+", self.v_times.get().strip()) if x]
        return {"type": "schedule", "date": _date_in(self.v_date.get()), "once": self.v_once.get(),
                "every_year": self.v_year.get(), "times": times,
                "hours": _ints(self.v_hours.get(), 0, 23) if self.v_hours.get().strip() else [],
                "minutes": _ints(self.v_minutes.get(), 0, 59) if self.v_minutes.get().strip() else [],
                "weekdays": [i for i, v in enumerate(self.v_wd) if v.get()],
                "weeks": [w for w, v in self.v_weeks.items() if v.get()],
                "repeat_every_min": int(self.v_rep.get() or 0), "repeat_max": int(self.v_repmax.get() or 0),
                "until": _date_in(self.v_until.get()), "expiry_action": _key(EXPIRY, self.v_exp.get())}

    def _update_preview(self):
        try:
            trig = sch.validate_trigger(self._trigger())
            now = datetime.now()
            nxt, cur = [], now
            for _ in range(5):
                nf = sch.next_fire(trig, cur)
                if nf is None:
                    break
                nxt.append(nf)
                cur = nf
            txt = sch.describe(trig) + "\nNächste Termine: " + (
                ", ".join(de_short(d) for d in nxt) if nxt else "keine")
            self.lbl_prev.config(text=txt, fg=OK)
        except (ValueError, tk.TclError) as e:
            self.lbl_prev.config(text=f"⚠ {e}", fg=WARN)

    # --------------------------------------------------------------- Wie
    def _build_how(self, rule, ev):
        p = self.p_how
        self.v_pos = tk.StringVar(value=_label(POSITIONS, rule["position"]))
        self.v_wait = tk.StringVar(value=rule["wait"])
        self.v_fo = tk.DoubleVar(value=rule["fade_out"])
        self.v_fi = tk.DoubleVar(value=rule["fade_in"])
        self.v_res = tk.StringVar(value=_label(RESUMES, rule["resume"]))
        self.v_maxw = tk.IntVar(value=rule["max_wait_min"])
        self.v_tout = tk.StringVar(value=_label(TIMEOUTS, rule["on_timeout"]))
        self.v_eas = tk.BooleanVar(value=rule["end_at_start"])
        self.v_shuf = tk.BooleanVar(value=rule["shuffle"])
        self.v_sched = tk.BooleanVar(value=rule["as_scheduled"])
        self.v_title = tk.BooleanVar(value=rule["send_name_as_title"])
        self.v_stop = tk.BooleanVar(value=rule["skip_if_stopped"])
        self.v_pend = tk.BooleanVar(value=rule["skip_if_scheduled_pending"])
        sw = rule.get("sweeper") or {}
        self.v_swf = tk.StringVar(value=sw.get("folder", ""))
        self.v_sws = tk.DoubleVar(value=sw.get("max_sec", 15))
        r = 0

        def row(text, w, hint=""):
            nonlocal r
            label(p, text).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            w.grid(row=r, column=1, sticky="w")
            if hint:
                label(p, hint, fg=DIM, font=F(8)).grid(row=r, column=2, sticky="w", padx=6)
            r += 1
        row("Einfügen:", ttk.Combobox(p, textvariable=self.v_pos, values=[lab for _, lab in POSITIONS],
                                      state="readonly", width=28))
        fr = tk.Frame(p, bg=BG)
        ttk.Radiobutton(fr, text="sofort (mit Fade-Out)", value="immediate", variable=self.v_wait).pack(side="left")
        ttk.Radiobutton(fr, text="nach dem laufenden Titel", value="after_track",
                        variable=self.v_wait).pack(side="left", padx=8)
        row("Start:", fr)
        fr2 = tk.Frame(p, bg=BG)
        ttk.Spinbox(fr2, from_=0, to=15, increment=0.5, textvariable=self.v_fo, width=5).pack(side="left")
        label(fr2, " Sek. Fade-Out, ").pack(side="left")
        ttk.Spinbox(fr2, from_=0, to=15, increment=0.5, textvariable=self.v_fi, width=5).pack(side="left")
        label(fr2, " Sek. Fade-In").pack(side="left")
        row("Blenden:", fr2)
        row("Danach:", ttk.Combobox(p, textvariable=self.v_res, values=[lab for _, lab in RESUMES],
                                    state="readonly", width=30), "bei „sofort“")
        fr3 = tk.Frame(p, bg=BG)
        ttk.Spinbox(fr3, from_=0, to=240, textvariable=self.v_maxw, width=5).pack(side="left")
        label(fr3, " Min., ").pack(side="left")
        ttk.Combobox(fr3, textvariable=self.v_tout, values=[lab for _, lab in TIMEOUTS], state="readonly",
                     width=24).pack(side="left")
        row("Max. warten:", fr3, "bei „nach dem Titel“, 0 = unbegrenzt")
        fr4 = tk.Frame(p, bg=BG)
        ttk.Entry(fr4, textvariable=self.v_swf, width=26).pack(side="left")
        ttk.Button(fr4, text="…", width=3, style="Small.TButton",
                   command=lambda: self.v_swf.set(filedialog.askdirectory(parent=self) or self.v_swf.get())
                   ).pack(side="left", padx=3)
        label(fr4, " max.").pack(side="left")
        ttk.Spinbox(fr4, from_=1, to=60, textvariable=self.v_sws, width=4).pack(side="left")
        label(fr4, " Sek.").pack(side="left")
        row("Sweeper davor:", fr4, "nur bei „sofort“")
        for var, text in ((self.v_eas, "Ende zur Startzeit (früher starten, damit es zur Uhrzeit endet)"),
                          (self.v_shuf, "Titel vor dem Einfügen mischen"),
                          (self.v_sched, "als geplante Titel einfügen (nach dem Abspielen entfernen)"),
                          (self.v_title, "Ereignisname als Streamtitel senden"),
                          (self.v_stop, "nicht ausführen, wenn die Wiedergabe gestoppt ist"),
                          (self.v_pend, "nicht ausführen, wenn noch geplante Titel anstehen")):
            ttk.Checkbutton(p, text=text, variable=var).grid(row=r, column=0, columnspan=3, sticky="w")
            r += 1
        self.v_ovl = tk.BooleanVar(value=rule["overlay"])
        self.v_duck = tk.DoubleVar(value=rule["duck_db"])
        fr5 = tk.Frame(p, bg=BG)
        ttk.Checkbutton(fr5, text="über die Musik legen (Overlay) – Musik absenken um", variable=self.v_ovl).pack(
            side="left")
        ttk.Spinbox(fr5, from_=-40, to=0, increment=1, width=5, textvariable=self.v_duck).pack(side="left", padx=4)
        label(fr5, "dB (0 = nicht absenken)", fg=DIM, font=F(8)).pack(side="left")
        fr5.grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def _rule(self) -> dict:
        sw = {"folder": self.v_swf.get(), "max_sec": float(self.v_sws.get())} if self.v_swf.get().strip() else None
        return {"position": _key(POSITIONS, self.v_pos.get()), "wait": self.v_wait.get(),
                "fade_out": float(self.v_fo.get()), "fade_in": float(self.v_fi.get()),
                "resume": _key(RESUMES, self.v_res.get()), "max_wait_min": int(self.v_maxw.get()),
                "on_timeout": _key(TIMEOUTS, self.v_tout.get()), "end_at_start": self.v_eas.get(),
                "shuffle": self.v_shuf.get(), "as_scheduled": self.v_sched.get(),
                "send_name_as_title": self.v_title.get(), "skip_if_stopped": self.v_stop.get(),
                "skip_if_scheduled_pending": self.v_pend.get(), "sweeper": sw,
                "overlay": self.v_ovl.get(), "duck_db": float(self.v_duck.get())}

    def _save(self):
        try:
            data = {"name": self.v_name.get().strip() or "Ereignis", "group_name": self.v_group.get().strip(),
                    "color": _key(COLORS, self.v_color.get()), "enabled": self.v_on.get(),
                    "trigger": sch.validate_trigger(self._trigger()), "actions": self.actions,
                    "insert_rule": sch.validate_insert_rule(self._rule())}
        except (ValueError, tk.TclError) as e:
            self.lbl_err.config(text=f"⚠ {e}")
            return
        if data["group_name"] == HOURLY_GROUP:
            self.lbl_err.config(text="⚠ Diese Gruppe ist für den Stunden-Jingle reserviert")
            return
        if not self.actions:
            self.lbl_err.config(text="⚠ Bitte unter „Was“ mindestens eine Aktion hinzufügen")
            return
        self.result = data
        self.destroy()

    def show(self):
        self.grab_set()
        self.wait_window()
        return self.result


class DayOverview(tk.Toplevel):
    """Tagesübersicht: alle Termine eines Tages als Balken, Konflikte rot."""

    def __init__(self, app, client):
        super().__init__(app)
        self.app, self.client = app, client
        self.title("Tagesübersicht Zeitplan")
        self.configure(bg=BG, padx=12, pady=10)
        self.day = date.today()
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        ttk.Button(top, text="◀", width=3, command=lambda: self._go(-1)).pack(side="left")
        self.lbl = label(top, "", font=F(12, "bold"))
        self.lbl.pack(side="left", padx=10)
        ttk.Button(top, text="▶", width=3, command=lambda: self._go(1)).pack(side="left")
        ttk.Button(top, text="Heute", command=self._today).pack(side="left", padx=8)
        self.lbl_conf = label(top, "", fg=ERR)
        self.lbl_conf.pack(side="right")
        self.cv = tk.Canvas(self, width=900, height=170, bg=BG2, highlightthickness=0)
        self.cv.pack(fill="x", pady=8)
        self.tree = scrolled_tree(self, ("at", "name", "dur", "info"), ("Zeit", "Ereignis", "Dauer", "Hinweis"),
                                  (70, 260, 60, 360), height=10)
        self.tree.frame.pack(fill="both", expand=True)
        self.tree.tag_configure("conflict", foreground=ERR)
        self.tree.tag_configure("off", foreground=DIM)
        self._load()

    def _go(self, d):
        self.day += timedelta(days=d)
        self._load()

    def _today(self):
        self.day = date.today()
        self._load()

    def _load(self):
        self.lbl.config(text=f"{WD_LONG[self.day.weekday()]}, {self.day:%d.%m.%Y}")
        try:
            data = self.client.get(f"/events/preview?date={self.day.isoformat()}")
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail, parent=self)
            return
        runs = [r for r in data["runs"] if r["group"] != HOURLY_GROUP or True]
        c = self.cv
        c.delete("all")
        w = int(c["width"])
        x0, x1 = 40, w - 10
        for h in range(0, 25, 2):
            x = x0 + (x1 - x0) * h / 24
            c.create_line(x, 0, x, 170, fill="#3a404c")
            c.create_text(x, 160, text=f"{h:02d}", fill=DIM, font=F(8))
        names = []
        for r in runs:
            if r["name"] not in names:
                names.append(r["name"])
        lane_h = max(10, min(22, 140 // max(1, len(names))))
        for r in runs:
            at = datetime.fromisoformat(r["at"])
            mins = at.hour * 60 + at.minute + at.second / 60
            x = x0 + (x1 - x0) * mins / 1440
            wbar = max(3, (x1 - x0) * (r["duration_s"] / 60) / 1440)
            y = 6 + names.index(r["name"]) * lane_h
            col = ERR if r["conflicts"] else (r["color"] or "#64b5f6")
            if not r["active"]:
                col = "#555c66"
            c.create_rectangle(x, y, x + wbar, y + lane_h - 3, fill=col, outline="")
        for i, n in enumerate(names):
            c.create_text(4, 6 + i * lane_h + lane_h / 2, text=n[:6], anchor="w", fill=DIM, font=F(7))
        self.tree.delete(*self.tree.get_children())
        for r in runs:
            at = datetime.fromisoformat(r["at"])
            info = ("⚠ Überschneidung mit " + ", ".join(sorted(set(r["conflicts"])))) if r["conflicts"] else (
                "aus" if not r["active"] else ("nach dem Titel" if r["wait"] == "after_track" else "sofort"))
            tag = "conflict" if r["conflicts"] else ("off" if not r["active"] else "")
            self.tree.insert("", "end", values=(f"{at:%H:%M:%S}", r["name"], fmt_time(r["duration_s"]), info),
                             tags=(tag,) if tag else ())
        n = sum(1 for r in runs if r["conflicts"])
        self.lbl_conf.config(text=f"⚠ {n} Termine mit Überschneidung" if n else "keine Überschneidungen",
                             fg=ERR if n else OK)


class MarkerDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.title("Zeitmarke einfügen")
        self.configure(bg=BG, padx=16, pady=12)
        self.transient(app)
        self.result = None
        nxt = (datetime.now() + timedelta(hours=1)).replace(minute=0, second=0)
        self.v_time = tk.StringVar(value=f"{nxt:%H:%M}")
        self.v_mode = tk.StringVar(value="soft")
        self.v_fade = tk.DoubleVar(value=2.0)
        label(self, "Uhrzeit:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(self, textvariable=self.v_time, width=10).grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(self, text="weich – laufenden Titel zu Ende spielen, dann hinter die Marke springen",
                        value="soft", variable=self.v_mode).grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(self, text="hart – zur Uhrzeit ausblenden und hinter die Marke springen",
                        value="hard", variable=self.v_mode).grid(row=2, column=0, columnspan=2, sticky="w")
        label(self, "Fade-Out (hart):").grid(row=3, column=0, sticky="w", pady=3)
        ttk.Spinbox(self, from_=0, to=10, increment=0.5, textvariable=self.v_fade, width=5).grid(row=3, column=1,
                                                                                               sticky="w")
        label(self, "Titel zwischen dem laufenden und der Marke werden übersprungen, wenn die Zeit erreicht ist. "
                    "Ist die Playlist zu früh dran, läuft sie einfach weiter.", fg=DIM, font=F(8), wraplength=420,
              justify="left").grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        bar = tk.Frame(self, bg=BG)
        bar.grid(row=5, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(bar, text="Abbrechen", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Einfügen", command=self._ok).pack(side="right", padx=6)

    def _ok(self):
        try:
            t = sch._parse_time(self.v_time.get())
            self.result = {"kind": "marker", "time": t, "mode": self.v_mode.get(), "fade_out": float(self.v_fade.get())}
        except (ValueError, tk.TclError) as e:
            messagebox.showwarning("Funkpult", str(e), parent=self)
            return
        self.destroy()

    def show(self):
        self.grab_set()
        self.wait_window()
        return self.result


class ScheduleTab:
    """Inhalt des Tabs „⏰ Zeitplan“."""

    def __init__(self, app, parent, client):
        self.app, self.client = app, client
        self.events: list[dict] = []
        self.groups: list[dict] = []
        t = parent
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x")
        self.btn_on = tk.Label(bar, text="ZEITPLAN AN", bg="#2e7d32", fg="white", font=F(9, "bold"), padx=8, pady=4,
                               cursor="hand2")
        self.btn_on.pack(side="left", padx=(0, 6))
        self.btn_on.bind("<Button-1>", lambda e: self.toggle())
        for text, cmd in (("Neu", self.new), ("Bearbeiten", self.edit), ("Löschen", self.delete)):
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 3))
        bar2 = tk.Frame(t, bg=BG)
        bar2.pack(fill="x", pady=(4, 0))
        ttk.Button(bar2, text="▶ Jetzt ausführen", style="Small.TButton", command=self.run_now).pack(side="left",
                                                                                                    padx=(0, 3))
        ttk.Button(bar2, text="Tagesübersicht…", style="Small.TButton",
                   command=lambda: DayOverview(app, client)).pack(side="left")
        self.mb_groups = ttk.Menubutton(bar2, text="Gruppen ▾", style="Small.TButton")
        self.m_groups = tk.Menu(self.mb_groups, tearoff=0)
        self.mb_groups["menu"] = self.m_groups
        self.mb_groups.pack(side="left", padx=3)
        self.tree = scrolled_tree(t, ("on", "name", "group", "when", "next"),
                                  ("", "Ereignis", "Gruppe", "Zeitplan", "Nächster"), (22, 120, 70, 150, 70), height=9)
        self.tree.frame.pack(fill="both", expand=True, pady=(4, 0))
        self.tree.bind("<Double-1>", lambda e: self.edit())
        self.tree.tag_configure("off", foreground=DIM)
        self.manual = ttk.LabelFrame(t, text=" Manuell: fällige Ereignisse ", padding=6)
        self.mlist = tk.Listbox(self.manual, height=3, bg=BG2, fg=FG, highlightthickness=0, borderwidth=0)
        self.mlist.pack(fill="x")
        mb = tk.Frame(self.manual, bg=BG)
        mb.pack(fill="x", pady=(4, 0))
        ttk.Button(mb, text="Starten", style="Small.TButton", command=self._manual_run).pack(side="left")
        ttk.Button(mb, text="Verwerfen", style="Small.TButton", command=self._manual_dismiss).pack(side="left", padx=4)
        self.lbl_runs = label(t, "Letzte Ausführungen", fg=DIM, font=F(9, "bold"))
        self.lbl_runs.pack(anchor="w", pady=(6, 2))
        self.runs = scrolled_tree(t, ("at", "name", "status"), ("Termin", "Ereignis", "Ergebnis"), (80, 110, 190),
                                  height=5)
        self.runs.frame.pack(fill="both", expand=True)
        self._mq: list[dict] = []

    # ------------------------------------------------------------ Anzeige
    def fill(self, data: dict):
        self.events = [e for e in data["events"] if e.get("group_name") != HOURLY_GROUP]
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        disabled = set(self.app.settings.get("scheduler.disabled_groups") or [])
        for ev in sorted(self.events, key=lambda e: (e.get("group_name", ""), e["name"].lower())):
            nf = ev.get("next_fire")
            when = "nach Titel" if ev["insert_rule"].get("wait") == "after_track" else "sofort"
            on = ev["enabled"] and ev.get("group_name", "") not in disabled
            tag = f"c{ev.get('color', '').lstrip('#')}" if ev.get("color") else ""
            if tag:
                self.tree.tag_configure(tag, foreground=ev["color"])
            self.tree.insert("", "end", iid=ev["id"], tags=(tag if on else "off",),
                             values=("●" if on else "○", ev["name"], ev.get("group_name", ""),
                                     f"{ev['description']} · {when}",
                                     (lambda d: f"{sch.WEEKDAYS[d.weekday()]} {d:%H:%M}")(datetime.fromisoformat(nf))
                                     if nf and on else "—"))
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])
        names = {e["id"]: e["name"] for e in data["events"]}
        self.runs.delete(*self.runs.get_children())
        for r in data.get("runs", [])[:40]:
            try:
                at = datetime.fromisoformat(r["planned_at"]).strftime("%d.%m. %H:%M")
            except ValueError:
                at = r["planned_at"]
            self.runs.insert("", "end", values=(at, names.get(r["event_id"], "?"),
                                                r["status"] + (f" – {r['detail']}" if r["detail"] else "")))
        groups = sorted({e.get("group_name", "") for e in self.events} - {""})
        self.m_groups.delete(0, "end")
        for g in groups:
            on = g not in disabled
            self.m_groups.add_command(label=f"{'☑' if on else '☐'} {g}",
                                      command=lambda g=g, on=on: self.app.act("PATCH", "/events/groups",
                                                                              {"name": g, "enabled": not on}))
        if not groups:
            self.m_groups.add_command(label="(keine Gruppen)", state="disabled")

    def update_status(self, planner: dict):
        on = planner.get("scheduler_enabled", True)
        self.btn_on.config(text="ZEITPLAN AN" if on else "ZEITPLAN AUS", bg="#2e7d32" if on else "#b26a00")
        self._on = on
        mq = planner.get("manual_queue") or []
        if mq:
            if not self.manual.winfo_ismapped():
                self.manual.pack(fill="x", pady=(6, 0), before=self.lbl_runs)
            items = [f"{datetime.fromisoformat(m['planned_at']):%H:%M}  {m['name']}" for m in mq]
            if list(self.mlist.get(0, "end")) != items:
                self.mlist.delete(0, "end")
                for x in items:
                    self.mlist.insert("end", x)
        elif self.manual.winfo_ismapped():
            self.manual.pack_forget()
        self._mq = mq

    # ------------------------------------------------------------ Aktionen
    def toggle(self):
        on = getattr(self, "_on", True)
        if on:
            mins = simpledialog.askinteger("Zeitplan ausschalten", "Für wie viele Minuten? (0 = bis zum "
                                           "Wiedereinschalten)", parent=self.app, minvalue=0, initialvalue=0)
            if mins is None:
                return
            self.app.act("PUT", "/scheduler", {"enabled": False, "off_minutes": mins})
        else:
            self.app.act("PUT", "/scheduler", {"enabled": True})

    def _selected(self):
        s = self.tree.selection()
        return next((e for e in self.events if s and e["id"] == s[0]), None)

    def _groups(self):
        return sorted({e.get("group_name", "") for e in self.events} - {""})

    def new(self):
        r = EventEditor(self.app, self.client, None, self._groups()).show()
        if r:
            self.app.act("POST", "/events", r, ok="Ereignis gespeichert")

    def edit(self):
        ev = self._selected()
        if ev:
            r = EventEditor(self.app, self.client, ev, self._groups()).show()
            if r:
                self.app.act("PATCH", f"/events/{ev['id']}", r, ok="Ereignis gespeichert")

    def delete(self):
        ev = self._selected()
        if ev and messagebox.askyesno("Funkpult", f"Ereignis „{ev['name']}“ löschen?"):
            self.app.act("DELETE", f"/events/{ev['id']}")

    def run_now(self):
        ev = self._selected()
        if ev:
            self.app.act("POST", f"/events/{ev['id']}/run", ok=f"„{ev['name']}“ wird gestartet")

    def _manual_run(self):
        s = self.mlist.curselection()
        if s and self._mq:
            self.app.act("POST", f"/events/{self._mq[s[0]]['event_id']}/run")

    def _manual_dismiss(self):
        s = self.mlist.curselection()
        if s and self._mq:
            self.app.act("POST", f"/events/{self._mq[s[0]]['event_id']}/dismiss")
