"""Video-Stream (E8) einrichten: Server-Adresse, Schlüssel, Bildgröße, Bildrate, Bitraten."""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

from funkpult.client import ClientError
from funkpult.ui.dialogs import _Dialog
from funkpult.ui.widgets import DIM, ERR, OK, WARN, F, label

SIZES = [("1280x720", "1280×720 (HD)"), ("1920x1080", "1920×1080 (Full HD)"), ("960x540", "960×540"),
         ("640x360", "640×360 (wenig Bandbreite)")]
FPS = ["25", "30", "50", "60"]
ENCODERS = [("auto", "automatisch (Apple-Hardware, sonst x264)"), ("h264_videotoolbox", "Apple-Hardware (VideoToolbox)"),
            ("libx264", "x264 (Software)")]


def describe(st: dict) -> tuple[str, str]:
    """Kurzer Status für die Streams-Ansicht: (Text, Farbe)."""
    if not st or not st.get("enabled"):
        return "Aus – nur der Radio-Stream läuft", DIM
    if not st.get("url"):
        return "⚠ Ein, aber keine Server-Adresse eingetragen", WARN
    pic = st.get("picture") or "schwarz"
    bild = "Bild: schwarz (keine Bild-Quelle auf Sendung)" if pic == "schwarz" else f"Bild: {pic}"
    dev_err = next((f"{d}: {v['error']}" for d, v in (st.get("devices") or {}).items() if v.get("error")), "")
    if st.get("state") == "verbunden":
        mb = (st.get("bytes_sent") or 0) / 1e6
        since = st.get("connected_since")
        dur = f", seit {time.strftime('%H:%M', time.localtime(since))}" if since else ""
        txt = f"✓ sendet an {st['url']}{dur} · {st.get('size')} · {mb:.0f} MB · {bild}"
        return (txt + (f"\n⚠ {dev_err}" if dev_err else ""), WARN if dev_err else OK)
    if st.get("error"):
        return f"⚠ {st['error']}  ({st['url']})", ERR
    return f"verbinde mit {st['url']} …", DIM


class VideoDialog(_Dialog):
    def __init__(self, master, client, settings: dict, status: dict | None = None):
        super().__init__(master, "Video-Stream (Bild + Ton)")
        self.client = client
        st = status or {}
        s = settings
        self.v_on = tk.BooleanVar(value=bool(s.get("video.enabled")))
        self.v_url = tk.StringVar(value=s.get("video.url") or "")
        self.v_key = tk.StringVar()
        self.has_key = bool(st.get("key") or s.get("video.key_ref"))
        size = s.get("video.size") or "1280x720"
        self.v_size = tk.StringVar(value=next((lab for k, lab in SIZES if k == size), size))
        self.v_fps = tk.StringVar(value=str(s.get("video.fps") or 25))
        self.v_br = tk.StringVar(value=str(s.get("video.bitrate") or 2500))
        self.v_abr = tk.StringVar(value=str(s.get("video.audio_bitrate") or 160))
        self.v_delay = tk.StringVar(value=str(s.get("video.audio_delay_ms") or 0))
        enc = s.get("video.encoder") or "auto"
        self.v_enc = tk.StringVar(value=next((lab for k, lab in ENCODERS if k == enc), ENCODERS[0][1]))
        label(self, "Sendet das Programm als Video an deinen eigenen Server (z. B. Owncast, MediaMTX, nginx-rtmp). "
                    "Der Radio-Stream läuft daneben weiter. Ton = Programm. Bild = die Quelle auf Sendung, wenn bei "
                    "ihr ein Bild-Gerät eingetragen ist (Quellen… → Soundkarte → „Bild“), sonst schwarz.",
              fg=DIM, font=F(9), wraplength=460, justify="left").grid(row=0, column=0, columnspan=3, sticky="w",
                                                                       pady=(0, 8))
        self._row(1, "", ttk.Checkbutton(self, text="eingeschaltet", variable=self.v_on))
        self._row(2, "Server-Adresse:", ttk.Entry(self, textvariable=self.v_url, width=46))
        label(self, "z. B. rtmp://mein-server.de/live  ·  rtmps://… (verschlüsselt)", fg=DIM, font=F(8),
              justify="left").grid(row=3, column=1, columnspan=2, sticky="w")
        self._row(4, "Stream-Schlüssel:", ttk.Entry(self, textvariable=self.v_key, show="•", width=30),
                  "gespeichert" if self.has_key else "falls der Server einen will")
        label(self, "Wird an die Adresse angehängt und im Schlüsselbund abgelegt. Leer lassen = unverändert.",
              fg=DIM, font=F(8), wraplength=460, justify="left").grid(row=5, column=1, columnspan=2, sticky="w")
        self.v_del = tk.BooleanVar(value=False)
        if self.has_key:
            self._row(6, "", ttk.Checkbutton(self, text="gespeicherten Schlüssel löschen", variable=self.v_del))
        self._row(7, "Bildgröße:", ttk.Combobox(self, textvariable=self.v_size, state="readonly", width=24,
                                                values=[lab for _, lab in SIZES]))
        self._row(8, "Bilder/s:", ttk.Combobox(self, textvariable=self.v_fps, state="readonly", width=6, values=FPS),
                  "Dante AV in Europa meist 25 oder 50")
        self._row(9, "Video-Bitrate (kbit/s):", ttk.Entry(self, textvariable=self.v_br, width=8),
                  "720p: 2500–4000, 1080p: 4500–6000")
        self._row(10, "Ton-Bitrate (kbit/s):", ttk.Entry(self, textvariable=self.v_abr, width=8), "AAC, z. B. 160")
        self._row(11, "Encoder:", ttk.Combobox(self, textvariable=self.v_enc, state="readonly", width=40,
                                               values=[lab for _, lab in ENCODERS]))
        self._row(12, "Ton verzögern (ms):", ttk.Entry(self, textvariable=self.v_delay, width=8),
                  "Bild kommt später? z. B. 80. Negativ = Bild verzögern")
        self.lbl_msg = label(self, "", fg=ERR, font=F(9), wraplength=460, justify="left")
        self.lbl_msg.grid(row=13, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self._buttons(14)

    def _store(self) -> bool:
        try:
            br, abr = int(self.v_br.get()), int(self.v_abr.get())
            delay = int(self.v_delay.get().replace("−", "-") or 0)
        except ValueError:
            self.lbl_msg.config(text="Bitraten und Verzögerung müssen ganze Zahlen sein.")
            return False
        size = next((k for k, lab in SIZES if lab == self.v_size.get()), self.v_size.get())
        enc = next(k for k, lab in ENCODERS if lab == self.v_enc.get())
        try:
            if self.v_key.get().strip():
                self.client.put("/video/key", {"key": self.v_key.get().strip()})
                self.v_key.set("")
            elif self.v_del.get():
                self.client.put("/video/key", {"key": ""})
            self.client.patch("/settings", {"video.enabled": self.v_on.get(), "video.url": self.v_url.get().strip(),
                                            "video.size": size, "video.fps": int(self.v_fps.get()),
                                            "video.bitrate": br, "video.audio_bitrate": abr, "video.encoder": enc,
                                            "video.audio_delay_ms": delay})
        except ClientError as e:
            self.lbl_msg.config(text=e.detail or e.code)
            return False
        return True

    def _save(self):
        if self._store():
            self.result = True
            self.destroy()
