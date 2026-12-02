# Etappenbericht E1 + E2

Stand: 02.12.2026 · Branch `neuaufbau` · Vorabversion unter *Releases* (`v2.0.0-vorab.*`)

## E1 – Robuster Kern (MVP)

| Punkt | Status | Nachweis |
|---|---|---|
| M1 Sendekern als eigener Prozess, Oberfläche als Client | ✅ | Kern läuft nach Schließen der Oberfläche weiter (manuell geprüft), CI startet den Kern der fertigen App einzeln |
| M2 Wiederanlauf am selben Titel und an derselben Stelle, sicherer Modus bei Absturzschleifen | ✅ | `test_recovery_after_kill`, `test_crash_loop_detection`, `test_recover_safe_mode_skips_suspect_title` |
| M3 SQLite, sofortiges Speichern, versionierte Migration mit Sicherung, tägliche Sicherung | ✅ | `test_data.py`, Migration v1→v2 mit Sicherung |
| M12 Direktes Streaming an Icecast und Shoutcast v1/v2, MP3/AAC/Opus/Ogg, Wiederverbindung, Titel | ✅ | `test_streaming.py` gegen einen nachgebauten Server; Selbsttest der App |
| M15 Sendeprotokoll mit CSV-Export | ✅ | `test_playlist_play_history_and_streaming` |
| M16 Logdatei, Stille-Erkennung, Notfall-Musik | ✅ | `test_silence_skips_to_next` |
| M18 Datenübernahme aus 1.0.x | ✅ | `test_import_v1`, Selbsttest |
| M19 Modus Automatik/Manuell | ✅ | `test_manual_mode_queues_events` |
| M20 Steuer-Schnittstelle (Token im Header, Rechte, Sperre, lokal/Netz) | ✅ | `test_health_and_auth`, `test_scoped_tokens` |

**Unterwegs gefundene und behobene echte Fehler:**
- ffmpeg puffert bei Pipe-Eingabe bis zu 14 s, bevor es sendet → abgeschaltet.
- Ein Termin innerhalb der Ausblendzeit wurde ausgelassen → löst jetzt sofort aus.
- Die Stille-Erkennung maß mit der Systemuhr → misst jetzt mit der Sendeuhr.
- Ein hängender Audiotreiber konnte den Kernstart blockieren → jetzt mit Zeitlimit und Ersatztakt.
- **Die Schnittstelle brauchte auf Macs bis zu 35 s zum Start (DNS-Abfrage)** → gefunden über die neue Startdiagnose, abgeschaltet, CI prüft „Start < 15 s“.

## E2 – Musikbibliothek

| Punkt | Status | Nachweis |
|---|---|---|
| M4 Titel-ID unabhängig vom Pfad (Fingerabdruck der Audiodaten ohne Tags) | ✅ | `test_scan_new_moved_missing`: Umbenennen + Verschieben + neuer Tag → gleiche ID, Zähler und Playlist bleiben |
| M5 Bibliothek: Ordner, Abgleich alle 10 Min., Suche, Filter, Dateitypen, Abspielzähler | ✅ | `test_library.py`, `test_library_api_end_to_end` |
| M6 Voranalyse: echte Dauer, Cue-In/Out, Mix-Punkt, EBU-R128-Lautheit, True Peak | ✅ | `test_analysis.py` (12 dB Unterschied → 12 LU gemessen) |
| M7 Lautheitsangleichung (optional) + Schutz-Limiter | ✅ | `test_loudness_normalisation`, `test_limiter_prevents_clipping` |
| M8 Playlist-Eintragstypen | ✅ teilweise | Kommentar und Zufallstitel (Track List) fertig; Zeitmarke kommt in E3, Stream/Eingang in E5 |
| S-4 Kein Crossfade für Jingles, Station-IDs, Sweeper, Werbung, Nachrichten | ✅ | `test_no_xfade_for_jingles` |

**Übergänge:** Titel starten nach der Anfangsstille und enden vor der Schlussstille. Die Lücke beträgt unter 30 ms (`test_cue_points_skip_silence`). Die Überblendung beginnt am Ausklang oder spätestens „Crossfade“ Sekunden vor dem Ende.

## Testumfang
- 60 automatische Tests unter Linux und macOS (Apple Silicon und Intel).
- Selbsttest der fertigen App: Encoder, Formate, Schlüsselbund, Datenübernahme, Sendeablauf mit Stream, Bibliothek, Analyse, Umbenennen.
- Der Kernprozess der fertigen App wird in CI einzeln gestartet, angesprochen und sauber beendet.

## Noch NICHT geprüft (nur auf deinem Mac möglich)
- Ton über eine echte Soundkarte bzw. BlackHole; Senden an deinen echten Icecast-Server.
- Start über launchd bei der Anmeldung (CI startet den Kern ohne launchd) und das Verhalten von Gatekeeper beim Kernstart.
- Große Bibliotheken: Der erste Abgleich vieler tausend Titel dauert, die Analyse läuft danach im Hintergrund weiter.

## Bekannte Grenzen
- Bei Ogg/Opus-Streams überträgt Icecast keine Titel über die Admin-Schnittstelle (Protokollgrenze). MP3/AAC sind nicht betroffen.
- Shoutcast verlangt das Passwort beim Titel-Update in der Adresse (Protokollvorgabe, nur zum eigenen Server).
- Ordner werden alle 10 Minuten abgeglichen, nicht sekundengenau überwacht.
- Die Tk-Oberfläche unterstützt VoiceOver nur eingeschränkt (S12).

## Als Nächstes: E3 – Scheduler wie RadioBOSS und Zeitmarken
- Ereignisse mit Uhrzeitlisten, Minutenlisten, Wochentagen, Wochen im Monat, „alle X Minuten“ und Ablaufdatum
- Aktionen: Datei, Playlist, Zufallsordner, Befehl, Generator
- 5 Einfügepositionen, Datumsplatzhalter
- Tagesübersicht mit Konfliktwarnung, Nachholen, Sommerzeit-Tests
- Zeitmarken hart/weich in der Playlist, Sweeper vor Ereignissen
