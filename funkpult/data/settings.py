"""Einstellungen mit Standardwerten und Typprüfung. Gespeichert sofort in der Datenbank (C4)."""

from __future__ import annotations

import json
import threading
from typing import Any

from funkpult.data.db import Database, now_iso

# Schlüssel -> (Standardwert, Typ, Beschreibung)
DEFAULTS: dict[str, tuple[Any, type, str]] = {
    "audio.device": ("", str, "Name des Ausgabegeräts ('' = Standard, '(kein Gerät)' = nur Streaming)"),
    "audio.samplerate": (44100, int, "Samplerate des Sendekerns"),
    "audio.volume": (100, int, "Lautstärke 0–100"),
    "audio.monitor_device": ("", str, "Mithör-Ausgang ('' = aus)"),
    "audio.monitor_volume": (80, int, "Mithör-Pegel 0–100"),
    "playback.crossfade": (3.0, float, "Überblendung in Sekunden (0 = lückenlos)"),
    "playback.loop": (True, bool, "Playlist endlos wiederholen"),
    "playback.mode": ("auto", str, "auto = Automatik, manual = Ereignisse nur sammeln"),
    "playback.active_playlist": ("", str, "ID der Sende-Playlist"),
    "audio.limiter": (True, bool, "Schutz-Limiter am Ausgang (verhindert Übersteuerung)"),
    "loudness.enabled": (False, bool, "Lautheitsangleichung (EBU R128) einschalten"),
    "loudness.target_lufs": (-16.0, float, "Ziel-Lautheit in LUFS"),
    "loudness.include_jingles": (True, bool, "Auch Jingles/Station-IDs angleichen"),
    "library.scan_interval_min": (10, int, "Bibliothek alle X Minuten abgleichen"),
    "scheduler.enabled": (True, bool, "Zeitplan eingeschaltet"),
    "scheduler.off_until": ("", str, "Zeitplan bis zu diesem Zeitpunkt aus (ISO), '' = dauerhaft"),
    "scheduler.disabled_groups": ([], list, "Ausgeschaltete Ereignisgruppen"),
    "generator.autofill_preset": ("", str, "Preset zum automatischen Nachfüllen ('' = aus)"),
    "generator.autofill_min": (20, int, "Nachfüllen, wenn die Playlist nur noch so viele Minuten reicht"),
    "generator.autofill_amount_min": (60, int, "So viele Minuten werden jeweils nachgefüllt"),
    "nowplaying.file": ("", str, "Titel-Datei ('' = Standardpfad)"),
    "nowplaying.enabled": (True, bool, "Titel-Datei schreiben"),
    "webhook.enabled": (False, bool, "Titel bei jedem Wechsel per HTTP an eine Adresse schicken (Webhook)"),
    "webhook.url": ("", str, "Webhook-Adresse (http/https); bei GET mit Platzhaltern wie {display}"),
    "webhook.method": ("POST", str, "POST (JSON) oder GET (Platzhalter in der Adresse)"),
    "webhook.token_ref": ("", str, "Verweis auf das Webhook-Token im Schlüsselbund (wird nie im Klartext gespeichert)"),
    "silence.enabled": (True, bool, "Stille-Erkennung aktiv"),
    "silence.threshold_db": (-50.0, float, "Schwelle in dBFS"),
    "silence.seconds": (20.0, float, "Dauer bis zur Reaktion"),
    "emergency.folder": ("", str, "Ordner mit Notfall-Musik"),
    "api.network_enabled": (False, bool, "Schnittstelle auch im Netzwerk erreichbar"),
    "api.port": (8737, int, "Port der Steuer-Schnittstelle"),
    "core.autostart": (True, bool, "Sendekern bei der Anmeldung starten"),
    "video.enabled": (False, bool, "Video-Stream (Bild + Ton) an einen eigenen Server senden"),
    "video.url": ("", str, "Server-Adresse für den Video-Stream (rtmp://, rtmps:// oder srt://)"),
    "video.key_ref": ("", str, "Verweis auf den Stream-Schlüssel im Schlüsselbund (wird nie im Klartext gespeichert)"),
    "video.size": ("1280x720", str, "Bildgröße des Video-Streams, z. B. 1280x720 oder 1920x1080"),
    "video.fps": (25, int, "Bilder pro Sekunde (25, 30, 50 oder 60)"),
    "video.bitrate": (2500, int, "Video-Bitrate in kbit/s"),
    "video.audio_bitrate": (160, int, "Ton-Bitrate des Video-Streams in kbit/s (AAC)"),
    "video.encoder": ("auto", str, "auto (Apple-Hardware, sonst x264), h264_videotoolbox oder libx264"),
    "video.audio_delay_ms": (0, int, "Ton gegenüber dem Bild verzögern in ms (negativ = Bild verzögern), −1000 bis 1000"),
    "archive.enabled": (False, bool, "Programm mitschneiden (stündliche MP3-Dateien)"),
    "archive.folder": ("", str, "Ordner für den Mitschnitt ('' = Musik/Funkpult Mitschnitt)"),
    "archive.bitrate": (128, int, "Bitrate des Mitschnitts in kbit/s"),
    "archive.keep_days": (30, int, "Mitschnitte nach X Tagen löschen (0 = nie)"),
    "audit.keep_days": (365, int, "Änderungsprotokoll nach X Tagen löschen (0 = nie)"),
    "users.session_hours": (12.0, float, "Anmeldung gilt so viele Stunden ohne Bedienung"),
    "ui.autologout_min": (0, int, "Oberfläche meldet nach X Minuten ohne Bedienung ab (0 = nie)"),
    "ui.wizard_done": (False, bool, "Erststart-Assistent wurde abgeschlossen oder übersprungen"),
    "ui.geometry": ("1180x820", str, "Fenstergröße"),
    "ui.import_report_shown": (False, bool, "Hinweis zur Datenübernahme wurde gezeigt"),
}


class SettingsError(ValueError):
    pass


class Settings:
    def __init__(self, db: Database):
        self.db = db
        self._cache: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.revision = 0
        for row in db.query("SELECT key, value FROM settings"):
            try:
                self._cache[row["key"]] = json.loads(row["value"])
            except ValueError:
                pass

    def get(self, key: str) -> Any:
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        if key in DEFAULTS:
            return DEFAULTS[key][0]
        raise KeyError(key)

    def all(self) -> dict[str, Any]:
        out = {k: v[0] for k, v in DEFAULTS.items()}
        with self._lock:
            out.update({k: v for k, v in self._cache.items() if k in DEFAULTS})
        return out

    @staticmethod
    def coerce(key: str, value: Any) -> Any:
        if key not in DEFAULTS:
            raise SettingsError(f"Unbekannte Einstellung: {key}")
        typ = DEFAULTS[key][1]
        try:
            if typ is bool:
                if isinstance(value, str):
                    v = value.strip().lower()
                    if v in ("1", "true", "ja", "an", "on"):
                        return True
                    if v in ("0", "false", "nein", "aus", "off"):
                        return False
                    raise ValueError
                return bool(value)
            if typ is int:
                return int(float(value))
            if typ is float:
                return float(value)
            if typ is list:
                if isinstance(value, str):
                    value = [v.strip() for v in value.split(",") if v.strip()]
                if not isinstance(value, (list, tuple)):
                    raise ValueError
                return [str(v) for v in value]
            return str(value)
        except (TypeError, ValueError):
            raise SettingsError(f"Ungültiger Wert für {key}: {value!r}") from None

    def update(self, values: dict[str, Any], actor: str = "system") -> dict[str, Any]:
        clean = {k: self.coerce(k, v) for k, v in values.items()}
        if "playback.mode" in clean and clean["playback.mode"] not in ("auto", "manual"):
            raise SettingsError("playback.mode muss 'auto' oder 'manual' sein")
        if "webhook.method" in clean:
            clean["webhook.method"] = clean["webhook.method"].upper()
            if clean["webhook.method"] not in ("POST", "GET"):
                raise SettingsError("webhook.method muss POST oder GET sein")
        if "webhook.url" in clean:
            u = clean["webhook.url"].strip()
            if u and not u.lower().startswith(("http://", "https://")):
                raise SettingsError("Die Webhook-Adresse muss mit http:// oder https:// beginnen")
            clean["webhook.url"] = u
        if "video.url" in clean:
            u = clean["video.url"].strip()
            if u and not u.lower().startswith(("rtmp://", "rtmps://", "srt://")):
                raise SettingsError("Die Video-Server-Adresse muss mit rtmp://, rtmps:// oder srt:// beginnen")
            clean["video.url"] = u
        if "video.fps" in clean and clean["video.fps"] not in (25, 30, 50, 60):
            raise SettingsError("video.fps: 25, 30, 50 oder 60")
        if "video.size" in clean:
            from funkpult.core.video import VideoError, parse_size
            try:
                w, h = parse_size(clean["video.size"])
            except VideoError as e:
                raise SettingsError(str(e)) from None
            clean["video.size"] = f"{w}x{h}"
        if "video.bitrate" in clean:
            clean["video.bitrate"] = max(300, min(20000, clean["video.bitrate"]))
        if "video.audio_bitrate" in clean:
            clean["video.audio_bitrate"] = max(64, min(320, clean["video.audio_bitrate"]))
        if "video.audio_delay_ms" in clean:
            clean["video.audio_delay_ms"] = max(-1000, min(1000, clean["video.audio_delay_ms"]))
        if "video.encoder" in clean and clean["video.encoder"] not in ("auto", "h264_videotoolbox", "libx264"):
            raise SettingsError("video.encoder: auto, h264_videotoolbox oder libx264")
        if "audio.volume" in clean:
            clean["audio.volume"] = max(0, min(100, clean["audio.volume"]))
        if "audio.monitor_volume" in clean:
            clean["audio.monitor_volume"] = max(0, min(100, clean["audio.monitor_volume"]))
        if "playback.crossfade" in clean:
            clean["playback.crossfade"] = max(0.0, min(15.0, clean["playback.crossfade"]))
        ts = now_iso()
        with self.db.tx() as c:
            for k, v in clean.items():
                c.execute("INSERT INTO settings(key, value, updated_at) VALUES (?,?,?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                          (k, json.dumps(v, ensure_ascii=False), ts))
        with self._lock:
            self._cache.update(clean)
            self.revision += 1
        if actor != "system":
            self.db.audit(actor, "settings.update", "settings", "", clean)
        return clean
