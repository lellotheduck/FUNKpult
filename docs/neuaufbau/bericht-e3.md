# Etappenbericht E3 – Zeitplan wie RadioBOSS und Zeitmarken

Stand: 02.12.2026 · Branch `neuaufbau`

## Umgesetzt

| Punkt | Status | Nachweis |
|---|---|---|
| Wunsch: Stunden-Jingle aus der Hauptansicht, als Option unter Einstellungen | ✅ | Einstellungsfenster (⌘, / ⚙), `test_ui_smoke` |
| M10 Auslöser: Uhrzeiten, Stunden × Minuten, Wochentage, Wochen im Monat, Wiederholung, einmalig/jährlich, Ablauf | ✅ | `test_scheduler.py` (11 Tests) |
| M10 Datums-Platzhalter (`?yyyy ?mm ?dd ?hh ?nn ?wd ?wk ?any`, `?+1d`) | ✅ | `test_placeholders`, `test_folder_random_and_placeholders` |
| M10 Sommerzeit: März-Lücke löst einmal aus und gilt nicht als verpasst; Oktober nur einmal | ✅ | `test_dst_spring_gap_not_missed`, `test_dst_autumn_double_hour_once` |
| M10 Einfügen in die Playlist (5 Positionen), geplante Einträge werden nach dem Spielen entfernt | ✅ | `test_events.py` |
| M10 Sofort mit Fade bzw. nach Titel, Playlist pausieren und fortsetzen, max. Wartezeit (spielen/verwerfen) | ✅ | `test_event_exact_…`, `test_wait_timeout_delete`, `test_immediate_resume_next…` |
| M10 Ende zur Startzeit, Sweeper, Mischen, Bedingungen, mehrere Aktionen, Befehle | ✅ | `test_end_at_start`, `test_commands_groups_…`, `test_skip_if_scheduled_pending` |
| M10 Gruppen schalten, Zeitplan an/aus (auch befristet), Ablauf (deaktivieren/löschen) | ✅ | `test_expiry_disables_event`, `test_schedule_api` |
| M10 Tagesübersicht mit Konflikterkennung | ✅ | `test_schedule_api`, Oberfläche |
| M9 Zeitmarken hart/weich, einmal pro Tag, zu früh → durchlaufen | ✅ | `test_hard_marker_…`, `test_soft_marker_…`, `test_marker_reached_early_…` |
| Anzeige: Ankunft an der Marke zu früh/zu spät, entfallende Titel | ✅ | Oberfläche |
| S-3 Sweeper vor Ereignissen | ✅ | Editor „Wie“ |
| M19 Modus Manuell (fällige Ereignisse sammeln) | ✅ | `test_manual_mode_queues_events` |

**Verbesserungen gegenüber RadioBOSS** (laut PDF dort offen oder nicht dokumentiert):
- Zeitmarken springen wirklich. RadioBOSS kennt Stundenmarker nur als Anzeige, Anwender wünschen sich dort seit Jahren „nicht über die Marke laufen“.
- Konflikterkennung in der Tagesübersicht (PDF 10.10: in RadioBOSS nicht dokumentiert).
- Verpasste Termine werden protokolliert (PDF 10.10: in RadioBOSS offen).
- Sommerzeit ist ausdrücklich geregelt und getestet.

**Unterwegs gefundene und behobene Fehler:**
- Reine Befehls-Ereignisse wurden übersprungen, wenn nichts lief, und lösten 3 s zu früh aus. Jetzt laufen sie immer pünktlich (wie RadioBOSS).
- „Ende zur Startzeit“ hat den Vorlauf zwar berechnet, aber erst zur Startzeit gespielt.
- Der Vorlauf wurde 20-mal pro Sekunde je Ereignis inklusive Dateisuche neu berechnet → jetzt pro Termin zwischengespeichert.

## Testumfang
- 85 automatische Tests (vorher 60).
- Selbsttest der fertigen App zusätzlich: Befehl zur Uhrzeit, Ereignis gespielt, Tagesübersicht, Zeitmarke.

## Noch offen / bewusst später
- **Overlay-Wiedergabe** (Ereignis über die Musik legen, Musik absenken): braucht einen eigenen Overlay-Kanal mit Absenkung → kommt mit E5 (Quellen und Cart Wall).
- **Stream, Line-In und Relay als Aktion:** kommt mit E5 (Quellen mit Prioritätenliste).
- **„Generator“ als Aktion:** kommt mit E4.
- DTMF-Auslöser: bewusst nicht (Won't).

## Nur auf deinem Mac prüfbar
- Zeitplan im echten Dauerbetrieb über Stunden, z. B. Nachrichten zur vollen Stunde mit echter Nachrichtendatei.
- Sommerzeit: Die Umstellung ist erst wieder am 28.03.2027; getestet ist sie mit simulierter Uhr.

## Als Nächstes: E4 – Generator wie RadioBOSS
- Kategorien, Rotation, Filter, Priorität
- Wiederholungsschutz (Interpret, Titel, Album, „feat.“, verwandte Interpreten)
- Lockerung statt Zufallstitel, Zieldauer, Presets, Dayparting
- automatisch per Zeitplan
