#!/usr/bin/env python3
"""
Funkpult – einfache Playout-Software (ähnlich RadioBoss)

Audiodateien laden -> werden nacheinander (mit optionalem Crossfade) gespielt.
Die Ausgabe geht auf ein frei wählbares Audiogerät. Wählt man dort ein
virtuelles Kabel (z. B. "CABLE Input (VB-Audio Virtual Cable)"), kann man in
BUTT das Gegenstück ("CABLE Output") als Quelle/Eingang auswählen.
"""

from __future__ import annotations

import json
import os
import queue
import random
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox, ttk

from audio_engine import FFMPEG, AudioEngine, Track, read_metadata

APP_NAME = "Funkpult"
IS_MAC = sys.platform == "darwin"
HOME = os.path.expanduser("~")
if IS_MAC:
    CONFIG_DIR = os.path.join(HOME, "Library", "Application Support", "Funkpult")
    # sichtbarer Ort, damit man die Datei in BUTT leicht auswählen kann
    DEFAULT_NP_FILE = os.path.join(HOME, "Documents", "Funkpult", "nowplaying.txt")
else:
    CONFIG_DIR = os.path.join(HOME, ".funkpult")
    DEFAULT_NP_FILE = os.path.join(CONFIG_DIR, "nowplaying.txt")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

if IS_MAC:
    UI_FONT, MONO_FONT, FS = "Helvetica Neue", "Menlo", 2   # mac: Punktgrößen etwas größer
    MOD, MOD_LABEL = "Command", "⌘"
    VIRT_HINT = ("Tipp: „BlackHole 2ch“ oder ein Gerät aus\nder App „Loopback“ hier wählen und in\n"
                 "BUTT dasselbe Gerät als Eingang einstellen.")
elif sys.platform == "win32":
    UI_FONT, MONO_FONT, FS = "Segoe UI", "Consolas", 0
    MOD, MOD_LABEL = "Control", "Strg+"
    VIRT_HINT = ("Tipp: „CABLE Input“ (VB-CABLE) hier\nwählen und in BUTT „CABLE Output“\n"
                 "als Eingang einstellen.")
else:
    UI_FONT, MONO_FONT, FS = "DejaVu Sans", "DejaVu Sans Mono", 0
    MOD, MOD_LABEL = "Control", "Strg+"
    VIRT_HINT = ("Tipp: Null-Sink hier wählen und in\nBUTT dessen „Monitor“ als Eingang.")


def F(size: int, *style):
    return (UI_FONT, size + FS, *style)


# Ohne ffmpeg (libsndfile): MP3, WAV, FLAC, OGG/Vorbis, Opus, AIFF
BASIC_EXT = {".mp3", ".wav", ".wave", ".flac", ".ogg", ".oga", ".opus", ".aif", ".aiff",
             ".aifc", ".w64", ".rf64", ".caf"}
# Mit ffmpeg zusätzlich praktisch alles Gängige
FFMPEG_EXT = {".m4a", ".m4b", ".mp4", ".aac", ".alac", ".wma", ".asf", ".mp2", ".mpa",
              ".mpga", ".ac3", ".eac3", ".dts", ".amr", ".3gp", ".mka", ".webm", ".wv",
              ".ape", ".tta", ".mpc", ".spx", ".au", ".snd", ".dsf", ".dff", ".mov", ".mkv"}
AUDIO_EXT = BASIC_EXT | FFMPEG_EXT if FFMPEG else BASIC_EXT

# Optional: Drag & Drop aus dem Explorer
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
    BaseTk = TkinterDnD.Tk
except Exception:
    DND_FILES = None
    BaseTk = tk.Tk

BG = "#1e2229"
BG2 = "#272c35"
FG = "#e6e6e6"
ACCENT = "#3fa7ff"
PLAYING = "#2e7d32"


# Zeitpunkt des Jingles
WHEN_EXACT = "genau zur Uhrzeit"
WHEN_AFTER = "nach dem laufenden Titel"

# Zeitplan-Intervalle (Minuten)
INTERVALS = {
    "alle 5 Minuten": 5, "alle 10 Minuten": 10, "alle 15 Minuten": 15,
    "alle 20 Minuten": 20, "alle 30 Minuten": 30, "stündlich": 60,
    "alle 2 Stunden": 120, "alle 3 Stunden": 180, "alle 4 Stunden": 240,
    "alle 6 Stunden": 360, "alle 12 Stunden": 720, "täglich": 1440,
}


def next_slot(after: datetime, interval: int, minute: int, h_from: int, h_to: int) -> datetime | None:
    """Nächster Termin nach `after`.

    Termine liegen jeden Tag ab `h_from` Uhr (+ Minute) im Abstand `interval`,
    solange sie vor `h_to` Uhr liegen. Beispiel stündlich, Minute 0, 0–24 Uhr:
    00:00, 01:00, … 23:00.  Täglich, Minute 0, ab 10 Uhr: jeden Tag 10:00.
    """
    if h_to <= h_from:
        return None
    offset = minute % interval if interval < 60 else minute
    day0 = after.replace(hour=0, minute=0, second=0, microsecond=0)
    for d in range(0, 3):
        base = day0 + timedelta(days=d)
        t = base + timedelta(hours=h_from, minutes=offset)
        end = base + timedelta(hours=h_to)
        while t < end:
            if t > after:
                return t
            t += timedelta(minutes=interval)
    return None


def fmt_time(sec: float | None) -> str:
    if sec is None:
        return "--:--"
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class App(BaseTk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1120x820")
        self.minsize(760, 480)
        self.configure(bg=BG)

        self.engine = AudioEngine()
        self.tracks: list[Track] = []
        self.last_index = -1            # Index des zuletzt gestarteten Titels
        self.meta_q: queue.Queue = queue.Queue()
        self.ui_q: queue.Queue = queue.Queue()
        self.seeking = False
        self.vu = [0.0, 0.0]
        self.devices: list[tuple[int, str]] = []
        self.drag_item = None

        self.var_crossfade = tk.DoubleVar(value=3.0)
        self.var_loop = tk.BooleanVar(value=True)
        self.var_stop_after = tk.BooleanVar(value=False)
        self.var_volume = tk.DoubleVar(value=100)
        self.var_device = tk.StringVar()
        self.var_sr = tk.StringVar(value="44100")
        self.var_monitor = tk.StringVar(value="(aus)")
        self.var_mon_vol = tk.DoubleVar(value=80)
        self.var_np_file = tk.StringVar(value=DEFAULT_NP_FILE)
        self.var_pos = tk.DoubleVar(value=0)

        # Zeitplan (Stunden-Jingle)
        self.var_j_on = tk.BooleanVar(value=True)
        self.var_j_interval = tk.StringVar(value="stündlich")
        self.var_j_minute = tk.IntVar(value=0)
        self.var_j_from = tk.IntVar(value=0)
        self.var_j_to = tk.IntVar(value=24)
        self.var_j_fadeout = tk.DoubleVar(value=3.0)
        self.var_j_fadein = tk.DoubleVar(value=3.0)
        self.var_j_resume = tk.StringVar(value="Stelle")
        self.var_j_when = tk.StringVar(value=WHEN_EXACT)
        self.var_j_maxwait = tk.IntVar(value=15)
        self.waiting_since: datetime | None = None
        self.jingle_track: Track | None = None
        self.sched_mode = "idle"        # idle | fading | jingle
        self.next_jingle: datetime | None = None
        self.jingle_at: datetime | None = None
        self.resume: tuple[Track, float] | None = None

        self._set_icon()
        self._style()
        self._build()
        self._load_config()
        self._refresh_devices(select_saved=True)
        self._apply_device(show_error=True)

        threading.Thread(target=self._meta_worker, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if IS_MAC:
            # ⌘Q / „Funkpult beenden“ soll ebenfalls Playlist speichern
            self.createcommand("tk::mac::Quit", self._on_close)
            # Dateien auf das Dock-Symbol ziehen / „Öffnen mit“
            self.createcommand("::tk::mac::OpenDocument", lambda *p: self._insert_tracks(p))
        self.after(50, self._tick)

    # ------------------------------------------------------------------ UI
    def _set_icon(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(base, "icon.png")
        if os.path.isfile(p):
            try:
                self._icon_img = tk.PhotoImage(file=p).subsample(4, 4)
                self.iconphoto(True, self._icon_img)
            except Exception:
                pass

    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=FG, fieldbackground=BG2,
                     bordercolor="#3a404c", lightcolor=BG2, darkcolor=BG2)
        st.configure("TButton", background=BG2, foreground=FG, padding=(10, 5))
        st.map("TButton", background=[("active", "#353c48")])
        st.configure("Small.TButton", padding=(6, 3))
        st.configure("Big.TButton", font=F(12, "bold"), padding=(14, 8))
        st.configure("Treeview", background=BG2, fieldbackground=BG2, foreground=FG,
                     rowheight=24, borderwidth=0)
        st.configure("Treeview.Heading", background="#313743", foreground=FG)
        st.map("Treeview", background=[("selected", "#3b5375")])
        st.configure("TCheckbutton", background=BG, foreground=FG)
        st.map("TCheckbutton", background=[("active", BG)])
        st.configure("TLabelframe", background=BG)
        st.configure("TLabelframe.Label", background=BG, foreground="#9aa4b2")
        st.configure("TCombobox", fieldbackground=BG2, foreground=FG, background=BG2, arrowcolor=FG)
        st.map("TCombobox", fieldbackground=[("readonly", BG2)], foreground=[("readonly", FG)],
               selectbackground=[("readonly", BG2)], selectforeground=[("readonly", FG)])
        st.configure("Horizontal.TScale", background=BG, troughcolor=BG2)
        st.configure("TSpinbox", fieldbackground=BG2, foreground=FG, arrowcolor=FG)
        st.configure("TEntry", fieldbackground=BG2, foreground=FG)
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=BG2, foreground="#9aa4b2", padding=(10, 4))
        st.map("TNotebook.Tab", background=[("selected", "#3b5375")],
               foreground=[("selected", FG)])
        st.configure("TFrame", background=BG)
        self.option_add("*TCombobox*Listbox.background", BG2)
        self.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        # --- Kopf: Jetzt läuft + VU ---------------------------------------
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))

        info = tk.Frame(top, bg=BG)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text="JETZT LÄUFT", bg=BG, fg="#9aa4b2",
                 font=F(9, "bold")).pack(anchor="w")
        self.lbl_now = tk.Label(info, text="—", bg=BG, fg=FG, anchor="w",
                                font=F(16, "bold"))
        self.lbl_now.pack(anchor="w", fill="x")
        self.lbl_next = tk.Label(info, text="Als Nächstes: —", bg=BG, fg="#9aa4b2", anchor="w",
                                 font=F(10))
        self.lbl_next.pack(anchor="w", fill="x")

        vbox = tk.Frame(top, bg=BG)
        vbox.pack(side="right", padx=(10, 0))
        self.vu_canvas = tk.Canvas(vbox, width=260, height=44, bg=BG2, highlightthickness=0)
        self.vu_canvas.pack()
        self.lbl_jnext = tk.Label(vbox, text="", bg=BG, fg="#ffb74d", font=F(10, "bold"), anchor="e")
        self.lbl_jnext.pack(fill="x", pady=(4, 0))

        # --- Fortschritt --------------------------------------------------
        prog = tk.Frame(self, bg=BG)
        prog.pack(fill="x", padx=12, pady=4)
        self.lbl_elapsed = tk.Label(prog, text="00:00", bg=BG, fg=FG, width=8,
                                    font=(MONO_FONT, 12 + FS))
        self.lbl_elapsed.pack(side="left")
        self.scale_pos = ttk.Scale(prog, from_=0, to=1, variable=self.var_pos,
                                   orient="horizontal")
        self.scale_pos.pack(side="left", fill="x", expand=True, padx=6)
        self.scale_pos.bind("<ButtonPress-1>", lambda e: setattr(self, "seeking", True))
        self.scale_pos.bind("<ButtonRelease-1>", self._on_seek)
        self.lbl_remaining = tk.Label(prog, text="-00:00", bg=BG, fg="#ffb74d", width=8,
                                      font=(MONO_FONT, 12 + FS, "bold"))
        self.lbl_remaining.pack(side="left")

        # --- Transport ----------------------------------------------------
        tr = tk.Frame(self, bg=BG)
        tr.pack(fill="x", padx=12, pady=6)
        ttk.Button(tr, text="⏮", style="Big.TButton", width=4, command=self.prev).pack(side="left")
        ttk.Button(tr, text="▶  Play", style="Big.TButton", command=self.play_selected).pack(side="left", padx=4)
        self.btn_pause = ttk.Button(tr, text="⏸  Pause", style="Big.TButton", command=self.pause)
        self.btn_pause.pack(side="left", padx=4)
        ttk.Button(tr, text="⏹  Stop", style="Big.TButton", command=self.stop).pack(side="left", padx=4)
        ttk.Button(tr, text="⏭", style="Big.TButton", width=4, command=self.next).pack(side="left", padx=4)

        vol = tk.Frame(tr, bg=BG)
        vol.pack(side="right")
        tk.Label(vol, text="Lautstärke", bg=BG, fg="#9aa4b2").pack(side="left")
        ttk.Scale(vol, from_=0, to=100, variable=self.var_volume, length=160,
                  command=lambda v: self._set_volume()).pack(side="left", padx=6)
        self.lbl_vol = tk.Label(vol, text="100 %", bg=BG, fg=FG, width=6)
        self.lbl_vol.pack(side="left")

        # --- Statusleiste -------------------------------------------------
        self.status = tk.Label(self, text="Bereit.", bg="#15181d", fg="#9aa4b2", anchor="w", padx=10)
        self.status.pack(fill="x", side="bottom", pady=(8, 0))

        # --- Hauptbereich: Playlist + Einstellungen ------------------------
        main = tk.Frame(self, bg=BG)
        main.pack(fill="both", expand=True, padx=12, pady=(4, 0))

        right = tk.Frame(main, bg=BG, width=280)
        right.pack(side="right", fill="y", padx=(12, 0))
        left = tk.Frame(main, bg=BG)
        left.pack(side="left", fill="both", expand=True)

        bar = tk.Frame(left, bg=BG)
        bar.pack(fill="x", pady=(0, 4))
        for text, cmd in [("+ Dateien", self.add_files), ("+ Ordner", self.add_folder),
                          ("Entfernen", self.remove_selected), ("▲", lambda: self.move(-1)),
                          ("▼", lambda: self.move(1)), ("Mischen", self.shuffle)]:
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd,
                       width=3 if len(text) == 1 else None).pack(side="left", padx=(0, 3))

        # Menü
        menubar = tk.Menu(self)
        m = tk.Menu(menubar, tearoff=0)
        m.add_command(label="Dateien hinzufügen…", command=self.add_files, accelerator=f"{MOD_LABEL}O")
        m.add_command(label="Ordner hinzufügen…", command=self.add_folder)
        m.add_separator()
        m.add_command(label="Playlist laden…", command=self.load_m3u)
        m.add_command(label="Playlist speichern…", command=self.save_m3u, accelerator=f"{MOD_LABEL}S")
        m.add_command(label="Playlist leeren", command=self.clear)
        if not IS_MAC:  # auf dem Mac gibt es „Beenden“ im App-Menü (⌘Q)
            m.add_separator()
            m.add_command(label="Beenden", command=self._on_close)
        menubar.add_cascade(label="Datei", menu=m)
        self.config(menu=menubar)
        self.bind(f"<{MOD}-o>", lambda e: self.add_files())
        self.bind(f"<{MOD}-s>", lambda e: self.save_m3u())

        tv_frame = tk.Frame(left, bg=BG)
        tv_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tv_frame, columns=("nr", "title", "dur"),
                                 show="headings", selectmode="extended")
        self.tree.heading("nr", text="#")
        self.tree.heading("title", text="Titel")
        self.tree.heading("dur", text="Dauer")
        self.tree.column("nr", width=40, anchor="e", stretch=False)
        self.tree.column("title", width=480, anchor="w")
        self.tree.column("dur", width=70, anchor="e", stretch=False)
        self.tree.tag_configure("playing", background=PLAYING, foreground="white",
                                font=F(10, "bold"))
        self.tree.tag_configure("next", foreground=ACCENT)
        self.tree.tag_configure("error", foreground="#ef5350")
        sb = ttk.Scrollbar(tv_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<BackSpace>", lambda e: self.remove_selected())
        self.tree.bind("<ButtonPress-1>", self._drag_start, add="+")
        self.tree.bind("<B1-Motion>", self._drag_motion, add="+")
        self.bind("<space>", lambda e: self.pause() if self.focus_get() is not None
                  and not isinstance(self.focus_get(), (ttk.Entry, tk.Entry, ttk.Spinbox)) else None)

        # Ablagefeld: Dateien hier hineinziehen -> unten an die Playlist anhängen
        self.dropzone = self._make_dropzone(
            left,
            "⬇   Dateien hierher ziehen – werden unten an die Playlist angehängt"
            if DND_FILES else "＋  Klicken, um Dateien unten an die Playlist anzuhängen",
            on_files=lambda paths: self._insert_tracks(self._expand(paths)),
            on_click=self.add_files, height=3)
        self.dropzone.pack(fill="x", pady=(6, 0))

        if DND_FILES:
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<Drop>>", self._on_drop)

        # --- Einstellungen rechts (Tabs) ---------------------------------
        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)
        tab_j = ttk.Frame(nb, padding=(0, 8, 0, 0))
        tab_audio = ttk.Frame(nb, padding=(0, 8, 0, 0))
        tab_play = ttk.Frame(nb, padding=(0, 8, 0, 0))
        nb.add(tab_j, text="⏰ Zeitplan")
        nb.add(tab_audio, text="Audio / BUTT")
        nb.add(tab_play, text="Wiedergabe")
        self._build_jingle_tab(tab_j)

        # --- Einstellungen rechts -----------------------------------------
        out = ttk.LabelFrame(tab_audio, text=" Ausgabe (→ BUTT) ", padding=8)
        out.pack(fill="x")
        tk.Label(out, text="Ausgabegerät:", bg=BG, fg=FG).pack(anchor="w")
        self.cb_device = ttk.Combobox(out, textvariable=self.var_device, state="readonly", width=36)
        self.cb_device.pack(fill="x", pady=2)
        row = tk.Frame(out, bg=BG)
        row.pack(fill="x", pady=2)
        tk.Label(row, text="Samplerate:", bg=BG, fg=FG).pack(side="left")
        ttk.Combobox(row, textvariable=self.var_sr, values=["44100", "48000"],
                     state="readonly", width=7).pack(side="left", padx=4)
        btns = tk.Frame(out, bg=BG)
        btns.pack(fill="x", pady=(4, 0))
        ttk.Button(btns, text="Aktualisieren", command=self._refresh_devices).pack(side="left")
        ttk.Button(btns, text="Übernehmen", command=self._apply_device).pack(side="left", padx=4)
        tk.Label(out, text=VIRT_HINT, bg=BG, fg="#9aa4b2", justify="left",
                 font=F(8)).pack(anchor="w", pady=(6, 0))

        mon = ttk.LabelFrame(tab_audio, text=" Mithören (Vorhören) ", padding=8)
        mon.pack(fill="x", pady=(6, 0))
        self.cb_monitor = ttk.Combobox(mon, textvariable=self.var_monitor, state="readonly", width=36)
        self.cb_monitor.pack(fill="x", pady=2)
        self.cb_monitor.bind("<<ComboboxSelected>>", lambda e: self._apply_monitor())
        row = tk.Frame(mon, bg=BG)
        row.pack(fill="x")
        tk.Label(row, text="Pegel", bg=BG, fg="#9aa4b2").pack(side="left")
        ttk.Scale(row, from_=0, to=100, variable=self.var_mon_vol, length=150,
                  command=lambda v: self._set_mon_volume()).pack(side="left", padx=6)

        pl = ttk.LabelFrame(tab_play, text=" Übergänge ", padding=8)
        pl.pack(fill="x", pady=6)
        row = tk.Frame(pl, bg=BG)
        row.pack(fill="x")
        tk.Label(row, text="Crossfade (Sek.):", bg=BG, fg=FG).pack(side="left")
        ttk.Spinbox(row, from_=0, to=15, increment=0.5, textvariable=self.var_crossfade,
                    width=5, command=self._apply_settings).pack(side="left", padx=4)
        ttk.Checkbutton(pl, text="Playlist endlos wiederholen", variable=self.var_loop,
                        command=self._apply_settings).pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(pl, text="Nach aktuellem Titel stoppen", variable=self.var_stop_after,
                        command=self._apply_settings).pack(anchor="w")

        npf = ttk.LabelFrame(tab_audio, text=" Titel-Datei für BUTT ", padding=8)
        npf.pack(fill="x")
        row = tk.Frame(npf, bg=BG)
        row.pack(fill="x")
        ttk.Button(row, text="…", width=3, style="Small.TButton",
                   command=self._choose_np_file).pack(side="right", padx=(4, 0))
        ttk.Entry(row, textvariable=self.var_np_file, width=28).pack(side="left", fill="x", expand=True)

    def _build_jingle_tab(self, tab):
        jf = ttk.LabelFrame(tab, text=" Jingle-Datei ", padding=8)
        jf.pack(fill="x")
        self.jzone = self._make_dropzone(
            jf, "Datei hierher ziehen\noder klicken" if DND_FILES else "Klicken zum Auswählen",
            on_files=lambda p: self._set_jingle(self._expand(p)[0] if self._expand(p) else None),
            on_click=self._choose_jingle, height=2)
        self.jzone.pack(fill="x")
        row = tk.Frame(jf, bg=BG)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="▶ Jetzt testen", style="Small.TButton",
                   command=lambda: self._start_jingle_sequence(manual=True)).pack(side="left")
        ttk.Button(row, text="Entfernen", style="Small.TButton",
                   command=lambda: self._set_jingle(None)).pack(side="left", padx=4)

        sf = ttk.LabelFrame(tab, text=" Wann abspielen? ", padding=8)
        sf.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(sf, text="Zeitplan aktiv", variable=self.var_j_on,
                        command=self._sched_changed).grid(row=0, column=0, columnspan=4, sticky="w")

        def lbl(r, text):
            tk.Label(sf, text=text, bg=BG, fg=FG).grid(row=r, column=0, sticky="w", pady=3)

        lbl(1, "Wie oft:")
        cb = ttk.Combobox(sf, textvariable=self.var_j_interval, values=list(INTERVALS),
                          state="readonly", width=16)
        cb.grid(row=1, column=1, columnspan=3, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._sched_changed())

        lbl(2, "Zur Minute:")
        self._spin(sf, self.var_j_minute, 0, 59, 1).grid(row=2, column=1, sticky="w")
        tk.Label(sf, text="(0 = volle Stunde)", bg=BG, fg="#9aa4b2", font=F(8)).grid(
            row=2, column=2, columnspan=2, sticky="w", padx=4)

        lbl(3, "Nur von:")
        self._spin(sf, self.var_j_from, 0, 23, 1).grid(row=3, column=1, sticky="w")
        tk.Label(sf, text="bis", bg=BG, fg=FG).grid(row=3, column=2, padx=4)
        self._spin(sf, self.var_j_to, 1, 24, 1).grid(row=3, column=3, sticky="w")
        tk.Label(sf, text="Uhr", bg=BG, fg=FG).grid(row=3, column=4, sticky="w", padx=(4, 0))

        lbl(4, "Zeitpunkt:")
        cbw = ttk.Combobox(sf, textvariable=self.var_j_when, values=[WHEN_EXACT, WHEN_AFTER],
                           state="readonly", width=22)
        cbw.grid(row=4, column=1, columnspan=4, sticky="w")
        cbw.bind("<<ComboboxSelected>>", lambda e: self._sched_changed())
        lbl(5, "Max. warten:")
        self._spin(sf, self.var_j_maxwait, 0, 120, 1).grid(row=5, column=1, sticky="w")
        tk.Label(sf, text="Min. (0 = unbegrenzt)", bg=BG, fg="#9aa4b2", font=F(8)).grid(
            row=5, column=2, columnspan=3, sticky="w", padx=4)
        tk.Label(sf, text="Titel spielt zu Ende → Jingle → nächster Titel.",
                 bg=BG, fg="#9aa4b2", justify="left", font=F(8)).grid(
            row=6, column=0, columnspan=5, sticky="w", pady=(2, 0))

        ff = ttk.LabelFrame(tab, text=" Überblendung ", padding=8)
        ff.pack(fill="x", pady=(8, 0))
        tk.Label(ff, text="Fade-Out davor (Sek.):", bg=BG, fg=FG).grid(row=0, column=0, sticky="w", pady=3)
        self._spin(ff, self.var_j_fadeout, 0, 15, 0.5).grid(row=0, column=1, sticky="w", padx=4)
        tk.Label(ff, text="Fade-In danach (Sek.):", bg=BG, fg=FG).grid(row=1, column=0, sticky="w", pady=3)
        self._spin(ff, self.var_j_fadein, 0, 15, 0.5).grid(row=1, column=1, sticky="w", padx=4)
        tk.Label(ff, text="Danach weiter:", bg=BG, fg=FG).grid(row=2, column=0, sticky="w", pady=3)
        ttk.Combobox(ff, textvariable=self.var_j_resume, state="readonly", width=16,
                     values=["Stelle", "Titelanfang", "nächster Titel"]).grid(row=2, column=1, sticky="w", padx=4)
        tk.Label(ff, text="„Stelle“ = genau dort, wo das Ausblenden\nbegann (mit Fade-In).",
                 bg=BG, fg="#9aa4b2", justify="left", font=F(8)).grid(row=3, column=0, columnspan=2, sticky="w")

        self.lbl_jinfo = tk.Label(tab, text="", bg=BG, fg="#ffb74d", justify="left", anchor="w",
                                  font=F(10, "bold"))
        self.lbl_jinfo.pack(fill="x", pady=(10, 0))

    def _spin(self, parent, var, lo, hi, inc):
        sp = ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=var, width=5,
                         command=self._sched_changed)
        sp.bind("<FocusOut>", lambda e: self._sched_changed())
        sp.bind("<Return>", lambda e: self._sched_changed())
        return sp

    def _make_dropzone(self, parent, text, on_files, on_click, height=3):
        """Feld, in das man Dateien aus dem Finder/Explorer ziehen kann."""
        frame = tk.Frame(parent, bg="#4a5568", padx=2, pady=2)   # Rahmen
        lab = tk.Label(frame, text=text, bg=BG2, fg="#9aa4b2", height=height,
                       font=F(11, "bold"), cursor="hand2", wraplength=520)
        lab.pack(fill="both", expand=True)
        lab.bind("<Button-1>", lambda e: on_click())
        frame.label = lab
        if DND_FILES:
            def enter(e):
                frame.config(bg=ACCENT)
                lab.config(fg=FG)
                return e.action

            def leave(e):
                frame.config(bg="#4a5568")
                lab.config(fg="#9aa4b2")

            def drop(e):
                leave(e)
                on_files(self.tk.splitlist(e.data))
                return e.action
            for w in (frame, lab):
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<DropEnter>>", enter)
                w.dnd_bind("<<DropLeave>>", leave)
                w.dnd_bind("<<Drop>>", drop)
        return frame

    def _expand(self, paths):
        """Ordner rekursiv auflösen, Reihenfolge der Dateien beibehalten."""
        out = []
        for p in paths:
            if os.path.isdir(p):
                for root, dirs, files in os.walk(p):
                    dirs.sort(key=str.lower)
                    out += [os.path.join(root, f) for f in sorted(files, key=str.lower)
                            if os.path.splitext(f)[1].lower() in AUDIO_EXT]
            elif os.path.splitext(p)[1].lower() in AUDIO_EXT:
                out.append(p)
        return out

    # ----------------------------------------------------- Zeitplan/Jingle
    def _choose_jingle(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXT))
        p = filedialog.askopenfilename(title="Jingle-Datei wählen",
                                       filetypes=[("Audiodateien", exts), ("Alle Dateien", "*.*")])
        if p:
            self._set_jingle(p)

    def _set_jingle(self, path):
        if path and os.path.isfile(path):
            self.jingle_track = Track(os.path.abspath(path), no_xfade=True)
            self.meta_q.put(self.jingle_track)
        else:
            self.jingle_track = None
        self._update_jingle_label()
        self._sched_changed()

    def _update_jingle_label(self):
        t = self.jingle_track
        if t is None:
            self.jzone.label.config(text="Datei hierher ziehen\noder klicken" if DND_FILES
                                    else "Klicken zum Auswählen", fg="#9aa4b2")
        else:
            self.jzone.label.config(text=f"♪ {t.display}\n{fmt_time(t.duration)}", fg=FG)

    def _sched_settings(self):
        try:
            return (INTERVALS.get(self.var_j_interval.get(), 60),
                    max(0, min(59, int(self.var_j_minute.get()))),
                    max(0, min(23, int(self.var_j_from.get()))),
                    max(1, min(24, int(self.var_j_to.get()))))
        except (tk.TclError, ValueError):
            return 60, 0, 0, 24

    def _fade_out_sec(self):
        try:
            return max(0.0, float(self.var_j_fadeout.get()))
        except (tk.TclError, ValueError):
            return 3.0

    def _fade_in_sec(self):
        try:
            return max(0.0, float(self.var_j_fadein.get()))
        except (tk.TclError, ValueError):
            return 3.0

    def _sched_changed(self):
        self.next_jingle = None
        if self.var_j_on.get() and self.jingle_track is not None:
            # Termin muss so weit in der Zukunft liegen, dass das Fade-Out noch passt
            after = datetime.now() + timedelta(seconds=self._fade_out_sec())
            self.next_jingle = next_slot(after, *self._sched_settings())
        self._update_sched_label()

    def _update_sched_label(self):
        if self.sched_mode == "fading":
            txt = "⏰ Blende aus – Jingle gleich …"
        elif self.sched_mode == "jingle":
            txt = "⏰ Jingle läuft"
        elif self.sched_mode == "waiting":
            txt = f"⏰ Jingle nach diesem Titel (fällig seit {self.waiting_since:%H:%M})"
        elif self.jingle_track is None:
            txt = ""
        elif not self.var_j_on.get():
            txt = "⏰ Zeitplan aus"
        elif self.next_jingle is None:
            txt = "⏰ kein Termin (Uhrzeiten prüfen)"
        else:
            delta = (self.next_jingle - datetime.now()).total_seconds()
            txt = f"⏰ Nächster Jingle: {self.next_jingle:%H:%M} Uhr  (in {fmt_time(delta)})"
        self.lbl_jnext.config(text=txt)
        self.lbl_jinfo.config(text=txt)

    def _scheduler(self):
        now = datetime.now()
        if self.sched_mode == "idle":
            if self.next_jingle is None:
                if self.var_j_on.get() and self.jingle_track is not None:
                    self._sched_changed()
            else:
                wait_mode = self.var_j_when.get() == WHEN_AFTER
                lead = 0.0 if wait_mode else self._fade_out_sec()
                if now >= self.next_jingle - timedelta(seconds=lead):
                    slot = self.next_jingle
                    self.next_jingle = next_slot(slot, *self._sched_settings())
                    if (now - slot).total_seconds() > 60:
                        self.set_status(f"Jingle-Termin {slot:%H:%M} verpasst (Rechner im Ruhezustand?)")
                    elif wait_mode:
                        self._start_waiting(slot)
                    else:
                        self._start_jingle_sequence(at=slot)
        elif self.sched_mode == "fading" and self.jingle_at is not None and now >= self.jingle_at:
            self._play_jingle_now()
        elif self.sched_mode == "waiting":
            try:
                maxwait = max(0, int(self.var_j_maxwait.get()))
            except (tk.TclError, ValueError):
                maxwait = 15
            if self.engine.current is None:
                # Titel ist zu Ende, Jingle war nicht vorgeladen -> jetzt sofort spielen,
                # danach mit dem nächsten Playlist-Titel weiter
                nxt = self._next_in_playlist()
                self.resume = (nxt, 0.0) if nxt else None
                self.waiting_since = None
                self._play_jingle_now()
            elif maxwait and (now - self.waiting_since).total_seconds() > maxwait * 60:
                self.sched_mode = "idle"
                self.set_status(f"Titel läuft länger als {maxwait} Min. – Jingle wird jetzt eingeblendet.")
                self._start_jingle_sequence()
        self._update_sched_label()

    def _start_waiting(self, slot: datetime):
        """Jingle ist fällig, aber erst nach dem laufenden Titel spielen."""
        if self.engine.current is None or self.engine.paused:
            self.set_status(f"Jingle {slot:%H:%M} ausgelassen – Wiedergabe ist gestoppt/pausiert.")
            return
        self.sched_mode = "waiting"
        self.waiting_since = slot
        self.set_status(f"Jingle ({slot:%H:%M}) kommt nach dem laufenden Titel.")
        self._update_tags()

    def _start_jingle_sequence(self, at: datetime | None = None, manual: bool = False):
        """Fade-Out des laufenden Titels, dann (zum Zeitpunkt `at`) Jingle."""
        if self.jingle_track is None:
            if manual:
                messagebox.showinfo(APP_NAME, "Bitte zuerst eine Jingle-Datei hineinziehen.")
            return
        if self.sched_mode != "idle":
            return
        cur = self.engine.current
        if cur is None or self.engine.paused:
            if not manual:
                self.set_status(f"Jingle {datetime.now():%H:%M} ausgelassen – Wiedergabe ist gestoppt/pausiert.")
                return
            self.resume = None
        else:
            mode = self.var_j_resume.get()
            fo = self._fade_out_sec()
            # Stelle merken, an der das Ausblenden beginnt
            pos = cur.position
            rem = cur.remaining
            if mode == "nächster Titel" or (rem is not None and rem <= fo + 2):
                nxt = self._next_in_playlist()
                self.resume = (nxt, 0.0) if nxt else None
            elif mode == "Titelanfang":
                self.resume = (cur.track, 0.0)
            else:
                self.resume = (cur.track, pos)
        fo = self._fade_out_sec() if cur is not None else 0.0
        self.engine.stop(fade=fo, event=False)
        self.sched_mode = "fading"
        self.jingle_at = at if at is not None else datetime.now() + timedelta(seconds=fo)
        self.lbl_now.config(text="⏰ Blende aus …")
        self._update_tags()

    def _play_jingle_now(self):
        if self.engine._stream is None:
            self._apply_device()
        self.sched_mode = "jingle"
        self.engine.play(self.jingle_track, fade_out=0.05, fade_in=0.0)

    def _finish_jingle(self):
        """Jingle zu Ende -> normales Programm mit Fade-In fortsetzen."""
        self.sched_mode = "idle"
        res, self.resume = self.resume, None
        if res is None or res[0] is None:
            self.lbl_now.config(text="—")
            self._write_nowplaying("")
            self.set_status("Jingle gespielt – Wiedergabe war gestoppt.")
            self._update_tags()
            return
        track, pos = res
        self.engine.play(track, start=pos, fade_out=0.0,
                         fade_in=self._fade_in_sec() if pos > 0 else 0.0)
        self.set_status(f"Programm fortgesetzt bei {fmt_time(pos)}: {track.display}")

    def _cancel_jingle(self, keep_waiting: bool = False):
        if self.sched_mode == "waiting" and keep_waiting:
            return
        if self.sched_mode != "idle":
            self.sched_mode = "idle"
            self.resume = None
            self.waiting_since = None

    # ------------------------------------------------------------ Geräte
    def _refresh_devices(self, select_saved: bool = False):
        try:
            import sounddevice as sd
            hostapis = sd.query_hostapis()
            devs = sd.query_devices()
        except Exception as e:
            self.set_status(f"Audio-System nicht verfügbar: {e}", error=True)
            return
        self.devices = []
        for i, d in enumerate(devs):
            if d["max_output_channels"] > 0:
                api = hostapis[d["hostapi"]]["name"]
                self.devices.append((i, f"{d['name']}  [{api}]"))
        names = ["(Standard-Ausgabegerät)"] + [n for _, n in self.devices]
        self.cb_device["values"] = names
        self.cb_monitor["values"] = ["(aus)"] + [n for _, n in self.devices]
        if self.var_monitor.get() not in self.cb_monitor["values"]:
            self.var_monitor.set("(aus)")
        wanted = self.var_device.get() if select_saved else self.var_device.get()
        if wanted not in names:
            self.var_device.set(names[0])

    def _device_index(self, name: str | None = None):
        name = self.var_device.get() if name is None else name
        for i, n in self.devices:
            if n == name:
                return i
        return None

    def _apply_device(self, show_error: bool = False):
        cur = self.engine.current_track
        pos = self.engine.position
        try:
            self.engine.open_stream(self._device_index(), int(self.var_sr.get()))
            self.set_status(f"Ausgabe: {self.var_device.get()} @ {self.var_sr.get()} Hz")
        except Exception as e:
            self.set_status(f"Ausgabegerät konnte nicht geöffnet werden: {e}", error=True)
            if show_error:
                messagebox.showerror(APP_NAME, f"Ausgabegerät konnte nicht geöffnet werden:\n{e}")
            return
        self._apply_monitor()
        # bei Samplerate-Wechsel laufenden Titel neu starten
        if cur is not None and self.engine.current is not None \
                and self.engine.current.sr != self.engine.samplerate:
            self.engine.play(cur, start=pos, fade_out=0.0)

    # ---------------------------------------------------------- Playlist
    def _insert_tracks(self, paths, index: int | None = None):
        new = []
        for p in paths:
            if os.path.isfile(p) and os.path.splitext(p)[1].lower() in AUDIO_EXT:
                new.append(Track(os.path.abspath(p)))
        if not new:
            return
        if index is None:
            index = len(self.tracks)
        self.tracks[index:index] = new
        for t in new:
            self.meta_q.put(t)
        self._rebuild_tree()
        self.set_status(f"{len(new)} Titel hinzugefügt.")

    def add_files(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXT))
        paths = filedialog.askopenfilenames(title="Audiodateien hinzufügen",
                                            filetypes=[("Audiodateien", exts), ("Alle Dateien", "*.*")])
        self._insert_tracks(paths)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Ordner hinzufügen")
        if not folder:
            return
        paths = []
        for root, _, files in os.walk(folder):
            for f in sorted(files, key=str.lower):
                paths.append(os.path.join(root, f))
        self._insert_tracks(paths)

    def _on_drop(self, event):
        paths = []
        for p in self.tk.splitlist(event.data):
            if os.path.isdir(p):
                for root, _, files in os.walk(p):
                    paths += [os.path.join(root, f) for f in sorted(files, key=str.lower)]
            else:
                paths.append(p)
        self._insert_tracks(paths)

    def _selected_indices(self):
        ids = set(self.tree.selection())
        return [i for i, t in enumerate(self.tracks) if str(t.uid) in ids]

    def remove_selected(self):
        idx = self._selected_indices()
        if not idx:
            return
        cur = self.engine.current_track
        for i in reversed(idx):
            # last_index sinnvoll nachführen, damit "Nächster" stimmt
            if i <= self.last_index and not (cur and self.tracks[i].uid == cur.uid):
                self.last_index -= 1
            del self.tracks[i]
        self._rebuild_tree()

    def move(self, direction: int):
        idx = self._selected_indices()
        if not idx:
            return
        if direction < 0 and idx[0] == 0 or direction > 0 and idx[-1] == len(self.tracks) - 1:
            return
        order = idx if direction < 0 else list(reversed(idx))
        for i in order:
            j = i + direction
            self.tracks[i], self.tracks[j] = self.tracks[j], self.tracks[i]
        self._sync_last_index()
        self._rebuild_tree(keep_selection=True)

    def shuffle(self):
        cur = self.engine.current_track
        if cur is not None and cur in self.tracks:
            rest = [t for t in self.tracks if t is not cur]
            random.shuffle(rest)
            self.tracks = [cur] + rest
        else:
            random.shuffle(self.tracks)
        self._sync_last_index()
        self._rebuild_tree()

    def clear(self):
        if self.tracks and messagebox.askyesno(APP_NAME, "Playlist wirklich leeren?"):
            self.tracks.clear()
            self.last_index = -1
            self._rebuild_tree()

    def _sync_last_index(self):
        cur = self.engine.current_track
        if cur is not None:
            for i, t in enumerate(self.tracks):
                if t.uid == cur.uid:
                    self.last_index = i
                    return

    def _rebuild_tree(self, keep_selection: bool = False):
        sel = self.tree.selection() if keep_selection else ()
        self.tree.delete(*self.tree.get_children())
        for i, t in enumerate(self.tracks):
            self.tree.insert("", "end", iid=str(t.uid),
                             values=(i + 1, t.display, fmt_time(t.duration)))
        if sel:
            self.tree.selection_set([s for s in sel if self.tree.exists(s)])
        self._update_tags()
        total = sum(t.duration or 0 for t in self.tracks)
        self.title(f"{APP_NAME} – {len(self.tracks)} Titel, {fmt_time(total)}")

    def _update_tags(self):
        cur = self.engine.current_track
        nxt = self.next_track()
        for t in self.tracks:
            iid = str(t.uid)
            if not self.tree.exists(iid):
                continue
            tags = []
            if cur is not None and t.uid == cur.uid:
                tags.append("playing")
            elif nxt is not None and t.uid == nxt.uid:
                tags.append("next")
            if getattr(t, "failed", False):
                tags.append("error")
            self.tree.item(iid, tags=tags)
        if nxt is not None and nxt.no_xfade:
            label = f"⏰ {nxt.display} (Jingle)"
        else:
            label = nxt.display if nxt else "—"
        self.lbl_next.config(text=f"Als Nächstes: {label}")

    # ---- Drag innerhalb der Liste ----
    def _drag_start(self, event):
        self.drag_item = self.tree.identify_row(event.y) or None

    def _drag_motion(self, event):
        if not self.drag_item:
            return
        target = self.tree.identify_row(event.y)
        if not target or target == self.drag_item:
            return
        ids = [str(t.uid) for t in self.tracks]
        i, j = ids.index(self.drag_item), ids.index(target)
        self.tracks.insert(j, self.tracks.pop(i))
        self.tree.move(self.drag_item, "", j)
        for k, t in enumerate(self.tracks):
            self.tree.set(str(t.uid), "nr", k + 1)
        self._sync_last_index()
        self._update_tags()

    # ---- M3U ----
    def save_m3u(self):
        path = filedialog.asksaveasfilename(defaultextension=".m3u8",
                                            filetypes=[("Playlist", "*.m3u8 *.m3u")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            for t in self.tracks:
                f.write(f"#EXTINF:{int(t.duration or -1)},{t.display}\n{t.path}\n")
        self.set_status(f"Playlist gespeichert: {path}")

    def load_m3u(self):
        path = filedialog.askopenfilename(filetypes=[("Playlist", "*.m3u8 *.m3u"), ("Alle", "*.*")])
        if not path:
            return
        base = os.path.dirname(path)
        paths = []
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                with open(path, encoding=enc) as f:
                    lines = f.read().splitlines()
                break
            except UnicodeDecodeError:
                continue
        for line in lines:
            line = line.strip()
            if line and not line.startswith("#"):
                paths.append(line if os.path.isabs(line) else os.path.join(base, line))
        self._insert_tracks(paths)

    # -------------------------------------------------------- Wiedergabe
    def next_track(self) -> Track | None:
        """Was als Nächstes kommt (inkl. Jingle-Logik)."""
        if self.sched_mode == "waiting":
            return self.jingle_track
        if self.sched_mode != "idle":
            return self.resume[0] if self.resume else None
        return self._next_in_playlist()

    def _next_in_playlist(self) -> Track | None:
        """Nächster Titel der Playlist nach dem aktuellen/zuletzt gespielten."""
        if not self.tracks:
            return None
        cur = self.engine.current_track
        i = self.last_index
        if cur is not None:
            for k, t in enumerate(self.tracks):
                if t.uid == cur.uid:
                    i = k
                    break
        j = i + 1
        if j >= len(self.tracks):
            if not self.var_loop.get():
                return None
            j = 0
        # defekte Titel überspringen
        for _ in range(len(self.tracks)):
            t = self.tracks[j]
            if not getattr(t, "failed", False):
                return t
            j = (j + 1) % len(self.tracks)
            if j == 0 and not self.var_loop.get():
                return None
        return None

    def play_track(self, track: Track, fade: float | None = None):
        if self.engine._stream is None:
            self._apply_device(show_error=True)
            if self.engine._stream is None:
                return
        is_j = self.jingle_track is not None and track.uid == self.jingle_track.uid
        if not (is_j and self.sched_mode == "waiting"):
            self._cancel_jingle(keep_waiting=True)
        if fade is None:
            fade = min(self.engine.crossfade, 2.0) if self.engine.current else 0.0
        self.engine.play(track, fade_out=fade)
        self.btn_pause.config(text="⏸  Pause")

    def play_selected(self):
        if self.sched_mode != "idle" and not self.tree.selection():
            return
        idx = self._selected_indices()
        if idx:
            self.play_track(self.tracks[idx[0]])
        elif self.engine.paused:
            self.pause()
        elif self.engine.current is None and self.tracks:
            nxt = self.next_track() if self.last_index >= 0 else self.tracks[0]
            if nxt:
                self.play_track(nxt)

    def pause(self):
        paused = self.engine.toggle_pause()
        self.btn_pause.config(text="▶  Weiter" if paused else "⏸  Pause")

    def stop(self):
        self._cancel_jingle()
        self.engine.stop()
        self.btn_pause.config(text="⏸  Pause")

    def next(self):
        nxt = self.next_track()
        if nxt:
            self.play_track(nxt)

    def prev(self):
        cur = self.engine.current_track
        if cur and self.engine.position > 3:
            self.play_track(cur, fade=0.1)
            return
        i = self.last_index
        if self.tracks:
            self.play_track(self.tracks[max(0, i - 1)], fade=0.3)

    def _on_seek(self, _event):
        self.seeking = False
        if self.engine.current is not None:
            self.engine.seek(self.var_pos.get())

    def _apply_monitor(self):
        name = self.var_monitor.get()
        dev = None if name == "(aus)" else self._device_index(name)
        if name != "(aus)" and dev is None:
            return
        try:
            self.engine.open_monitor(dev)
        except Exception as e:
            self.var_monitor.set("(aus)")
            self.set_status(f"Mithör-Gerät konnte nicht geöffnet werden: {e}", error=True)

    def _set_mon_volume(self):
        self.engine.monitor_volume = (self.var_mon_vol.get() / 100.0) ** 1.6

    def _set_volume(self):
        v = self.var_volume.get()
        self.engine.volume = (v / 100.0) ** 1.6  # angenehmere Kurve
        self.lbl_vol.config(text=f"{int(v)} %")

    def _apply_settings(self):
        try:
            self.engine.crossfade = max(0.0, float(self.var_crossfade.get()))
        except (tk.TclError, ValueError):
            pass
        self.engine.stop_after_current = self.var_stop_after.get()
        self._update_tags()

    def _choose_np_file(self):
        p = filedialog.asksaveasfilename(title="Titel-Datei", defaultextension=".txt",
                                         initialfile="nowplaying.txt",
                                         filetypes=[("Textdatei", "*.txt")])
        if p:
            self.var_np_file.set(p)

    def _write_nowplaying(self, text: str):
        path = self.var_np_file.get().strip()
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
        except Exception as e:
            self.set_status(f"Titel-Datei nicht schreibbar: {e}", error=True)

    # ------------------------------------------------------------ Loop
    def _tick(self):
        try:
            self._apply_settings_quiet()
            self._handle_events()
            self._scheduler()
            self._handle_meta_updates()
            self._manage_preload()
            self._update_progress()
            self._draw_vu()
        finally:
            self.after(50, self._tick)

    def _apply_settings_quiet(self):
        try:
            self.engine.crossfade = max(0.0, float(self.var_crossfade.get()))
        except (tk.TclError, ValueError):
            pass

    def _handle_events(self):
        while True:
            try:
                ev = self.engine.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "started":
                track = ev[1]
                self._sync_last_index()
                is_j = self.jingle_track is not None and track.uid == self.jingle_track.uid
                if is_j and self.sched_mode == "waiting":
                    # Titel ist zu Ende, Jingle schließt an -> danach nächster Playlist-Titel
                    self.sched_mode = "jingle"
                    self.waiting_since = None
                    nxt = self._next_in_playlist()
                    self.resume = (nxt, 0.0) if nxt else None
                elif not is_j and self.sched_mode == "jingle":
                    # nach dem Jingle nahtlos (vorgeladen) weiter
                    self.sched_mode = "idle"
                    self.resume = None
                    self._sync_last_index()
                self.lbl_now.config(text=("⏰ " if is_j else "") + track.display)
                self._write_nowplaying(track.display)
                self.set_status(f"Spielt: {track.path}")
                self._update_tags()
                if self.tree.exists(str(track.uid)):
                    self.tree.see(str(track.uid))
            elif kind == "ended" and self.sched_mode == "jingle" and self.jingle_track is not None \
                    and ev[1].uid == self.jingle_track.uid:
                self._finish_jingle()
            elif kind == "ended" and self.sched_mode != "idle":
                pass   # Titel endete während des Ausblendens -> ignorieren
            elif kind == "ended" and getattr(ev[1], "failed", False) and self.next_track():
                self.play_track(self.next_track(), fade=0.0)   # defekten Titel überspringen
            elif kind == "ended":
                self.lbl_now.config(text="—")
                self._write_nowplaying("")
                self.set_status("Playlist zu Ende.")
                self._update_tags()
            elif kind == "stopped_after":
                self.var_stop_after.set(False)
                self.lbl_now.config(text="—")
                self._write_nowplaying("")
                self.set_status("Gestoppt nach aktuellem Titel.")
                self._sync_last_index()
                self._update_tags()
            elif kind == "stopped":
                self.lbl_now.config(text="—")
                self._write_nowplaying("")
                self.set_status("Gestoppt.")
                self._update_tags()
            elif kind == "error":
                track, msg = ev[1], ev[2]
                if track is not None:
                    track.failed = True
                    self.set_status(f"Fehler bei {os.path.basename(track.path)}: {msg}", error=True)
                    self._update_tags()
                else:
                    self.set_status(msg, error=True)

    def _manage_preload(self):
        cur = self.engine.current
        if self.sched_mode == "fading" or cur is None:
            if self.engine.preloaded_track is not None:
                self.engine.preload(None)
            return
        if self.sched_mode == "jingle":
            # nach dem Jingle nahtlos weiter, wenn ein Titel von vorn beginnt
            desired = self.resume[0] if self.resume and self.resume[1] == 0 else None
        else:
            desired = None if self.var_stop_after.get() else self.next_track()
        if desired is None:
            if self.engine.preloaded_track is not None:
                self.engine.preload(None)
            return
        pre = self.engine.preloaded_track
        if pre is not None and pre.uid == desired.uid:
            return
        rem = cur.remaining
        if rem is None or rem < self.engine.crossfade + 15:
            self.engine.preload(desired)
            self._update_tags()

    def _update_progress(self):
        cur = self.engine.current
        if cur is None:
            self.lbl_elapsed.config(text="00:00")
            self.lbl_remaining.config(text="-00:00")
            if not self.seeking:
                self.var_pos.set(0)
            return
        pos = cur.position
        dur = cur.track.duration
        self.lbl_elapsed.config(text=fmt_time(pos))
        rem = cur.remaining
        self.lbl_remaining.config(text="-" + fmt_time(rem),
                                  fg="#ef5350" if rem is not None and rem < 10 else "#ffb74d")
        if not self.seeking:
            self.scale_pos.configure(to=max(1.0, dur or pos + 1))
            self.var_pos.set(pos)

    def _draw_vu(self):
        c = self.vu_canvas
        w, h = int(c["width"]), int(c["height"])
        c.delete("all")
        lv = self.engine.levels
        for ch in range(2):
            self.vu[ch] = max(lv[ch], self.vu[ch] * 0.85)
            frac = min(1.0, self.vu[ch])
            # in dB-Skala (-48..0 dB)
            import math
            db = 20 * math.log10(frac) if frac > 1e-5 else -96
            x = int((max(-48.0, db) + 48.0) / 48.0 * (w - 24))
            y0 = 6 + ch * 18
            c.create_text(10, y0 + 6, text="LR"[ch], fill="#9aa4b2", font=F(8, "bold"))
            c.create_rectangle(22, y0, w - 2, y0 + 12, fill="#1a1d23", outline="")
            g_end = int((w - 24) * 0.75)
            y_end = int((w - 24) * 0.9)
            for start, end, col in ((0, g_end, "#43a047"), (g_end, y_end, "#fdd835"),
                                    (y_end, w - 24, "#e53935")):
                if x > start:
                    c.create_rectangle(22 + start, y0, 22 + min(x, end), y0 + 12, fill=col, outline="")

    # ------------------------------------------------------- Metadaten
    def _meta_worker(self):
        while True:
            t = self.meta_q.get()
            if t is None:
                return
            read_metadata(t)
            self.ui_q.put(t)

    def _handle_meta_updates(self):
        changed = False
        while True:
            try:
                t = self.ui_q.get_nowait()
            except queue.Empty:
                break
            if self.jingle_track is not None and t.uid == self.jingle_track.uid:
                self._update_jingle_label()
            iid = str(t.uid)
            if self.tree.exists(iid):
                self.tree.set(iid, "title", t.display)
                self.tree.set(iid, "dur", fmt_time(t.duration))
                changed = True
            cur = self.engine.current_track
            if cur is not None and cur.uid == t.uid:
                self.lbl_now.config(text=t.display)
                self._write_nowplaying(t.display)
        if changed:
            total = sum(t.duration or 0 for t in self.tracks)
            self.title(f"{APP_NAME} – {len(self.tracks)} Titel, {fmt_time(total)}")
            self._update_tags()

    # --------------------------------------------------------- Sonstiges
    def set_status(self, text: str, error: bool = False):
        self.status.config(text=text, fg="#ef5350" if error else "#9aa4b2")

    def _load_config(self):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            return
        self.var_device.set(cfg.get("device", ""))
        self.var_sr.set(str(cfg.get("samplerate", 44100)))
        self.var_volume.set(cfg.get("volume", 100))
        self.var_crossfade.set(cfg.get("crossfade", 3.0))
        self.var_loop.set(cfg.get("loop", True))
        self.var_np_file.set(cfg.get("nowplaying_file", self.var_np_file.get()))
        self.var_monitor.set(cfg.get("monitor", "(aus)"))
        j = cfg.get("jingle", {})
        self.var_j_on.set(j.get("enabled", True))
        self.var_j_interval.set(j.get("interval", "stündlich"))
        self.var_j_minute.set(j.get("minute", 0))
        self.var_j_from.set(j.get("from", 0))
        self.var_j_to.set(j.get("to", 24))
        self.var_j_fadeout.set(j.get("fade_out", 3.0))
        self.var_j_fadein.set(j.get("fade_in", 3.0))
        self.var_j_resume.set(j.get("resume", "Stelle"))
        self.var_j_when.set(j.get("when", WHEN_EXACT))
        self.var_j_maxwait.set(j.get("max_wait", 15))
        if j.get("file"):
            self._set_jingle(j["file"])
        self.var_mon_vol.set(cfg.get("monitor_volume", 80))
        self._set_mon_volume()
        self.geometry(cfg.get("geometry", "1120x820"))
        self._set_volume()
        self._apply_settings()
        self._insert_tracks(cfg.get("playlist", []))

    def _save_config(self):
        cfg = {
            "device": self.var_device.get(),
            "samplerate": int(self.var_sr.get()),
            "volume": self.var_volume.get(),
            "crossfade": self.engine.crossfade,
            "loop": self.var_loop.get(),
            "nowplaying_file": self.var_np_file.get(),
            "monitor": self.var_monitor.get(),
            "jingle": {
                "file": self.jingle_track.path if self.jingle_track else "",
                "enabled": self.var_j_on.get(),
                "interval": self.var_j_interval.get(),
                "minute": self._sched_settings()[1],
                "from": self._sched_settings()[2],
                "to": self._sched_settings()[3],
                "fade_out": self._fade_out_sec(),
                "fade_in": self._fade_in_sec(),
                "resume": self.var_j_resume.get(),
                "when": self.var_j_when.get(),
                "max_wait": int(self.var_j_maxwait.get() or 0),
            },
            "monitor_volume": self.var_mon_vol.get(),
            "geometry": self.geometry(),
            "playlist": [t.path for t in self.tracks],
        }
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _on_close(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self._save_config()
        self._write_nowplaying("")
        self.engine.shutdown()
        self.meta_q.put(None)
        self.destroy()


def selftest() -> int:
    """Prüft im fertigen Programm, ob alle Bausteine vorhanden sind (für den Build)."""
    import subprocess
    import tempfile
    import time
    import audio_engine as ae
    ok = True

    def check(name, cond, info=""):
        nonlocal ok
        print(f"[{'OK' if cond else 'FEHLER'}] {name} {info}", flush=True)
        ok = ok and bool(cond)

    check("Tk", tk.TkVersion >= 8.6, f"Version {tk.TkVersion}")
    check("Drag & Drop (tkinterdnd2)", DND_FILES is not None)
    try:
        root = BaseTk()
        root.withdraw()
        if DND_FILES:
            lab = tk.Label(root)
            lab.drop_target_register(DND_FILES)   # lädt die tkdnd-Bibliothek
        root.update()
        root.destroy()
        check("Fenster/Drag-&-Drop-Bibliothek", True)
    except Exception as e:
        check("Fenster/Drag-&-Drop-Bibliothek", False, str(e))
    try:
        import sounddevice as sd
        check("PortAudio", True, sd.get_portaudio_version()[1])
    except Exception as e:
        check("PortAudio", False, str(e))
    check("ffmpeg", ae.FFMPEG is not None, str(ae.FFMPEG))
    tmp = tempfile.mkdtemp()
    for ext, extra in ((".mp3", []), (".wav", []), (".m4a", ["-c:a", "aac"]), (".flac", [])):
        f = os.path.join(tmp, "test" + ext)
        if ae.FFMPEG:
            subprocess.run([ae.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=440:duration=2", *extra, f], check=False)
        t = Track(f)
        read_metadata(t)
        src = ae.Source(f, 44100)
        n, t0 = 0, time.time()
        while not src.finished and time.time() - t0 < 10:
            c = src.read(4096)
            n += len(c)
            if not len(c):
                time.sleep(0.005)
        check(f"Dekodieren {ext}", abs(n / 44100 - 2) < 0.2, f"{n / 44100:.2f}s, Dauer {t.duration}")
    print("SELFTEST", "BESTANDEN" if ok else "FEHLGESCHLAGEN", flush=True)
    return 0 if ok else 1


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if sys.platform == "win32":
        try:  # scharfe Darstellung auf HiDPI-Bildschirmen
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    if IS_MAC:
        # Ruhezustand verhindern, solange der Player läuft (sonst verpasst er Jingle-Termine)
        try:
            import subprocess
            subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
