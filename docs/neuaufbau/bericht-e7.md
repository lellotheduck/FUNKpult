# Etappenbericht E7 – Feinschliff und Abschlussprüfung (Phase 5)

Stand: 03.12.2026 · Branch `neuaufbau`

## Umgesetzt (deine Auswahl)

| Punkt | Status | Nachweis |
|---|---|---|
| **S-2 Container**: mehrere Einträge als untrennbarer Block (Einfügen, Verschieben, Mischen trennt nie) | ✅ | `test_container.py` (4 Tests), `test_ui_container_and_webhook`, Selbsttest |
| Container: weiche Marken und „nach dem Titel“-Ereignisse warten bis zum Block-Ende, „Weiter“ überspringt den Block | ✅ | `test_soft_marker_waits_for_whole_container`, `test_event_after_track_waits_for_container_end`, `test_next_skips_whole_container` |
| **S-10 Now-Playing-Webhook** (POST mit JSON oder GET mit Platzhaltern, Token im Schlüsselbund, Test-Knopf) | ✅ | `test_webhook.py` (7 Tests), Selbsttest |
| Webhook: langsamer Server hält nie die Sendung auf, veraltete Titel werden übersprungen, keine Dateipfade nach außen | ✅ | `test_server_error_retries_and_slow_server_never_blocks`, `test_post_json_with_token_and_dedupe` |
| **Mikrofon über Musik**: Quelle „über der Musik“, Playlist läuft abgesenkt weiter (Standard −12 dB) | ✅ | `test_live_over_program_ducks_music_not_mic`, `test_sources.py`, Selbsttest |
| **Fernbedienung im Browser**: Titel, Restzeit, Als Nächstes, Start/Pause/Stopp/Weiter, Quellen, Cart Wall, Playlist | ✅ | `test_remote.py`, Browser-Test mit Chromium (Handy und Desktop, siehe unten) |
| Fernbedienung: Anmeldung mit Name + PIN oder Token, strenge Inhaltsrichtlinie (CSP), kein Fremdcode, Adresse im Tab System | ✅ | `test_remote.py`, `test_ui_container_and_webhook` |
| Anmeldung gehärtet: Sperre eskaliert (1, 2, 4 … min, höchstens 1 h), zusätzlich Sperre je Gerät (IP) | ✅ | `test_login_lockout`, `test_remote.py` |
| **CI-Hänger** auf den GitHub-Macs gefunden und behoben | ✅ | siehe unten |
| Datenübernahme aus 1.0.x von Anfang bis Ende | ✅ | `test_migration_v1.py` (neu) |
| Datenschutz-Seite für die Software (S15) | ✅ | `docs/DATENSCHUTZ.md` (neu) |

## Browser-Test der Fernbedienung
Hier im Container lief ein echter Sendekern mit Testdaten. Chromium hat die Seite bedient wie ein iPhone 13 und wie ein Desktop-Browser. Ergebnis:
- falsche PIN → „Name oder PIN falsch“; richtige PIN → angemeldet als „Moni (Moderation)“
- Start → „Läuft“, Titel und Restzeit stimmen; „Als Nächstes“ zeigt den Folgetitel
- Container in der Playlist mit ▣ und Randlinie markiert
- Cart-Taste spielt und zeigt die Restzeit
- „Weiter“ → nächster Titel; Abmelden löscht das Token
- Ein Testname mit HTML (`<b>Applaus</b>`) erscheint als Text, eine manipulierte Farbe wird verworfen
- **keine** CSP- oder Skriptfehler in der Konsole (einzige Meldung: die 401-Antwort der absichtlich falschen PIN)

## Unterwegs gefunden und behoben

**1. Überblendung verschluckte kurze Titel (gefunden im Browser-Test).**
- Ist ein Titel nicht länger als die eingestellte Überblendung (Standard 3 s), startete der Folgetitel sofort und lief über die ganze Länge darüber.
- Betroffen war jedes kurze Intro und jede Station-ID in der Playlist.
- Jetzt wird höchstens ein Viertel der Titellänge überblendet. Ein 3-s-Intro läuft also 2¼ s allein.
- Planer-Vorschau und Generator rechnen mit derselben Regel.

**2. CI-Hänger (2 h bis zum Abbruch).** Zwei Ursachen, die sich verstärkten:
- *Ein modales Meldungsfenster im Test:* Scheiterte das Speichern einer Cart-Taste, öffnete die Oberfläche eine Fehlermeldung. Auf dem Build-Rechner klickt sie niemand weg. Weil der Hauptthread dabei in Tcl wartet, griff auch das Zeitlimit nicht.
  - Nachgewiesen hier per gdb am hängenden Prozess (`cart.py:175 → messagebox.showerror`).
  - Jetzt fängt `tests/conftest.py` jedes Meldungsfenster ab, und der Test scheitert sofort mit klarer Meldung.
- *Warum das Speichern scheiterte:* Der Client baute für **jede** Anfrage einen neuen urllib-Opener und lud dabei jedes Mal den kompletten Zertifikatsspeicher, rund 20 ms Rechenzeit.
  - Die Oberfläche fragt mehrmals pro Sekunde ab. Unter Last liefen Anfragen deshalb in das 5-s-Zeitlimit.
  - Jetzt gibt es einen einzigen Opener nur für http. Das spart auch auf deinem Mac im Betrieb Rechenzeit.

**3. Threads liefen nach dem Beenden weiter.**
- `Core.shutdown()` hielt die Wartungsschleife nicht an. Sie hätte jede Sekunde Audio, Streams und Mitschnitt neu „synchronisiert“.
- Bibliotheks-Scan und Lautheitsanalyse arbeiteten nach dem Schließen der Datenbank weiter („Cannot operate on a closed database“).
- Im Betrieb endet der Prozess danach ohnehin. In der Testsuite stauten sich so aber Dutzende Geister-Threads.
- Jetzt hält `shutdown()` alles an und wartet darauf. Der neue Test `test_shutdown_stops_all_background_threads` prüft das.
- Ebenso räumt der Test-Streamserver seine Threads auf.

**4. Weitere Funde.**
- Ein Sound-Karten-Eingang wurde im Planer-Thread geöffnet. Ein hängender Treiber hätte die Planung aufgehalten. Jetzt öffnet er im Hintergrund.
- Das Webhook-Token konnte über die allgemeinen Einstellungen auf ein fremdes Schlüsselbund-Geheimnis zeigen, z. B. ein Stream-Passwort. Jetzt ist es nur über den eigenen Endpunkt setzbar.
- **Übernahme aus 1.0.x:** Ein einzelner unbrauchbarer Wert in `config.json` verwarf bisher *alle* Einstellungen. Jetzt wird Wert für Wert übernommen, und Fehler stehen im Bericht.
- UI-Tests warten auf Bedingungen statt fester Pausen. Das betrifft langsame Build-Rechner.
- **Sekundenlange Aussetzer bei vielen gleichzeitigen Anfragen.**
  - Der Server des Kerns hielt nur 5 wartende Verbindungen (Python-Standard). Oberfläche, Fernbedienung und Skripte öffnen oft mehrere zugleich.
  - War der Kern kurz ausgelastet, verwarf das Betriebssystem weitere Verbindungsversuche, und der Client wartete auf TCP-Wiederholungen (1 s, 3 s, …).
  - Gemessen: 27 von 60 Anfragen über 1 s. Mit einer Warteschlange von 64 keine.
  - Das erklärt die wechselnden Zeitüberschreitungen auf den Build-Rechnern. Auf deinem Mac konnte es sich als kurzes Einfrieren der Oberfläche zeigen.
  - Neuer Test: `test_many_parallel_requests_do_not_stall`. Anfragen über 2 s protokolliert der Kern jetzt als „Langsame Anfrage …“.

## Phase 5: Schwachstellen S1–S15 aus dem PDF

Legende: ✅ behoben · ⚠ teilweise · ➖ bewusst nicht (deine Entscheidung) bzw. entfällt

| Nr. | Schwachstelle | Status | Nachweis / Begründung |
|---|---|---|---|
| S1 | Nur Windows | ✅ | Läuft nativ auf macOS. Die CI baut für Apple Silicon und Intel und startet den Selbsttest in der fertigen App. |
| S2 | Keine Web-Oberfläche | ✅ | Fernbedienung im Browser (C-1). Ehrliche Grenze: Sie bedient, plant aber nicht. Zeitplan, Generator und Bibliothek bleiben in der Mac-App. |
| S3 | API-Passwort in der URL, altes TLS, `cmd` startet Programme | ✅ / ⚠ | Token nur im Header, ein Token in der URL wird abgelehnt (`test_health_and_auth`). Rechte-Stufen (`test_scoped_tokens`), Sperren bei Fehlversuchen. **Kein Befehl startet Programme.** ⚠ Die Schnittstelle spricht http ohne TLS. Deshalb ist sie standardmäßig nur auf dem Mac erreichbar, und die Anleitung rät von Portfreigaben ab. Von unterwegs: VPN. |
| S4 | Daten hängen am Pfad, Historie geht beim Umbenennen verloren | ✅ | Titel werden am Klang erkannt (Inhalts-Hash ohne Tags). Umbenennen und Verschieben behalten Sendeprotokoll und Zähler (`test_hash_ignores_tags`, `test_scan_new_moved_missing`, Selbsttest „Umbenennen erkannt“). |
| S5 | Daten verstreut, Formate undokumentiert | ✅ | Eine SQLite-Datenbank mit Schema-Version und Migrationen v1→v7, Sicherung vor jeder Migration, tägliche Sicherung, Export als ZIP. Datenmodell in `phase3-konzept.md` §4.4 und `funkpult/data/db.py`. |
| S6 | Hänger und Absturzschleifen | ✅ | Sendekern getrennt von der Oberfläche, Neustart durch launchd. Fortsetzen an derselben Stelle (`test_recovery_after_kill`), Absturzschleife → sicherer Modus (`test_crash_loop_detection`). Neu: sauberes Beenden aller Threads. |
| S7 | Passwort-Ablage nicht dokumentiert | ✅ | Stream-Passwörter und Webhook-Token im macOS-Schlüsselbund, PINs nur als PBKDF2-Hash, dokumentiert in README und `DATENSCHUTZ.md`. |
| S8 | Generator und Reports als getrennte Programme | ✅ | Generator, Zeitplan und Sendeprotokoll (CSV) sind in derselben App und greifen ineinander (Generator per Zeitplan, Selbsttest). |
| S9 | Plugins nicht isoliert | ➖ | Bewusst keine Plugins (Konzept: Won't). Damit gibt es auch kein Absturzrisiko durch Fremdcode. |
| S10 | Hörerwünsche nur über Skripte, feste IP | ➖ | Ausdrücklich nicht gewünscht (K13). Schnittstelle und Webhook würden es später erlauben. |
| S11 | Teamarbeit über Standorte nur punktuell | ⚠ | Mehrere Personen mit Rollen und Änderungsprotokoll. Bedienung vom Handy oder zweiten Rechner im Studio-Netz. Über Standorte hinweg nur per VPN. Eine Mehrplatz-Datenbank ist bewusst nicht vorgesehen (ein Rechner, ein Sender). |
| S12 | Barrierefreiheit unklar | ⚠ offen | Die Tk-Oberfläche bleibt mit VoiceOver schwach (bekannt seit Phase 3). Die Browser-Fernbedienung ist echtes HTML mit Beschriftungen, Knöpfen und `lang="de"` und damit grundsätzlich VoiceOver-tauglich. **Mit VoiceOver geprüft habe ich sie nicht.** Ein vollwertiger Zugang wäre nur mit nativer Oberfläche (Swift) möglich. |
| S13 | Kein Assistent für den ersten Start | ✅ | Einrichtungsassistent mit Testton, Ordnern, Stream-Verbindungstest und Admin (`test_ui_wizard_and_export`). Nach einer Übernahme aus 1.0.x erscheint er nicht ungefragt (`test_migration_v1`). |
| S14 | Zertifikate von Hand kopieren | ➖ | Entfällt: Funkpult betreibt keinen eigenen TLS-Server. Hinweis: Auch die Verbindung zu Icecast läuft unverschlüsselt (wie bei BUTT üblich). |
| S15 | Keine Datenschutzerklärung | ✅ | `docs/DATENSCHUTZ.md`: was lokal liegt und wie lange, was wohin gesendet wird. Keine Telemetrie, keine Update-Prüfung. Jede Aussage habe ich am Code geprüft. |

## Datenübernahme aus 1.0.x (Phase 5)
Neuer Test `test_migration_v1.py`. Ausgangspunkt ist eine `config.json` mit genau den Schlüsseln, die 1.0.4 schreibt (`_save_config` auf `main`):
- Der Kern startet zum ersten Mal und legt die Datenbank direkt in Schema 7 an.
- Übernommen werden Lautstärke (Kommazahl aus 1.0.x), Mithören, Überblendung, Endlosschleife und Titel-Datei.
- Die Playlist kommt in gleicher Reihenfolge an. Fehlende Dateien bleiben sichtbar markiert.
- Der Stunden-Jingle wird zum Zeitplan-Ereignis mit Intervall und Zeitfenster.
- Danach wird **gesendet**: Der erste Titel läuft, die Titel-Datei wird geschrieben, das Sendeprotokoll füllt sich.
- Die alte `config.json` bleibt byte-genau unverändert, Version 1.0.4 bleibt also nutzbar.
- Ein zweiter Start übernimmt nichts doppelt.
- Gerätenamen sind in beiden Versionen gleich aufgebaut („Name  [Core Audio]“). Das Ausgabegerät wird also wiedergefunden.

## Testumfang
- 162 automatische Tests (nach E6: 136), alle grün. Hier liefen zwei vollständige Durchläufe in Folge ohne Hänger, je etwa 2 Minuten.
- Selbsttest (Quellcode) bestanden, neu mit Container, Webhook, Mikrofon über Musik und Fernbedienung.
- Browser-Test der Fernbedienung mit Chromium (siehe oben).

## Nur auf deinem Mac prüfbar
- Fernbedienung vom **iPhone im WLAN**: *System → „Im Netzwerk erreichbar“*, dann die angezeigte Adresse öffnen. macOS fragt evtl. einmal, ob Funkpult eingehende Verbindungen annehmen darf.
- **Mikrofon über Musik** mit echtem Mikrofon: Quelle auf „über der Musik“ stellen, sprechen, die Musik geht runter und kommt zurück.
- **Webhook** gegen deine echte Website-Adresse („Speichern und testen“).

## Nachtrag nach Rückmeldung
- **Änderungsprotokoll:** Löschfrist 1 Jahr umgesetzt (`audit.keep_days`, Standard 365, 0 = nie). Der Sendekern räumt beim Start und dann täglich auf.
- **Eingang und Kanäle aus Listen:** Im Quellen-Dialog Geräte-Liste mit „Neu suchen“ (frische Geräteabfrage in einem eigenen Prozess, weil PortAudio angesteckte Geräte erst nach einem Neustart sieht) und Angebot „Sendekern jetzt neu starten“. Kanal-Liste mit Stereo-Paaren und Mono-Kanälen passend zum Gerät (Focusrite: „1 (Mono)“, Dante Virtual Soundcard: z. B. „9+10 (Stereo)“).

## Empfehlungen für danach (nicht umgesetzt, bitte entscheiden)
- **S12 Barrierefreiheit** bleibt die größte offene Schwachstelle. Ein erster Schritt wäre eine VoiceOver-Prüfung der Browser-Fernbedienung. Der große Schritt wäre eine native Oberfläche.
- **Verschlüsselung** (https für die Fernbedienung, TLS zu Icecast) wäre nötig, falls du Funkpult je über das Internet bedienen willst.
