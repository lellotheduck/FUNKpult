# Funkpult-Neuaufbau – Phase 1: Analyse

Stand: 02.12.2026 · Branch `neuaufbau` · Hauptquelle: „RadioBOSS (DJSoft) – Analyse & Bauplan für eine Neuentwicklung“ (PDF, 182 Seiten, 42 Kapitel)

## 0. Einordnung

- **Das PDF** beschreibt **RadioBOSS** (Windows-Radioautomation von DJSoft, 199–299 USD) und leitet daraus einen
  Bauplan für eine Neuentwicklung ab (Kap. 34–40).
- **Die bestehende App** ist **Funkpult** (dieses Repository, Version 1.0.4): ein schlanker Mac-Player, der
  RadioBOSS zum Vorbild hat.
- Das PDF ist also die Funktions- und Schwachstellenquelle für das *Vorbild*. Für den Neuaufbau heißt das:
  Funkpult soll die guten Ideen von RadioBOSS übernehmen, dessen Schwachstellen vermeiden und von der
  Konkurrenz lernen.

**So habe ich das PDF gelesen:**
- Vollständig gelesen: Kap. 1–5, 22–27 und 30–38, 40, 42.
- Aus Kap. 6–21: die Abschnitte „Grenzen“, „Schwächen“ und „Empfehlung/Nachbau“ sowie die Funktionsliste.
- Nur überflogen: Kap. 28 (Bedienungsanleitung), 39 (Testkonzept) und 41 (Quellen).

## 1. Zweck

| | RadioBOSS (laut PDF) | Funkpult heute (laut Code) |
|---|---|---|
| Zweck | Sendebetrieb rund um die Uhr ohne Moderator, für UKW- und Internetradio sowie Geschäftsbeschallung | Audiodateien in fester Reihenfolge abspielen, mit stündlichem Jingle; die Ausgabe geht über BlackHole/Loopback an BUTT, das an den Streamingserver sendet |
| Plattform | nur Windows | macOS (läuft auch unter Windows/Linux, dort aber ungetestet) |
| Kernidee | Playlist mit typisierten Einträgen, Scheduler als Taktgeber, Generator, Werbeplaner | eine Playlist und ein Zeitplan für einen Jingle |

## 2. Funktionen (RadioBOSS laut PDF Kap. 5 im Vergleich zu Funkpult)

| Bereich | Funktion (RadioBOSS) | Funkpult heute |
|---|---|---|
| Player | Playlist, Transport, OnAir-/Next-Anzeige | ✅ Playlist, Play/Pause/Stop/Vor/Zurück, „Jetzt läuft“/„Als Nächstes“ |
| Player | Crossfade mit Prioritätsregeln, Segue-Editor | ⚠️ Crossfade (eine feste Dauer) und lückenlos; kein Segue-Editor |
| Player | Container, Stundenmarker, Warteschlange, Track Lists | ❌ |
| Player | Streams/Podcasts als Playlist-Eintrag | ❌ |
| Bibliothek | Titeldatenbank, Suche, Tags, Marker (Cue/Intro/Outro) | ❌ (nur Tags lesen) |
| Bibliothek | Normalisierung (EBU R128), BPM, Stille-Erkennung | ❌ |
| Bibliothek | Playcount, Last Played | ❌ |
| Generator | Regelbasierte Playlist (Kategorien, Rotation, Wiederholungsschutz, Dayparting) | ❌ |
| Scheduler | Zeitgesteuerte Ereignisse (Datei/Playlist/Befehl), Einfügemodi, Sweeper, DTMF | ⚠️ genau **ein** Jingle-Ereignis mit Intervall, „genau zur Uhrzeit“ oder „nach dem Titel“, Fade, Fortsetzen |
| Werbung | Werbeplaner mit Blöcken und Raster | ❌ |
| Audio | Ausgabegerät, Fades, DSP/VST, EQ/Kompressor | ⚠️ Ausgabegerät, Mithör-Ausgang, Lautstärke; keine Effekte |
| Audio | Mikrofon/Line-In, Ducking, PFL (Vorhören) | ❌ (der Mithör-Ausgang hört nur das Programm, ist kein PFL) |
| Moderation | Voice Tracking, Auto-Intro, Zeit-/Wetteransage, Sprachausgabe (TTS) | ❌ |
| Cart/Jingles | Cart Wall, AUX-Player, Jingle-Menü | ❌ (nur der Zeitplan-Jingle) |
| Streaming | eingebaute Encoder (MP3/AAC/Opus …), Icecast/Shoutcast/RTMP, Archiv, Relay | ❌ (läuft über BUTT) |
| Metadaten | Titel an den Server, Now Playing per Datei/HTTP/FTP | ⚠️ nur `nowplaying.txt` (BUTT liest die Datei) |
| Reporting | Sendeprotokoll, Report Generator | ❌ |
| API | HTTP-Fernsteuerung | ❌ |
| Hörerwünsche | Wunschsystem über die API | ❌ |
| Ausfallschutz | Silence Detector, Neustart nach Absturz, Autostart | ❌ (nur: der Ausgabestream läuft immer weiter) |
| Weitere | Benutzerkonten, Profile, Backup | ❌ |
| Bedienung | Ablagefeld per Drag & Drop, Formate per ffmpeg, Ruhezustand verhindern | ✅ (eigene Funkpult-Stärken) |
| Verteilung | Installer | ✅ DMG über GitHub Actions (nicht notarisiert) |

## 3. Schwachstellen laut PDF (Kap. 33, Belege in Kap. 22–32)

| Nr. | Schwachstelle (steht im PDF) | Priorität im PDF | Betrifft Funkpult heute? |
|---|---|---|---|
| S1 | Nur Windows | Muss | **Nein:** Funkpult läuft auf macOS |
| S2 | Keine eingebaute Web-Oberfläche | Muss | Ja, es gibt keine Fernbedienung |
| S3 | API-Passwort steht in der URL, veraltetes TLS, `cmd` startet Programme | Muss | Entfällt, es gibt keine API (wird aber relevant, sobald eine dazukommt) |
| S4 | Zusatzinfos hängen am Dateipfad; Historie geht beim Umbenennen verloren | Muss | Ja: die Playlist speichert reine Pfade, es gibt noch keine Historie |
| S5 | Daten an vielen Orten, Formate undokumentiert | Muss | Teilweise: nur eine JSON-Datei, aber ohne Version und ohne Backup |
| S6 | Hänger und Absturzschleifen nach Updates | Muss | Risiko vorhanden: kein Wiederanlauf, kein sicherer Modus |
| S7 | Ablage der Passwörter nicht dokumentiert | Muss | Entfällt (noch keine Zugangsdaten); relevant bei eigenem Streaming |
| S8 | Generator und Reports als getrennte Programme (Medienbruch) | Soll | Entfällt, beides fehlt noch |
| S9 | Plugins nur Winamp/VST, nicht isoliert | Soll | Entfällt, keine Plugins |
| S10 | Hörerwünsche nur über API-Skripte, feste IP nötig | Soll | Fehlt |
| S11 | Teamarbeit über Standorte nur punktuell | Soll | Fehlt |
| S12 | Barrierefreiheit unklar | Soll | Ja: Tk unterstützt VoiceOver kaum |
| S13 | Kein Assistent für den ersten Start | Soll | Ja: BlackHole/BUTT-Einrichtung nur per README |
| S14 | Zertifikate werden von Hand kopiert | Soll | Entfällt |
| S15 | Keine Datenschutzerklärung für die Software | Soll | Entfällt, solange es keine Netzfunktionen gibt |

**Stärken, die erhalten bleiben sollen** (PDF 33.2): alles in einem Programm, tiefe Automatisierung,
Rotationsregeln, Ausfallschutz, niedriger Preis und guter Support.
**Anwender-Lehren** (PDF 32.5): Updates absichern, eingebaute Diagnose, Absturzschleifen verhindern,
Web-Fernbedienung und Hörerwünsche gleich mitliefern.

## 4. Konkurrenz laut PDF (Kap. 31)

| Segment | Produkte |
|---|---|
| Kostenlos (Desktop) | RadioDJ, ZaraRadio, PlayIt Live (Kern kostenlos, Module kostenpflichtig) |
| Günstige Kauflizenz | SAM Broadcaster Pro, StationPlaylist, ProppFrexx ONAIR |
| Teure Kauflizenz | mAirList, NextKast OnAir, Myriad 6 |
| Quelloffen (Server, Linux) | AzuraCast, LibreTime, Rivendell |
| Gehostet / Abo | Radio.co, Airtime Pro, RadioBOSS Cloud |

**Laut PDF lösen andere besser:**
- Bedienung im Browser: PlayIt Live, Myriad Anywhere, AzuraCast, LibreTime
- Linux: AzuraCast, LibreTime, Rivendell
- Steuerung von Mischpulten: mAirList
- Lizenz für mehrere Rechner: StationPlaylist, NextKast
- Komplette Planung in einem Programm: NextKast
- Eigene Hörer-Apps: Radio.co

**Wichtig für uns:** Alle Desktop-Konkurrenten laufen nur unter Windows. Unter macOS gibt es laut PDF
(33.3) keine vergleichbare Desktop-Lösung in dieser Preisklasse.

## 5. Schwachstellen, die ich im Code sehe (nicht aus dem PDF)

| Nr. | Bereich | Befund (sehe ich im Code) | Folge |
|---|---|---|---|
| C1 | Architektur | `funkpult.py` hat 1.419 Zeilen und mischt Oberfläche, Playlist-Logik, Zeitplan und Speichern | schwer wartbar, kaum testbar |
| C2 | Zuverlässigkeit | Zeitplan, Vorladen und Jingle-Auslösung laufen im 50-ms-Takt der Tk-Oberfläche; `engine.play()` blockiert die Oberfläche bis zu 1 s (`wait_ready`) | wenn die Oberfläche hängt, kommen Jingles zu spät; die Sendung hängt an der Oberfläche |
| C3 | Audio/Echtzeit | Der Audio-Callback in Python teilt sich eine Sperre (`RLock`) mit dem Oberflächen-Thread und reserviert in jedem Block neuen Speicher | Aussetzer-Risiko bei Last oder Garbage Collection – das Gegenteil von PDF Kap. 37.2 |
| C4 | Datenhaltung | `config.json` wird **nur beim Beenden** gespeichert, nicht atomar; eine beschädigte Datei wird still ignoriert (`except: return`) | Absturz oder Stromausfall: Änderungen sind weg; bei kaputter Datei startet Funkpult ohne Warnung mit leerer Playlist |
| C5 | Ausfallschutz | Kein Wiederanlauf: nach einem Absturz gibt es weder Autostart noch Fortsetzung an der alten Stelle | Sendeausfall bis zum manuellen Eingriff |
| C6 | Daten | Titel werden nur über den Pfad erkannt; kein Sendeprotokoll, kein Playcount | keine Wiederholungsregeln möglich, keine GEMA-Meldung |
| C7 | Klang | Keine Lautheitsangleichung | Pegelsprünge zwischen Titeln |
| C8 | Ausfallschutz | Keine Stille- oder Ausfallerkennung | Sendeloch bleibt unbemerkt |
| C9 | Audio | Der Mithör-Ausgang gleicht Takt-Drift aus, indem er ganze Blöcke verwirft | gelegentliche Knackser beim Mithören |
| C10 | Wartbarkeit | Die Jingle-Ablaufsteuerung besteht aus Text-Zuständen (`idle/waiting/fading/jingle`) quer im GUI-Code und kennt nur einen Jingle | jede weitere Planungsfunktion wird schnell fehleranfällig |
| C11 | Diagnose | 16 stille `except Exception`, keine Logdatei | Fehler verschwinden spurlos; Support aus der Ferne ist nicht möglich |
| C12 | Qualität | Keine automatischen Tests (nur `--selftest`), die Tk-Oberfläche ist schwer testbar | Regressionen fallen erst im Sendebetrieb auf |
| C13 | Verteilung | DMG nicht signiert/notarisiert | Gatekeeper-Hürde („Dennoch öffnen“) |
| C14 | Performance | Ein ffmpeg-Prozess pro Titel und pro Spulvorgang; die Dauer kommt aus den Tags statt aus der dekodierten Länge | Crossfade-Zeitpunkt kann abweichen; Spulen dauert spürbar |
| C15 | Pflege | Windows-Skripte sind vorhanden, aber nie getestet | toter Code oder falsche Erwartungen |

**Was gut ist und bleiben soll:**
- Der Ausgabestream läuft durchgehend, BUTT verliert die Quelle also nie.
- Lückenlose Übergänge und Crossfade.
- Die Jingle-Logik („nach dem Titel“, „Max. warten“, Fortsetzen an der Stelle).
- Das Ablagefeld, alle Formate über ffmpeg, die Titel-Datei für BUTT.
- DMG automatisch über CI mit Selbsttest.

## 6. Bestehende Daten (für die Übernahme)

Ort: `~/Library/Application Support/Funkpult/config.json`

| Inhalt | Felder |
|---|---|
| Playlist | `playlist`: Liste von Dateipfaden in Reihenfolge |
| Audio | `device`, `samplerate`, `volume`, `monitor`, `monitor_volume` |
| Wiedergabe | `crossfade`, `loop` |
| Titel-Datei | `nowplaying_file` (Standard: `~/Documents/Funkpult/nowplaying.txt`) |
| Jingle | `jingle.file`, `enabled`, `interval`, `minute`, `from`, `to`, `fade_out`, `fade_in`, `resume`, `when`, `max_wait` |
| Fenster | `geometry` |

Andere Daten speichert Funkpult nicht: kein Protokoll, keine Bibliothek. Die Übernahme ist deshalb überschaubar.
