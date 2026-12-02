"""Gemeinsame Oberflächen-Bausteine: Farben, Schriften, Stil, Ablagefeld, Zeitformat."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
    BaseTk = TkinterDnD.Tk
except Exception:
    DND_FILES = None
    BaseTk = tk.Tk

IS_MAC = sys.platform == "darwin"
BG, BG2, BG3, FG, DIM = "#1e2229", "#272c35", "#313743", "#e6e6e6", "#9aa4b2"
ACCENT, PLAYING, WARN, ERR, OK = "#3fa7ff", "#2e7d32", "#ffb74d", "#ef5350", "#66bb6a"

if IS_MAC:
    UI_FONT, MONO_FONT, FS = "Helvetica Neue", "Menlo", 2
    MOD, MOD_LABEL = "Command", "⌘"
else:
    UI_FONT, MONO_FONT, FS = ("Segoe UI", "Consolas", 0) if sys.platform == "win32" else ("DejaVu Sans", "DejaVu Sans Mono", 0)
    MOD, MOD_LABEL = "Control", "Strg+"


def F(size: int, *style):
    return (UI_FONT, size + FS, *style)


def M(size: int, *style):
    return (MONO_FONT, size + FS, *style)


def fmt_time(sec) -> str:
    if sec is None:
        return "--:--"
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def apply_style(root: tk.Misc) -> None:
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=FG, fieldbackground=BG2, bordercolor="#3a404c",
                 lightcolor=BG2, darkcolor=BG2)
    st.configure("TButton", background=BG2, foreground=FG, padding=(10, 5))
    st.map("TButton", background=[("active", "#353c48"), ("disabled", BG)], foreground=[("disabled", "#5c6470")])
    st.configure("Small.TButton", padding=(7, 3), width=0)     # keine Mindestbreite (Theme: 11 Zeichen)
    st.configure("Big.TButton", font=F(12, "bold"), padding=(14, 8))
    st.configure("Treeview", background=BG2, fieldbackground=BG2, foreground=FG, rowheight=24, borderwidth=0)
    st.configure("Treeview.Heading", background=BG3, foreground=FG)
    st.map("Treeview", background=[("selected", "#3b5375")])
    st.configure("TCheckbutton", background=BG, foreground=FG)
    st.map("TCheckbutton", background=[("active", BG)])
    st.configure("TRadiobutton", background=BG, foreground=FG)
    st.map("TRadiobutton", background=[("active", BG)])
    st.configure("TLabelframe", background=BG)
    st.configure("TLabelframe.Label", background=BG, foreground=DIM)
    st.configure("TCombobox", fieldbackground=BG2, foreground=FG, background=BG2, arrowcolor=FG)
    st.map("TCombobox", fieldbackground=[("readonly", BG2)], foreground=[("readonly", FG)],
           selectbackground=[("readonly", BG2)], selectforeground=[("readonly", FG)])
    st.configure("Horizontal.TScale", background=BG, troughcolor=BG2)
    st.configure("TSpinbox", fieldbackground=BG2, foreground=FG, arrowcolor=FG)
    st.configure("TEntry", fieldbackground=BG2, foreground=FG)
    st.configure("TNotebook", background=BG, borderwidth=0)
    st.configure("TNotebook.Tab", background=BG2, foreground=DIM, padding=(5, 4), font=F(9))
    st.map("TNotebook.Tab", background=[("selected", "#3b5375")], foreground=[("selected", FG)])
    st.configure("TFrame", background=BG)
    root.option_add("*TCombobox*Listbox.background", BG2)
    root.option_add("*TCombobox*Listbox.foreground", FG)


def label(parent, text="", fg=FG, font=None, **kw) -> tk.Label:
    return tk.Label(parent, text=text, bg=BG, fg=fg, font=font or F(10), **kw)


def make_dropzone(root, parent, text: str, on_files, on_click, height: int = 2) -> tk.Frame:
    """Feld, in das man Dateien aus dem Finder ziehen kann (Klick öffnet Dateiauswahl)."""
    frame = tk.Frame(parent, bg="#4a5568", padx=2, pady=2)
    lab = tk.Label(frame, text=text, bg=BG2, fg=DIM, height=height, font=F(11, "bold"), cursor="hand2",
                   wraplength=560)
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
            lab.config(fg=DIM)

        def drop(e):
            leave(e)
            on_files(list(root.tk.splitlist(e.data)))
            return e.action

        for w in (frame, lab):
            w.drop_target_register(DND_FILES)
            w.dnd_bind("<<DropEnter>>", enter)
            w.dnd_bind("<<DropLeave>>", leave)
            w.dnd_bind("<<Drop>>", drop)
    return frame


def scrolled_tree(parent, columns, headings, widths, anchors=None, height=10) -> ttk.Treeview:
    fr = tk.Frame(parent, bg=BG)
    tv = ttk.Treeview(fr, columns=columns, show="headings", height=height, selectmode="extended")
    for i, c in enumerate(columns):
        tv.heading(c, text=headings[i])
        tv.column(c, width=widths[i], anchor=(anchors or {}).get(c, "w"), stretch=(i == 1))
    sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
    tv.configure(yscrollcommand=sb.set)
    tv.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    tv.frame = fr
    return tv


class Tooltip:
    """Kurzer Hinweis beim Überfahren mit der Maus (für Symbol-Knöpfe)."""

    def __init__(self, widget, text: str, delay_ms: int = 500):
        self.w, self.text, self.delay = widget, text, delay_ms
        self.tip = None
        self.job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e=None):
        self._hide()
        self.job = self.w.after(self.delay, self._show)

    def _show(self):
        if self.tip or not self.w.winfo_exists():
            return
        x, y = self.w.winfo_rootx() + 8, self.w.winfo_rooty() + self.w.winfo_height() + 4
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg="#3b4250", fg=FG, font=F(9), padx=6, pady=3).pack()

    def _hide(self, _e=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None
