"""Now-Playing-Webhook (S-10) einrichten: Adresse, Methode, Token, Test."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from funkpult.client import ClientError
from funkpult.ui.dialogs import _Dialog
from funkpult.ui.widgets import DIM, ERR, OK, F, label

METHODS = [("POST", "POST – JSON mit Titel, Interpret, Quelle"), ("GET", "GET – Platzhalter in der Adresse")]


def describe(st: dict) -> tuple[str, str]:
    """Kurzer Status für die Streams-Ansicht: (Text, Farbe)."""
    if not st or not st.get("enabled") or not st.get("url"):
        return "Aus – Titel nur in der Titel-Datei", DIM
    if st.get("last_error"):
        return f"⚠ {st['last_error']}  ({st['url']})", ERR
    if st.get("last_ok_at"):
        return f"✓ zuletzt gesendet: {st.get('last_display') or '—'}  ({st['url']})", OK
    return f"Ein – wartet auf den nächsten Titel ({st['url']})", DIM


class WebhookDialog(_Dialog):
    def __init__(self, master, client, settings: dict, status: dict | None = None):
        super().__init__(master, "Titel an eine Adresse schicken (Webhook)")
        self.client = client
        st = status or {}
        self.v_on = tk.BooleanVar(value=bool(settings.get("webhook.enabled")))
        self.v_url = tk.StringVar(value=settings.get("webhook.url") or "")
        m = (settings.get("webhook.method") or "POST").upper()
        self.v_method = tk.StringVar(value=next(lab for k, lab in METHODS if k == m))
        self.v_token = tk.StringVar()
        self.has_token = bool(st.get("token") or settings.get("webhook.token_ref"))
        label(self, "Bei jedem Titelwechsel schickt Funkpult den Titel an diese Adresse – z. B. für die Website, "
                    "ein Homepage-Widget oder einen Chat-Bot. Die Titel-Datei bleibt zusätzlich.",
              fg=DIM, font=F(9), wraplength=440, justify="left").grid(row=0, column=0, columnspan=3, sticky="w",
                                                                       pady=(0, 8))
        self._row(1, "", ttk.Checkbutton(self, text="eingeschaltet", variable=self.v_on))
        self._row(2, "Adresse:", ttk.Entry(self, textvariable=self.v_url, width=46))
        self._row(3, "Methode:", ttk.Combobox(self, textvariable=self.v_method, state="readonly", width=40,
                                              values=[lab for _, lab in METHODS]))
        label(self, "GET-Platzhalter: {display} {title} {artist} {source} {event}\n"
                    "z. B. https://meine-seite.de/np.php?song={display}",
              fg=DIM, font=F(8), justify="left").grid(row=4, column=1, columnspan=2, sticky="w")
        self._row(5, "Token:", ttk.Entry(self, textvariable=self.v_token, show="•", width=30),
                  "gespeichert" if self.has_token else "optional")
        label(self, "Wird als „Authorization: Bearer …“ gesendet und im Schlüsselbund abgelegt. Leer lassen = "
                    "unverändert.", fg=DIM, font=F(8), wraplength=440, justify="left").grid(
            row=6, column=1, columnspan=2, sticky="w")
        self.v_del = tk.BooleanVar(value=False)
        if self.has_token:
            self._row(7, "", ttk.Checkbutton(self, text="gespeichertes Token löschen", variable=self.v_del))
        fr = tk.Frame(self, bg=self.cget("bg"))
        fr.grid(row=8, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Button(fr, text="Speichern und testen", style="Small.TButton", command=self._test).pack(side="left")
        self.lbl_test = label(fr, "", fg=DIM, font=F(9))
        self.lbl_test.pack(side="left", padx=8)
        self._buttons(9)

    def _store(self) -> bool:
        method = next(k for k, lab in METHODS if lab == self.v_method.get())
        try:
            self.client.patch("/settings", {"webhook.enabled": self.v_on.get(), "webhook.url": self.v_url.get().strip(),
                                            "webhook.method": method})
            if self.v_token.get().strip():
                self.client.put("/nowplaying/webhook/token", {"token": self.v_token.get().strip()})
                self.v_token.set("")
            elif self.v_del.get():
                self.client.put("/nowplaying/webhook/token", {"token": ""})
        except ClientError as e:
            self.lbl_test.config(text=e.detail or e.code, fg=ERR)
            return False
        return True

    def _test(self):
        if not self._store():
            return
        try:
            r = self.client.post("/nowplaying/webhook/test", timeout=15)
        except ClientError as e:
            self.lbl_test.config(text=e.detail or e.code, fg=ERR)
            return
        if r.get("ok"):
            self.lbl_test.config(text=f"✓ angekommen (Antwort {r.get('status')})", fg=OK)
        else:
            self.lbl_test.config(text=f"✗ {r.get('error')}", fg=ERR)

    def _save(self):
        if self._store():
            self.result = True
            self.destroy()
