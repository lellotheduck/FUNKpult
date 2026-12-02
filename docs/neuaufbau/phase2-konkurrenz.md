# Funkpult-Neuaufbau – Phase 2: Konkurrenz

Stand: 02.12.2026 · Grundlage: PDF Kap. 31 und Webrecherche (Quellen am Ende)

## 1. Wie die wichtigsten Konkurrenten funktionieren

| Produkt | Plattform | Bedienkonzept | Kernfunktionen | Besondere Lösung |
|---|---|---|---|---|
| **RadioBOSS** (Vorbild, PDF) | Windows | Eine Playlist mit typisierten Einträgen; der Scheduler fügt Inhalte ein; der Generator ist ein eigenes Programm | Generator mit Kategorien und Wiederholungsschutz, Scheduler mit 5 Einfügemodi und ~50 Befehlen, Werbeplaner, Encoder, API | Ereignisse „ohne Warten“, „Ende zur Startzeit“, Sweeper vor Ereignissen, Datumsplatzhalter im Dateinamen |
| **PlayIt Live** | Windows | „Clocks“: Stundenvorlagen werden Zeiten der Woche zugeordnet; Live-Assist- oder Automatikmodus | Clock-Scheduler (kostenlos), Rotation mit Interpretentrennung, geplante Ereignisse, QuickCarts | **Feste Zeitmarken hart/weich**: hart = sofort umschalten, weich = laufenden Titel zu Ende spielen |
| **mAirList** | Windows | Playout mit Event-Scheduler; Musikplanung in der mAirListDB; Pulte von DHD/Lawo/Axia steuerbar | Systemweiter Event-Scheduler, eingebauter Icecast/Shoutcast-Encoder, Cartwall mit Tabs | **Eine Aktionssprache überall**: dieselben Aktionen in Scheduler, Playlist-Einträgen und Cartwall; Encoder sendet Player-Ausgang **oder Soundkarten-Eingang** |
| **SAM Broadcaster Pro** | Windows | Clockwheel plus Rotationsregeln im Config-Menü | Clockwheel nach Kategorien, Wiederholungsregeln (Album/Interpret/Titel), Encoder | **Eingebaute Audiobearbeitung** (AGC, Mehrband-Kompressor, Clipper); „NoRules“ für Station-IDs |
| **StationPlaylist** | Windows | Studio (Playout) und Creator (Planung) getrennt | Rotation nach Musikkategorien und Spot-Gruppen, Voice Tracking, Remote VT | Lizenz für zwei PCs je Station; Ausfallsicherung |
| **Myriad 6** | Windows | „Log“ mit Dashboard: zeigt, was läuft, was kommt und **wie übergeblendet wird** | Timing-Marker (Intro/Extro), Segue-Editor, Time-Stretch | **Übergänge sichtbar machen**, bevor sie passieren |
| **Radiologik** | **macOS** | DJ (Playout) und Scheduler; Musikauswahl über die Musik-App bzw. iTunes-„intelligente Wiedergabelisten“ | Programmblöcke mit Start/Ende, Werbung, Zeitansagen | **Track Prep**: Titel werden vorab für saubere Übergänge analysiert |
| **MegaSeg** | **macOS** | DJ- und Radioprogramm mit Live-Assist und Auto-DJ | Musikplanung mit Interpretentrennung, Logging, „Send to Server“ für Metadaten an Icecast/Shoutcast | Ein Mac-Programm für Live und Automation |
| **AzuraCast** | Linux/Docker | Web-Oberfläche, mehrere Stationen | Playlists, Icecast/Liquidsoap, Let’s-Encrypt-Zertifikate | Fertige Station in wenigen Minuten, komplett im Browser |
| **LibreTime** | Linux | Web-Kalender mit „Shows“ | **Smart Blocks** (Titel nach Kriterien), Podcasts, Live-Eingang | Kalender-Planung: Shows mit Playlists, Smart Blocks oder Live-Eingang |
| **RadioDJ** | Windows | Datenbank-Playout (MySQL/MariaDB) | Rotationen aus Kategorien, Filter (Stimmung, Geschlecht, Sprache …) | Kostenlos, große Community |

**Korrektur zum PDF:** Kap. 33.3 sagt, unter macOS gebe es keine vergleichbare Desktop-Lösung. Die Recherche
findet aber mit **Radiologik** (MacinMind, ca. 179 USD, Version 2026.x) und **MegaSeg** (Fidelity Media,
Version 6.x) zwei Mac-Programme für Radioautomation. Beide sind weniger umfangreich als RadioBOSS:
- Radiologik hängt an der Musik-App von Apple.
- MegaSeg braucht für das eigentliche Streaming einen externen Encoder.

Die Marktlücke ist also kleiner als im PDF dargestellt, aber vorhanden: Eine Mac-Automation mit
RadioBOSS-Planung **und** eingebautem Streaming haben wir nicht gefunden.

## 2. Vergleichstabelle: Funkpult heute vs. Konkurrenz

Legende: ✅ vorhanden · ⚠️ teilweise · ❌ fehlt · ? nicht belegt

| Fähigkeit | Funkpult 1.0.4 | RadioBOSS | PlayIt Live | mAirList | SAM | Radiologik | MegaSeg | AzuraCast/LibreTime |
|---|---|---|---|---|---|---|---|---|
| Läuft auf macOS | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ | (Server/Browser) |
| Musikbibliothek mit Suche/Tags | ❌ | ✅ | ✅ | ✅ | ✅ | ⚠️ (Musik-App) | ✅ | ✅ |
| Rotation/Generator mit Wiederholungsschutz | ❌ | ✅ | ✅ | ✅ (DB) | ✅ | ✅ | ✅ | ⚠️ Smart Blocks |
| Zeitmarken hart/weich | ❌ | ⚠️ nur Anzeige-Marker | ✅ | ? | ? | ⚠️ Blockzeiten | ? | ⚠️ Show-Grenzen |
| Scheduler mit vielen Ereignissen | ⚠️ ein Jingle | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Cart Wall | ❌ | ✅ | ✅ | ✅ | ✅ | ? | ? | ❌ |
| Soundkarten-Eingang live senden | ❌ | ✅ | ✅ | ✅ | ✅ | ? | ✅ (Live-Assist) | ✅ |
| Eingebauter Encoder zu Icecast | ❌ (BUTT) | ✅ | ✅ | ✅ | ✅ | ? | ❌ (extern) | ✅ |
| Lautheitsangleichung | ❌ | ✅ (R128) | ? | ✅ | ✅ (AGC) | ? | ? | ⚠️ |
| Sendeprotokoll | ❌ | ✅ | ✅ | ✅ | ✅ | ? | ✅ | ✅ |
| Ausfallschutz (Stille, Neustart) | ❌ | ✅ | ? | ✅ | ? | ? | ? | ✅ (Server) |
| Mehrere Bediener mit Rechten | ❌ | ✅ (Advanced) | ✅ (Premium) | ✅ | ? | ? | ? | ✅ |
| Bedienung im Browser | ❌ | ❌ | ✅ (Premium) | ⚠️ | ❌ | ❌ | ❌ | ✅ |
| Preis | kostenlos (eigen) | 199–299 USD | 0 USD + Module | 400–1.000 € | 299 USD | ~179 USD | kostenpflichtig | kostenlos |

## 3. Was die anderen besser lösen – und wo sie selbst schwach sind

| Produkt | Besser als Funkpult/RadioBOSS | Eigene Schwäche |
|---|---|---|
| PlayIt Live | Harte/weiche Zeitmarken, Clocks, Interpretentrennung schon in der Gratisversion | Nur Windows; Fernzugriff, Voice Tracking und Werbung kosten extra |
| mAirList | Eine Aktionssprache für Scheduler, Playlist und Cartwall; Encoder mit Eingang | Nur Windows, teuer (400–1.000 €), Funktionsumfang je Edition |
| SAM | Eingebaute Audiobearbeitung, ausgereiftes Clockwheel | Nur Windows; ältere Oberfläche |
| Myriad | Übergänge im Dashboard sichtbar, Timing-Marker | Nur Windows, britischer Profi-Markt |
| Radiologik | Läuft auf dem Mac, Track Prep für Übergänge | Hängt an der Musik-App; Planung und Playout sind zwei Programme |
| MegaSeg | Mac, Live-Assist und Automation in einem | Streaming nur mit externem Encoder |
| AzuraCast/LibreTime | Browser, Kalender, Smart Blocks, kostenlos | Brauchen einen Linux-Server; keine Studio-Live-Assistenz wie Cart Wall oder PFL (PDF 31.5) |
| RadioBOSS | Sehr großer Funktionsumfang, günstig | Windows, Generator als eigenes Programm, Daten hängen am Pfad, unsichere API (S1–S15) |

## 4. Entscheidung: Was übernehmen wir, was bewusst nicht?

| ID | Idee (Quelle) | Entscheidung | Begründung |
|---|---|---|---|
| K1 | **Scheduler und Generator wie RadioBOSS** (Vorbild) | ✅ übernehmen | Ausdrücklich gewünscht; beides ist laut PDF 33.2 eine Kernstärke |
| K2 | **Harte und weiche Zeitmarken** (PlayIt Live, Myriad) | ✅ übernehmen | Du willst „Zeitmarken anlegen“. In RadioBOSS sind Stundenmarker nur Anzeige; Anwender wünschen dort seit Jahren „Titel nicht über die Marke laufen lassen“ (Forum). Das lösen wir besser |
| K3 | **Eine Aktionssprache überall** (mAirList) | ✅ übernehmen | Scheduler, Playlist-Befehle, Cart Wall und später die Fernsteuerung nutzen dieselben Befehle → weniger Code, weniger Fehler (deckt sich mit PDF 34.2 „Alles ist ein Befehl“) |
| K4 | **Encoder sendet Programm oder Soundkarten-Eingang** (mAirList, RadioBOSS) | ✅ übernehmen | Ausdrücklich gewünscht (Soundkarte anschließen und streamen) |
| K5 | **Voranalyse für Übergänge** (Radiologik „Track Prep“, Myriad Timing-Marker) | ✅ übernehmen | Saubere Übergänge ohne Stille am Titelende, Lautheit für die Angleichung; die Analyse läuft im Hintergrund statt in Echtzeit (PDF 37.1) |
| K6 | **Übergänge und Nächstes sichtbar** (Myriad-Dashboard) | ✅ übernehmen (einfach) | Die Playlist zeigt geplante Startzeiten, Zeitmarken und die Wartezeit bis zum nächsten Ereignis |
| K7 | **Einfache Audiobearbeitung** (SAM) | ⚠️ teilweise | Nur Lautheitsangleichung (gewünscht) und ein Schutz-Limiter. Kein Mehrband-Prozessor, weil der Aufwand hoch und der Nutzen bei vorab angeglichenen Titeln gering ist |
| K8 | **Live-Assist- und Automatikmodus** (PlayIt, MegaSeg) | ✅ übernehmen | Wichtig, wenn mehrere Personen bedienen: Umschalter „Automatik“/„Manuell“ wie der Manual-Schalter in RadioBOSS |
| K9 | **Bedienung im Browser** (PlayIt Remote, AzuraCast) | ⏸ offen | Hängt an deiner Antwort zur Fernsteuerung (siehe Rückfragen). Die Architektur wird es ermöglichen |
| K10 | **Kalender mit Shows** (LibreTime) | ❌ nicht übernehmen | Doppelt sich mit Scheduler und Zeitmarken; zwei Planungsmodelle würden verwirren |
| K11 | **Clocks/Stundenvorlagen** (PlayIt, SAM) | ⚠️ über den Generator abgedeckt | RadioBOSS-Presets mit Rotation sind gleichwertig; ein zweites Konzept daneben wäre doppelt |
| K12 | **Werbeplaner, Kampagnen** (RadioBOSS, NextKast) | ❌ vorerst nicht | Nicht gewünscht; Werbung lässt sich als Dateityp plus Scheduler-Ereignis abspielen |
| K13 | **Hörerwünsche** (RadioBOSS, LibreTime) | ❌ nicht | Ausdrücklich nicht gewünscht |
| K14 | **Plugins (VST)** (RadioBOSS) | ❌ nicht | Laut PDF S9 ein Absturzrisiko; für den Bedarf nicht nötig |
| K15 | **Integrierter Streaming-Server** (RadioBOSS) | ❌ nicht | Der Hersteller rät selbst davon ab (PDF 23.7); wir senden an deinen Icecast |
| K16 | **Abhängigkeit von der Musik-App** (Radiologik) | ❌ bewusst nicht | Eigene Bibliothek mit Ordnerüberwachung ist robuster und unabhängig von Apple-Änderungen |

## Quellen (Webrecherche)

- PlayIt Live: [Built-in Scheduler](https://www.playitsoftware.com/Features/Live/BuiltInScheduler), [Clock Scheduling](https://playitsoftware.com/Features/Live/ClockScheduling), [Scheduled Events](https://www.playitsoftware.com/Features/Live/ScheduledEvents), [Fixed Time Marker](https://docs.playitsoftware.com/PlayItLive/111/Edit-Fixed-Time-Marker-Settings.html), [Live Assist](https://docs.playitsoftware.com/PlayItLive/218/main-window/live-assist-mode/)
- mAirList: [Radio Automation](https://mairlist.com/en/products/radio-automation), [Event Scheduler](https://wiki.mairlist.com/features:event-scheduler), [Actions](https://wiki.mairlist.com/_export/xhtml/features:actions)
- SAM Broadcaster: [Introduction to Clockwheel Rotation](https://support.spacial.com/hc/en-us/articles/229535467-Introduction-to-Clockwheel-Rotation), [Video Tutorials](https://support.spacial.com/hc/en-us/sections/206508467-Video-Tutorials)
- StationPlaylist: [Studio](https://office.stationplaylist.com/studio.html), [Remote VT](https://office.stationplaylist.com/remotevt.html)
- Myriad: [Timing Markers](https://broadcastradio.freshdesk.com/support/solutions/articles/101000549613-setting-using-timing-markers-in-myriad-playout-6), [Dashboard](https://broadcastradio.freshdesk.com/support/solutions/articles/101000549663-understanding-the-dashboard-in-myriad-playout-6)
- Radiologik: [MacinMind](https://macinmind.com/Radiologik), [Scheduler-Hilfe](https://macinmind.com/Help/Radiologik/Scheduler), [Softpedia-Changelog](https://mac.softpedia.com/progChangelog/Radiologik-Scheduler-Changelog-26040.html)
- MegaSeg: [Changelog](https://mac.softpedia.com/progChangelog/MegaSeg-Changelog-4806.html), [digitaldjtips](https://digitaldjtips.com/?p=2462121)
- LibreTime: [Playlists/Smart Blocks](https://libretime.org/docs/user-manual/playlists/), [Scheduling Shows](https://libretime.org/docs/user-manual/scheduling-shows/)
- RadioDJ: [Track Rotations](https://djgarybaldy.blogspot.com/2020/08/radiodj-track-rotations-autodj-selector.html)
- RadioBOSS: [Hour markers](https://manual.djsoft.net/radioboss/en/hour-markers.htm), [Forum: Titel über Stundenmarker](https://www.djsoft.net/community/goto/post?id=60047), [Forum: Insert at next hourmarker](https://www.djsoft.net/community/goto/post?id=35540)
