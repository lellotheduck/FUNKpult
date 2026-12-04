"""Quellen (M13) in der Oberfläche: Quellenleiste im Hauptfenster und Dialog zum Anlegen/Ordnen."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from funkpult.client import ClientError
from funkpult.ui.dialogs import _Dialog
from funkpult.ui.widgets import BG, BG2, BG3, DIM, ERR, OK, PLAYING, WARN, F, Tooltip, label, scrolled_tree

NO_PICTURE = "(kein Bild)"
KIND_LABEL = {"schedule": "Zeitplan", "playlist": "Playlist", "input": "Soundkarte", "relay": "Stream-Relay"}
OFF_FG = "#5c6470"


def state_text(s: dict) -> str:
    if s.get("over"):
        return "ÜBER DER MUSIK"
    if s.get("on_air"):
        return "AUF SENDUNG"
    if s["kind"] in ("schedule", "playlist"):
        return "bereit" if s.get("ready") else "wartet auf Ereignis"
    if not s.get("enabled"):
        return "aus"
    if s.get("error"):
        return s["error"][:60]
    return "bereit" if s.get("ready") else "kein Signal"


def level_text(s: dict) -> str:
    lv = s.get("level_db")
    if lv is None or not s.get("enabled"):
        return ""
    return "—" if lv <= -100 else f"{lv:.0f} dB"


class SourceBar:
    """Zeile über der Playlist: alle Quellen in Vorrang-Reihenfolge. Klick auf eine Live-Quelle = ein/aus."""

    def __init__(self, app, parent):
        self.app = app
        self.frame = tk.Frame(parent, bg=BG)
        label(self.frame, "QUELLEN", fg=DIM, font=F(9, "bold")).pack(side="left", padx=(0, 8))
        self.chips_frame = tk.Frame(self.frame, bg=BG)
        self.chips_frame.pack(side="left")
        ttk.Button(self.frame, text="🎛 Cart Wall", style="Small.TButton",
                   command=app.open_cart).pack(side="right")
        ttk.Button(self.frame, text="Quellen…", style="Small.TButton",
                   command=lambda: SourcesDialog.open(app)).pack(side="right", padx=4)
        self.chips: dict[str, tk.Label] = {}
        self._key = None

    def update(self, st: dict | None):
        if not st:
            return
        sources = st.get("sources") or []
        key = tuple((s["id"], s["name"]) for s in sources)
        if key != self._key:
            self._key = key
            for w in self.chips_frame.winfo_children():
                w.destroy()
            self.chips = {}
            for i, s in enumerate(sources):
                if i:
                    label(self.chips_frame, "›", fg=DIM).pack(side="left", padx=1)
                chip = tk.Label(self.chips_frame, text="", font=F(9, "bold"), padx=8, pady=3, cursor="hand2")
                chip.pack(side="left")
                chip.bind("<Button-1>", lambda e, sid=s["id"]: self._click(sid))
                Tooltip(chip, "Links steht die Quelle mit Vorrang. Klick auf Soundkarte/Relay: ein- oder "
                              "ausschalten")
                self.chips[s["id"]] = chip
        for s in sources:
            chip = self.chips.get(s["id"])
            if chip is None:
                continue
            lv = level_text(s)
            txt = ("● " if s.get("on_air") else "○ ") + s["name"] + (" ⤵" if s.get("mode") == "over" else "") + \
                (" 🎥" if s.get("video_device") else "") + \
                (f"  {lv}" if lv else "")
            if s.get("on_air"):
                bg, fg = (ERR if s["kind"] in ("input", "relay") else PLAYING), "white"
            elif s["kind"] in ("input", "relay") and not s.get("enabled"):
                bg, fg = BG, OFF_FG
            elif s.get("ready"):
                bg, fg = BG3, OK
            else:
                bg, fg = BG2, (WARN if s.get("error") else DIM)
            if chip.cget("text") != txt or chip.cget("bg") != bg:
                chip.config(text=txt, bg=bg, fg=fg)

    def _click(self, sid: str):
        s = next((x for x in (self.app.status or {}).get("planner", {}).get("sources", {}).get("sources", [])
                  if x["id"] == sid), None)
        if s is None or s["kind"] not in ("input", "relay"):
            SourcesDialog.open(self.app)
            return
        on = not s.get("enabled")
        self.app.act("POST", f"/sources/{sid}/{'on' if on else 'off'}",
                     ok=f"Quelle „{s['name']}“ {'eingeschaltet' if on else 'ausgeschaltet'}")


class SourcesDialog(tk.Toplevel):
    """Prioritätenliste: oben = Vorrang. Auf Sendung geht die höchste Quelle, die an und bereit ist."""

    _inst = None

    @classmethod
    def open(cls, app):
        if cls._inst is not None and cls._inst.winfo_exists():
            cls._inst.lift()
            return cls._inst
        cls._inst = cls(app)
        return cls._inst

    def __init__(self, app):
        super().__init__(app)
        self.app, self.client = app, app.client
        self.title("Quellen und Vorrang")
        self.configure(bg=BG, padx=14, pady=12)
        self.transient(app)
        label(self, "Oben steht, was Vorrang hat. Auf Sendung geht die höchste Quelle, die eingeschaltet und "
                    "bereit ist – fällt sie weg, übernimmt automatisch die nächste. Die Playlist ist die "
                    "Rückfallebene.", fg=DIM, font=F(9), wraplength=620, justify="left").pack(anchor="w")
        self.tree = scrolled_tree(self, ("rank", "name", "kind", "state", "level"),
                                  ("#", "Quelle", "Art", "Zustand", "Pegel"), (30, 200, 110, 200, 70), height=9)
        self.tree.frame.pack(fill="both", expand=True, pady=6)
        self.tree.tag_configure("air", foreground=OK, font=F(10, "bold"))
        self.tree.tag_configure("off", foreground=OFF_FG)
        self.tree.tag_configure("err", foreground=WARN)
        self.tree.bind("<Double-1>", lambda e: self.edit())
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x")
        for text, cmd in (("▲", lambda: self.move(-1)), ("▼", lambda: self.move(1)),
                          ("+ Soundkarte", lambda: self.new("input")), ("+ Stream-Relay", lambda: self.new("relay")),
                          ("Bearbeiten", self.edit), ("Ein/Aus", self.toggle), ("Löschen", self.delete)):
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 3))
        ttk.Button(bar, text="Schließen", command=self.destroy).pack(side="right")
        label(self, "„Zeitplan-Ereignisse“ über einer Live-Quelle: Nachrichten & Co. unterbrechen die Live-Sendung. "
                    "Darunter: Ereignisse warten, bis die Live-Quelle endet.", fg=DIM, font=F(8),
              wraplength=620, justify="left").pack(anchor="w", pady=(8, 0))
        self.lbl_err = label(self, "", fg=WARN, font=F(9))
        self.lbl_err.pack(anchor="w")
        self.bind("<Escape>", lambda e: self.destroy())
        self.sources: list[dict] = []
        self.load()
        self._refresh_loop()

    def load(self):
        try:
            self.sources = self.client.get("/sources")["sources"]
        except ClientError as e:              # still anzeigen (Dialog aktualisiert sich ohnehin regelmäßig)
            self.lbl_err.config(text=f"⚠ {e.detail or e.code}")
            return
        self.lbl_err.config(text="")
        self._fill()

    def _fill(self):
        live = {s["id"]: s for s in ((self.app.status or {}).get("planner", {}).get("sources", {})
                                     .get("sources") or [])}
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for i, src in enumerate(self.sources):
            s = {**src, **{k: v for k, v in live.get(src["id"], {}).items() if k != "name"}}
            tag = "air" if s.get("on_air") else ("off" if not s.get("enabled") else ("err" if s.get("error") else ""))
            self.tree.insert("", "end", iid=src["id"], tags=(tag,),
                             values=(i + 1, src["name"], KIND_LABEL.get(src["kind"], src["kind"]), state_text(s),
                                     level_text(s)))
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])

    def _refresh_loop(self):
        if not self.winfo_exists():
            return
        if self.app.status and self.app.status.get("rev", {}).get("sources") != getattr(self, "_rev", None):
            self._rev = self.app.status["rev"]["sources"]
            self.load()
        else:
            self._fill()
        self.after(700, self._refresh_loop)

    def _sel(self):
        s = self.tree.selection()
        return next((x for x in self.sources if s and x["id"] == s[0]), None)

    def move(self, d):
        src = self._sel()
        if not src:
            return
        ids = [x["id"] for x in self.sources]
        i = ids.index(src["id"])
        j = i + d
        if not 0 <= j < len(ids):
            return
        ids[i], ids[j] = ids[j], ids[i]
        try:
            self.client.put("/sources/order", {"ids": ids})
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
        self.load()
        self.tree.selection_set(src["id"])

    def new(self, kind):
        r = SourceEditor(self, self.client, {"kind": kind, "name": "", "config": {}, "enabled": True}).show()
        if r and kind == "input":
            request_microphone_access()
            request_camera_access((r.get("config") or {}).get("video_device", ""))
        if r:
            try:
                self.client.post("/sources", r)
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.load()

    def edit(self):
        src = self._sel()
        if not src:
            return
        if src["builtin"]:
            messagebox.showinfo("Funkpult", "Zeitplan und Playlist sind immer da. Ihren Vorrang legst du mit ▲/▼ "
                                            "fest.", parent=self)
            return
        r = SourceEditor(self, self.client, src).show()
        if r:
            new_dev = (r.get("config") or {}).get("video_device", "")
            if new_dev and new_dev != (src.get("config") or {}).get("video_device"):
                request_camera_access(new_dev)
            try:
                self.client.patch(f"/sources/{src['id']}", r)
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.load()

    def toggle(self):
        src = self._sel()
        if src and not src["builtin"]:
            try:
                self.client.post(f"/sources/{src['id']}/{'off' if src['enabled'] else 'on'}")
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.load()

    def delete(self):
        src = self._sel()
        if src and not src["builtin"] and messagebox.askyesno("Funkpult", f"Quelle „{src['name']}“ löschen?",
                                                               parent=self):
            try:
                self.client.delete(f"/sources/{src['id']}")
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.load()


def request_microphone_access() -> None:
    """macOS fragt beim ersten Zugriff auf einen Eingang nach der Mikrofon-Freigabe. Die Oberfläche öffnet dazu
    kurz einen Eingang, damit die Abfrage im Vordergrund erscheint (der Sendekern läuft im Hintergrund)."""
    import sys
    import threading
    if sys.platform != "darwin":
        return

    def run():
        try:
            import sounddevice as sd
            with sd.InputStream(channels=1, samplerate=44100, blocksize=1024):
                sd.sleep(300)
        except Exception:      # kein Eingang / abgelehnt – die Quelle zeigt dann „kein Signal“
            pass
    threading.Thread(target=run, daemon=True).start()


def request_camera_access(device: str) -> None:
    """Wie beim Mikrofon: Die Kamera-Freigabe fragt macOS im Vordergrund ab – die Oberfläche liest dazu einmal
    kurz ein Bild vom gewählten Gerät (ein Capture-Gerät gilt für macOS als Kamera)."""
    import subprocess
    import sys
    if sys.platform != "darwin" or not device or device == NO_PICTURE:
        return
    from funkpult.core.media import FFMPEG
    from funkpult.core.video import TEST_DEVICE
    if not FFMPEG or device == TEST_DEVICE:
        return

    def run():
        try:
            subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-f", "avfoundation", "-i", f"{device}:none",
                            "-frames:v", "1", "-f", "null", "-"], stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=60)
        except (OSError, subprocess.TimeoutExpired):   # abgelehnt / Gerät weg – der Status zeigt es dann an
            pass
    threading.Thread(target=run, daemon=True).start()


INPUT_MODES = [("level", "bei Signal (über der Schwelle)"), ("manual", "immer, solange eingeschaltet")]
RELAY_MODES = [("connection", "solange Daten ankommen"), ("level", "bei Signal (über der Schwelle)")]
PLAY_MODES = [("replace", "ersetzt das Programm (Musik hält an)"),
              ("over", "über das Programm legen (Musik leiser)")]


DEFAULT_INPUT = "(Standard-Eingang)"


def channel_choices(n: int | None) -> list[str]:
    """Kanal-Auswahl für ein Gerät mit n Eingängen: erst Stereo-Paare, dann einzelne Kanäle (Mono).

    Ein Mikrofon steckt meist an einem einzelnen Eingang (Focusrite: Eingang 1 → „1 (Mono)“), Dante liefert viele
    Kanäle, aus denen man ein Stereo-Paar wählt.
    """
    n = max(1, int(n or 2))
    pairs = [f"{a}+{a + 1} (Stereo)" for a in range(1, n, 2)]
    return pairs + [f"{k} (Mono)" for k in range(1, n + 1)]


def channel_label(chs: list[int]) -> str:
    if len(chs) == 2 and chs[1] == chs[0] + 1:
        return f"{chs[0]}+{chs[1]} (Stereo)"
    if len(chs) == 1:
        return f"{chs[0]} (Mono)"
    return ", ".join(str(c) for c in chs)


def parse_channels(text: str) -> list[int]:
    """„3+4 (Stereo)“ → [3, 4], „1 (Mono)“ → [1], „1, 2“ → [1, 2]."""
    import re
    return [int(x) for x in re.findall(r"\d+", text.split("(")[0])]


class SourceEditor(_Dialog):
    def __init__(self, master, client, src: dict):
        kind = src["kind"]
        super().__init__(master, ("Soundkarten-Eingang" if kind == "input" else "Stream-Relay") +
                         (" bearbeiten" if src.get("id") else " anlegen"))
        self.kind = kind
        c = src.get("config") or {}
        self.v_name = tk.StringVar(value=src.get("name") or ("Studio" if kind == "input" else "Relay"))
        self.v_on = tk.BooleanVar(value=src.get("enabled", True))
        modes = INPUT_MODES if kind == "input" else RELAY_MODES
        self.modes = modes
        self.v_mode = tk.StringVar(value=next((lab for k, lab in modes if k == c.get("ready_mode")), modes[0][1]))
        self.v = {k: tk.StringVar(value=str(c.get(k, d))) for k, d in
                  (("threshold_db", -45), ("on_delay_s", 0.5 if kind == "input" else 2),
                   ("off_delay_s", 10), ("fade_s", 2), ("gain_db", 0), ("buffer_s", 3), ("duck_db", -12))}
        self.v_over = tk.StringVar(value=PLAY_MODES[1][1] if c.get("mode") == "over" else PLAY_MODES[0][1])
        r = 0
        self._row(r, "Name:", ttk.Entry(self, textvariable=self.v_name, width=30))
        r += 1
        if kind == "input":
            self.client = client
            try:
                self.devs = {d["name"]: d.get("channels") for d in client.get("/devices")["inputs"]}
            except ClientError:
                self.devs = {}
            self.v_dev = tk.StringVar(value=c.get("device") or DEFAULT_INPUT)
            fr = tk.Frame(self, bg=self.cget("bg"))
            self.cb_dev = ttk.Combobox(fr, textvariable=self.v_dev, state="readonly", width=40)
            self.cb_dev.pack(side="left")
            ttk.Button(fr, text="Neu suchen", style="Small.TButton", command=self.rescan).pack(side="left", padx=4)
            self._row(r, "Eingang:", fr)
            self.cb_dev.bind("<<ComboboxSelected>>", lambda e: self._fill_channels())
            r += 1
            self.lbl_dev = label(self, "", fg=DIM, font=F(8), wraplength=420, justify="left")
            self.lbl_dev.grid(row=r, column=1, columnspan=2, sticky="w")
            self.btn_restart = ttk.Button(self, text="Sendekern jetzt neu starten", style="Small.TButton",
                                          command=self._restart_core)
            r += 1
            self.restart_row = r
            r += 1
            self.v_ch = tk.StringVar(value=channel_label(c.get("channels") or [1, 2]))
            self.cb_ch = ttk.Combobox(self, textvariable=self.v_ch, state="readonly", width=16)
            self._row(r, "Kanäle:", self.cb_ch, "Mikrofon: einzelner Kanal (Mono), z. B. „1 (Mono)“")
            self._fill_devices()
            r += 1
            self.v_video = tk.StringVar(value=c.get("video_device") or NO_PICTURE)
            self.cb_video = ttk.Combobox(self, textvariable=self.v_video, state="readonly", width=40,
                                         values=[NO_PICTURE] + ([c["video_device"]] if c.get("video_device") else []))
            self._row(r, "Bild:", self.cb_video, "für den Video-Stream, z. B. Capture-Gerät hinter Dante AV")
            self._load_video_devices()
        else:
            self.v_url = tk.StringVar(value=c.get("url", ""))
            self._row(r, "Stream-Adresse:", ttk.Entry(self, textvariable=self.v_url, width=44),
                      "MP3/AAC/Ogg, z. B. Icecast-Mount")
            r += 1
            self._row(r, "Puffer (s):", ttk.Entry(self, textvariable=self.v["buffer_s"], width=6),
                      "mehr = robuster bei wackeligem Netz")
        r += 1
        cb_over = ttk.Combobox(self, textvariable=self.v_over, state="readonly", width=32,
                               values=[lab for _, lab in PLAY_MODES])
        self._row(r, "Auf Sendung:", cb_over)
        r += 1
        self.e_duck = ttk.Entry(self, textvariable=self.v["duck_db"], width=6)
        self._row(r, "Musik absenken (dB):", self.e_duck, "nur „über das Programm legen“, z. B. −12")
        cb_over.bind("<<ComboboxSelected>>", lambda e: self._over_changed())
        self._over_changed()
        r += 1
        self._row(r, "Bereit:", ttk.Combobox(self, textvariable=self.v_mode, state="readonly", width=32,
                                             values=[lab for _, lab in modes]))
        r += 1
        self._row(r, "Schwelle (dBFS):", ttk.Entry(self, textvariable=self.v["threshold_db"], width=6),
                  "Signal darüber zählt als „da“")
        r += 1
        self._row(r, "Einschalten nach (s):", ttk.Entry(self, textvariable=self.v["on_delay_s"], width=6),
                  "so lange Signal, bis die Quelle übernimmt")
        r += 1
        self._row(r, "Ausschalten nach (s):", ttk.Entry(self, textvariable=self.v["off_delay_s"], width=6),
                  "so lange Stille, bis zurückgeschaltet wird")
        r += 1
        self._row(r, "Überblenden (s):", ttk.Entry(self, textvariable=self.v["fade_s"], width=6))
        r += 1
        self._row(r, "Pegel (dB):", ttk.Entry(self, textvariable=self.v["gain_db"], width=6), "Anpassung, z. B. +6")
        r += 1
        self._row(r, "", ttk.Checkbutton(self, text="eingeschaltet", variable=self.v_on))
        self._buttons(r + 1)

    # ---------------------------------------------------------------- Geräte und Kanäle
    def _fill_devices(self):
        names = list(self.devs)
        cur = self.v_dev.get()
        if cur != DEFAULT_INPUT and cur not in names:
            names.append(cur)                       # gespeichertes Gerät gerade nicht angeschlossen
            self.lbl_dev.config(text="⚠ Dieses Gerät ist gerade nicht angeschlossen bzw. nicht bekannt – "
                                     "anstecken und „Neu suchen“.", fg=WARN)
        self.cb_dev.config(values=[DEFAULT_INPUT] + names)
        self._fill_channels()

    def _fill_channels(self):
        choices = channel_choices(self.devs.get(self.v_dev.get()))
        cur = self.v_ch.get()
        if cur not in choices:
            chs = parse_channels(cur)
            if chs and channel_label(chs) in choices:
                self.v_ch.set(channel_label(chs))
            elif chs:
                choices = choices + [cur]           # bisher gespeicherte Auswahl behalten (Gerät gerade weg)
            else:
                self.v_ch.set(choices[0])
        self.cb_ch.config(values=choices)

    def rescan(self):
        """Neu angesteckte Geräte finden (Focusrite, Dante Virtual Soundcard …) – die Sendung läuft weiter."""
        self.lbl_dev.config(text="Suche Geräte …", fg=DIM)
        self.update_idletasks()
        try:
            r = self.client.get("/devices/rescan", timeout=20)
        except ClientError as e:
            self.lbl_dev.config(text=f"⚠ Suche fehlgeschlagen: {e.detail or e.code}", fg=ERR)
            return
        self.devs = {d["name"]: d.get("channels") for d in r["inputs"]}
        self._fill_devices()
        if r.get("error"):
            self.lbl_dev.config(text=f"⚠ Suche fehlgeschlagen: {r['error']}", fg=ERR)
        elif r.get("restart_needed"):
            self.lbl_dev.config(text="Neu gefunden: " + ", ".join(r["new"]) + ". Funkpult kann sie nach einem "
                                     "kurzen Neustart des Sendekerns nutzen (1–2 s Pause, danach geht es an "
                                     "derselben Stelle weiter). Auswählen und speichern geht schon jetzt.", fg=WARN)
            self.btn_restart.grid(row=self.restart_row, column=1, sticky="w", pady=(2, 4))
        else:
            self.lbl_dev.config(text=f"✓ {len(self.devs)} Eingänge gefunden, alle sofort nutzbar.", fg=OK)
            self.btn_restart.grid_remove()

    def _load_video_devices(self):
        """Bild-Geräte im Hintergrund holen (ffmpeg fragt macOS – kann eine Sekunde dauern)."""
        box: dict = {}

        def work():
            try:
                box["devices"] = self.client.get("/devices/video", timeout=20)["devices"]
            except ClientError:
                box["devices"] = []
        threading.Thread(target=work, daemon=True).start()

        def poll():
            try:
                if not self.winfo_exists():
                    return
            except tk.TclError:                     # Dialog schon zu
                return
            if "devices" not in box:
                self.after(100, poll)
                return
            names = list(box["devices"])
            cur = self.v_video.get()
            if cur != NO_PICTURE and cur not in names:
                names.append(cur)                   # gespeichertes Gerät gerade nicht angeschlossen
            self.cb_video.config(values=[NO_PICTURE] + names)
        self.after(100, poll)

    def _restart_core(self):
        app = self._root()
        if hasattr(app, "restart_core"):
            app.restart_core(confirm=True)
        self.btn_restart.grid_remove()

    def _over_changed(self):
        self.e_duck.config(state="normal" if self.v_over.get() == PLAY_MODES[1][1] else "disabled")

    def _save(self):
        try:
            cfg = {k: float(v.get().replace(",", ".").replace("−", "-")) for k, v in self.v.items()
                   if self.kind == "relay" or k != "buffer_s"}
        except ValueError:
            messagebox.showwarning("Funkpult", "Zeiten und Pegel müssen Zahlen sein.", parent=self)
            return
        cfg["mode"] = next(k for k, lab in PLAY_MODES if lab == self.v_over.get())
        cfg["duck_db"] = max(-40.0, min(0.0, cfg["duck_db"]))
        cfg["ready_mode"] = next(k for k, lab in self.modes if lab == self.v_mode.get())
        if self.kind == "input":
            dev = self.v_dev.get()
            cfg["device"] = "" if dev.startswith("(") else dev
            cfg["video_device"] = "" if self.v_video.get() == NO_PICTURE else self.v_video.get()
            cfg["channels"] = parse_channels(self.v_ch.get())
            if not cfg["channels"]:
                messagebox.showwarning("Funkpult", "Bitte Kanäle wählen, z. B. „1 (Mono)“.", parent=self)
                return
        else:
            cfg["url"] = self.v_url.get().strip()
        self.result = {"kind": self.kind, "name": self.v_name.get().strip(), "enabled": self.v_on.get(),
                       "config": cfg}
        self.destroy()

