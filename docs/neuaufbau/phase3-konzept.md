# Funkpult-Neuaufbau – Phase 3: Neukonzept und Umsetzungsplan

Stand: 02.12.2026 · Status: **freigegeben am 02.12.2026 mit Änderungen** (siehe Abschnitt 6)

## 1. Zielbild

Funkpult wird zu einer vollwertigen Radioautomation für **einen Mac**, die **unbeaufsichtigt rund um die Uhr** sendet.
Ein eigener **Sendekern** im Hintergrund spielt, plant und streamt **direkt an Icecast und weitere Plattformen**.
Die Oberfläche ist nur das Bedienpult: Schließen oder Absturz der Oberfläche unterbricht die Sendung nicht.

Der Sendekern übernimmt von RadioBOSS:
- die Musikbibliothek
- den Generator mit Rotation und Wiederholungsschutz
- den Scheduler, ergänzt um **harte und weiche Zeitmarken**

Neu dazu kommen eine Cart Wall, ein Soundkarten-Eingang als Live-Quelle, eine optionale Lautheitsangleichung und
ein lückenloses Sendeprotokoll.

Mehrere Personen bedienen das Programm mit eigenem Zugang. Alle Daten liegen in einem Ordner, werden
automatisch gesichert, und die Daten der bisherigen Version werden beim ersten Start übernommen.

## 2. Funktionsliste (MoSCoW)

Kürzel:
- **S1–S15:** Schwachstellen aus dem PDF (Kap. 33)
- **C1–C15:** Schwachstellen, die ich im Code sehe (Phase 1)
- **K1–K16:** Konkurrenz-Ideen (Phase 2)
- **W:** ausdrücklich von dir gewünscht

### Must – gehört in die erste vollständige Version

| Nr. | Funktion | Behebt / greift auf |
|---|---|---|
| M1 | **Sendekern als eigener Hintergrundprozess**, Oberfläche als Client über eine lokale, abgesicherte Schnittstelle (nur dieser Mac, Zugangstoken) | S6, C2, C3; PDF 34.2 „Kern ohne Oberfläche“ |
| M2 | **Wiederanlauf**: Autostart bei der Anmeldung, Neustart durch macOS (launchd) nach einem Absturz, Fortsetzung am gemerkten Titel und an der gemerkten Stelle; nach 3 Abstürzen in 10 Min. **sicherer Modus** mit Notfall-Playlist | S6, C5; PDF 32.5 |
| M3 | **Datenhaltung**: ein Datenordner, SQLite-Datenbank (absturzsicher, WAL), Änderungen sofort gespeichert, versionierte Datenbank-Updates mit Sicherung vorher, tägliche automatische Sicherung (14 Tage) | S5, C4; PDF 24.8 |
| M4 | **Titel-ID unabhängig vom Pfad** (Inhalts-Hash): Umbenennen oder Verschieben behält Zähler und Einstellungen | S4, C6 |
| M5 | **Musikbibliothek**: Ordner überwachen, Tags lesen, Suche und Filter, **Dateitypen** (Musik, Jingle, Station-ID, Sweeper, Werbung, Nachrichten), Abspielzähler und „zuletzt gespielt“ | W (RadioBOSS übernehmen), PDF Kap. 7 |
| M6 | **Voranalyse** jedes Titels im Hintergrund: echte Dauer, Stille am Anfang und Ende → Cue- und Mix-Punkte, Lautheit (EBU R128) | K5, C14 |
| M7 | **Lautheitsangleichung als Option** (Ziel z. B. −16 LUFS, pro Dateityp abschaltbar) plus Schutz-Limiter | W, C7, K7 |
| M8 | **Playlist mit typisierten Einträgen**: Titel, Kommentar, **Zeitmarke**, Befehl, Stream-URL, Soundkarten-Eingang, Track List (Platzhalter „zufällig aus Ordner/Kategorie“). Der heutige Modus „Dateien reinziehen, in Reihenfolge spielen“ und das Ablagefeld **bleiben** | PDF 8.12 (statt Kennungen im Dateinamen), Bestand |
| M9 | **Zeitmarken** in der Playlist: **hart** (zur Uhrzeit ausblenden und an der Marke weiter), **weich** (laufenden Titel zu Ende, dann springen); optional: Titel, die nicht mehr passen, überspringen, oder die Lücke mit Sweepern füllen | W, K2; behebt die RadioBOSS-Lücke „Titel laufen über die Stundenmarke“ |
| M10 | **Scheduler wie RadioBOSS**: Ereignisse mit Auslöser (Datum, Uhrzeiten, Minutenlisten, Wochentage, Wochen im Monat, „alle X Min.“, Ablaufdatum), Aktionen (Datei, Playlist, zufällig aus Ordner, Stream, Eingang, Befehl, Generator), **5 Einfügepositionen**, geplante oder normale Titel, „ohne Warten“ / „nach Titelende“ / „Ende zur Startzeit“, maximale Wartezeit, Pause oder Overlay, Bedingungen, **Datumsplatzhalter** (`news_?yyyy?mm?dd_?hh.mp3`), Gruppen und Farben, Tagesübersicht mit **Konfliktwarnung**, **Nachholen** verpasster Ereignisse, korrekte **Sommerzeit** | W, K1; PDF 10.12; ersetzt C10 |
| M11 | **Generator wie RadioBOSS** als Ansicht im Hauptprogramm: Kategorien, Rotation, Filter, Priorität, Wiederholungsschutz (Interpret, Titel, Album, „feat.“ getrennt), **Lockerung statt Zufallstitel**, Zieldauer, Presets, automatisch per Scheduler | W, K1, S8; PDF 9.8 |
| M12 | **Eingebautes Streaming**: Icecast und Shoutcast (v1/v2), Formate MP3, AAC, Opus, Ogg; **mehrere Ziele gleichzeitig**, automatische Wiederverbindung, Titel-Metadaten; Passwörter im **macOS-Schlüsselbund** | W, K4, S7 |
| M13 | **Quellen mit Prioritätenliste**. Quellen: *Sendeplan* (Playlist/Automatik), beliebig viele *Soundkarten-Eingänge*, *Stream-Relays* (MP3/AAC/Ogg-URL) und weitere. Jede Quelle ist an/aus und meldet „bereit“ (Pegel über Schwelle, Verbindung steht oder manuell). **Auf Sendung geht die höchste Quelle, die an und bereit ist**, umgeschaltet wird mit Überblendung. Der Sendeplan hat typischerweise die niedrigste Priorität und dient als Rückfallebene. Reihenfolge und Schalter lassen sich per Oberfläche, Scheduler und Schnittstelle ändern | W (Antwort 3), K4; Idee: Fallback-Kette in AzuraCast/Liquidsoap, „Priority over the relay“ in RadioBOSS |
| M14 | **Cart Wall**: Seiten mit Tasten, Start sofort (vorgeladen), Modi „einmal/Schleife“, Tastenkürzel, Farben | W; PDF Kap. 14 |
| M15 | **Sendeprotokoll**: jeder gespielte Eintrag mit Soll- und Istzeit, Dauer und Quelle (Playlist/Ereignis/Cart/Live); nicht veränderbar; Export als CSV (z. B. für die GEMA mit ISRC/Komponist) | W; PDF 17.6 |
| M16 | **Ausfallschutz**: Stille-Erkennung auf dem Programm → Notfall-Playlist, Überwachung der Streams, **Logdatei**, Diagnose-Ansicht | C8, C11; PDF Kap. 20 |
| M17 | **Mehrere Bediener**: Benutzer mit Passwort/PIN und Rollen (Admin, Programmplanung, Moderation); Protokoll, wer was geändert hat | W (Frage 1), S11 (lokal) |
| M18 | **Datenübernahme** aus Funkpult 1.0.x (Playlist, Jingle-Zeitplan, Audio- und Streaming-Einstellungen) | Vorgabe |
| M19 | **Modus Automatik/Manuell** (fällige Ereignisse werden im Manuell-Modus gesammelt statt gestartet) | K8; RadioBOSS „Manual“ |
| M20 | **Steuer-Schnittstelle (REST, `/api/v1`)**: die Bedienung läuft primär am Mac; zusätzlich steuern externe Programme **Einstellungen, Quellenwahl/Prioritäten** und Wiedergabe. Token im Header (nie in der URL), Rechte je Token (lesen/steuern/einstellen), standardmäßig nur lokal, **Freigabe fürs Netzwerk als Schalter**, Fehlversuchssperre, Protokoll | W (Antwort 1), S3 (die RadioBOSS-Fehler vermeiden), K9 |

### Should – direkt danach

| Nr. | Funktion | Behebt / greift auf |
|---|---|---|
| S-1 | Dayparting (Titel nur zu bestimmten Stunden/Tagen) | RadioBOSS 9.5 |
| S-2 | Container (Gruppe als ein untrennbarer Eintrag, z. B. Werbeblock) | RadioBOSS 8.8 |
| S-3 | Sweeper vor Ereignissen (füllt den Rest statt hart abzuschneiden) | RadioBOSS 10.5 |
| S-4 | Crossfade-Regeln je Dateityp (z. B. Jingles ohne Überblendung) | RadioBOSS 8.4–8.6 |
| S-5 | Vorhören (PFL) auf dem Mithör-Ausgang für Bibliothek und Cart | RadioBOSS 12; verbessert C9 |
| S-7 | Mitschnitt des Programms (Stream-Archiv) mit Löschfrist | RadioBOSS 15 |
| S-8 | Erststart-Assistent: Ausgabe mit Testton, Musikordner, Stream mit Verbindungstest | S13 |
| S-9 | Export/Import des ganzen Senders als ZIP | S5; PDF 24.8 |
| S-10 | Now-Playing zusätzlich per HTTP-Webhook (Datei bleibt) | RadioBOSS 16 |

### Could – wenn Zeit bleibt

| Nr. | Funktion | Bemerkung |
|---|---|---|
| C-1 | **Fernbedienung im Browser** (eigene Web-Oberfläche auf Basis von M20) | S2, K9 – Schnittstelle kommt mit M20, eine Web-Oberfläche ist optional |
| C-2 | Zeitansage und Text-zu-Sprache (macOS-Stimme `say`) | RadioBOSS 13 |
| C-3 | Segue-Editor (Übergang zweier Titel von Hand einstellen) | RadioBOSS 8.7 |
| C-4 | Voice Tracking (Moderation vorproduzieren) | nicht gewünscht genannt |
| C-5 | Mikrofon über Musik mit automatischem Absenken (Ducking) | als Quellen-Option „über Sendeplan legen“ denkbar |
| C-6 | Podcast-Eintrag (neueste Folge laden) | RadioBOSS 8.11 |

### Won't – bewusst nicht

| Funktion | Begründung |
|---|---|
| Werbeplaner, Kampagnen | Ausdrücklich nicht gewünscht (Antwort 4) |
| YouTube/Twitch (RTMP) | Vorerst nicht vorsehen (Antwort 2) |
| Hörerwünsche | Ausdrücklich nicht gewünscht (K13) |
| Windows/Linux | „macOS reicht“; die ungetesteten Windows-Skripte werden entfernt (C15) |
| Plugins (VST/Winamp) | Absturzrisiko (S9), kein Bedarf (K14) |
| Integrierter Streaming-Server | RadioBOSS rät selbst ab (K15) |
| Video, DTMF, COM-Port, Mischpultsteuerung | Kein Bedarf für deinen Sender |
| Mehrplatz-Datenbank (PostgreSQL), Mehrsender | Ein Rechner, ein Sender (Frage 1) |
| Signierte/notarisierte App | Vorerst nicht gewünscht (Frage 8); jederzeit nachrüstbar |
| Kompletter Technikwechsel (Rust/Tauri oder Swift) | Siehe Abschnitt 4: vorerst nicht, Architektur bleibt aber dafür offen |

## 3. Wichtigste Abläufe: alt und neu

| Ablauf | Heute (1.0.4) | Neu |
|---|---|---|
| **Musik ins Programm** | Dateien ins Feld ziehen → wird in Reihenfolge gespielt | Bleibt möglich. Zusätzlich: Musikordner als Bibliothek, der **Generator** füllt die Playlist nach Rotation, der **Scheduler** lädt z. B. um 00:00 die Tagesplaylist |
| **Stündlicher Jingle** | Ein Jingle-Feld mit Intervall, „genau“ oder „nach Titel“ | Ein **Scheduler-Ereignis** „Jingle stündlich :00“ mit Einfügeregel; beliebig viele Ereignisse (Nachrichten, Sendungen …). Deine alte Einstellung wird **automatisch zu so einem Ereignis** |
| **Volle Stunde exakt treffen** | Nicht möglich | **Zeitmarke** 11:00 hart oder weich; die Playlist zeigt, wie viel Zeit bis zur Marke bleibt |
| **Senden** | Funkpult → BlackHole → BUTT → Icecast; der Titel kommt über eine Datei | Funkpult → **direkt** an Icecast und weitere Ziele, Titel automatisch. Der Audio-Ausgang (z. B. für BUTT) bleibt als Option |
| **Live mit Soundkarte** | Nicht möglich | Eingang wählen → „Live“ (Knopf, Ereignis oder Playlist-Eintrag) → Automatik pausiert → „Zurück“ mit Fade |
| **Jingle spontan** | Nicht möglich | Taste in der Cart Wall oder Tastenkürzel |
| **Absturz/Neustart** | Stille, bis jemand eingreift; Änderungen seit dem Start weg | Die Oberfläche kann abstürzen, ohne dass es still wird. Stürzt der Kern ab, startet macOS ihn in Sekunden neu: gleicher Titel, gleiche Stelle, Stream verbindet sich neu |
| **Nachweis** | Keiner | Sendeprotokoll ansehen, filtern, als CSV exportieren |
| **Mehrere Bediener** | Jeder bedient alles | Anmeldung, Rechte je Rolle, Änderungsprotokoll |

## 4. Architektur und Datenmodell

### 4.1 Technik-Stack: Prüfung

| Option | Vorteile | Nachteile | Bewertung |
|---|---|---|---|
| **Python (wie heute) + klare Trennung Kern/Oberfläche** | Bestehender, getesteter Code (Decoder, Crossfade, Jingle-Logik, DMG-Bau mit Selbsttest) wird weiterverwendet; schnell umsetzbar; von dir so gewünscht | Python ist für Echtzeit-Audio nur bedingt geeignet; die Tk-Oberfläche ist mit VoiceOver schwach (S12) | **Empfohlen für jetzt**, mit den Echtzeit-Regeln unten |
| Rust-Kern + Tauri-Web-Oberfläche (Empfehlung im PDF) | Sehr robust, Oberfläche auch im Browser | Kompletter Neubau; Monate statt Wochen, bis der heutige Stand wieder erreicht ist | Später möglich, nicht jetzt |
| Native Mac-App (Swift, AVAudioEngine) | Beste Mac-Integration, VoiceOver, Signierung | Ebenfalls kompletter Neubau; kein bestehender Code nutzbar | Später möglich, nicht jetzt |

**Entscheidung:** Python bleibt. Die Echtzeit-Probleme (C2, C3) kommen nicht von der Sprache allein, sondern vom
Aufbau, nämlich davon, dass die Sendung an der Oberfläche hängt. Diesen Aufbau ändern wir:
- Der Audio-Callback reserviert keinen Speicher und teilt keine Sperre mit anderen Teilen.
- Dekodieren und Kodieren laufen in eigenen Threads bzw. ffmpeg-Prozessen.
- Der Gerätepuffer ist großzügig (Playout braucht keine Studio-Latenz).

Weil der Kern über eine definierte Schnittstelle bedient wird, ließe sich später eine Web- oder Swift-Oberfläche
anschließen oder der Kern ersetzen, ohne den Rest neu zu schreiben.

### 4.2 Prozesse

```
┌────────────────────────── Mac ──────────────────────────┐
│  Funkpult.app                                            │
│   ├─ Oberfläche (Tk) ── lokale API (HTTP, Token) ──┐     │
│   │    darf jederzeit geschlossen werden           │     │
│   └─ Sendekern (läuft im Hintergrund, launchd) <───┘     │
│        ├─ Audio-Engine: Decks A/B, Cart, Overlay, Live,  │
│        │   Mischung, Lautheit, Limiter, Pegel            │
│        ├─ Planer: Playlist/Zeitleiste, Zeitmarken,       │
│        │   Scheduler, Generator                          │
│        ├─ Streaming-Worker je Ziel (ffmpeg → Icecast…)   │
│        ├─ Bibliothek: Ordnerwächter, Analyse (Hintergr.) │
│        ├─ Sendeprotokoll, Log, Sicherung                 │
│        └─ Journal: aktueller Titel + Position (1×/s)     │
│  launchd: startet den Kern bei Anmeldung und nach Absturz│
└──────────────────────────────────────────────────────────┘
          │ Audio-Gerät (optional, z. B. BlackHole/Lautsprecher)
          └─► Icecast / Shoutcast
```

**Regeln (aus PDF 34.2 und 37, angepasst):**
1. Die Sendung hängt nur am Kern.
2. Alles ist ein Befehl: Oberfläche, Scheduler, Cart Wall und Playlist-Befehle nutzen dieselbe Befehlsliste (K3).
3. Der Audio-Thread arbeitet nur mit vorbereiteten Puffern.
4. Jeder Streaming-Ausgang hat einen eigenen Worker. Ein hängender Server betrifft nur seinen Ausgang.
5. Fehler werden protokolliert, nie still verschluckt (C11).

### 4.3 Code-Struktur (statt einer Datei mit 1.400 Zeilen, C1)

```
funkpult/
  core/        engine.py  sources.py  mixer.py  loudness.py
               planner.py timeline.py markers.py scheduler.py generator.py
               library.py analysis.py streaming.py history.py
               commands.py  api.py  journal.py  watchdog.py  users.py
  data/        db.py  migrations/  import_v1.py  backup.py
  ui/          app.py  playlist_view.py  library_view.py  scheduler_view.py
               generator_view.py  cart_view.py  history_view.py  settings_view.py
  tests/       Tests für Scheduler (inkl. Sommerzeit), Generator, Zeitmarken,
               Migration, Engine (ohne Soundkarte), API
```

### 4.4 Datenmodell (SQLite, abgeleitet aus PDF Kap. 35, auf einen Sender zugeschnitten)

| Bereich | Tabellen | Wichtig |
|---|---|---|
| Bibliothek | `tracks`, `track_tags`, `tags`, `library_roots` | `tracks.id` (UUID) + `content_hash`; Pfad relativ zur Bibliothekswurzel; Dateityp; Cue/Mix/Intro/Outro; Lautheit; Abspielzähler |
| Programm | `playlists`, `playlist_items`, `categories`, `presets`, `preset_slots`, `rotation_rules` | `playlist_items.kind` = track/comment/marker/command/stream/input/track_list; Marker mit Uhrzeit + hart/weich |
| Scheduler | `events`, `event_actions`, `event_runs` | Wiederholung als Regel mit Zeitzone; jede Ausführung wird protokolliert (für Nachholen und Nachweis) |
| Cart | `cart_pages`, `cart_buttons` | Taste → Titel-ID, Modus, Farbe, Kürzel |
| Ausgabe | `stream_outputs`, `metadata_outputs` | Passwort nur als Verweis auf den Schlüsselbund |
| Betrieb | `playback_history` (nur anhängen), `audit_log`, `users`, `settings`, `schema_version` | Titel/Interpret als Schnappschuss im Protokoll |

**Datenordner:** `~/Library/Application Support/Funkpult/`
- `funkpult.db`
- `journal.json`
- `logs/`
- `backups/`
- `config.json` (alt, bleibt unverändert liegen)

**Datenübernahme (M18):** Beim ersten Start der neuen Version, wenn `config.json` existiert und noch keine Datenbank:

| Alt (`config.json`) | Neu |
|---|---|
| `playlist` (Pfade) | Titel in die Bibliothek aufnehmen; Playlist „Hauptprogramm“ in **derselben Reihenfolge** |
| `jingle.*` | Scheduler-Ereignis mit denselben Zeiten: „genau“ → *ohne Warten* mit Fade-Out; „nach Titel“ → *nach Titelende* mit max. Wartezeit; „Danach weiter: Stelle/Titelanfang/nächster“ → Fortsetzungsregel |
| `device`, `samplerate`, `volume`, `monitor*`, `crossfade`, `loop`, `nowplaying_file` | Einstellungen |

- Die alte Datei bleibt unverändert. Die Version 1.0.4 bleibt dadurch weiter nutzbar.
- Die Übernahme zeigt am Ende einen Bericht, z. B. „37 Titel, 1 Ereignis übernommen, 2 Dateien nicht gefunden“.

## 5. Umsetzung in Etappen

Nach jeder Etappe:
1. Die DMG wird auf GitHubs Mac-Rechnern gebaut.
2. Die App startet dort; Selbsttest und automatische Tests laufen.
3. Ich lege dir einen kurzen Bericht vor, und du testest auf deinem MacBook.

| Etappe | Inhalt | Ergebnis für dich |
|---|---|---|
| **E1 – MVP: robuster Kern** | M1, M2, M3, M18, M16 (Log/Stille), M15 (Grundform), M12 (Icecast und Shoutcast), M19, M20 (Grundgerüst: Wiedergabe, Playlist, Einstellungen, Streams); bestehende Funktionen (Playlist in Reihenfolge, Ablagefeld, Crossfade, Jingle als Ereignis) auf den neuen Kern | Funkpult kann alles wie heute, sendet aber **direkt an Icecast**, übersteht Abstürze und verliert keine Daten mehr; deine Daten sind übernommen |
| **E2 – Bibliothek** | M4, M5, M6, M7, M8 | Musikordner als Bibliothek, Suche, Dateitypen, saubere Übergänge, Lautheitsangleichung |
| **E3 – Scheduler und Zeitmarken** | M9, M10, S-3 | RadioBOSS-Zeitplan mit allen Einfügemodi, Zeitmarken hart/weich, Tagesübersicht |
| **E4 – Generator** | M11, S-1, S-4 | Playlists automatisch nach Rotation und Regeln, auch per Zeitplan |
| **E5 – Quellen und Cart Wall** | M13 (Prioritätenliste: Sendeplan, Soundkarten, Stream-Relays), M14, S-5, Quellen-Endpunkte in M20 | Live-Eingang und MP3-Streams einbinden, Vorrang festlegen, Jingle-Tasten, Vorhören |
| **E6 – Mehrbenutzer und Betrieb** | M17, S-7, S-8, S-9, Token-Verwaltung für M20 | Benutzer und Rechte, mehrere Streams, Mitschnitt, Assistent, Export |
| **E7 – Feinschliff und Abschlusskontrolle** | Should/Could nach Absprache, Phase 5 | Prüfung aller Schwachstellen und der Datenübernahme |

**Ehrlicher Hinweis zum Testen:**
- Ich kann auf GitHubs Macs bauen, starten und alles ohne Soundkarte und ohne echten Icecast-Server automatisch
  testen. Für das Streaming starte ich dort einen Test-Icecast.
- Wie es auf deinem MacBook mit echter Soundkarte, BlackHole und deinem Server klingt, kannst nur du
  prüfen. Deshalb kommt nach jeder Etappe eine Test-DMG zu dir.

## 6. Freigabe und Änderungen (02.12.2026)

| Punkt | Entscheidung |
|---|---|
| Bedienung | Primär direkt am Mac. Zusätzlich eine Schnittstelle, über die extern Einstellungen und die Quellenwahl gesteuert werden → **M20 neu** |
| Plattformen | Icecast und Shoutcast; YouTube/Twitch nicht vorsehen → RTMP gestrichen |
| Live/Quellen | **Prioritätenliste** der Quellen (Sendeplan, Live-Soundkarte, MP3-Stream, weitere) → **M13 erweitert** |
| Werbeplaner | Nicht benötigt → Won't |
| Reihenfolge | E1 zuerst: freigegeben |
