# Etappenbericht E4 – Generator wie RadioBOSS

Stand: 02.12.2026 · Branch `neuaufbau`

## Umgesetzt

| Punkt | Status | Nachweis |
|---|---|---|
| M11 Kategorien: Quelle (Dateityp, Ordner, Bibliotheksordner, alles), Filter (Genre, Interpret, Jahr, Länge) | ✅ | `test_generator_api`, Kategorie-Editor |
| M11 Auswahl zufällig gewichtet, der Reihe nach, Serie | ✅ | GEN-05, GEN-06 |
| M11 Priorität mit Regeln (Genre, Jahr, gespielt vor X Tagen, Anzahl …), < 0 = gesperrt | ✅ | GEN-05 (Verhältnis ≈ 4:1) |
| M11 Rotation mit Menge in Titeln oder Minuten, „nur einmal“ (Intro), Outro | ✅ | GEN-07 |
| M11 Zieldauer (abzüglich Überblendung), Startzeit | ✅ | GEN-01 |
| M11 Wiederholungsschutz: Interpret, Titel, Album, Songtitel, „nicht wie gestern“ | ✅ | GEN-02, `test_history_and_planned_are_respected` |
| Interpreten-Erkennung: „feat.“/„ft.“/„vs.“, „The …“, Akzente, ähnliche Schreibweisen, verwandte Interpreten | ✅ | `test_artist_keys_and_related`, `test_feat_partner_is_blocked`, `test_similar_spelling_…` |
| Stufenweise Lockerung statt Zufallstitel, jede Lockerung im Protokoll | ✅ | GEN-03 |
| Sendezeiten (Dayparting) je Titel, Raster 7 × 24 | ✅ | GEN-04, Oberfläche |
| Gleicher Seed → gleiche Playlist | ✅ | GEN-08 |
| Vorschau → genau diese Titel übernehmen (ans Ende, nach dem laufenden Titel, ersetzen) | ✅ | `test_preview_then_apply_same_items`, `test_positions_…` |
| Zeitplan-Aktion „Generator“ (z. B. 23:00 das Morgenprogramm erzeugen) | ✅ | `test_schedule_action_generate`, Selbsttest |
| Auto-Nachfüllen, wenn die Playlist knapp wird (nur Automatik, nur während der Sendung) | ✅ | `test_autofill_when_playlist_runs_low` |
| Schnittstelle `/api/v1/generator…` | ✅ | `test_generator_api` |

**Verbesserungen gegenüber RadioBOSS** (laut PDF dort offen oder Schwachstelle):
- Die Lockerung ist nachvollziehbar. Unter der Vorschau steht, welcher Platz mit welcher Lockerung gefüllt wurde. In RadioBOSS bleibt das unsichtbar (PDF 9.10).
- Die Vorschau ist verbindlich: „In die Playlist“ übernimmt genau die angezeigten Titel und würfelt nicht neu.
- Schon eingeplante Playlist-Titel zählen beim Wiederholungsschutz mit, nicht nur das Sendeprotokoll.

## Unterwegs gefunden und behoben
- **Tempo:** Die erste Fassung brauchte für 8 Stunden aus 5000 Titeln 104 Sekunden, der Grund war der Namensvergleich jedes Kandidaten mit jedem gespielten Titel. Jetzt werden Interpreten einmal pro Lauf gruppiert, Sperrzeiten per binärer Suche geprüft und Titel per gewichteter Stichprobe gezogen. 24 Stunden aus 5000 Titeln dauern etwa 1 Sekunde, ein Test wacht darüber.
- **Ähnlichkeit zu großzügig:** „Artist 1“ und „Artist 10“ galten als gleich. Namen mit unterschiedlichen Zahlen gelten jetzt nie als ähnlich, ganz kurze Namen nur bei exakter Gleichheit.
- **Genre und Jahr wurden nie gelesen.** Die Spalten gibt es seit E2, gefüllt wurden sie aber nicht, also hätten die Generator-Filter nichts gefunden. Jetzt liest Funkpult Genre, Jahr, Komponist und ISRC. Vorhandene Bibliotheken werden einmalig nachgelesen (Schema v4), von Hand Geändertes bleibt.
- **Nach einem Update lief der alte Sendekern weiter.** launchd hat keinen Grund für einen Neustart, die neue Oberfläche bekam deshalb „Unbekannter Pfad“. Jetzt trägt jeder Build eine Kennung, und die Oberfläche startet einen veralteten Kern einmal neu. Die Sendung setzt an derselben Stelle fort.
- **Befehls- und Generator-Ereignisse** wurden übersprungen, wenn gerade ein anderes Ereignis lief. Sie spielen selbst kein Audio und laufen jetzt immer pünktlich.
- **Oberfläche:** Mit 7 Tabs wurden die Beschriftungen abgeschnitten, das Theme gab allen Knöpfen eine Mindestbreite. Der Seitenbereich ist jetzt breiter, die Knöpfe sind schmaler, und die Hinweise an den Symbol-Knöpfen kommen als Tooltip.

## Datenübernahme
- Schema v3: Kategorien, Presets, Sendezeiten. Schema v4: Tag-Version. Vor jeder Migration wird automatisch gesichert (`backups/vor-migration-…`).
- Bestehende Playlist, Ereignisse, Bibliothek und Protokoll bleiben unverändert, das prüft `test_migration_…`.

## Testumfang
- 109 automatische Tests (nach E3: 85).
- Der Selbsttest der fertigen App prüft zusätzlich Generator-Vorschau, Übernehmen und Generator per Zeitplan.

## Nur auf deinem Mac prüfbar
- Generator mit deiner echten Bibliothek: Stimmen Genre und Jahr aus deinen Tags? Passen die Kategorien?
- Auto-Nachfüllen im Dauerbetrieb über Nacht.
- Darstellung der Tabs mit der Mac-Schrift (unter Linux geprüft, die Mac-Schrift ist etwas schmaler).

## Als Nächstes: E5 – Quellen mit Prioritätenliste, Cart Wall
- Eingänge: eigene Playlist bzw. Zeitplan, Soundkarte live, MP3-Stream als Relay, weitere Eingänge
- Prioritätenliste: Wer hat Vorrang? Umschalten per Oberfläche und Schnittstelle
- Overlay (Ereignis über Musik legen, Musik absenken), Cart Wall (Jingle-Tasten), Vorhören (PFL)
