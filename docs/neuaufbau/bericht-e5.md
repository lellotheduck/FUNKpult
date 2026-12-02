# Etappenbericht E5 – Quellen mit Prioritätenliste, Cart Wall, Vorhören

Stand: 02.12.2026 · Branch `neuaufbau`

## Umgesetzt

| Punkt | Status | Nachweis |
|---|---|---|
| M13 Quellen in einer Prioritätenliste: Zeitplan, Playlist, Soundkarten-Eingänge, Stream-Relays (beliebig viele) | ✅ | `test_sources.py`, `test_data.py` |
| M13 Auf Sendung geht die höchste Quelle, die an und bereit ist; Umschalten mit Überblendung | ✅ | `test_live_input_takes_over_and_returns`, `test_disabled_or_lower_priority…` |
| M13 Bereit-Erkennung: Signal über Schwelle mit Ein-/Ausschaltverzögerung, „immer“, Relay solange Daten fließen | ✅ | `test_live_input…`, `test_relay_ready_while_data_flows` |
| Wunsch aus Phase 3: **Zeitplan vor oder hinter Live** frei wählbar | ✅ | `test_schedule_above_live_interrupts`, `test_schedule_below_live_waits_then_plays` |
| Playlist hält während Live an und läuft an derselben Stelle weiter | ✅ | `test_live_source_holds_program_and_resumes` |
| Live-Phasen im Sendeprotokoll (M15) | ✅ | `test_live_input…`, Selbsttest |
| Quellenwahl per Schnittstelle (M20): ein/aus per ID oder Name, Reihenfolge, Anlegen/Ändern | ✅ | `test_sources_cart_pfl_api` |
| Quellen per Zeitplan schalten (Befehle „Quelle ein/aus“) | ✅ | `test_command_source_on_off` |
| Relay: ffmpeg mit automatischem Neuverbinden (2–30 s), Puffer einstellbar | ✅ | `test_relay_capture_decodes_and_reconnects`, Selbsttest über HTTP |
| Driftausgleich zwischen Eingangs-, Ausgabe- und Netztakt | ✅ | `test_live_channel_drift_and_reprime` |
| M14 Cart Wall: Seiten, 24 Tasten je Seite, vorgeladen, einmal/Schleife, Farben, Tastenkürzel, Absenkung | ✅ | `test_cart.py`, `test_ui_sources_and_cart` |
| Overlay-Ereignisse (aus E3 offen): über die Musik legen, Musik absenken | ✅ | `test_overlay_event_plays_over_music`, `test_overlay_ducks_program` |
| S-5 Vorhören auf dem Mithör-Ausgang, Programm dort stumm | ✅ | `test_preview_player_never_on_air` |

## Wie die Umschaltung funktioniert
- Playlist und Zeitplan laufen über den **Programm-Bus** der Engine. Übernimmt eine Live-Quelle, wird er ausgeblendet und angehalten.
- Live-Quellen haben je einen eigenen Puffer. Die Engine liest ihn ständig, auch wenn die Quelle nicht sendet, sonst wäre er beim Umschalten veraltet.
- Cart-Tasten und Overlay-Ereignisse liegen in einer eigenen **Overlay-Ebene** darüber. Sie senken alles darunter ab: Programm und Live.
- Die Entscheidung trifft der Planer 20-mal pro Sekunde, ohne Sperren im Audio-Thread.

## Unterwegs gefunden und behoben
- **Pegelerkennung:** Lief der Planer-Takt zweimal ohne neuen Audioblock, galt das Signal als weg, und die Einschaltverzögerung lief nie ab. Jetzt wird nur bei neuem Audio bewertet. Ohne Test wäre das am Mac nur sporadisch aufgefallen.
- **Zeitplan über Live:** Die Ausblendphase vor einem Ereignis zählte schon als „Zeitplan spielt“. Das hätte 3 Sekunden Stille zwischen Live und Nachrichten bedeutet. Jetzt übernimmt der Zeitplan genau zum Start.
- **Streamtitel doppelt:** Ein Wechsel zwischen Zeitplan und Playlist wurde als Quellenwechsel gemeldet, obwohl beides Programm ist.
- **Overlay-Ereignisse kamen 3 s zu früh.** Der Vorlauf ist für das Ausblenden gedacht, und bei einem Overlay wird nichts ausgeblendet.
- **Relay mit MP3-Dateien im Netz:** Sie wurden schneller als in Echtzeit geladen und liefen über. Jetzt liest ffmpeg in Echtzeit (`-re`).
- **Mikrofon-Freigabe:** macOS beendet Apps, die ohne Begründungstext auf einen Eingang zugreifen. Der Text steht jetzt in der App (`NSMicrophoneUsageDescription`), und die Oberfläche fragt die Freigabe beim Anlegen eines Soundkarten-Eingangs an.

## Datenübernahme
- Schema v5: `sources` (mit den eingebauten Quellen Zeitplan und Playlist), `cart_pages` (mit „Seite 1“), `cart_buttons`. Vorher wird automatisch gesichert.
- Bestehende Daten bleiben unverändert. Ohne neue Quellen verhält sich Funkpult genau wie vorher, denn die Playlist ist die einzige bereite Quelle.

## Testumfang
- 126 automatische Tests (nach E4: 109).
- Der Selbsttest der fertigen App prüft zusätzlich:
  - Relay über HTTP geht auf Sendung
  - Programm hält an
  - Rückkehr zur Playlist
  - Eintrag im Sendeprotokoll
  - Cart-Taste

## Nur auf deinem Mac prüfbar
- **Soundkarten-Eingang mit echtem Mikrofon/Mischpult:**
  - Schwelle und Verzögerungen passend einstellen
  - Latenz prüfen (Ziel etwa 0,1–0,2 s)
  - Mikrofon-Freigabe: Da die Vorabversionen ad hoc signiert sind, kann macOS nach jedem Update neu fragen.
- **Relay mit deinem echten Stream:** Stabilität über Stunden prüfen, ebenso das Verhalten bei Verbindungsabbruch.
- **Vorhören:** mit Kopfhörer am Mithör-Ausgang.
- **Tastenkürzel:** F-Tasten am MacBook brauchen ggf. die fn-Taste (oder in den Systemeinstellungen „F-Tasten als Standard“).

## Bewusst offen
- **Relay „einmal abspielen“** (z. B. Nachrichten-MP3 nur einmal, nicht neu verbinden): Heute verbindet ein Relay nach dem Ende neu. Für „einmal zur vollen Stunde“ sind Zeitplan-Befehle „Quelle ein/aus“ vorgesehen. Eine Aktion „Datei aus dem Netz laden und einfügen“ wäre eine sinnvolle Ergänzung für E7.
- **Mikrofon über Musik (Ducking statt Umschalten, C-5):** Derzeit ersetzt eine Live-Quelle das Programm. Eine Quellen-Option „über das Programm legen“ ließe sich mit der neuen Overlay-Ebene ergänzen. Bei Bedarf bitte Bescheid geben.

## Als Nächstes: E6 – Mehrere Bedienerinnen und Bediener, Datensicherung, Ersteinrichtung
- Rollen und Rechte (M17), Token-Verwaltung
- Archiv und Export als ZIP
- Assistent für den ersten Start
