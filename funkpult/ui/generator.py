"""Generator wie RadioBOSS: Tab mit Vorschau/Übernehmen, Preset- und Kategorie-Editor, Sendezeiten-Raster."""

from __future__ import annotations

import os
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

from funkpult.client import ClientError
from funkpult.ui.dialogs import FILE_TYPES, _Dialog, _key, _label
from funkpult.ui.widgets import BG, BG2, BG3, DIM, ERR, FG, OK, WARN, F, fmt_time, label, scrolled_tree

PLACEMENTS = [("append", "ans Ende der Playlist"), ("after_current", "nach dem laufenden Titel"),
              ("replace", "alles nach dem laufenden Titel ersetzen")]
SOURCES = [("type", "Dateityp"), ("folder", "Ordner"), ("root", "Bibliotheksordner"), ("all", "ganze Bibliothek")]
SELECTIONS = [("random", "zufällig (gewichtet nach Priorität)"), ("in_order", "der Reihe nach (merkt sich die Stelle)"),
              ("series", "Serie (pro Lauf ein Teil weiter)")]
UNITS = [("tracks", "Titel"), ("minutes", "Minuten")]
RULE_FIELDS = [("genre", "Genre"), ("artist", "Interpret"), ("title", "Titel"), ("album", "Album"), ("year", "Jahr"),
               ("play_count", "Anzahl gespielt"), ("last_played_days", "zuletzt gespielt vor Tagen"),
               ("added_days", "hinzugefügt vor Tagen")]
RULE_OPS = ["=", "!=", "contains", "<", "<=", ">", ">="]
WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def _num(text: str, default=None, typ=float):
    text = (text or "").strip().replace(",", ".")
    if not text:
        return default
    return typ(float(text))


# ================================================================ Tab
class GeneratorTab:
    """Inhalt des Tabs „Generator“."""

    def __init__(self, app, parent, client):
        self.app, self.client = app, client
        self.data: dict = {"categories": [], "presets": [], "defaults": {}}
        self.token = None
        t = parent
        row = tk.Frame(t, bg=BG)
        row.pack(fill="x")
        label(row, "Preset:").pack(side="left")
        self.v_preset = tk.StringVar()
        self.cb_preset = ttk.Combobox(row, textvariable=self.v_preset, state="readonly", width=18)
        self.cb_preset.pack(side="left", padx=4)
        self.cb_preset.bind("<<ComboboxSelected>>", lambda e: self._preset_selected())
        for text, cmd in (("Neu", self.new_preset), ("Bearbeiten", self.edit_preset), ("Löschen", self.delete_preset)):
            ttk.Button(row, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 3))
        g = tk.Frame(t, bg=BG)
        g.pack(fill="x", pady=(6, 0))
        self.v_minutes = tk.StringVar(value="60")
        self.v_place = tk.StringVar(value=PLACEMENTS[0][1])
        self.v_start = tk.StringVar(value="")
        label(g, "Dauer (Min.):").grid(row=0, column=0, sticky="w")
        ttk.Entry(g, textvariable=self.v_minutes, width=6).grid(row=0, column=1, sticky="w", padx=4)
        label(g, "Start:").grid(row=0, column=2, sticky="e", padx=(8, 0))
        ttk.Entry(g, textvariable=self.v_start, width=6).grid(row=0, column=3, sticky="w", padx=4)
        label(g, "leer = automatisch, sonst HH:MM", fg=DIM, font=F(8)).grid(row=0, column=4, sticky="w")
        label(g, "Einfügen:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Combobox(g, textvariable=self.v_place, state="readonly", width=34,
                     values=[lab for _, lab in PLACEMENTS]).grid(row=1, column=1, columnspan=4, sticky="w", padx=4,
                                                                 pady=(4, 0))
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="Vorschau", style="Small.TButton", command=self.preview).pack(side="left")
        self.btn_apply = ttk.Button(bar, text="→ In die Playlist", style="Small.TButton", command=self.apply,
                                    state="disabled")
        self.btn_apply.pack(side="left", padx=4)
        ttk.Button(bar, text="Kategorien…", style="Small.TButton",
                   command=lambda: CategoryManager(app, client, self)).pack(side="right")
        self.tree = scrolled_tree(t, ("at", "title", "cat"), ("Start", "Titel", "Kategorie"), (48, 260, 90), height=9)
        self.tree.frame.pack(fill="both", expand=True, pady=(4, 0))
        self.tree.tag_configure("relax", foreground=WARN)
        self.lbl_log = label(t, "Preset wählen und „Vorschau“ drücken. Gelb = Regeln mussten gelockert werden.",
                             fg=DIM, font=F(8), justify="left", anchor="w", wraplength=520)
        self.lbl_log.pack(fill="x", pady=(2, 0))
        af = ttk.LabelFrame(t, text=" Auto-Nachfüllen ", padding=6)
        af.pack(fill="x", pady=(6, 0))
        self.v_af = tk.StringVar(value="(aus)")
        self.v_af_min = tk.StringVar(value="20")
        self.v_af_amount = tk.StringVar(value="60")
        self.cb_af = ttk.Combobox(af, textvariable=self.v_af, state="readonly", width=16)
        self.cb_af.grid(row=0, column=0, columnspan=2, sticky="w")
        label(af, "wenn Playlist < ").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(af, textvariable=self.v_af_min, width=4).grid(row=1, column=1, sticky="w", pady=(4, 0))
        label(af, "Min., dann").grid(row=1, column=2, sticky="w", pady=(4, 0))
        ttk.Entry(af, textvariable=self.v_af_amount, width=4).grid(row=1, column=3, sticky="w", pady=(4, 0))
        label(af, "Min. anhängen").grid(row=1, column=4, sticky="w", pady=(4, 0))
        ttk.Button(af, text="Übernehmen", style="Small.TButton", command=self.save_autofill).grid(
            row=0, column=4, sticky="e")
        self._af_loaded = False

    # ------------------------------------------------------------ Daten
    def presets(self) -> list[dict]:
        return self.data.get("presets", [])

    def categories(self) -> list[dict]:
        return self.data.get("categories", [])

    def fill(self, data: dict):
        self.data = data
        names = [p["name"] for p in self.presets()]
        self.cb_preset["values"] = names
        if self.v_preset.get() not in names:
            self.v_preset.set(names[0] if names else "")
            self._preset_selected()
        self.cb_af["values"] = ["(aus)"] + names
        af = data.get("autofill") or {}
        if not self._af_loaded:
            self._af_loaded = True
            p = next((p for p in self.presets() if p["id"] == af.get("preset")), None)
            self.v_af.set(p["name"] if p else "(aus)")
            self.v_af_min.set(str(af.get("min", 20)))
            self.v_af_amount.set(str(af.get("amount_min", 60)))

    def reload(self):
        self.app.act("GET", "/generator", then=self.fill)

    def _current(self) -> dict | None:
        return next((p for p in self.presets() if p["name"] == self.v_preset.get()), None)

    def _preset_selected(self):
        p = self._current()
        if p and p.get("target_minutes"):
            self.v_minutes.set(str(p["target_minutes"]))
        self._clear_preview()

    def _clear_preview(self):
        self.token = None
        self.btn_apply.config(state="disabled")
        self.tree.delete(*self.tree.get_children())

    # ------------------------------------------------------------ Aktionen
    def _body(self) -> dict | None:
        p = self._current()
        if not p:
            self.app.set_status("Zuerst ein Preset anlegen bzw. wählen", error=True)
            return None
        try:
            minutes = _num(self.v_minutes.get(), None)
        except ValueError:
            self.app.set_status("Dauer muss eine Zahl sein", error=True)
            return None
        return {"preset": p["id"], "placement": _key(PLACEMENTS, self.v_place.get()), "target_minutes": minutes,
                "start": self.v_start.get().strip() or None}

    def preview(self):
        body = self._body()
        if body:
            self._clear_preview()
            self.lbl_log.config(text="Erzeuge Vorschau …", fg=DIM)
            self.app.act("POST", "/generator/preview", body, then=self._show_preview)

    def _show_preview(self, r: dict):
        self.tree.delete(*self.tree.get_children())
        for i, it in enumerate(r["items"]):
            at = datetime.fromisoformat(it["at"])
            title = " – ".join(x for x in (it.get("artist"), it.get("title")) if x) or os.path.basename(it["path"])
            relaxed = it["relax"] not in ("streng", "der Reihe nach", "ohne Wiederholungsschutz")
            self.tree.insert("", "end", iid=str(i), tags=("relax",) if relaxed else (),
                             values=(f"{at:%H:%M}", title, it["category"]))
        lines = list(r.get("log") or [])
        if r.get("error"):
            lines.insert(0, "Fehler: " + r["error"])
        warn = [x for x in lines[1:] if x.startswith("⚠")]
        self.lbl_log.config(text="\n".join(lines[:1] + warn[:3] + ([f"… {len(lines) - 1 - len(warn[:3])} weitere "
                                                                     "Hinweise"] if len(lines) > 4 else [])),
                            fg=ERR if r.get("error") else (WARN if warn else OK))
        self.token = r.get("token")
        self.btn_apply.config(state="normal" if self.token and r["items"] else "disabled")

    def apply(self):
        if not self.token:
            return
        body = {"token": self.token, "placement": _key(PLACEMENTS, self.v_place.get())}
        self._clear_preview()
        self.app.act("POST", "/generator/apply", body,
                     then=lambda r: self.app.set_status(f"{r['added']} Titel aus „{r['preset']}“ in die Playlist "
                                                        f"übernommen ({fmt_time(r['duration_s'])})"))

    def save_autofill(self):
        p = next((p for p in self.presets() if p["name"] == self.v_af.get()), None)
        try:
            vals = {"generator.autofill_preset": p["id"] if p else "",
                    "generator.autofill_min": int(_num(self.v_af_min.get(), 20)),
                    "generator.autofill_amount_min": int(_num(self.v_af_amount.get(), 60))}
        except ValueError:
            self.app.set_status("Minuten müssen Zahlen sein", error=True)
            return
        self.app.act("PATCH", "/settings", vals,
                     ok="Auto-Nachfüllen " + (f"mit „{p['name']}“ eingeschaltet" if p else "ausgeschaltet"))

    def new_preset(self):
        if not self.categories():
            if messagebox.askyesno("Funkpult", "Es gibt noch keine Kategorien. Jetzt eine anlegen?\n\n"
                                   "Tipp: Eine Kategorie „Musik“ (Dateityp Musik) reicht für den Anfang."):
                CategoryManager(self.app, self.client, self)
            return
        r = PresetEditor(self.app, None, self.categories(), self.data.get("defaults", {})).show()
        if r:
            self.app.act("POST", "/generator/presets", r, ok="Preset gespeichert", then=lambda _: self.reload())
            self.v_preset.set(r["name"])

    def edit_preset(self):
        p = self._current()
        if p:
            r = PresetEditor(self.app, p, self.categories(), self.data.get("defaults", {})).show()
            if r:
                self.app.act("PATCH", f"/generator/presets/{p['id']}", r, ok="Preset gespeichert",
                             then=lambda _: self.reload())
                self.v_preset.set(r["name"])

    def delete_preset(self):
        p = self._current()
        if p and messagebox.askyesno("Funkpult", f"Preset „{p['name']}“ löschen?"):
            self.app.act("DELETE", f"/generator/presets/{p['id']}", then=lambda _: self.reload())


# ================================================================ Preset-Editor
class PresetEditor(tk.Toplevel):
    """Rotation (Reihenfolge der Kategorien) und Wiederholungsschutz."""

    def __init__(self, app, preset: dict | None, categories: list[dict], defaults: dict):
        super().__init__(app)
        self.title("Preset bearbeiten" if preset else "Neues Preset")
        self.configure(bg=BG)
        self.transient(app)
        self.result = None
        self.cats = categories
        p = preset or {"name": "", "rotation": [], "settings": {}, "target_minutes": 60}
        st = {**defaults, **(p.get("settings") or {})}
        self.rotation = [dict(r) for r in p.get("rotation", [])]
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        p1, p2 = tk.Frame(nb, bg=BG, padx=12, pady=10), tk.Frame(nb, bg=BG, padx=12, pady=10)
        nb.add(p1, text="Rotation")
        nb.add(p2, text="Wiederholungsschutz")
        # --- Rotation
        g = tk.Frame(p1, bg=BG)
        g.pack(fill="x")
        self.v_name = tk.StringVar(value=p.get("name", ""))
        self.v_target = tk.StringVar(value=str(p.get("target_minutes") or ""))
        label(g, "Name:").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=self.v_name, width=28).grid(row=0, column=1, sticky="w")
        label(g, "Standard-Dauer:").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(g, textvariable=self.v_target, width=6).grid(row=1, column=1, sticky="w")
        label(g, "Minuten (leer = Rotation einmal durchlaufen)", fg=DIM, font=F(8)).grid(row=1, column=2, sticky="w")
        label(p1, "Rotation – wird so lange wiederholt, bis die Dauer erreicht ist:", fg=DIM).pack(anchor="w",
                                                                                                    pady=(8, 2))
        self.tree = scrolled_tree(p1, ("nr", "cat", "amount", "flags"), ("#", "Kategorie", "Menge", "Besonderheit"),
                                  (30, 170, 90, 150), height=8)
        self.tree.frame.pack(fill="both", expand=True)
        add = tk.Frame(p1, bg=BG)
        add.pack(fill="x", pady=(6, 0))
        self.v_cat = tk.StringVar(value=categories[0]["name"] if categories else "")
        self.v_amount = tk.StringVar(value="1")
        self.v_unit = tk.StringVar(value=UNITS[0][1])
        self.v_once = tk.BooleanVar(value=False)
        self.v_outro = tk.BooleanVar(value=False)
        ttk.Combobox(add, textvariable=self.v_cat, state="readonly", width=16,
                     values=[c["name"] for c in categories]).pack(side="left")
        ttk.Entry(add, textvariable=self.v_amount, width=4).pack(side="left", padx=4)
        ttk.Combobox(add, textvariable=self.v_unit, state="readonly", width=8,
                     values=[lab for _, lab in UNITS]).pack(side="left")
        ttk.Checkbutton(add, text="nur einmal am Anfang", variable=self.v_once).pack(side="left", padx=4)
        ttk.Checkbutton(add, text="am Ende (Outro)", variable=self.v_outro).pack(side="left")
        bar = tk.Frame(p1, bg=BG)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="+ Hinzufügen", style="Small.TButton", command=self._add).pack(side="left")
        ttk.Button(bar, text="▲", width=3, style="Small.TButton", command=lambda: self._move(-1)).pack(side="left",
                                                                                                    padx=3)
        ttk.Button(bar, text="▼", width=3, style="Small.TButton", command=lambda: self._move(1)).pack(side="left")
        ttk.Button(bar, text="Entfernen", style="Small.TButton", command=self._remove).pack(side="left", padx=3)
        # --- Wiederholungsschutz
        self.v = {}
        rows = [("artist_min", "Gleicher Interpret frühestens nach", "Min."),
                ("track_min", "Gleicher Titel frühestens nach", "Min."),
                ("album_min", "Gleiches Album frühestens nach", "Min."),
                ("title_min", "Gleicher Songtitel (Cover/Remix) nach", "Min."),
                ("yesterday_window_min", "„Nicht wie gestern“: Fenster ±", "Min."),
                ("matching_threshold", "Ähnliche Schreibweise ab", "(0.80–1.00, 1 = nur exakt)")]
        for i, (k, text, unit) in enumerate(rows):
            self.v[k] = tk.StringVar(value=str(st.get(k, "")))
            label(p2, text).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Entry(p2, textvariable=self.v[k], width=6).grid(row=i, column=1, sticky="w", padx=4)
            label(p2, unit, fg=DIM, font=F(8)).grid(row=i, column=2, sticky="w")
        checks = [("not_same_time_yesterday", "nicht zur gleichen Zeit wie gestern"),
                  ("ignore_remix", "Remix/Edit-Zusätze beim Songtitel ignorieren"),
                  ("split_ampersand", "„A & B“ als zwei Interpreten behandeln"),
                  ("use_history", "Sendeprotokoll berücksichtigen (was schon lief)"),
                  ("aging_bonus", "lange nicht gespielte Titel bevorzugen"),
                  ("filter_unplayable", "fehlende Dateien überspringen")]
        r0 = len(rows)
        for j, (k, text) in enumerate(checks):
            self.v[k] = tk.BooleanVar(value=bool(st.get(k)))
            ttk.Checkbutton(p2, text=text, variable=self.v[k]).grid(row=r0 + j, column=0, columnspan=3, sticky="w")
        r1 = r0 + len(checks)
        self.v["on_error"] = tk.StringVar(value="Platz überspringen" if st.get("on_error") != "empty"
                                          else "ganze Playlist verwerfen")
        label(p2, "Wenn eine Kategorie leer bleibt:").grid(row=r1, column=0, sticky="w", pady=(6, 2))
        ttk.Combobox(p2, textvariable=self.v["on_error"], state="readonly", width=24,
                     values=["Platz überspringen", "ganze Playlist verwerfen"]).grid(row=r1, column=1, columnspan=2,
                                                                                    sticky="w", pady=(6, 2))
        label(p2, "Verwandte Interpreten (eine Gruppe pro Zeile, durch Komma getrennt):", fg=DIM).grid(
            row=r1 + 1, column=0, columnspan=3, sticky="w", pady=(6, 2))
        self.txt_rel = tk.Text(p2, height=4, width=56, bg=BG2, fg=FG, insertbackground=FG, borderwidth=0)
        self.txt_rel.grid(row=r1 + 2, column=0, columnspan=3, sticky="we")
        self.txt_rel.insert("1.0", "\n".join(", ".join(g) for g in st.get("related_artists") or []))
        label(p2, "Reichen die Titel nicht, lockert der Generator die Regeln Schritt für Schritt (Songtitel → Album → "
                  "halbe Sperrzeiten → …) und schreibt das ins Protokoll – statt einen beliebigen Titel zu nehmen.",
              fg=DIM, font=F(8), wraplength=470, justify="left").grid(row=r1 + 3, column=0, columnspan=3, sticky="w",
                                                                      pady=(6, 0))
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=10, pady=10)
        self.lbl_err = label(bar, "", fg=ERR, font=F(9))
        self.lbl_err.pack(side="left")
        ttk.Button(bar, text="Abbrechen", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Speichern", command=self._save).pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self._refresh()

    def _cat_name(self, cid):
        return next((c["name"] for c in self.cats if c["id"] == cid), "(gelöscht)")

    def _refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.rotation):
            amount = f"{r['amount']:g} {_label(UNITS, r.get('unit', 'tracks'))}"
            flags = ", ".join(x for x, on in (("nur einmal", r.get("only_once")), ("Outro", r.get("outro"))) if on)
            self.tree.insert("", "end", iid=str(i), values=(i + 1, self._cat_name(r["category_id"]), amount, flags))

    def _add(self):
        c = next((c for c in self.cats if c["name"] == self.v_cat.get()), None)
        try:
            amount = _num(self.v_amount.get(), 1)
        except ValueError:
            self.lbl_err.config(text="Menge muss eine Zahl sein")
            return
        if not c or amount <= 0:
            self.lbl_err.config(text="Kategorie wählen, Menge > 0")
            return
        self.rotation.append({"category_id": c["id"], "amount": amount, "unit": _key(UNITS, self.v_unit.get()),
                              "only_once": self.v_once.get(), "outro": self.v_outro.get()})
        self.lbl_err.config(text="")
        self._refresh()

    def _sel(self):
        s = self.tree.selection()
        return int(s[0]) if s else None

    def _move(self, d):
        i = self._sel()
        if i is None or not 0 <= i + d < len(self.rotation):
            return
        self.rotation[i], self.rotation[i + d] = self.rotation[i + d], self.rotation[i]
        self._refresh()
        self.tree.selection_set(str(i + d))

    def _remove(self):
        i = self._sel()
        if i is not None:
            del self.rotation[i]
            self._refresh()

    def _save(self):
        name = self.v_name.get().strip()
        if not name:
            self.lbl_err.config(text="Bitte einen Namen eingeben")
            return
        if not self.rotation:
            self.lbl_err.config(text="Die Rotation braucht mindestens eine Kategorie")
            return
        try:
            st = {k: int(_num(self.v[k].get(), 0)) for k in ("artist_min", "track_min", "album_min", "title_min",
                                                             "yesterday_window_min")}
            st["matching_threshold"] = max(0.5, min(1.0, _num(self.v["matching_threshold"].get(), 0.92)))
            target = _num(self.v_target.get(), None, int)
        except ValueError:
            self.lbl_err.config(text="Zeiten und Werte müssen Zahlen sein")
            return
        for k in ("not_same_time_yesterday", "ignore_remix", "split_ampersand", "use_history", "aging_bonus",
                  "filter_unplayable"):
            st[k] = bool(self.v[k].get())
        st["on_error"] = "empty" if self.v["on_error"].get() == "ganze Playlist verwerfen" else "skip"
        st["related_artists"] = [[x.strip() for x in line.split(",") if x.strip()]
                                 for line in self.txt_rel.get("1.0", "end").splitlines() if "," in line]
        self.result = {"name": name, "rotation": self.rotation, "target_minutes": target, "settings": st}
        self.destroy()

    def show(self):
        self.grab_set()
        self.wait_window()
        return self.result


# ================================================================ Kategorien
class CategoryManager(tk.Toplevel):
    def __init__(self, app, client, tab: GeneratorTab):
        super().__init__(app)
        self.app, self.client, self.tab = app, client, tab
        self.title("Generator-Kategorien")
        self.configure(bg=BG, padx=12, pady=10)
        self.transient(app)
        self.tree = scrolled_tree(self, ("name", "src", "sel"), ("Kategorie", "Quelle / Filter", "Auswahl"),
                                  (140, 230, 110),
                                  height=10)
        self.tree.frame.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.edit())
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._count())
        self.lbl = label(self, "", fg=DIM, font=F(9))
        self.lbl.pack(anchor="w", pady=(4, 0))
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", pady=(6, 0))
        for text, cmd in (("Neu", self.new), ("Bearbeiten", self.edit), ("Löschen", self.delete)):
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 3))
        ttk.Button(bar, text="Schließen", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.load()

    def load(self):
        try:
            data = self.client.get("/generator")
        except ClientError as e:
            self.lbl.config(text=e.detail or e.code, fg=ERR)
            return
        self.tab.fill(data)
        self.cats = data["categories"]
        self.roots = {}
        try:
            self.roots = {r["id"]: r["path"] for r in self.client.get("/library/roots")["roots"]}
        except (ClientError, KeyError):
            pass
        self.tree.delete(*self.tree.get_children())
        for c in self.cats:
            src = describe_source(c["source"], self.roots)
            flt = describe_filters(c.get("filters") or {})
            self.tree.insert("", "end", iid=c["id"], values=(c["name"], f"{src} · {flt}" if flt else src,
                                                             _label(SELECTIONS, c["selection"]).split(" (")[0]))

    def _sel(self):
        s = self.tree.selection()
        return next((c for c in self.cats if s and c["id"] == s[0]), None)

    def _count(self):
        c = self._sel()
        if not c:
            return
        try:
            r = self.client.get(f"/generator/categories/{c['id']}/tracks")
            self.lbl.config(text=f"„{c['name']}“: {r['total']} Titel, {r['artists']} Interpreten, "
                                 f"{r['minutes'] // 60} h {r['minutes'] % 60} min", fg=OK if r["total"] else ERR)
        except ClientError as e:
            self.lbl.config(text=e.detail or e.code, fg=ERR)

    def _save(self, cid, body):
        try:
            if cid:
                self.client.patch(f"/generator/categories/{cid}", body)
            else:
                self.client.post("/generator/categories", body)
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            return
        self.load()

    def new(self):
        r = CategoryEditor(self, None, self.roots).show()
        if r:
            self._save(None, r)

    def edit(self):
        c = self._sel()
        if c:
            r = CategoryEditor(self, c, self.roots).show()
            if r:
                self._save(c["id"], r)

    def delete(self):
        c = self._sel()
        if c and messagebox.askyesno("Funkpult", f"Kategorie „{c['name']}“ löschen?", parent=self):
            try:
                self.client.delete(f"/generator/categories/{c['id']}")
            except ClientError as e:
                messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.load()


def describe_source(src: dict, roots: dict | None = None) -> str:
    k = src.get("kind", "type")
    if k == "type":
        return f"Typ: {_label(FILE_TYPES, src.get('file_type', 'music'))}"
    if k == "folder":
        return f"📁 {os.path.basename(src.get('path', '').rstrip('/'))}"
    if k == "root":
        return f"Bibl.: {os.path.basename((roots or {}).get(src.get('root_id'), '?').rstrip('/'))}"
    if k == "tracks":
        return f"{len(src.get('ids') or [])} feste Titel"
    return "ganze Bibliothek"


def describe_filters(f: dict) -> str:
    parts = []
    if f.get("genre"):
        parts.append(f"Genre {f['genre']}")
    if f.get("artist"):
        parts.append(f"Interpret {f['artist']}")
    if f.get("year_min") or f.get("year_max"):
        parts.append(f"{f.get('year_min') or '…'}–{f.get('year_max') or '…'}")
    if f.get("min_sec") or f.get("max_sec"):
        parts.append(f"{f.get('min_sec') or 0}–{f.get('max_sec') or '∞'} s")
    return ", ".join(parts)


class CategoryEditor(_Dialog):
    def __init__(self, master, cat: dict | None, roots: dict):
        super().__init__(master, "Kategorie bearbeiten" if cat else "Neue Kategorie")
        c = cat or {"name": "", "source": {"kind": "type", "file_type": "music"}, "filters": {},
                    "selection": "random", "base_priority": 50, "priority_rules": [], "ignore_norepeat": False}
        src, f = c.get("source") or {}, c.get("filters") or {}
        self.roots = roots
        self.v_name = tk.StringVar(value=c.get("name", ""))
        self.v_kind = tk.StringVar(value=_label(SOURCES, src.get("kind", "type")))
        self.v_ftype = tk.StringVar(value=_label(FILE_TYPES, src.get("file_type", "music")))
        self.v_path = tk.StringVar(value=src.get("path", ""))
        self.v_root = tk.StringVar(value=roots.get(src.get("root_id", ""), ""))
        self.v_sel = tk.StringVar(value=_label(SELECTIONS, c.get("selection", "random")))
        self.v_prio = tk.IntVar(value=int(c.get("base_priority", 50)))
        self.v_ign = tk.BooleanVar(value=bool(c.get("ignore_norepeat")))
        self.vf = {k: tk.StringVar(value=str(f.get(k, ""))) for k in ("genre", "artist", "year_min", "year_max",
                                                                      "min_sec", "max_sec")}
        self.rules = [dict(r) for r in c.get("priority_rules") or []]
        self._row(0, "Name:", ttk.Entry(self, textvariable=self.v_name, width=30))
        self._row(1, "Quelle:", ttk.Combobox(self, textvariable=self.v_kind, state="readonly", width=20,
                                             values=[lab for _, lab in SOURCES]))
        self._row(2, "Dateityp:", ttk.Combobox(self, textvariable=self.v_ftype, state="readonly", width=20,
                                               values=[lab for _, lab in FILE_TYPES]))
        fr = tk.Frame(self, bg=BG)
        ttk.Entry(fr, textvariable=self.v_path, width=26).pack(side="left")
        ttk.Button(fr, text="…", width=3, style="Small.TButton", command=self._pick).pack(side="left", padx=4)
        self._row(3, "Ordner:", fr)
        self._row(4, "Bibliotheksordner:", ttk.Combobox(self, textvariable=self.v_root, state="readonly", width=30,
                                                        values=list(roots.values())))
        ff = tk.Frame(self, bg=BG)
        for i, (k, text, w) in enumerate((("genre", "Genre", 10), ("artist", "Interpret", 10))):
            label(ff, text, font=F(9)).grid(row=0, column=2 * i, sticky="w")
            ttk.Entry(ff, textvariable=self.vf[k], width=w).grid(row=0, column=2 * i + 1, padx=(2, 8))
        for i, (k, text) in enumerate((("year_min", "Jahr von"), ("year_max", "bis"))):
            label(ff, text, font=F(9)).grid(row=1, column=2 * i, sticky="w", pady=2)
            ttk.Entry(ff, textvariable=self.vf[k], width=6).grid(row=1, column=2 * i + 1, padx=(2, 8), sticky="w")
        for i, (k, text) in enumerate((("min_sec", "Länge ab s"), ("max_sec", "bis s"))):
            label(ff, text, font=F(9)).grid(row=2, column=2 * i, sticky="w")
            ttk.Entry(ff, textvariable=self.vf[k], width=6).grid(row=2, column=2 * i + 1, padx=(2, 8), sticky="w")
        self._row(5, "Filter:", ff)
        self._row(6, "Auswahl:", ttk.Combobox(self, textvariable=self.v_sel, state="readonly", width=34,
                                              values=[lab for _, lab in SELECTIONS]))
        pf = tk.Frame(self, bg=BG)
        ttk.Scale(pf, from_=0, to=100, variable=self.v_prio, length=160,
                  command=lambda v: self.lbl_prio.config(text=str(int(float(v))))).pack(side="left")
        self.lbl_prio = label(pf, str(self.v_prio.get()), font=F(9))
        self.lbl_prio.pack(side="left", padx=6)
        self._row(7, "Grund-Priorität:", pf)
        rf = tk.Frame(self, bg=BG)
        self.lst = tk.Listbox(rf, height=3, width=46, bg=BG2, fg=FG, highlightthickness=0, borderwidth=0)
        self.lst.pack(fill="x")
        add = tk.Frame(rf, bg=BG)
        add.pack(fill="x", pady=(3, 0))
        self.r_field = tk.StringVar(value=RULE_FIELDS[0][1])
        self.r_op = tk.StringVar(value="=")
        self.r_val = tk.StringVar()
        self.r_delta = tk.StringVar(value="+20")
        ttk.Combobox(add, textvariable=self.r_field, state="readonly", width=14,
                     values=[lab for _, lab in RULE_FIELDS]).pack(side="left")
        ttk.Combobox(add, textvariable=self.r_op, state="readonly", width=7, values=RULE_OPS).pack(side="left", padx=2)
        ttk.Entry(add, textvariable=self.r_val, width=8).pack(side="left")
        ttk.Entry(add, textvariable=self.r_delta, width=5).pack(side="left", padx=2)
        ttk.Button(add, text="+", width=2, style="Small.TButton", command=self._add_rule).pack(side="left")
        ttk.Button(add, text="−", width=2, style="Small.TButton", command=self._del_rule).pack(side="left", padx=2)
        self._row(8, "Prioritätsregeln:", rf)
        label(self, "Regel: wenn Feld passt, Priorität ± Wert. Ergebnis unter 0 = Titel gesperrt.", fg=DIM,
              font=F(8)).grid(row=9, column=1, sticky="w")
        self._row(10, "", ttk.Checkbutton(self, text="Wiederholungsschutz ignorieren (z. B. Jingles, Station-IDs)",
                                          variable=self.v_ign))
        self._buttons(11)
        self._refresh_rules()

    def _pick(self):
        d = filedialog.askdirectory(parent=self)
        if d:
            self.v_path.set(d)
            self.v_kind.set(_label(SOURCES, "folder"))

    def _refresh_rules(self):
        self.lst.delete(0, "end")
        for r in self.rules:
            self.lst.insert("end", f"{_label(RULE_FIELDS, r['field'])} {r['op']} {r.get('value', '')}  →  "
                                   f"{r['delta']:+d}")

    def _add_rule(self):
        try:
            delta = int(self.r_delta.get().replace("+", "").strip())
        except ValueError:
            messagebox.showwarning("Funkpult", "Änderung der Priorität als Zahl, z. B. +20 oder -30", parent=self)
            return
        self.rules.append({"field": _key(RULE_FIELDS, self.r_field.get()), "op": self.r_op.get(),
                           "value": self.r_val.get().strip(), "delta": delta})
        self._refresh_rules()

    def _del_rule(self):
        for i in reversed(self.lst.curselection()):
            del self.rules[i]
        self._refresh_rules()

    def _save(self):
        name = self.v_name.get().strip()
        if not name:
            messagebox.showwarning("Funkpult", "Bitte einen Namen eingeben.", parent=self)
            return
        kind = _key(SOURCES, self.v_kind.get())
        src = {"kind": kind}
        if kind == "type":
            src["file_type"] = _key(FILE_TYPES, self.v_ftype.get())
        elif kind == "folder":
            if not os.path.isdir(self.v_path.get()):
                messagebox.showwarning("Funkpult", "Bitte einen vorhandenen Ordner wählen.", parent=self)
                return
            src["path"] = self.v_path.get()
        elif kind == "root":
            rid = next((k for k, v in self.roots.items() if v == self.v_root.get()), None)
            if not rid:
                messagebox.showwarning("Funkpult", "Bitte einen Bibliotheksordner wählen.", parent=self)
                return
            src["root_id"] = rid
        try:
            filters = {k: (v.get().strip() if k in ("genre", "artist") else _num(v.get(), None, int))
                       for k, v in self.vf.items()}
        except ValueError:
            messagebox.showwarning("Funkpult", "Jahr und Länge müssen Zahlen sein.", parent=self)
            return
        self.result = {"name": name, "source": src, "filters": {k: v for k, v in filters.items() if v not in ("", None)},
                       "selection": _key(SELECTIONS, self.v_sel.get()), "base_priority": int(self.v_prio.get()),
                       "priority_rules": self.rules, "ignore_norepeat": self.v_ign.get()}
        self.destroy()


# ================================================================ Sendezeiten
class DaypartDialog(tk.Toplevel):
    """Raster 7 Tage × 24 Stunden: in welchen Stunden ein Titel vom Generator gewählt werden darf."""

    CELL = 17

    def __init__(self, master, daypart: dict | None, count: int):
        super().__init__(master)
        self.title("Sendezeiten")
        self.configure(bg=BG, padx=14, pady=12)
        self.transient(master)
        self.resizable(False, False)
        self.result = None
        self.on = [[True] * 24 for _ in range(7)]
        if daypart:
            for d in range(7):
                hours = daypart.get(str(d))
                if hours is not None:
                    self.on[d] = [h in hours for h in range(24)]
        label(self, f"Sendezeiten für {count} Titel – grün = darf laufen. Klicken oder ziehen zum Umschalten.",
              fg=DIM, font=F(9)).pack(anchor="w")
        c = self.CELL
        self.cv = tk.Canvas(self, width=30 + 24 * c + 1, height=18 + 7 * c + 1, bg=BG, highlightthickness=0)
        self.cv.pack(pady=6)
        for h in range(0, 24, 3):
            self.cv.create_text(30 + h * c + c / 2, 8, text=str(h), fill=DIM, font=F(8))
        for d in range(7):
            self.cv.create_text(14, 18 + d * c + c / 2, text=WD[d], fill=DIM, font=F(8))
        self.cells = {}
        for d in range(7):
            for h in range(24):
                x, y = 30 + h * c, 18 + d * c
                self.cells[d, h] = self.cv.create_rectangle(x, y, x + c - 1, y + c - 1, width=0)
        self._paint()
        self._drag_to = None
        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x")
        for text, fn in (("Immer", lambda d, h: True), ("Nie", lambda d, h: False),
                         ("Tagsüber 6–19", lambda d, h: 6 <= h < 19), ("Abends/Nachts", lambda d, h: h >= 19 or h < 6),
                         ("Wochenende", lambda d, h: d >= 5)):
            ttk.Button(bar, text=text, style="Small.TButton", command=lambda fn=fn: self._set_all(fn)).pack(
                side="left", padx=(0, 3))
        bb = tk.Frame(self, bg=BG)
        bb.pack(fill="x", pady=(10, 0))
        ttk.Button(bb, text="Abbrechen", command=self.destroy).pack(side="right")
        ttk.Button(bb, text="Speichern", command=self._save).pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())

    def _paint(self):
        for (d, h), item in self.cells.items():
            self.cv.itemconfig(item, fill="#2e7d32" if self.on[d][h] else BG3)

    def _hit(self, e):
        c = self.CELL
        h, d = int((e.x - 30) // c), int((e.y - 18) // c)
        return (d, h) if 0 <= d < 7 and 0 <= h < 24 else None

    def _press(self, e):
        p = self._hit(e)
        if p:
            self._drag_to = not self.on[p[0]][p[1]]
            self._motion(e)

    def _motion(self, e):
        p = self._hit(e)
        if p and self._drag_to is not None and self.on[p[0]][p[1]] != self._drag_to:
            self.on[p[0]][p[1]] = self._drag_to
            self.cv.itemconfig(self.cells[p], fill="#2e7d32" if self._drag_to else BG3)

    def _set_all(self, fn):
        self.on = [[bool(fn(d, h)) for h in range(24)] for d in range(7)]
        self._paint()

    def _save(self):
        if all(all(row) for row in self.on):
            self.result = {"daypart": None}
        else:
            self.result = {"daypart": {str(d): [h for h in range(24) if self.on[d][h]] for d in range(7)}}
        self.destroy()

    def show(self):
        self.grab_set()
        self.wait_window()
        return self.result


# ================================================================ Zeitplan-Aktion
class GenerateActionDialog(_Dialog):
    """Aktion „Generator“ für ein Zeitplan-Ereignis."""

    def __init__(self, master, presets: list[dict]):
        super().__init__(master, "Generator als Aktion")
        self.presets = presets
        self.v_p = tk.StringVar(value=presets[0]["name"] if presets else "")
        self.v_place = tk.StringVar(value=PLACEMENTS[0][1])
        self.v_min = tk.StringVar(value=str((presets[0].get("target_minutes") if presets else None) or 60))
        self.v_start = tk.StringVar(value="")
        self._row(0, "Preset:", ttk.Combobox(self, textvariable=self.v_p, state="readonly", width=24,
                                             values=[p["name"] for p in presets]))
        self._row(1, "Einfügen:", ttk.Combobox(self, textvariable=self.v_place, state="readonly", width=34,
                                               values=[lab for _, lab in PLACEMENTS]))
        self._row(2, "Dauer (Min.):", ttk.Entry(self, textvariable=self.v_min, width=6))
        self._row(3, "Startzeit:", ttk.Entry(self, textvariable=self.v_start, width=6),
                  "leer = automatisch; HH:MM z. B. um 23:00 schon den Morgen planen")
        self._buttons(4)

    def _save(self):
        p = next((p for p in self.presets if p["name"] == self.v_p.get()), None)
        if not p:
            messagebox.showwarning("Funkpult", "Zuerst im Tab „Generator“ ein Preset anlegen.", parent=self)
            return
        try:
            minutes = _num(self.v_min.get(), None)
        except ValueError:
            messagebox.showwarning("Funkpult", "Dauer muss eine Zahl sein.", parent=self)
            return
        self.result = {"type": "generate", "preset": p["id"], "preset_name": p["name"],
                       "placement": _key(PLACEMENTS, self.v_place.get()), "target_minutes": minutes,
                       "start": self.v_start.get().strip()}
        self.destroy()


def describe_generate(a: dict) -> str:
    extra = f", {a['target_minutes']:g} Min." if a.get("target_minutes") else ""
    start = f", Start {a['start']}" if a.get("start") else ""
    return f"🎛 Generator „{a.get('preset_name') or a.get('preset')}“ – {_label(PLACEMENTS, a.get('placement'))}" \
           f"{extra}{start}"


def daypart_summary(dp: dict | None) -> str:
    if not dp:
        return "immer"
    total = sum(len(v) for v in dp.values()) + 24 * (7 - len(dp))
    return f"{total} von 168 Stunden"

