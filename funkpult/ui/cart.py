"""Cart Wall (M14): Fenster mit Jingle-Tasten auf mehreren Seiten, Tastenkürzel, Vorhören.

Bedienung:
- Klick auf eine Taste = abspielen (über die Musik gelegt); nochmal = ausblenden.
- Rechtsklick (bzw. ctrl-Klick) = bearbeiten, vorhören, leeren. Leere Taste anklicken = belegen.
- Audiodatei aus dem Finder auf eine Taste ziehen = belegen.
- Tastenkürzel (z. B. F1 oder Buchstaben) wirken im Haupt- und im Cart-Fenster, nicht in Eingabefeldern.
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from funkpult.client import ClientError
from funkpult.core.media import AUDIO_EXT
from funkpult.ui.dialogs import _Dialog
from funkpult.ui.widgets import (BG, BG2, BG3, DIM, DND_FILES, FG, IS_MAC, PLAYING, F, fmt_time, label)

COLS, ROWS = 4, 6
COLORS = [("", "Standard"), ("#c62828", "Rot"), ("#2e7d32", "Grün"), ("#1565c0", "Blau"), ("#ef6c00", "Orange"),
          ("#6a1b9a", "Lila"), ("#00838f", "Türkis"), ("#5d4037", "Braun")]
TEXT_INPUT_CLASSES = {"Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox", "Listbox"}


def hotkey_matches(hotkey: str, event) -> bool:
    hk = (hotkey or "").strip()
    if not hk:
        return False
    if hk.lower() == (event.keysym or "").lower():
        return True
    return len(hk) == 1 and event.char and hk.lower() == event.char.lower()


class CartWindow(tk.Toplevel):
    _inst = None

    @classmethod
    def open(cls, app):
        if cls._inst is not None and cls._inst.winfo_exists():
            cls._inst.deiconify()
            cls._inst.lift()
            return cls._inst
        cls._inst = cls(app)
        return cls._inst

    def __init__(self, app):
        super().__init__(app)
        self.app, self.client = app, app.client
        self.title("Cart Wall")
        self.configure(bg=BG, padx=10, pady=10)
        self.geometry("760x560")
        self.page_id = app.cart_page_id
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        self.pages_frame = tk.Frame(top, bg=BG)
        self.pages_frame.pack(side="left")
        for text, cmd in (("+ Seite", self.add_page), ("Umbenennen", self.rename_page), ("Seite löschen",
                                                                                         self.delete_page)):
            ttk.Button(top, text=text, style="Small.TButton", command=cmd).pack(side="right", padx=(3, 0))
        grid = tk.Frame(self, bg=BG)
        grid.pack(fill="both", expand=True, pady=8)
        self.tiles: list[tk.Label] = []
        for r in range(ROWS):
            grid.rowconfigure(r, weight=1, uniform="r")
            for c in range(COLS):
                grid.columnconfigure(c, weight=1, uniform="c")
                t = tk.Label(grid, text="", bg=BG2, fg=DIM, font=F(10, "bold"), wraplength=160, justify="center",
                             relief="flat", bd=0, cursor="hand2")
                t.grid(row=r, column=c, sticky="nsew", padx=3, pady=3)
                slot = r * COLS + c
                t.bind("<Button-1>", lambda e, s=slot: self.press(s))
                for seq in ("<Button-3>", "<Button-2>" if IS_MAC else "<Button-3>", "<Control-Button-1>"):
                    t.bind(seq, lambda e, s=slot: self.menu(e, s))
                if DND_FILES:
                    t.drop_target_register(DND_FILES)
                    t.dnd_bind("<<Drop>>", lambda e, s=slot: self._drop(e, s))
                self.tiles.append(t)
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="■  Alle stoppen", command=lambda: app.act("POST", "/cart/stop")).pack(side="left")
        label(bottom, "Klick = spielen/stoppen · Rechtsklick = bearbeiten · Datei auf Taste ziehen = belegen",
              fg=DIM, font=F(8)).pack(side="left", padx=10)
        self.bind("<KeyPress>", app.cart_hotkey, add="+")
        self.bind("<Escape>", lambda e: self.withdraw())
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self._page_key = None
        self.refresh()

    # ------------------------------------------------------------ Anzeige
    def pages(self) -> list[dict]:
        return (self.app.cart_data or {}).get("pages") or []

    def page(self) -> dict | None:
        ps = self.pages()
        p = next((p for p in ps if p["id"] == self.page_id), None)
        if p is None and ps:
            p = ps[0]
            self.page_id = self.app.cart_page_id = p["id"]
        return p

    def refresh(self):
        if not self.winfo_exists():
            return
        ps = self.pages()
        key = tuple((p["id"], p["name"]) for p in ps) + (self.page_id,)
        if key != self._page_key:
            self._page_key = key
            for w in self.pages_frame.winfo_children():
                w.destroy()
            for p in ps:
                on = p["id"] == self.page_id
                b = tk.Label(self.pages_frame, text=p["name"], bg="#3b5375" if on else BG2, fg=FG if on else DIM,
                             font=F(9, "bold"), padx=10, pady=4, cursor="hand2")
                b.pack(side="left", padx=(0, 3))
                b.bind("<Button-1>", lambda e, pid=p["id"]: self.select_page(pid))
        p = self.page()
        playing = ((self.app.status or {}).get("planner", {}).get("cart") or {}).get("playing") or {}
        by_slot = {b["slot"]: b for b in (p["buttons"] if p else [])}
        for slot, t in enumerate(self.tiles):
            b = by_slot.get(slot)
            if b is None:
                txt, bg, fg = "＋", BG2, "#4a5361"
            else:
                rem = playing.get(b["id"], False)
                hk = f"[{b['hotkey']}]  " if b.get("hotkey") else ""
                loop = " ⟲" if b.get("mode") == "loop" else ""
                txt = f"{b['label']}{loop}\n{hk}" + (f"▶ {fmt_time(rem)}" if rem not in (False, None) else
                                                     ("▶" if b["id"] in playing else ""))
                bg = PLAYING if b["id"] in playing else (b.get("color") or BG3)
                fg = "white" if b["id"] in playing or b.get("color") else FG
            if t.cget("text") != txt or t.cget("bg") != bg:
                t.config(text=txt, bg=bg, fg=fg)

    def select_page(self, pid):
        self.page_id = self.app.cart_page_id = pid
        self.refresh()

    def _button(self, slot) -> dict | None:
        p = self.page()
        return next((b for b in (p["buttons"] if p else []) if b["slot"] == slot), None)

    # ------------------------------------------------------------ Aktionen
    def press(self, slot):
        b = self._button(slot)
        if b is None:
            self.edit(slot)
            return
        self.app.act("POST", f"/cart/buttons/{b['id']}/play")

    def menu(self, event, slot):
        b = self._button(slot)
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="Bearbeiten…" if b else "Belegen…", command=lambda: self.edit(slot))
        if b:
            m.add_command(label="🎧 Vorhören", command=lambda: self.app.preview_path(b["path"]))
            m.add_command(label="Leeren", command=lambda: self.app.act("DELETE", f"/cart/buttons/{b['id']}"))
        m.tk_popup(event.x_root, event.y_root)

    def edit(self, slot):
        p = self.page()
        if p is None:
            return
        b = self._button(slot) or {"page_id": p["id"], "slot": slot, "label": "", "path": "", "color": "",
                                   "mode": "once", "duck_db": -12, "hotkey": ""}
        r = CartButtonDialog(self, self.app, b).show()
        if r:
            self._put(r)

    def _put(self, body):
        try:
            self.client.put("/cart/buttons", body)
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
        self.app.reload_cart()

    def _drop(self, event, slot):
        files = [f for f in self.tk.splitlist(event.data) if os.path.splitext(f)[1].lower() in AUDIO_EXT]
        p = self.page()
        if files and p:
            old = self._button(slot) or {}
            self._put({**{k: old[k] for k in ("color", "mode", "duck_db", "hotkey") if k in old},
                       "page_id": p["id"], "slot": slot, "path": files[0], "label": ""})
        return event.action

    def add_page(self):
        name = simpledialog.askstring("Cart Wall", "Name der neuen Seite:", parent=self)
        if name:
            try:
                self.page_id = self.app.cart_page_id = self.client.post("/cart/pages", {"name": name})["id"]
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.app.reload_cart()

    def rename_page(self):
        p = self.page()
        if p:
            name = simpledialog.askstring("Cart Wall", "Neuer Name:", initialvalue=p["name"], parent=self)
            if name:
                self.app.act("PATCH", f"/cart/pages/{p['id']}", {"name": name}, then=lambda r: self.app.reload_cart())

    def delete_page(self):
        p = self.page()
        if p and messagebox.askyesno("Funkpult", f"Seite „{p['name']}“ mit allen Tasten löschen?", parent=self):
            self.app.act("DELETE", f"/cart/pages/{p['id']}", then=lambda r: self.app.reload_cart())


class CartButtonDialog(_Dialog):
    def __init__(self, master, app, b: dict):
        super().__init__(master, "Cart-Taste")
        self.app, self.b = app, b
        self.v_path = tk.StringVar(value=b.get("path", ""))
        self.v_label = tk.StringVar(value=b.get("label", ""))
        self.v_color = tk.StringVar(value=next((lab for k, lab in COLORS if k == b.get("color")), COLORS[0][1]))
        self.v_loop = tk.BooleanVar(value=b.get("mode") == "loop")
        self.v_duck = tk.DoubleVar(value=float(b.get("duck_db", -12)))
        self.v_hotkey = tk.StringVar(value=b.get("hotkey", ""))
        fr = tk.Frame(self, bg=BG)
        ttk.Entry(fr, textvariable=self.v_path, width=36).pack(side="left")
        ttk.Button(fr, text="…", width=3, style="Small.TButton", command=self._pick).pack(side="left", padx=3)
        ttk.Button(fr, text="🎧", width=3, style="Small.TButton",
                   command=lambda: app.preview_path(self.v_path.get())).pack(side="left")
        self._row(0, "Datei:", fr)
        self._row(1, "Beschriftung:", ttk.Entry(self, textvariable=self.v_label, width=24), "leer = Dateiname")
        self._row(2, "Farbe:", ttk.Combobox(self, textvariable=self.v_color, state="readonly", width=12,
                                            values=[lab for _, lab in COLORS]))
        self._row(3, "", ttk.Checkbutton(self, text="Schleife (bis zum nächsten Drücken)", variable=self.v_loop))
        df = tk.Frame(self, bg=BG)
        ttk.Scale(df, from_=-30, to=0, variable=self.v_duck, length=160,
                  command=lambda v: self.lbl_duck.config(text=self._duck_text())).pack(side="left")
        self.lbl_duck = label(df, self._duck_text(), font=F(9))
        self.lbl_duck.pack(side="left", padx=6)
        self._row(4, "Musik absenken:", df)
        self._row(5, "Tastenkürzel:", ttk.Entry(self, textvariable=self.v_hotkey, width=6), "z. B. F1, 1 oder q")
        self._buttons(6)

    def _duck_text(self):
        v = round(self.v_duck.get())
        return "nicht absenken" if v >= 0 else f"um {-v} dB"

    def _pick(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXT))
        p = filedialog.askopenfilename(parent=self, filetypes=[("Audiodateien", exts), ("Alle", "*.*")])
        if p:
            self.v_path.set(p)

    def _save(self):
        if not os.path.exists(self.v_path.get()):
            messagebox.showwarning("Funkpult", "Bitte eine vorhandene Audiodatei wählen.", parent=self)
            return
        self.result = {"page_id": self.b["page_id"], "slot": self.b["slot"], "path": self.v_path.get(),
                       "label": self.v_label.get().strip(),
                       "color": next(k for k, lab in COLORS if lab == self.v_color.get()),
                       "mode": "loop" if self.v_loop.get() else "once", "duck_db": round(self.v_duck.get()),
                       "hotkey": self.v_hotkey.get().strip()}
        self.destroy()
