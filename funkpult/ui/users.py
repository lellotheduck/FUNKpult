"""Benutzer in der Oberfläche (M17): Anmelden, Abmelden, eigene PIN, Benutzerverwaltung, Änderungsprotokoll."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from funkpult.client import ClientError
from funkpult.ui.dialogs import _Dialog
from funkpult.ui.widgets import BG, DIM, ERR, F, label, scrolled_tree

ROLE_HELP = {"moderation": "Wiedergabe, Playlist, Cart Wall, Quellen schalten",
             "programm": "zusätzlich Zeitplan, Generator, Bibliothek, Einstellungen",
             "admin": "zusätzlich Benutzer, Zugänge, System"}


def _ts(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return iso


class LoginDialog(_Dialog):
    def __init__(self, master, client, names: list[str], reason: str = ""):
        super().__init__(master, "Anmelden")
        self.client = client
        if reason:
            label(self, reason, fg=DIM, font=F(9), wraplength=320, justify="left").grid(
                row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.v_name = tk.StringVar(value=names[0] if len(names) == 1 else "")
        self.v_pin = tk.StringVar()
        cb = ttk.Combobox(self, textvariable=self.v_name, values=names, width=22)
        self._row(1, "Name:", cb)
        e = ttk.Entry(self, textvariable=self.v_pin, show="•", width=24)
        self._row(2, "PIN:", e)
        self.lbl_err = label(self, "", fg=ERR, font=F(9))
        self.lbl_err.grid(row=3, column=0, columnspan=3, sticky="w")
        self._buttons(4)
        (e if self.v_name.get() else cb).focus_set()
        self.bind("<Return>", lambda ev: self._save())

    def _save(self):
        try:
            r = self.client.post("/auth/login", {"name": self.v_name.get().strip(), "pin": self.v_pin.get()})
        except ClientError as e:
            self.lbl_err.config(text=e.detail or e.code)
            self.v_pin.set("")
            return
        self.result = r
        self.destroy()


class PinDialog(_Dialog):
    def __init__(self, master, client):
        super().__init__(master, "Eigene PIN ändern")
        self.client = client
        self.v = {k: tk.StringVar() for k in ("old", "new", "rep")}
        for i, (k, text) in enumerate((("old", "Bisherige PIN:"), ("new", "Neue PIN:"), ("rep", "Wiederholen:"))):
            self._row(i, text, ttk.Entry(self, textvariable=self.v[k], show="•", width=20))
        self.lbl_err = label(self, "", fg=ERR, font=F(9))
        self.lbl_err.grid(row=3, column=0, columnspan=3, sticky="w")
        self._buttons(4)

    def _save(self):
        if self.v["new"].get() != self.v["rep"].get():
            self.lbl_err.config(text="Die neuen PINs stimmen nicht überein")
            return
        try:
            self.client.post("/auth/pin", {"old": self.v["old"].get(), "new": self.v["new"].get()})
        except ClientError as e:
            self.lbl_err.config(text=e.detail or e.code)
            return
        self.result = True
        self.destroy()


class UserEditor(_Dialog):
    def __init__(self, master, user: dict | None, roles: dict, first: bool = False):
        super().__init__(master, "Benutzer bearbeiten" if user else "Neuer Benutzer")
        u = user or {"name": "", "role": "admin" if first else "moderation", "active": True}
        self.roles = roles
        self.v_name = tk.StringVar(value=u["name"])
        self.v_role = tk.StringVar(value=roles.get(u["role"], u["role"]))
        self.v_pin = tk.StringVar()
        self.v_active = tk.BooleanVar(value=u["active"])
        self.new = user is None
        self._row(0, "Name:", ttk.Entry(self, textvariable=self.v_name, width=24))
        cb = ttk.Combobox(self, textvariable=self.v_role, values=list(roles.values()), state="readonly", width=20)
        if first:
            cb.config(state="disabled")
        self._row(1, "Rolle:", cb)
        self.lbl_role = label(self, "", fg=DIM, font=F(8))
        self.lbl_role.grid(row=2, column=1, columnspan=2, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._help())
        self._row(3, "PIN:" if self.new else "Neue PIN:", ttk.Entry(self, textvariable=self.v_pin, show="•", width=24),
                  "mind. 4 Zeichen" + ("" if self.new else ", leer = unverändert"))
        if not self.new:
            self._row(4, "", ttk.Checkbutton(self, text="aktiv (darf sich anmelden)", variable=self.v_active))
        if first:
            label(self, "Der erste Benutzer ist Admin. Danach kann ohne Anmeldung nur noch zugesehen werden.",
                  fg=DIM, font=F(8), wraplength=360, justify="left").grid(row=5, column=0, columnspan=3, sticky="w")
        self._buttons(6)
        self._help()

    def _help(self):
        key = next((k for k, v in self.roles.items() if v == self.v_role.get()), "")
        self.lbl_role.config(text=ROLE_HELP.get(key, ""))

    def _save(self):
        if not self.v_name.get().strip():
            messagebox.showwarning("Funkpult", "Bitte einen Namen eingeben.", parent=self)
            return
        if self.new and len(self.v_pin.get()) < 4:
            messagebox.showwarning("Funkpult", "Die PIN braucht mindestens 4 Zeichen.", parent=self)
            return
        r = {"name": self.v_name.get().strip(),
             "role": next(k for k, v in self.roles.items() if v == self.v_role.get())}
        if self.v_pin.get():
            r["pin"] = self.v_pin.get()
        if not self.new:
            r["active"] = self.v_active.get()
        self.result = r
        self.destroy()


class UsersDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app, self.client = app, app.client
        self.title("Benutzer")
        self.configure(bg=BG, padx=14, pady=12)
        self.transient(app)
        label(self, "Ohne Benutzer bedient jeder am Mac alles. Mit Benutzern wird nach Anmeldung bedient; "
                    "ohne Anmeldung kann nur zugesehen werden. Jede Änderung steht mit Namen im "
                    "Änderungsprotokoll.", fg=DIM, font=F(9), wraplength=560, justify="left").pack(anchor="w")
        self.tree = scrolled_tree(self, ("name", "role", "active", "last"), ("Name", "Rolle", "Aktiv", "Zuletzt angemeldet"),
                                  (160, 140, 60, 150), height=8)
        self.tree.frame.pack(fill="both", expand=True, pady=6)
        self.tree.bind("<Double-1>", lambda e: self.edit())
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x")
        for text, cmd in (("Neu…", self.add), ("Bearbeiten…", self.edit), ("Löschen", self.delete)):
            ttk.Button(bar, text=text, style="Small.TButton", command=cmd).pack(side="left", padx=(0, 3))
        ttk.Button(bar, text="Schließen", command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.users: list[dict] = []
        self.roles: dict = {}
        self.load()

    def load(self):
        try:
            d = self.client.get("/users")
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.destroy()
            return
        self.users, self.roles = d["users"], d["roles"]
        self.tree.delete(*self.tree.get_children())
        for u in self.users:
            self.tree.insert("", "end", iid=u["id"], values=(u["name"], u["role_label"], "ja" if u["active"] else "nein",
                                                             _ts(u["last_login_at"])))

    def _sel(self):
        s = self.tree.selection()
        return next((u for u in self.users if s and u["id"] == s[0]), None)

    def _call(self, method, path, body=None):
        try:
            self.client.request(method, path, body if body is not None else ({} if method != "GET" else None))
            return True
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            return False

    def add(self):
        first = not self.users
        r = UserEditor(self, None, self.roles, first=first).show()
        if r and self._call("POST", "/users", r):
            self.load()
            if first:
                messagebox.showinfo("Funkpult", f"„{r['name']}“ ist angelegt. Bitte jetzt anmelden.", parent=self)
                self.app.login()

    def edit(self):
        u = self._sel()
        if u:
            r = UserEditor(self, u, self.roles).show()
            if r and self._call("PATCH", f"/users/{u['id']}", r):
                self.load()

    def delete(self):
        u = self._sel()
        if u and messagebox.askyesno("Funkpult", f"Benutzer „{u['name']}“ löschen?", parent=self):
            if self._call("DELETE", f"/users/{u['id']}"):
                self.load()


ACTIONS = {"settings.update": "Einstellungen geändert", "event.save": "Ereignis gespeichert",
           "event.delete": "Ereignis gelöscht", "auth.login": "angemeldet", "auth.logout": "abgemeldet",
           "auth.failed": "Anmeldung fehlgeschlagen", "user.create": "Benutzer angelegt",
           "user.update": "Benutzer geändert", "user.delete": "Benutzer gelöscht", "token.create": "Zugang angelegt",
           "token.delete": "Zugang entzogen", "source.enable": "Quelle eingeschaltet",
           "source.disable": "Quelle ausgeschaltet", "source.save": "Quelle gespeichert",
           "source.order": "Vorrang geändert", "generator.apply": "Generator eingefügt"}


class AuditDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.title("Änderungsprotokoll")
        self.configure(bg=BG, padx=12, pady=10)
        self.transient(app)
        self.geometry("820x480")
        tree = scrolled_tree(self, ("ts", "actor", "action", "detail"), ("Zeit", "Wer", "Was", "Einzelheiten"),
                             (130, 140, 190, 330), height=18)
        tree.frame.pack(fill="both", expand=True)
        ttk.Button(self, text="Schließen", command=self.destroy).pack(anchor="e", pady=(6, 0))
        self.bind("<Escape>", lambda e: self.destroy())
        try:
            entries = app.client.get("/audit?limit=500")["entries"]
        except ClientError as e:
            messagebox.showerror("Funkpult", e.detail or e.code, parent=self)
            self.destroy()
            return
        for a in entries:
            who = a["actor"].split(":", 1)[-1] if ":" in a["actor"] else a["actor"]
            d = a.get("detail")
            txt = ", ".join(f"{k}: {v}" for k, v in d.items()) if isinstance(d, dict) else str(d or "")
            tree.insert("", "end", values=(_ts(a["ts"]), who, ACTIONS.get(a["action"], a["action"]), txt[:200]))


# ================================================================ Export / Import (S-9)
class ImportDialog(_Dialog):
    """Zeigt, was in der Sicherung steckt, und lässt Pfade umschreiben (z. B. anderer Benutzerordner)."""

    def __init__(self, master, manifest: dict):
        super().__init__(master, "Sender importieren")
        m = manifest
        c = m.get("counts") or {}
        info = (f"Sicherung vom {m.get('created_at', '?')[:16].replace('T', ' ')} (Funkpult {m.get('version', '?')})\n"
                f"{c.get('tracks', 0)} Titel · {c.get('playlist_items', 0)} Playlist-Einträge · "
                f"{c.get('events', 0)} Ereignisse · {c.get('cart_buttons', 0)} Cart-Tasten · "
                f"{c.get('users', 0)} Benutzer · {len(m.get('media') or {})} Mediendateien")
        label(self, info, font=F(9), justify="left").grid(row=0, column=0, columnspan=3, sticky="w")
        label(self, "Pfade umschreiben (alt → neu), z. B. wenn der Benutzerordner anders heißt:", fg=DIM,
              font=F(9)).grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 2))
        self.rows = []
        pm = list(m.get("suggested_map") or []) + [["", ""]] * (3 - len(m.get("suggested_map") or []))
        for i, (old, new) in enumerate(pm[:3]):
            vo, vn = tk.StringVar(value=old), tk.StringVar(value=new)
            ttk.Entry(self, textvariable=vo, width=30).grid(row=2 + i, column=0, sticky="w", pady=1)
            label(self, "→").grid(row=2 + i, column=1)
            ttk.Entry(self, textvariable=vn, width=30).grid(row=2 + i, column=2, sticky="w", pady=1)
            self.rows.append((vo, vn))
        miss = m.get("missing_roots") or []
        if miss:
            label(self, "⚠ Diese Musikordner fehlen auf diesem Mac (Titel bleiben „fehlt“, bis sie da sind oder die "
                        "Pfade passen):\n" + "\n".join(miss[:5]), fg="#ffb74d", font=F(8), justify="left",
                  wraplength=520).grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 0))
        label(self, "Die bisherige Datenbank wird vorher gesichert. Der Sendekern startet neu (kurze Unterbrechung). "
                    "Stream-Passwörter sind nicht in der Sicherung – bitte danach unter „Streams“ neu eingeben.",
              fg=DIM, font=F(8), justify="left", wraplength=520).grid(row=7, column=0, columnspan=3, sticky="w",
                                                                      pady=(8, 0))
        self._buttons(8)

    def _save(self):
        self.result = [[o.get().strip(), n.get().strip()] for o, n in self.rows if o.get().strip() and n.get().strip()]
        self.destroy()


def export_station(app):
    from tkinter import filedialog
    from datetime import date
    path = filedialog.asksaveasfilename(parent=app, defaultextension=".zip", filetypes=[("ZIP", "*.zip")],
                                        initialfile=f"Funkpult-Sender-{date.today():%Y-%m-%d}.zip")
    if not path:
        return
    media = messagebox.askyesno("Funkpult", "Jingles, Cart-Tasten und Zeitplan-Dateien mit in die ZIP packen?\n\n"
                                            "(Musik bleibt draußen – sie wird am Ziel über die Ordner wiedergefunden.)",
                                parent=app)
    app.act("POST", "/system/export", {"path": path, "include_media": media},
            then=lambda r: app.set_status(f"Sender exportiert: {r['file']} ({r['size'] / 1e6:.1f} MB, "
                                          f"{r['media']} Mediendateien)"))


def import_station(app):
    from tkinter import filedialog
    from funkpult.core import launcher
    path = filedialog.askopenfilename(parent=app, filetypes=[("Funkpult-Sicherung", "*.zip")])
    if not path:
        return
    try:
        m = app.client.post("/system/import/check", {"path": path})
    except ClientError as e:
        messagebox.showerror("Funkpult", e.detail or e.code, parent=app)
        return
    pm = ImportDialog(app, m).show()
    if pm is None:
        return
    try:
        r = app.client.post("/system/import", {"path": path, "path_map": pm}, timeout=120)
    except ClientError as e:
        messagebox.showerror("Funkpult", e.detail or e.code, parent=app)
        return
    app.set_status(f"Import vorbereitet ({r['paths_changed']} Pfade umgeschrieben) – Sendekern startet neu …")
    app.client.set_session(None)
    if not launcher.use_launchd():
        import threading
        import time

        def later():
            time.sleep(2.0)
            launcher.ensure_core(app.client)
        threading.Thread(target=later, daemon=True).start()
