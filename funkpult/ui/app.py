"""Funkpult-Oberfläche: Bedienpult für den Sendekern.

Die Oberfläche spielt selbst nichts ab. Sie zeigt den Zustand des Kerns und schickt Befehle über
dieselbe Schnittstelle, die auch externe Programme nutzen. Wird sie geschlossen oder stürzt sie ab,
läuft die Sendung weiter.
"""

from __future__ import annotations

import logging
import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox, ttk

from funkpult import APP_NAME, paths
from funkpult.client import ClientError, CoreClient
from funkpult.core import launcher, logsetup
from funkpult.core.media import AUDIO_EXT
from funkpult.core.remote_page import remote_url
from funkpult.ui import dialogs
from funkpult.ui.video import describe as describe_video
from funkpult.ui.webhook import describe as describe_webhook
from funkpult.ui.widgets import (ACCENT, BG, BG2, DIM, DND_FILES, ERR, FG, IS_MAC, MOD, MOD_LABEL, OK, PLAYING,
                                 WARN, BaseTk, F, M, Tooltip, apply_style, fmt_time, label, make_dropzone,
                                 scrolled_tree)

log = logging.getLogger("funkpult.ui")

STATE_TEXT = {"verbunden": ("● verbunden", OK), "verbinde": ("◌ verbindet …", WARN),
              "getrennt": ("● getrennt", ERR), "aus": ("○ aus", DIM), "startet": ("◌ startet", WARN),
              "unvollständig": ("○ unvollständig", DIM)}


class App(BaseTk):
    def __init__(self, client: CoreClient | None = None, start_core: bool = True):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1180x820")
        self.minsize(900, 600)
        self.configure(bg=BG)
        apply_style(self)
        self.client = client or CoreClient()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ui-call")
        self.results: queue.Queue = queue.Queue()
        self.status: dict | None = None
        self.items: list[dict] = []
        self.events: list[dict] = []
        self.settings: dict = {}
        self.revs = {"playlist": -1, "events": -1, "history": -1, "streams": -1, "settings": -1, "generator": -1,
                     "cart": -1}
        self.cart_data: dict = {}
        self.cart_page_id = ""
        self.connected = False
        self.seeking = False
        self.vu = [0.0, 0.0]
        self.drag_item = None
        self._closing = False
        self._import_shown = False
        self._vol_job = None

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if IS_MAC:
            self.createcommand("tk::mac::Quit", self._on_close)
            self.createcommand("tk::mac::ShowPreferences", self.open_settings)   # Funkpult → Einstellungen… (⌘,)
            self.createcommand("::tk::mac::OpenDocument", lambda *p: self.add_paths(list(p)))
        self._set_icon()
        threading.Thread(target=self._poll_loop, args=(start_core,), name="ui-poll", daemon=True).start()
        self.after(100, self._tick)

    # ================================================================== Aufbau
    def _set_icon(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        p = os.path.join(base, "icon.png")
        if os.path.isfile(p):
            try:
                self._icon = tk.PhotoImage(file=p).subsample(4, 4)
                self.iconphoto(True, self._icon)
            except tk.TclError:
                pass

    def _build(self):
        self._build_menu()
        self.banner = tk.Label(self, text="", bg=ERR, fg="white", font=F(10, "bold"), anchor="w", padx=12)
        # Kopf
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))
        self._top = top
        info = tk.Frame(top, bg=BG)
        info.pack(side="left", fill="x", expand=True)
        label(info, "JETZT LÄUFT", fg=DIM, font=F(9, "bold")).pack(anchor="w")
        self.lbl_now = label(info, "—", font=F(16, "bold"), anchor="w")
        self.lbl_now.pack(anchor="w", fill="x")
        self.lbl_next = label(info, "Als Nächstes: —", fg=DIM, anchor="w")
        self.lbl_next.pack(anchor="w", fill="x")
        right = tk.Frame(top, bg=BG)
        right.pack(side="right")
        self.vu_canvas = tk.Canvas(right, width=260, height=44, bg=BG2, highlightthickness=0)
        self.vu_canvas.pack()
        self.lbl_event = label(right, "", fg=WARN, font=F(10, "bold"), anchor="e")
        self.lbl_event.pack(fill="x", pady=(4, 0))
        # Fortschritt
        prog = tk.Frame(self, bg=BG)
        prog.pack(fill="x", padx=12, pady=4)
        self.lbl_elapsed = label(prog, "00:00", font=M(12), width=8)
        self.lbl_elapsed.pack(side="left")
        self.var_pos = tk.DoubleVar(value=0)
        self.scale_pos = ttk.Scale(prog, from_=0, to=1, variable=self.var_pos, orient="horizontal")
        self.scale_pos.pack(side="left", fill="x", expand=True, padx=6)
        self.scale_pos.bind("<ButtonPress-1>", lambda e: setattr(self, "seeking", True))
        self.scale_pos.bind("<ButtonRelease-1>", self._on_seek)
        self.lbl_remaining = label(prog, "-00:00", fg=WARN, font=M(12, "bold"), width=8)
        self.lbl_remaining.pack(side="left")
        # Transport
        tr = tk.Frame(self, bg=BG)
        tr.pack(fill="x", padx=12, pady=6)
        ttk.Button(tr, text="⏮", style="Big.TButton", width=4, command=lambda: self.act("POST", "/player/prev")).pack(side="left")
        ttk.Button(tr, text="▶  Play", style="Big.TButton", command=self.play_selected).pack(side="left", padx=4)
        self.btn_pause = ttk.Button(tr, text="⏸  Pause", style="Big.TButton",
                                    command=lambda: self.act("POST", "/player/pause"))
        self.btn_pause.pack(side="left", padx=4)
        ttk.Button(tr, text="⏹  Stop", style="Big.TButton", command=lambda: self.act("POST", "/player/stop")).pack(side="left", padx=4)
        ttk.Button(tr, text="⏭", style="Big.TButton", width=4, command=lambda: self.act("POST", "/player/next")).pack(side="left", padx=4)
        self.var_mode = tk.StringVar(value="auto")
        self.btn_mode = tk.Label(tr, text="AUTOMATIK", bg=PLAYING, fg="white", font=F(10, "bold"),
                                 padx=12, pady=8, cursor="hand2")
        self.btn_mode.pack(side="left", padx=14)
        self.btn_mode.bind("<Button-1>", lambda e: self.set_setting(
            "playback.mode", "manual" if self.var_mode.get() == "auto" else "auto"))
        ttk.Button(tr, text="⚙", width=3, command=self.open_settings).pack(side="left", padx=(0, 8))
        self.var_stop_after = tk.BooleanVar(value=False)
        ttk.Checkbutton(tr, text="Stopp nach\nTitel", variable=self.var_stop_after,
                        command=lambda: self.act("POST", "/player/stop_after",
                                                 {"enabled": self.var_stop_after.get()})).pack(side="left")
        vol = tk.Frame(tr, bg=BG)
        vol.pack(side="right")
        label(vol, "🔊", fg=DIM).pack(side="left")
        self.var_volume = tk.DoubleVar(value=100)
        ttk.Scale(vol, from_=0, to=100, variable=self.var_volume, length=110,
                  command=lambda v: self._volume_changed()).pack(side="left", padx=6)
        self.lbl_vol = label(vol, "100 %", width=5)
        self.lbl_vol.pack(side="left")
        # Quellen (Prioritätenliste) und Cart Wall
        from funkpult.ui.sources import SourceBar
        self.source_bar = SourceBar(self, self)
        self.source_bar.frame.pack(fill="x", padx=12, pady=(0, 4))
        self.bind("<KeyPress>", self.cart_hotkey, add="+")
        # Statusleiste (links Meldungen, rechts angemeldeter Benutzer)
        sb = tk.Frame(self, bg="#15181d")
        sb.pack(fill="x", side="bottom", pady=(8, 0))
        self.lbl_user = tk.Label(sb, text="", bg="#15181d", fg=DIM, padx=10, cursor="hand2")
        self.lbl_user.pack(side="right")
        self.lbl_user.bind("<Button-1>", lambda e: self.user_menu(e))
        self.statusbar = tk.Label(sb, text="Verbinde mit dem Sendekern …", bg="#15181d", fg=DIM, anchor="w", padx=10)
        self.statusbar.pack(fill="x", side="left", expand=True)
        self._last_input = time.monotonic()
        self.bind_all("<Any-KeyPress>", lambda e: setattr(self, "_last_input", time.monotonic()), add="+")
        self.bind_all("<Any-ButtonPress>", lambda e: setattr(self, "_last_input", time.monotonic()), add="+")
        self._login_open = False
        self._wizard_checked = False
        # Hauptbereich
        main = tk.Frame(self, bg=BG)
        main.pack(fill="both", expand=True, padx=12, pady=(4, 0))
        rightp = tk.Frame(main, bg=BG, width=560)
        rightp.pack(side="right", fill="y", padx=(12, 0))
        rightp.pack_propagate(False)
        left = tk.Frame(main, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        self._build_playlist(left)
        nb = ttk.Notebook(rightp)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        self.tab_library = ttk.Frame(nb, padding=(0, 8, 0, 0))
        self.tab_events = ttk.Frame(nb, padding=(0, 8, 0, 0))
        self.tab_generator = ttk.Frame(nb, padding=(0, 8, 0, 0))
        self.tab_audio = ttk.Frame(nb, padding=(0, 8, 0, 0))
        self.tab_streams = ttk.Frame(nb, padding=(0, 8, 0, 0))
        self.tab_history = ttk.Frame(nb, padding=(0, 8, 0, 0))
        self.tab_system = ttk.Frame(nb, padding=(0, 8, 0, 0))
        for tab, text in ((self.tab_library, "Bibliothek"), (self.tab_events, "Zeitplan"),
                          (self.tab_generator, "Generator"), (self.tab_audio, "Audio"),
                          (self.tab_streams, "Streams"), (self.tab_history, "Protokoll"),
                          (self.tab_system, "System")):
            nb.add(tab, text=text)
        self._build_library_tab()
        self._build_events_tab()
        self._build_generator_tab()
        self._build_audio_tab()
        self._build_streams_tab()
        self._build_history_tab()
        self._build_system_tab()
        self.bind("<space>", self._space)
        self.bind(f"<{MOD}-o>", lambda e: self.add_files())
        self.bind(f"<{MOD}-comma>", lambda e: self.open_settings())

    def _build_menu(self):
        mb = tk.Menu(self)
        m = tk.Menu(mb, tearoff=0)
        m.add_command(label="Dateien hinzufügen…", command=self.add_files, accelerator=f"{MOD_LABEL}O")
        m.add_command(label="Ordner hinzufügen…", command=self.add_folder)
        m.add_separator()
        m.add_command(label="Playlist leeren", command=self.clear_playlist)
        m.add_separator()
        m.add_command(label="Einrichtungsassistent…", command=self.open_wizard)
        if not IS_MAC:
            m.add_separator()
            m.add_command(label="Einstellungen…", command=self.open_settings)
        mb.add_cascade(label="Datei", menu=m)
        k = tk.Menu(mb, tearoff=0)
        k.add_command(label="Sendekern neu starten", command=self.restart_core)
        k.add_command(label="Sendekern beenden (Sendung stoppt)…", command=self.stop_core)
        k.add_separator()
        k.add_command(label="Datenordner im Finder zeigen", command=lambda: self._open(paths.data_dir()))
        mb.add_cascade(label="Sendekern", menu=k)
        u = tk.Menu(mb, tearoff=0)
        u.add_command(label="Anmelden…", command=self.login)
        u.add_command(label="Abmelden", command=self.logout)
        u.add_command(label="Eigene PIN ändern…", command=self.change_pin)
        u.add_separator()
        u.add_command(label="Benutzer verwalten…", command=self.open_users)
        u.add_command(label="Änderungsprotokoll…", command=self.open_audit)
        mb.add_cascade(label="Benutzer", menu=u)
        self.config(menu=mb)

    def _build_playlist(self, left):
        bar = tk.Frame(left, bg=BG)
        bar.pack(fill="x", pady=(0, 4))
        for text, cmd, w in [("+ Dateien", self.add_files, None), ("+ Ordner", self.add_folder, None),
                             ("Entfernen", self.remove_selected, None), ("▲", lambda: self.move(-1), 3),
                             ("▼", lambda: self.move(1), 3), ("Mischen", lambda: self.act("POST", "/playlist/shuffle"), None),
                             ("💬", self.add_comment, 3), ("🎲", self.add_track_list, 3), ("⏱", self.add_marker, 3),
                             ("▣", self.container_action, 3)]:
            b = ttk.Button(bar, text=text, style="Small.TButton", command=cmd, width=w)
            b.pack(side="left", padx=(0, 3))
            tip = {"💬": "Kommentar einfügen (wird nicht gespielt)", "🎲": "Zufallstitel aus Typ oder Ordner",
                   "⏱": "Zeitmarke einfügen (hart/weich)",
                   "▣": "Container: Auswahl als untrennbaren Block zusammenfassen (z. B. Nachrichten mit Intro und "
                        "Outro). Steht die Auswahl in einem Container: umbenennen oder auflösen"}.get(text)
            if tip:
                Tooltip(b, tip)
        self.tree = scrolled_tree(left, ("nr", "title", "start", "dur"), ("#", "Titel", "Start", "Dauer"),
                                  (40, 420, 80, 70), {"nr": "e", "start": "e", "dur": "e"}, height=16)
        self.tree.frame.pack(fill="both", expand=True)
        self.tree.tag_configure("playing", background=PLAYING, foreground="white", font=F(10, "bold"))
        self.tree.tag_configure("next", foreground=ACCENT)
        self.tree.tag_configure("error", foreground=ERR)
        self.tree.tag_configure("scheduled", foreground=WARN)
        self.tree.tag_configure("marker", foreground="#ce93d8", font=F(10, "bold"))
        self.tree.tag_configure("late", foreground=ERR)
        self.tree.tag_configure("early", foreground=OK)
        self.tree.tag_configure("skipped", foreground="#5c6470")
        self.tree.tag_configure("container", background="#1f3a3a")
        self.tree.bind("<Double-1>", lambda e: self.play_selected())
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<BackSpace>", lambda e: self.remove_selected())
        self.tree.bind("<ButtonPress-1>", self._drag_start, add="+")
        self.tree.bind("<ButtonRelease-1>", self._drag_end, add="+")
        if DND_FILES:
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<Drop>>", lambda e: self.add_paths(list(self.tk.splitlist(e.data))))
        zone = make_dropzone(self, left, "⬇   Dateien hierher ziehen – werden unten an die Playlist angehängt"
                             if DND_FILES else "＋  Klicken, um Dateien unten an die Playlist anzuhängen",
                             self.add_paths, self.add_files, height=3)
        zone.pack(fill="x", pady=(6, 0))

    # ------------------------------------------------------------ Bibliothek
    def _build_library_tab(self):
        t = self.tab_library
        row = tk.Frame(t, bg=BG)
        row.pack(fill="x")
        self.var_lib_q = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.var_lib_q)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<KeyRelease>", lambda ev: self._lib_search_later())
        self.var_lib_type = tk.StringVar(value="Alle Typen")
        cb = ttk.Combobox(row, textvariable=self.var_lib_type, state="readonly", width=12,
                          values=["Alle Typen"] + [lab for _, lab in dialogs.FILE_TYPES] + ["⚠ fehlt/defekt"])
        cb.pack(side="left", padx=(4, 0))
        cb.bind("<<ComboboxSelected>>", lambda ev: self._lib_search())
        self.lib_tree = scrolled_tree(t, ("title", "dur", "type", "plays"), ("Titel", "Dauer", "Typ", "×"),
                                      (250, 55, 80, 35), {"dur": "e", "plays": "e"}, height=14)
        self.lib_tree.frame.pack(fill="both", expand=True, pady=(4, 0))
        self.lib_tree.tag_configure("error", foreground=ERR)
        self.lib_tree.tag_configure("pending", foreground=DIM)
        self.lib_tree.tag_configure("daypart", foreground="#81c784")
        self.lib_tree.bind("<Double-1>", lambda e: self.lib_add(None))
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="→ Ans Ende", style="Small.TButton", command=lambda: self.lib_add(None)).pack(side="left")
        ttk.Button(bar, text="→ Als Nächstes", style="Small.TButton",
                   command=lambda: self.lib_add("next")).pack(side="left", padx=3)
        self.mb_type = ttk.Menubutton(bar, text="Typ ▾", style="Small.TButton")
        m = tk.Menu(self.mb_type, tearoff=0)
        for key, lab in dialogs.FILE_TYPES:
            m.add_command(label=lab, command=lambda k=key: self.lib_set_type(k))
        self.mb_type["menu"] = m
        self.mb_type.pack(side="left")
        ttk.Button(bar, text="Sendezeiten…", style="Small.TButton", command=self.lib_daypart).pack(side="left",
                                                                                                padx=3)
        self.btn_pfl = ttk.Button(bar, text="🎧", style="Small.TButton", width=3, command=self.lib_preview)
        self.btn_pfl.pack(side="left")
        Tooltip(self.btn_pfl, "Vorhören auf dem Mithör-Ausgang (geht nicht auf Sendung)")
        ttk.Button(bar, text="Ordner…", style="Small.TButton", command=self.open_roots).pack(side="right")
        self.lbl_lib = label(t, "", fg=DIM, font=F(9), justify="left", anchor="w", wraplength=520)
        self.lbl_lib.pack(fill="x")
        self._lib_job = None
        self._lib_rev = None

    def _lib_search_later(self):
        if self._lib_job:
            self.after_cancel(self._lib_job)
        self._lib_job = self.after(300, self._lib_search)

    def _lib_search(self):
        self._lib_job = None
        import urllib.parse
        typ = self.var_lib_type.get()
        q = {"q": self.var_lib_q.get(), "limit": "500"}
        if typ == "⚠ fehlt/defekt":
            q["status"] = "missing"
        elif typ != "Alle Typen":
            q["type"] = next(k for k, lab in dialogs.FILE_TYPES if lab == typ)
        self.act("GET", "/library?" + urllib.parse.urlencode(q), then=self._fill_library)

    def _fill_library(self, data):
        self.lib_tree.delete(*self.lib_tree.get_children())
        names = dict(dialogs.FILE_TYPES)
        self._lib_tracks = {tr["id"]: tr for tr in data["tracks"]}
        for tr in data["tracks"]:
            cue_in, cue_out = tr.get("cue_in_ms"), tr.get("cue_out_ms")
            dur = ((cue_out - (cue_in or 0)) if cue_out else tr.get("duration_ms")) or 0
            tags = ("error",) if tr["status"] != "ok" else (() if tr["analyzed"] else ("pending",))
            if tr.get("daypart") and tags == ():
                tags = ("daypart",)
            self.lib_tree.insert("", "end", iid=tr["id"], tags=tags,
                                 values=(tr["display"], fmt_time(dur / 1000) if dur else "--:--",
                                         names.get(tr["file_type"], tr["file_type"]), tr["play_count"]))
        self._lib_total = data["total"]

    def lib_add(self, position):
        ids = list(self.lib_tree.selection())
        if ids:
            self.act("POST", "/playlist/items", {"track_ids": ids, "position": position},
                     then=lambda r: self.set_status(f"{r['added']} Titel in die Playlist übernommen"))

    def lib_set_type(self, key):
        ids = list(self.lib_tree.selection())
        if ids:
            self.act("PATCH", "/library/tracks", {"ids": ids, "file_type": key}, then=lambda r: self._lib_search())

    def lib_daypart(self):
        from funkpult.ui.generator import DaypartDialog
        ids = list(self.lib_tree.selection())
        if not ids:
            self.set_status("Zuerst Titel in der Bibliothek markieren", error=True)
            return
        first = getattr(self, "_lib_tracks", {}).get(ids[0], {})
        r = DaypartDialog(self, first.get("daypart"), len(ids)).show()
        if r:
            self.act("PATCH", "/library/tracks", {"ids": ids, **r}, ok=f"Sendezeiten für {len(ids)} Titel gespeichert",
                     then=lambda _: self._lib_search())

    def lib_preview(self):
        if ((self.status or {}).get("preview") or {}).get("playing"):
            self.act("DELETE", "/pfl")
            return
        ids = list(self.lib_tree.selection())
        if not ids:
            self.set_status("Zuerst einen Titel in der Bibliothek markieren", error=True)
            return
        self.act("POST", "/pfl", {"track_id": ids[0]}, ok="Vorhören auf dem Mithör-Ausgang (nicht auf Sendung)")

    def preview_path(self, path: str):
        if path:
            self.act("POST", "/pfl", {"path": path}, ok="Vorhören auf dem Mithör-Ausgang (nicht auf Sendung)")

    # ------------------------------------------------------------- Cart Wall
    def open_cart(self):
        from funkpult.ui.cart import CartWindow
        self.cart_window = CartWindow.open(self)
        self.reload_cart()

    def reload_cart(self):
        self.act("GET", "/cart", then=lambda d: (setattr(self, "cart_data", d), self._refresh_cart()))

    def _refresh_cart(self):
        w = getattr(self, "cart_window", None)
        if w is not None and w.winfo_exists() and w.winfo_viewable():
            w.refresh()

    def cart_hotkey(self, event):
        """Tastenkürzel der Cart Wall (nicht, während in ein Eingabefeld getippt wird)."""
        from funkpult.ui.cart import TEXT_INPUT_CLASSES, hotkey_matches
        try:
            focus = self.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        if focus is not None and focus.winfo_class() in TEXT_INPUT_CLASSES:
            return None
        pages = (self.cart_data or {}).get("pages") or []
        page = next((p for p in pages if p["id"] == self.cart_page_id), pages[0] if pages else None)
        if page is None:
            return None
        for b in page["buttons"]:
            if hotkey_matches(b.get("hotkey", ""), event):
                self.act("POST", f"/cart/buttons/{b['id']}/play")
                return "break"
        return None

    # --------------------------------------------------------------- Benutzer
    def login(self, reason: str = ""):
        from funkpult.ui.users import LoginDialog
        if self._login_open:
            return
        try:
            me = self.client.get("/auth/me")
        except ClientError as e:
            self.set_status(e.detail or e.code, error=True)
            return
        if not me["users_exist"]:
            self.set_status("Es gibt noch keine Benutzer – Bedienung ohne Anmeldung (Benutzer → Benutzer verwalten)")
            return
        self._login_open = True
        try:
            r = LoginDialog(self, self.client, me["names"], reason).show()
        finally:
            self._login_open = False
        if r:
            self.client.set_session(r["token"], r["user"])
            self._last_input = time.monotonic()
            self.set_status(f"Angemeldet: {r['user']['name']} ({r['user']['role_label']})")
            self.revs = {k: -1 for k in self.revs}          # alles neu laden

    def logout(self):
        if self.client.session:
            try:
                self.client.post("/auth/logout")
            except ClientError:
                pass
            name = (self.client.user or {}).get("name", "")
            self.client.set_session(None)
            self.set_status(f"{name} abgemeldet – ohne Anmeldung kann nur zugesehen werden")

    def change_pin(self):
        from funkpult.ui.users import PinDialog
        if not self.client.session:
            self.set_status("Zuerst anmelden", error=True)
            return
        if PinDialog(self, self.client).show():
            self.set_status("PIN geändert")

    def open_wizard(self):
        from funkpult.ui.wizard import Wizard
        Wizard(self)

    def open_video(self):
        from funkpult.ui.video import VideoDialog
        VideoDialog(self, self.client, self.settings or {}, (self.status or {}).get("video")).show()

    def open_webhook(self):
        from funkpult.ui.webhook import WebhookDialog
        WebhookDialog(self, self.client, self.settings or {}, (self.status or {}).get("webhook")).show()

    def open_users(self):
        from funkpult.ui.users import UsersDialog
        UsersDialog(self)

    def open_audit(self):
        from funkpult.ui.users import AuditDialog
        AuditDialog(self)

    def user_menu(self, event):
        m = tk.Menu(self, tearoff=0)
        if self.client.session:
            m.add_command(label="Abmelden", command=self.logout)
            m.add_command(label="Benutzer wechseln…", command=lambda: (self.logout(), self.login()))
            m.add_command(label="Eigene PIN ändern…", command=self.change_pin)
        else:
            m.add_command(label="Anmelden…", command=self.login)
        m.add_separator()
        m.add_command(label="Benutzer verwalten…", command=self.open_users)
        m.add_command(label="Änderungsprotokoll…", command=self.open_audit)
        m.tk_popup(event.x_root, event.y_root)

    def _render_user(self, st: dict):
        u = self.client.user
        if u:
            txt = f"👤 {u['name']} ({u['role_label']})"
        elif st.get("users_exist"):
            txt = "👤 nicht angemeldet – nur ansehen"
        else:
            txt = "👤 ohne Benutzer"
        if self.lbl_user.cget("text") != txt:
            self.lbl_user.config(text=txt, fg=WARN if (st.get("users_exist") and not u) else DIM)
        mins = int(self.settings.get("ui.autologout_min") or 0) if self.settings else 0
        if u and mins > 0 and time.monotonic() - self._last_input > mins * 60:
            self.logout()

    def open_roots(self):
        dialogs.RootsDialog(self, self.client, on_change=lambda: self.after(1500, self._lib_search))

    def add_comment(self):
        from tkinter import simpledialog
        txt = simpledialog.askstring(APP_NAME, "Kommentar (wird nicht gespielt):", parent=self)
        if txt:
            sel = self._selected()
            pos = next((i["position"] + 1 for i in self.items if sel and i["id"] == sel[-1]), None)
            self.act("POST", "/playlist/items", {"kind": "comment", "text": txt, "position": pos})

    def add_marker(self):
        from funkpult.ui.schedule import MarkerDialog
        r = MarkerDialog(self).show()
        if r:
            sel = self._selected()
            r["position"] = next((i["position"] + 1 for i in self.items if sel and i["id"] == sel[-1]), None)
            self.act("POST", "/playlist/items", r, ok="Zeitmarke eingefügt")

    def container_action(self):
        """▣: Auswahl zu einem Container zusammenfassen bzw. den Container der Auswahl umbenennen/auflösen."""
        from tkinter import simpledialog
        sel = self._selected()
        chosen = [i for i in self.items if i["id"] in set(sel)]
        conts = {i.get("container_id") for i in chosen}
        if len(chosen) >= 2 and not (len(conts) == 1 and None not in conts):
            name = simpledialog.askstring(APP_NAME, f"Name für den Container ({len(chosen)} Einträge):",
                                          initialvalue="Block", parent=self)
            if name is not None:
                self.act("POST", "/playlist/containers", {"ids": [i["id"] for i in chosen], "name": name},
                         ok="Container angelegt – wird nie zerteilt")
            return
        cid = next((i.get("container_id") for i in chosen if i.get("container_id")), None)
        if not cid:
            self.set_status("Für einen Container mindestens zwei Einträge auswählen (Zeitmarken und Kommentare "
                            "gehen nicht)", error=True)
            return
        cur = next(i for i in self.items if i.get("container_id") == cid)
        m = tk.Menu(self, tearoff=0)
        m.add_command(label=f"Container „{cur['container_name']}“ umbenennen…", command=lambda: self._rename_container(
            cid, cur["container_name"]))
        m.add_command(label="Container auflösen (Einträge bleiben)", command=lambda: self.act(
            "DELETE", f"/playlist/containers/{cid}", ok="Container aufgelöst"))
        m.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def _rename_container(self, cid, old):
        from tkinter import simpledialog
        name = simpledialog.askstring(APP_NAME, "Neuer Name:", initialvalue=old, parent=self)
        if name:
            self.act("PATCH", f"/playlist/containers/{cid}", {"name": name})

    def add_track_list(self):
        r = dialogs.TrackListDialog(self).show()
        if r:
            sel = self._selected()
            r["position"] = next((i["position"] + 1 for i in self.items if sel and i["id"] == sel[-1]), None)
            self.act("POST", "/playlist/items", r)

    # ------------------------------------------------------------ Ereignisse
    def _build_events_tab(self):
        from funkpult.ui.schedule import ScheduleTab
        self.schedule = ScheduleTab(self, self.tab_events, self.client)

    # ------------------------------------------------------------- Generator
    def _build_generator_tab(self):
        from funkpult.ui.generator import GeneratorTab
        self.generator = GeneratorTab(self, self.tab_generator, self.client)

    # ----------------------------------------------------------------- Audio
    def _build_audio_tab(self):
        t = self.tab_audio
        self.audio_vars = {}

        def combo(parent, key, values=(), width=36, state="readonly"):
            var = tk.StringVar()
            cb = ttk.Combobox(parent, textvariable=var, values=values, state=state, width=width)

            def chosen(_e):
                v = var.get()
                if v in ("(Standard-Ausgabegerät)", "(aus)"):
                    v = ""
                self.set_setting(key, v)
            cb.bind("<<ComboboxSelected>>", chosen)
            self.audio_vars[key] = var
            return cb

        out = ttk.LabelFrame(t, text=" Audio-Ausgang (optional, z. B. Lautsprecher oder BlackHole) ", padding=8)
        out.pack(fill="x")
        self.cb_device = combo(out, "audio.device")
        self.cb_device.pack(fill="x")
        label(out, "„(kein Gerät)“ = nur streamen. Fällt das Gerät aus, läuft der Stream weiter.",
              fg=DIM, font=F(8), wraplength=360, justify="left").pack(anchor="w", pady=(2, 4))
        row = tk.Frame(out, bg=BG)
        row.pack(fill="x")
        label(row, "Samplerate:").pack(side="left")
        cb = combo(row, "audio.samplerate", ("44100", "48000"), width=8)
        cb.pack(side="left", padx=4)
        label(row, "(wirkt nach Neustart des Kerns)", fg=DIM, font=F(8)).pack(side="left")
        mon = ttk.LabelFrame(t, text=" Mithören ", padding=8)
        mon.pack(fill="x", pady=(8, 0))
        self.cb_monitor = combo(mon, "audio.monitor_device")
        self.cb_monitor.pack(fill="x")
        row = tk.Frame(mon, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        label(row, "Pegel", fg=DIM).pack(side="left")
        self.var_mon_vol = tk.DoubleVar(value=80)
        sc = ttk.Scale(row, from_=0, to=100, variable=self.var_mon_vol, length=200)
        sc.pack(side="left", padx=6)
        sc.bind("<ButtonRelease-1>", lambda e: self.set_setting("audio.monitor_volume", int(self.var_mon_vol.get())))
        pl = ttk.LabelFrame(t, text=" Wiedergabe ", padding=8)
        pl.pack(fill="x", pady=(8, 0))
        row = tk.Frame(pl, bg=BG)
        row.pack(fill="x")
        label(row, "Crossfade (Sek.):").pack(side="left")
        self.var_xf = tk.DoubleVar(value=3.0)
        sp = ttk.Spinbox(row, from_=0, to=15, increment=0.5, textvariable=self.var_xf, width=5,
                         command=lambda: self.set_setting("playback.crossfade", self.var_xf.get()))
        sp.pack(side="left", padx=4)
        sp.bind("<Return>", lambda e: self.set_setting("playback.crossfade", self.var_xf.get()))
        self.var_loop = tk.BooleanVar(value=True)
        ttk.Checkbutton(pl, text="Playlist endlos wiederholen", variable=self.var_loop,
                        command=lambda: self.set_setting("playback.loop", self.var_loop.get())).pack(anchor="w", pady=(4, 0))
        ld = ttk.LabelFrame(t, text=" Lautstärke angleichen ", padding=8)
        ld.pack(fill="x", pady=(8, 0))
        self.var_loud = tk.BooleanVar(value=False)
        ttk.Checkbutton(ld, text="Lautheitsangleichung (EBU R128) – alle Titel gleich laut", variable=self.var_loud,
                        command=lambda: self.set_setting("loudness.enabled", self.var_loud.get())).pack(anchor="w")
        row = tk.Frame(ld, bg=BG)
        row.pack(fill="x", pady=(2, 0))
        label(row, "Ziel:").pack(side="left")
        self.var_lufs = tk.DoubleVar(value=-16.0)
        sp = ttk.Spinbox(row, from_=-30, to=-8, increment=1, textvariable=self.var_lufs, width=5,
                         command=lambda: self.set_setting("loudness.target_lufs", self.var_lufs.get()))
        sp.pack(side="left", padx=4)
        label(row, "LUFS (Webradio üblich: −16)", fg=DIM, font=F(8)).pack(side="left")
        self.var_loud_j = tk.BooleanVar(value=True)
        ttk.Checkbutton(ld, text="auch Jingles und Station-IDs", variable=self.var_loud_j,
                        command=lambda: self.set_setting("loudness.include_jingles", self.var_loud_j.get())).pack(anchor="w")
        self.var_lim = tk.BooleanVar(value=True)
        ttk.Checkbutton(ld, text="Schutz-Limiter (verhindert Übersteuerung)", variable=self.var_lim,
                        command=lambda: self.set_setting("audio.limiter", self.var_lim.get())).pack(anchor="w")
        npf = ttk.LabelFrame(t, text=" Titel-Datei (Now Playing) ", padding=8)
        npf.pack(fill="x", pady=(8, 0))
        row = tk.Frame(npf, bg=BG)
        row.pack(fill="x")
        self.var_np = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.var_np)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda ev: self.set_setting("nowplaying.file", self.var_np.get()))
        e.bind("<FocusOut>", lambda ev: self.set_setting("nowplaying.file", self.var_np.get()))
        ttk.Button(row, text="…", width=3, style="Small.TButton", command=self._choose_np).pack(side="left", padx=(4, 0))
        sil = ttk.LabelFrame(t, text=" Ausfallschutz ", padding=8)
        sil.pack(fill="x", pady=(8, 0))
        self.var_sil = tk.BooleanVar(value=True)
        ttk.Checkbutton(sil, text="Stille-Erkennung (springt zum nächsten Titel)", variable=self.var_sil,
                        command=lambda: self.set_setting("silence.enabled", self.var_sil.get())).pack(anchor="w")
        row = tk.Frame(sil, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        label(row, "Notfall-Ordner:").pack(side="left")
        self.var_emerg = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_emerg, width=22).pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(row, text="…", width=3, style="Small.TButton", command=self._choose_emergency).pack(side="left")

    # --------------------------------------------------------------- Streams
    def _build_streams_tab(self):
        t = self.tab_streams
        self.st_tree = scrolled_tree(t, ("name", "target", "state"), ("Name", "Ziel", "Status"),
                                     (100, 160, 110), height=8)
        self.st_tree.frame.pack(fill="both", expand=True)
        self.st_tree.bind("<Double-1>", lambda e: self.edit_stream())
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=6)
        for text, cmd in [("Neu", self.new_stream), ("Bearbeiten", self.edit_stream), ("Löschen", self.delete_stream),
                          ("An/Aus", self.toggle_stream)]:
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 3))
        self.lbl_stream_info = label(t, "", fg=DIM, font=F(9), justify="left", wraplength=360, anchor="w")
        self.lbl_stream_info.pack(fill="x")
        vf = ttk.LabelFrame(t, text=" Video-Stream (Bild + Ton) ", padding=8)
        vf.pack(fill="x", pady=(8, 0))
        row = tk.Frame(vf, bg=BG)
        row.pack(fill="x")
        self.lbl_video = label(row, "", fg=DIM, font=F(8), justify="left", wraplength=400, anchor="w")
        self.lbl_video.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Einrichten…", style="Small.TButton", command=self.open_video).pack(side="right")
        ar = ttk.LabelFrame(t, text=" Mitschnitt des Programms ", padding=8)
        ar.pack(fill="x", pady=(8, 0))
        self.var_arch = tk.BooleanVar(value=False)
        ttk.Checkbutton(ar, text="Programm stündlich als MP3 mitschneiden", variable=self.var_arch,
                        command=lambda: self.set_setting("archive.enabled", self.var_arch.get())).pack(anchor="w")
        row = tk.Frame(ar, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Ordner…", style="Small.TButton", command=self._archive_folder).pack(side="left")
        label(row, "löschen nach", fg=DIM, font=F(9)).pack(side="left", padx=(8, 2))
        self.var_arch_days = tk.StringVar(value="30")
        cb = ttk.Combobox(row, textvariable=self.var_arch_days, width=4, values=["7", "14", "30", "90", "365", "0"])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._archive_days())
        cb.bind("<Return>", lambda e: self._archive_days())
        label(row, "Tagen (0 = nie)", fg=DIM, font=F(9)).pack(side="left", padx=2)
        ttk.Button(row, text="Im Finder zeigen", style="Small.TButton",
                   command=lambda: self._open(((self.status or {}).get("archive") or {}).get("folder", ""))).pack(
            side="right")
        self.lbl_arch = label(ar, "", fg=DIM, font=F(8), justify="left", wraplength=480, anchor="w")
        self.lbl_arch.pack(fill="x", pady=(4, 0))
        wh = ttk.LabelFrame(t, text=" Titel an Website/Dienst (Webhook) ", padding=8)
        wh.pack(fill="x", pady=(8, 0))
        row = tk.Frame(wh, bg=BG)
        row.pack(fill="x")
        self.lbl_webhook = label(row, "", fg=DIM, font=F(8), justify="left", wraplength=400, anchor="w")
        self.lbl_webhook.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Einrichten…", style="Small.TButton", command=self.open_webhook).pack(side="right")

    # ------------------------------------------------------------- Protokoll
    def _build_history_tab(self):
        t = self.tab_history
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="Aktualisieren", style="Small.TButton", command=self._load_history).pack(side="left")
        ttk.Button(bar, text="Als CSV exportieren…", style="Small.TButton", command=self._export_csv).pack(side="left", padx=4)
        self.hist_tree = scrolled_tree(t, ("time", "title", "dur", "src"), ("Zeit", "Titel", "Dauer", "Quelle"),
                                       (110, 170, 50, 60), height=20)
        self.hist_tree.frame.pack(fill="both", expand=True)

    # ---------------------------------------------------------------- System
    def _build_system_tab(self):
        t = self.tab_system
        self.lbl_sys = label(t, "", fg=FG, font=F(9), justify="left", anchor="w")
        self.lbl_sys.pack(fill="x")
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=6)
        ttk.Button(bar, text="Sicherung jetzt", style="Small.TButton",
                   command=lambda: self.act("POST", "/system/backup", ok="Sicherung erstellt")).pack(side="left")
        ttk.Button(bar, text="Kern neu starten", style="Small.TButton", command=self.restart_core).pack(side="left", padx=4)
        from funkpult.ui.users import export_station, import_station
        ttk.Button(bar, text="Sender exportieren…", style="Small.TButton",
                   command=lambda: export_station(self)).pack(side="left")
        ttk.Button(bar, text="Importieren…", style="Small.TButton",
                   command=lambda: import_station(self)).pack(side="left", padx=4)
        ub = ttk.LabelFrame(t, text=" Bedienung durch mehrere Personen ", padding=8)
        ub.pack(fill="x", pady=(4, 4))
        row_u = tk.Frame(ub, bg=BG)
        row_u.pack(fill="x")
        ttk.Button(row_u, text="Benutzer…", style="Small.TButton", command=self.open_users).pack(side="left")
        ttk.Button(row_u, text="Änderungsprotokoll…", style="Small.TButton", command=self.open_audit).pack(
            side="left", padx=4)
        label(row_u, "abmelden nach", fg=DIM, font=F(9)).pack(side="left", padx=(8, 2))
        self.var_autologout = tk.StringVar(value="nie")
        cb = ttk.Combobox(row_u, textvariable=self.var_autologout, state="readonly", width=8,
                          values=["nie", "5 Min.", "15 Min.", "30 Min.", "60 Min."])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.set_setting(
            "ui.autologout_min", 0 if self.var_autologout.get() == "nie" else int(self.var_autologout.get().split()[0])))
        api = ttk.LabelFrame(t, text=" Externe Steuerung (Schnittstelle) ", padding=8)
        api.pack(fill="x", pady=(4, 0))
        self.var_net = tk.BooleanVar(value=False)
        ttk.Checkbutton(api, text="Im Netzwerk erreichbar (sonst nur dieser Mac)", variable=self.var_net,
                        command=self._toggle_network).pack(anchor="w")
        self.lbl_api = label(api, "", fg=DIM, font=F(8), justify="left", wraplength=360)
        self.lbl_api.pack(anchor="w", pady=(2, 4))
        row_r = tk.Frame(api, bg=BG)
        row_r.pack(fill="x", pady=(0, 4))
        label(row_r, "Fernbedienung im Browser:", fg=DIM, font=F(9)).pack(side="left")
        self.lbl_remote = label(row_r, "", fg=ACCENT, font=F(9, "bold"))
        self.lbl_remote.pack(side="left", padx=4)
        ttk.Button(row_r, text="Öffnen", style="Small.TButton",
                   command=lambda: webbrowser.open(self.lbl_remote.cget("text"))).pack(side="left")
        ttk.Button(row_r, text="Kopieren", style="Small.TButton", command=self._copy_remote).pack(side="left", padx=4)
        self.tok_tree = scrolled_tree(api, ("name", "scopes", "used"), ("Zugang", "Rechte", "Zuletzt"),
                                      (110, 90, 110), height=3)
        self.tok_tree.frame.pack(fill="x")
        row = tk.Frame(api, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Zugang anlegen…", style="Small.TButton", command=self.new_token).pack(side="left")
        ttk.Button(row, text="Entziehen", style="Small.TButton", command=self.delete_token).pack(side="left", padx=4)
        self.var_autostart = tk.BooleanVar(value=True)
        ttk.Checkbutton(t, text="Sendekern bei der Anmeldung automatisch starten", variable=self.var_autostart,
                        command=self._toggle_autostart).pack(anchor="w", pady=(8, 0))
        label(t, "Protokoll (Log)", fg=DIM, font=F(9, "bold")).pack(anchor="w", pady=(8, 2))
        self.txt_log = tk.Text(t, height=10, bg=BG2, fg=FG, font=M(8), wrap="none", borderwidth=0)
        self.txt_log.pack(fill="both", expand=True)
        ttk.Button(t, text="Log aktualisieren", style="Small.TButton", command=self._load_log).pack(anchor="w", pady=4)

    # ============================================================ Kommunikation
    def act(self, method: str, path: str, body: dict | None = None, ok: str | None = None, then=None):
        """Befehl im Hintergrund senden; Ergebnis/Fehler in der Statusleiste."""
        def run():
            try:
                res = self.client.request(method, path, body if body is not None else ({} if method != "GET" else None),
                                          timeout=15)
                self.results.put(("ok", ok, then, res))
            except ClientError as e:
                if e.code in ("ANMELDEN", "SITZUNG_ABGELAUFEN"):
                    self.results.put(("auth_needed", e.detail, e.code, None))
                else:
                    self.results.put(("err", e.detail or e.code, None, None))
        self.pool.submit(run)

    def set_setting(self, key, value):
        self.act("PATCH", "/settings", {key: value})

    def _poll_loop(self, start_core: bool):
        if not self.client.alive():
            if start_core:
                self.results.put(("info", "Sendekern wird gestartet …", None, None))
                if not launcher.ensure_core(self.client, autostart=True):
                    self.results.put(("err", f"Sendekern startet nicht – siehe Log in {paths.log_dir()}", None, None))
        checked_build = not start_core          # Tests/eingebettete Kerne: keine Versionsprüfung
        while not self._closing:
            try:
                st = self.client.get("/status", timeout=3)
                if not checked_build:
                    checked_build = True
                    if self._core_outdated(st):
                        continue
                self.results.put(("status", None, None, st))
                rev = st.get("rev", {})
                if rev.get("playlist") != self.revs["playlist"] or self.status is None:
                    self.revs["playlist"] = rev.get("playlist")
                    self.results.put(("playlist", None, None, self.client.get("/playlist")))
                if rev.get("events") != self.revs["events"] or int(time.time()) % 5 == 0:
                    self.revs["events"] = rev.get("events")
                    self.results.put(("events", None, None, self.client.get("/events")))
                if st.get("settings_rev") != self.revs["settings"]:
                    self.revs["settings"] = st.get("settings_rev")
                    self.results.put(("settings", None, None, self.client.get("/settings")))
                    self.results.put(("devices", None, None, self.client.get("/devices")))
                    self.results.put(("tokens", None, None, self.client.get("/tokens")))
                if rev.get("streams") != self.revs["streams"] or int(time.time() * 2) % 4 == 0:
                    self.revs["streams"] = rev.get("streams")
                    self.results.put(("streams", None, None, self.client.get("/streams")))
                if rev.get("cart") != self.revs.get("cart"):
                    self.revs["cart"] = rev.get("cart")
                    self.results.put(("cart", None, None, self.client.get("/cart")))
                if rev.get("generator") != self.revs.get("generator"):
                    self.revs["generator"] = rev.get("generator")
                    self.results.put(("generator", None, None, self.client.get("/generator")))
                if rev.get("history") != self.revs["history"]:
                    self.revs["history"] = rev.get("history")
                    self.results.put(("history", None, None, self.client.get("/history?limit=300")))
            except ClientError as e:
                if e.code == "SITZUNG_ABGELAUFEN":          # z. B. Kern neu gestartet: neu anmelden
                    self.client.set_session(None)
                    self.results.put(("auth_needed", e.detail, e.code, None))
                    continue
                self.results.put(("down", e.detail, None, None))
                time.sleep(1.0)
            time.sleep(0.25)

    # ================================================================== Takt
    def _tick(self):
        try:
            while True:
                try:
                    kind, msg, then, data = self.results.get_nowait()
                except queue.Empty:
                    break
                self._handle_result(kind, msg, then, data)
            self._render_status()
        except Exception:
            log.exception("Fehler beim Anzeigen")
        finally:
            if not self._closing:
                self.after(100, self._tick)

    def _handle_result(self, kind, msg, then, data):
        if kind == "ok":
            if msg:
                self.set_status(msg)
            if then:
                then(data)
        elif kind == "err":
            self.set_status(msg, error=True)
        elif kind == "auth_needed":
            self.set_status(msg, error=True)
            if then == "SITZUNG_ABGELAUFEN":
                self.client.set_session(None)
            self.after(50, lambda: self.login(reason=msg))
        elif kind == "info":
            self.set_status(msg)
        elif kind == "down":
            self.connected = False
            self.set_status(f"Keine Verbindung zum Sendekern – {msg}", error=True)
        elif kind == "status":
            if not self.connected:
                self.connected = True
                self.set_status(f"Verbunden mit dem Sendekern {data.get('version', '')}")
            self.status = data
            rep = data.get("import_report")
            if (rep and not self._import_shown and rep.get("status") == "ok" and self.settings
                    and not self.settings.get("ui.import_report_shown")):
                self._import_shown = True
                self.set_setting("ui.import_report_shown", True)
                self.after(300, lambda: self._show_import(rep))
        elif kind == "playlist":
            self.items = data["items"]
            self._fill_playlist()
        elif kind == "events":
            self.events = data["events"]
            self._fill_events(data)
        elif kind == "settings":
            self.settings = data["values"]
            self._fill_settings()
        elif kind == "devices":
            outs = [d["name"] for d in data["outputs"]]
            self.cb_device["values"] = ["(Standard-Ausgabegerät)"] + outs
            self.cb_monitor["values"] = ["(aus)"] + outs[1:]
        elif kind == "streams":
            self._fill_streams(data)
        elif kind == "history":
            self._fill_history(data["entries"])
        elif kind == "tokens":
            self._fill_tokens(data["tokens"])
        elif kind == "generator":
            self.generator.fill(data)
        elif kind == "cart":
            self.cart_data = data
            self._refresh_cart()

    def set_status(self, text, error=False):
        self.statusbar.config(text=text, fg=ERR if error else DIM)

    # ================================================================ Anzeige
    def _render_status(self):
        st = self.status
        if not st:
            return
        p = st["player"]
        pl = st["planner"]
        cur = p.get("current")
        state = p["state"]
        srcs = (pl.get("sources") or {}).get("sources") or []
        live = next((s for s in srcs if s.get("on_air") and not s.get("over") and s["kind"] in ("input", "relay")),
                    None)
        over = [s["name"] for s in srcs if s.get("over")]
        if live:
            self.lbl_now.config(text=f"🎙 LIVE: {live['name']}", fg=ERR)
        elif cur:
            prefix = "⏰ " if cur.get("source") == "event" else ("🆘 " if cur.get("source") == "emergency" else "")
            extra = f"   🎙 {', '.join(over)} über der Musik" if over else ""
            self.lbl_now.config(text=prefix + (cur.get("display") or "—") + extra, fg=ERR if over else FG)
        else:
            self.lbl_now.config(text={"stopped": "— (gestoppt)", "paused": "— (Pause)"}.get(state, "—"), fg=FG)
        nxt = p.get("next")
        if pl["mode"] == "waiting" and pl.get("event"):
            nt = f"⏰ {pl['event']} (nach diesem Titel)"
        elif nxt:
            nt = nxt.get("display") or "—"
        else:
            nid = pl.get("next_item_id")
            it = next((i for i in self.items if i["id"] == nid), None)
            nt = it["display"] if it else "—"
        if live:
            nt = f"Playlist angehalten bei: {(cur or {}).get('display') or '—'}"
        ovl = p.get("overlays") or []
        if ovl:
            nt += "   ·   🎛 " + ", ".join(o.get("title") or "Overlay" for o in ovl)
        self.lbl_next.config(text=f"Als Nächstes: {nt}" if not live else nt)
        self.btn_pause.config(text="▶  Weiter" if state == "paused" else "⏸  Pause")
        pos, rem, dur = p.get("position") or 0, p.get("remaining"), p.get("duration")
        self.lbl_elapsed.config(text=fmt_time(pos))
        self.lbl_remaining.config(text="-" + fmt_time(rem), fg=ERR if rem is not None and rem < 10 else WARN)
        if not self.seeking:
            self.scale_pos.configure(to=max(1.0, dur or pos + 1))
            self.var_pos.set(pos)
        # Ereignis-Anzeige
        if pl["mode"] == "fading":
            ev_txt = f"⏰ {pl.get('event')}: blende aus …"
        elif pl["mode"] == "event":
            ev_txt = f"⏰ {pl.get('event')} läuft"
        elif pl["mode"] == "waiting":
            ev_txt = f"⏰ {pl.get('event')} nach diesem Titel"
        else:
            ev_txt = ""
        self.lbl_event.config(text=ev_txt)
        # Banner: sicherer Modus / Ausgabeproblem
        warn = []
        if st.get("safe_mode"):
            warn.append(f"Sicherer Modus: {st['safe_mode']} – Log prüfen (System-Tab)")
        if st["output"]["status"].startswith("Ersatz"):
            warn.append(f"Audio-Ausgang: {st['output']['status']} ({st['output']['error']}) – Stream läuft weiter")
        if warn:
            self.banner.config(text="   ".join(warn))
            if not self.banner.winfo_ismapped():
                self.banner.pack(fill="x", before=self._top)
        elif self.banner.winfo_ismapped():
            self.banner.pack_forget()
        if pl.get("message") and not self.statusbar.cget("fg") == ERR:
            self.statusbar.config(text=pl["message"])
        self._tag_playlist()
        self._draw_vu(p.get("levels") or [0, 0])
        if self.var_stop_after.get() != pl.get("stop_after"):
            self.var_stop_after.set(bool(pl.get("stop_after")))
        self.schedule.update_status(pl)
        self.source_bar.update(pl.get("sources"))
        if not self._wizard_checked and self.settings and self.revs.get("playlist", -1) != -1:
            self._wizard_checked = True
            from funkpult.ui.wizard import should_show
            if should_show(st, self.settings, len(self.items)):
                self.after(400, self.open_wizard)
        self._render_user(st)
        self._render_archive(st.get("archive") or {})
        vtxt, vfg = describe_video(st.get("video") or {})
        if self.lbl_video.cget("text") != vtxt:
            self.lbl_video.config(text=vtxt, fg=vfg)
        txt, fg = describe_webhook(st.get("webhook") or {})
        if self.lbl_webhook.cget("text") != txt:
            self.lbl_webhook.config(text=txt, fg=fg)
        self._refresh_cart()
        pv = st.get("preview") or {}
        self.btn_pfl.config(text="■" if pv.get("playing") else "🎧")
        lib = st.get("library") or {}
        lt = st.get("rev", {}).get("tracks"), st.get("rev", {}).get("library")
        if lt != self._lib_rev and self.nb.select() == str(self.tab_library):
            self._lib_rev = lt
            self._lib_search_later()
        txt = f"{getattr(self, '_lib_total', 0)} Titel gefunden"
        if lib.get("running"):
            txt += f" · Einlesen läuft: {lib.get('checked', 0)} geprüft, {lib.get('new', 0)} neu"
        if lib.get("analyzing"):
            txt += f" · analysiere: {os.path.basename(lib['analyzing'])}"
        if lib.get("error"):
            txt += f" · ⚠ {lib['error']}"
        self.lbl_lib.config(text=txt + "\nGrau = noch nicht analysiert · Rot = fehlt/defekt · Doppelklick = ans Ende")
        o = st["output"]
        self.lbl_sys.config(text=(
            f"Version {st['version']} · Kern läuft seit {fmt_time(st['uptime_s'])} (PID {st['pid']})\n"
            f"Audio-Ausgang: {o['device'] or 'Standard'} – {o['status']}\n"
            f"Aussetzer (Puffer leer): {p.get('underruns', 0)} · ffmpeg: {'ja' if st.get('ffmpeg') else 'FEHLT'}\n"
            f"Start: {st.get('recover') or '—'}\nDaten: {paths.data_dir()}"))

    def _draw_vu(self, lv):
        c = self.vu_canvas
        w = int(c["width"])
        c.delete("all")
        for ch in range(2):
            self.vu[ch] = max(lv[ch], self.vu[ch] * 0.8)
            fr = min(1.0, self.vu[ch])
            db = 20 * math.log10(fr) if fr > 1e-5 else -96
            x = int((max(-48.0, db) + 48.0) / 48.0 * (w - 24))
            y0 = 6 + ch * 18
            c.create_text(10, y0 + 6, text="LR"[ch], fill=DIM, font=F(8, "bold"))
            c.create_rectangle(22, y0, w - 2, y0 + 12, fill="#1a1d23", outline="")
            g, y = int((w - 24) * 0.75), int((w - 24) * 0.9)
            for a, b, col in ((0, g, "#43a047"), (g, y, "#fdd835"), (y, w - 24, "#e53935")):
                if x > a:
                    c.create_rectangle(22 + a, y0, 22 + min(x, b), y0 + 12, fill=col, outline="")

    def _fill_playlist(self):
        sel = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        for i, it in enumerate(self.items):
            dur = (fmt_time(it["duration_ms"] / 1000) if it["duration_ms"] else
                   ("" if it["kind"] != "track" else "--:--"))
            self.tree.insert("", "end", iid=it["id"], values=(i + 1, container_prefix(self.items, i) + it["display"],
                                                              "", dur))
        keep = [s for s in sel if self.tree.exists(s)]
        if keep:
            self.tree.selection_set(keep)
        total = sum((i["duration_ms"] or 0) for i in self.items) / 1000
        self.title(f"{APP_NAME} – {len(self.items)} Titel, {fmt_time(total)}")
        self._last_tags = None

    def _tag_playlist(self):
        st = self.status
        if not st:
            return
        cur = st["player"].get("current") or {}
        cur_id = cur.get("item_id")
        nxt = st["player"].get("next") or {}
        next_id = nxt.get("item_id") or st["planner"].get("next_item_id")
        failed = set(st["planner"].get("failed_items") or [])
        key = (cur_id, next_id, tuple(sorted(failed)), int(time.time()))
        if key == getattr(self, "_last_tags", None):
            return
        self._last_tags = key
        now = datetime.now()
        playing = st["player"]["state"] == "playing"
        cur_end = now + timedelta(seconds=st["player"].get("remaining") or 0)
        idx = next((k for k, it in enumerate(self.items) if it["id"] == cur_id), None)

        def marker_time(it):
            try:
                h, m, *r = [int(x) for x in str((it.get("payload") or {}).get("time", "")).split(":")]
                return now.replace(hour=h, minute=m, second=r[0] if r else 0, microsecond=0)
            except ValueError:
                return None

        # 1. Durchlauf: voraussichtliche Ankunft je Eintrag, späteste verspätete Zeitmarke finden
        arrive, t, late_marker, keep_until = {}, cur_end, None, idx
        if idx is not None and playing:
            for k in range(idx + 1, len(self.items)):
                it = self.items[k]
                if it["id"] in failed or (it["kind"] == "track" and it["status"] in ("missing", "broken")):
                    continue
                arrive[it["id"]] = t
                if it["kind"] == "marker":
                    mt = marker_time(it)
                    fired = (it.get("payload") or {}).get("fired") == now.date().isoformat()
                    if mt and not fired and t > mt:
                        late_marker = k
                    continue
                t += timedelta(milliseconds=it["duration_ms"] or 0)
            if late_marker is not None:        # Sprung einrechnen: Titel davor entfallen
                m = self.items[late_marker]
                mt = marker_time(m)
                hard = (m.get("payload") or {}).get("mode") == "hard"
                # weich: erst nach dem laufenden Container springen (S-2) – dessen Rest wird noch gespielt
                block_end = idx
                cid = self.items[idx].get("container_id")
                while cid and block_end + 1 < len(self.items) and self.items[block_end + 1].get("container_id") == cid:
                    block_end += 1
                t = max(now, mt) if hard else (arrive.get(self.items[block_end + 1]["id"], cur_end)
                                               if block_end > idx and block_end + 1 < len(self.items) else cur_end)
                keep_until = idx if hard else block_end
                for k in range(late_marker + 1, len(self.items)):
                    it = self.items[k]
                    if it["id"] in arrive:
                        arrive[it["id"]] = t
                        if it["kind"] != "marker":
                            t += timedelta(milliseconds=it["duration_ms"] or 0)
        for k, it in enumerate(self.items):
            tags = []
            if it["id"] == cur_id:
                tags.append("playing")
            elif it["id"] == next_id:
                tags.append("next")
            if it.get("scheduled"):
                tags.append("scheduled")
            if it["kind"] == "marker":
                tags.append("marker")
            if it.get("container_id") and "playing" not in tags:
                tags.append("container")
            if it["id"] in failed or (it["kind"] == "track" and it["status"] in ("missing", "broken")):
                tags.append("error")
            start, extra = "", None
            if late_marker is not None and idx is not None and keep_until < k < late_marker and it["kind"] != "marker":
                start, tags = "entfällt", tags + ["skipped"]
            elif it["id"] in arrive:
                start = f"{arrive[it['id']]:%H:%M:%S}"
            if it["kind"] == "marker":
                mt = marker_time(it)
                if mt and it["id"] in arrive:
                    dev = (arrive[it["id"]] - mt).total_seconds()
                    extra = ("+" if dev > 0 else "−") + fmt_time(abs(dev))
                    tags.append("late" if dev > 0 else "early")
            if self.tree.exists(it["id"]):
                self.tree.item(it["id"], tags=tags)
                self.tree.set(it["id"], "start", start)
                if it["kind"] == "marker":
                    self.tree.set(it["id"], "dur", extra or "")

    def _fill_events(self, data):
        self.schedule.fill(data)

    def _archive_folder(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(parent=self, title="Ordner für den Mitschnitt")
        if d:
            self.set_setting("archive.folder", d)

    def _archive_days(self):
        try:
            self.set_setting("archive.keep_days", int(self.var_arch_days.get()))
        except ValueError:
            self.set_status("Löschfrist in Tagen als Zahl", error=True)

    def _render_archive(self, a: dict):
        if not a:
            return
        if not a.get("enabled"):
            txt = f"Aus. Ordner: {a.get('folder')}"
        elif a.get("error"):
            txt = f"⚠ {a['error']}"
        elif a.get("recording"):
            txt = f"● Aufnahme läuft: {os.path.basename(a.get('file', ''))} · {a.get('bitrate')} kbit/s · " \
                  f"Löschfrist {a.get('keep_days') or 'keine'} Tage\nOrdner: {a.get('folder')}"
        else:
            txt = "startet …"
        if self.lbl_arch.cget("text") != txt:
            self.lbl_arch.config(text=txt, fg=ERR if a.get("error") else (OK if a.get("recording") else DIM))

    def _fill_settings(self):
        self.var_arch.set(bool(self.settings.get("archive.enabled")))
        self.var_arch_days.set(str(self.settings.get("archive.keep_days")))
        al = int(self.settings.get("ui.autologout_min") or 0)
        self.var_autologout.set("nie" if not al else f"{al} Min.")
        s = self.settings
        self.var_mode.set(s.get("playback.mode", "auto"))
        if self.var_mode.get() == "auto":
            self.btn_mode.config(text="AUTOMATIK", bg=PLAYING)
        else:
            self.btn_mode.config(text="MANUELL", bg="#b26a00")
        self.audio_vars["audio.device"].set(s.get("audio.device") or "(Standard-Ausgabegerät)")
        self.audio_vars["audio.samplerate"].set(str(s.get("audio.samplerate")))
        self.audio_vars["audio.monitor_device"].set(s.get("audio.monitor_device") or "(aus)")
        self.var_mon_vol.set(s.get("audio.monitor_volume", 80))
        self.var_xf.set(s.get("playback.crossfade", 3.0))
        self.var_loop.set(bool(s.get("playback.loop", True)))
        self.var_np.set(s.get("nowplaying.file") or paths.default_nowplaying_file())
        self.var_sil.set(bool(s.get("silence.enabled", True)))
        self.var_loud.set(bool(s.get("loudness.enabled", False)))
        self.var_lufs.set(s.get("loudness.target_lufs", -16.0))
        self.var_loud_j.set(bool(s.get("loudness.include_jingles", True)))
        self.var_lim.set(bool(s.get("audio.limiter", True)))
        self.var_emerg.set(s.get("emergency.folder", ""))
        self.var_net.set(bool(s.get("api.network_enabled", False)))
        self.var_autostart.set(bool(s.get("core.autostart", True)))
        if self._vol_job is None:
            self.var_volume.set(s.get("audio.volume", 100))
            self.lbl_vol.config(text=f"{int(self.var_volume.get())} %")
        port = s.get("api.port", 8737)
        self.lbl_remote.config(text=remote_url(port, bool(s.get("api.network_enabled", False))))
        self.lbl_api.config(text=(f"Port {port}. Externe Programme brauchen einen Zugang (Token) und senden ihn "
                                  f"im Header „Authorization: Bearer …“. Netzwerk-Änderung wirkt nach Neustart "
                                  f"des Kerns."))

    def _fill_streams(self, data):
        sel = self.st_tree.selection()
        self.st_tree.delete(*self.st_tree.get_children())
        self._streams = {s["id"]: s for s in data["streams"]}
        for s in data["streams"]:
            stt = s["status"]
            text, _col = STATE_TEXT.get(stt.get("state"), (stt.get("state"), DIM))
            if stt.get("error") and stt.get("state") != "verbunden":
                text += f" ({stt['error'][:40]})"
            target = f"{s['protocol']}://{s['host']}:{s['port']}{s['mount'] if s['protocol'] == 'icecast' else ''}"
            self.st_tree.insert("", "end", iid=s["id"], values=(s["name"], target, text))
        if sel and self.st_tree.exists(sel[0]):
            self.st_tree.selection_set(sel[0])
        self.lbl_stream_info.config(text="Funkpult sendet direkt an deinen Server – BUTT ist nicht mehr nötig.\n"
                                         f"Ablage der Passwörter: {data.get('secret_store', 'Schlüsselbund')}.")

    def _fill_history(self, entries):
        self.hist_tree.delete(*self.hist_tree.get_children())
        for h in entries:
            try:
                t = datetime.fromisoformat(h["aired_at"]).astimezone().strftime("%d.%m. %H:%M:%S")
            except ValueError:
                t = h["aired_at"]
            name = (f"{h['artist_snapshot']} - {h['title_snapshot']}" if h["artist_snapshot"] and h["title_snapshot"]
                    else h["title_snapshot"] or os.path.basename(h["path_snapshot"] or ""))
            dur = fmt_time((h["played_ms"] or 0) / 1000) if h["ended_at"] else "läuft"
            src = {"playlist": "Playlist", "event": "Ereignis", "emergency": "Notfall"}.get(h["source"], h["source"])
            self.hist_tree.insert("", "end", values=(t, name, dur, src))

    def _fill_tokens(self, tokens):
        self.tok_tree.delete(*self.tok_tree.get_children())
        for t in tokens:
            used = (datetime.fromisoformat(t["last_used_at"]).astimezone().strftime("%d.%m. %H:%M")
                    if t.get("last_used_at") else "nie")
            self.tok_tree.insert("", "end", iid=t["id"], values=(t["name"], ", ".join(t["scopes"]), used))

    # ================================================================ Aktionen
    def open_settings(self):
        from funkpult.ui.settings_window import SettingsWindow
        SettingsWindow.open(self, self.client)

    def add_paths(self, paths_):
        files = [p for p in paths_ if os.path.isdir(p) or os.path.splitext(p)[1].lower() in AUDIO_EXT]
        if not files:
            self.set_status("Keine unterstützten Audiodateien", error=True)
            return
        self.act("POST", "/playlist/items", {"paths": files}, then=lambda r: self.set_status(f"{r['added']} Titel angehängt"))

    def add_files(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXT))
        p = filedialog.askopenfilenames(title="Audiodateien hinzufügen",
                                        filetypes=[("Audiodateien", exts), ("Alle Dateien", "*.*")])
        if p:
            self.add_paths(list(p))

    def add_folder(self):
        d = filedialog.askdirectory(title="Ordner hinzufügen")
        if d:
            self.add_paths([d])

    def _selected(self):
        ids = set(self.tree.selection())
        return [it["id"] for it in self.items if it["id"] in ids]

    def remove_selected(self):
        ids = self._selected()
        if ids:
            self.act("DELETE", "/playlist/items", {"ids": ids})

    def move(self, direction):
        ids = self._selected()
        if not ids:
            return
        order = [it["id"] for it in self.items]
        first = order.index(ids[0])
        last = order.index(ids[-1])
        to = first - 1 if direction < 0 else last + 2
        if to < 0 or to > len(order):
            return
        self.act("POST", "/playlist/move", {"ids": ids, "to": to})

    def clear_playlist(self):
        if self.items and messagebox.askyesno(APP_NAME, "Playlist wirklich leeren?"):
            self.act("POST", "/playlist/clear")

    def play_selected(self):
        ids = self._selected()
        self.act("POST", "/player/play", {"item_id": ids[0]} if ids else {})

    def _space(self, e):
        if isinstance(self.focus_get(), (ttk.Entry, tk.Entry, ttk.Spinbox, tk.Text)):
            return
        self.act("POST", "/player/pause")

    def _on_seek(self, _e):
        self.seeking = False
        self.act("POST", "/player/seek", {"position": self.var_pos.get()})

    def _volume_changed(self):
        self.lbl_vol.config(text=f"{int(self.var_volume.get())} %")
        if self._vol_job:
            self.after_cancel(self._vol_job)

        def send():
            self._vol_job = None
            self.set_setting("audio.volume", int(self.var_volume.get()))
        self._vol_job = self.after(150, send)

    def _drag_start(self, e):
        self.drag_item = self.tree.identify_row(e.y) or None

    def _drag_end(self, e):
        src, self.drag_item = self.drag_item, None
        target = self.tree.identify_row(e.y)
        if not src or not target or src == target:
            return
        order = [it["id"] for it in self.items]
        ids = self._selected() if src in self.tree.selection() else [src]
        to = order.index(target) + (1 if order.index(target) > order.index(src) else 0)
        self.act("POST", "/playlist/move", {"ids": ids, "to": to})

    # Ereignisse
    # Streams
    def new_stream(self):
        r = dialogs.StreamDialog(self).show()
        if r:
            self.act("POST", "/streams", r, ok="Stream gespeichert")

    def _sel_stream(self):
        s = self.st_tree.selection()
        return getattr(self, "_streams", {}).get(s[0]) if s else None

    def edit_stream(self):
        s = self._sel_stream()
        if s:
            r = dialogs.StreamDialog(self, s).show()
            if r:
                self.act("PATCH", f"/streams/{s['id']}", r, ok="Stream gespeichert")

    def toggle_stream(self):
        s = self._sel_stream()
        if s:
            self.act("PATCH", f"/streams/{s['id']}", {"enabled": not s["enabled"]})

    def delete_stream(self):
        s = self._sel_stream()
        if s and messagebox.askyesno(APP_NAME, f"Stream „{s['name']}“ löschen?"):
            self.act("DELETE", f"/streams/{s['id']}")

    # Protokoll
    def _load_history(self):
        self.revs["history"] = -1

    def _export_csv(self):
        p = filedialog.asksaveasfilename(defaultextension=".csv", initialfile=f"Sendeprotokoll-{datetime.now():%Y-%m-%d}.csv",
                                         filetypes=[("CSV", "*.csv")])
        if not p:
            return

        def run():
            try:
                data = self.client.get("/history.csv", raw=True, timeout=30)
                with open(p, "wb") as f:
                    f.write(data)
                self.results.put(("info", f"Protokoll gespeichert: {p}", None, None))
            except (ClientError, OSError) as e:
                self.results.put(("err", f"Export fehlgeschlagen: {e}", None, None))
        self.pool.submit(run)

    # System
    def _load_log(self):
        def show(r):
            self.txt_log.delete("1.0", "end")
            self.txt_log.insert("end", "\n".join(r["lines"]))
            self.txt_log.see("end")
        self.act("GET", "/log?lines=300", then=show)

    def _toggle_network(self):
        self.set_setting("api.network_enabled", self.var_net.get())
        if messagebox.askyesno(APP_NAME, "Damit die Änderung wirkt, muss der Sendekern neu starten "
                                         "(kurze Unterbrechung von 1–2 Sekunden). Jetzt neu starten?"):
            self.restart_core(confirm=False)

    def _copy_remote(self):
        self.clipboard_clear()
        self.clipboard_append(self.lbl_remote.cget("text"))
        self.set_status("Adresse der Fernbedienung kopiert")

    def _toggle_autostart(self):
        self.set_setting("core.autostart", self.var_autostart.get())
        threading.Thread(target=launcher.set_autostart, args=(self.var_autostart.get(),), daemon=True).start()

    def new_token(self):
        r = dialogs.TokenDialog(self).show()
        if r:
            self.act("POST", "/tokens", r, then=lambda res: (dialogs.show_token(self, res["token"],
                                                                                 self.settings.get("api.port", 8737)),
                                                              self.act("GET", "/tokens", then=lambda t: self._fill_tokens(t["tokens"]))))

    def delete_token(self):
        s = self.tok_tree.selection()
        if s and messagebox.askyesno(APP_NAME, "Diesen Zugang entziehen?"):
            self.act("DELETE", f"/tokens/{s[0]}", then=lambda r: self.act("GET", "/tokens",
                                                                         then=lambda t: self._fill_tokens(t["tokens"])))

    def _core_outdated(self, st: dict) -> bool:
        """Nach einem Update läuft evtl. noch der alte Sendekern -> einmal neu starten (Sendung setzt fort)."""
        from funkpult import build_id
        mine, theirs = build_id(), st.get("build")
        if not mine or theirs == mine:
            return False
        log.warning("Sendekern hat anderen Programmstand (%s, Oberfläche %s) – starte ihn neu", theirs, mine)
        self.results.put(("info", "Sendekern wird auf die neue Version umgestellt …", None, None))
        try:
            self.client.post("/system/restart")
        except ClientError:
            pass
        time.sleep(1.5)
        if not launcher.use_launchd():
            launcher.ensure_core(self.client)
        t0 = time.time()
        while time.time() - t0 < 20 and not self._closing:     # warten, bis der neue Kern antwortet
            try:
                if self.client.get("/status", timeout=2).get("build") == mine:
                    break
            except ClientError:
                pass
            time.sleep(0.5)
        return True

    def restart_core(self, confirm=True):
        if confirm and not messagebox.askyesno(APP_NAME, "Sendekern neu starten? Die Sendung setzt nach 1–2 Sekunden "
                                                         "an derselben Stelle fort."):
            return

        def run():
            try:
                self.client.post("/system/restart")
            except ClientError:
                pass
            if not launcher.use_launchd():      # ohne launchd selbst wieder starten
                time.sleep(1.5)
                launcher.ensure_core(self.client)
        threading.Thread(target=run, daemon=True).start()
        self.set_status("Sendekern startet neu …")

    def stop_core(self):
        if not messagebox.askyesno(APP_NAME, "Sendekern wirklich beenden? Die Sendung und alle Streams stoppen, "
                                             "bis Funkpult wieder geöffnet wird."):
            return

        def run():
            try:
                self.client.post("/system/shutdown")
            except ClientError:
                pass
            launcher.stop_core_service()
        threading.Thread(target=run, daemon=True).start()

    def _choose_np(self):
        p = filedialog.asksaveasfilename(title="Titel-Datei", defaultextension=".txt", initialfile="nowplaying.txt")
        if p:
            self.var_np.set(p)
            self.set_setting("nowplaying.file", p)

    def _choose_emergency(self):
        d = filedialog.askdirectory(title="Ordner mit Notfall-Musik")
        if d:
            self.var_emerg.set(d)
            self.set_setting("emergency.folder", d)

    def _show_import(self, rep):
        missing = rep.get("fehlend") or []
        names = {"audio.device": "Ausgabegerät", "audio.samplerate": "Samplerate", "audio.volume": "Lautstärke",
                 "audio.monitor_device": "Mithören", "audio.monitor_volume": "Mithör-Pegel",
                 "playback.crossfade": "Crossfade", "playback.loop": "Endlosschleife",
                 "nowplaying.file": "Titel-Datei"}
        sett = ", ".join(names.get(k, k) for k in rep.get("einstellungen", [])) or "keine"
        msg = (f"Deine Daten aus Funkpult 1.0 wurden übernommen:\n\n• {rep.get('titel', 0)} Titel in der Playlist "
               f"(gleiche Reihenfolge)\n• {rep.get('ereignisse', 0)} Jingle-Zeitplan als Ereignis\n"
               f"• Einstellungen: {sett}")
        if missing:
            msg += f"\n\n{len(missing)} Datei(en) nicht gefunden (rot markiert), z. B.:\n" + "\n".join(missing[:3])
        msg += "\n\nNeu: Funkpult kann direkt an Icecast/Shoutcast senden (Tab „Streams“)."
        messagebox.showinfo(APP_NAME, msg)

    @staticmethod
    def _open(path):
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])

    def _on_close(self):
        """Nur die Oberfläche schließen – die Sendung läuft im Sendekern weiter."""
        self._closing = True
        try:
            self.set_setting("ui.geometry", self.geometry())
        except Exception:
            pass
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.destroy()


def container_prefix(items: list[dict], i: int) -> str:
    """Klammer vor Einträgen eines Containers: ┏ [Name] … ┃ … ┗"""
    cid = items[i].get("container_id")
    if not cid:
        return ""
    first = i == 0 or items[i - 1].get("container_id") != cid
    last = i == len(items) - 1 or items[i + 1].get("container_id") != cid
    if first:
        return f"┏ ▣ {items[i].get('container_name') or 'Container'}: "
    return "┗ " if last else "┃ "


def run_ui(argv=None) -> int:
    logsetup.setup("oberflaeche")
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    app = App()
    app.mainloop()
    return 0
