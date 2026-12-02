# Etappenbericht E6 – Mehrere Bedienerinnen und Bediener, Mitschnitt, Umzug, Einrichtung

Stand: 02.12.2026 · Branch `neuaufbau`

## Umgesetzt

| Punkt | Status | Nachweis |
|---|---|---|
| M17 Benutzer mit PIN und Rollen (Moderation, Programmplanung, Admin) | ✅ | `test_users_roles_and_login`, `test_ui_users_login` |
| M17 Ohne Anmeldung nur zusehen (sobald es Benutzer gibt); ohne Benutzer alles wie bisher | ✅ | `test_users_roles_and_login`, Selbsttest |
| M17 Änderungsprotokoll mit Namen, auch fehlgeschlagene Anmeldungen | ✅ | `test_users_roles_and_login` (Audit) |
| Sperre nach 5 falschen PINs (1 Minute je Name), gesperrte Benutzer sofort abgemeldet | ✅ | `test_login_lockout`, `test_users_roles_and_login` |
| Mindestens ein aktiver Admin bleibt, erster Benutzer ist Admin | ✅ | `test_users_roles_and_login` |
| Notfall: alle Benutzer zurücksetzen über die Kommandozeile | ✅ | `test_reset_users_cli` |
| Automatisch abmelden nach X Minuten | ✅ | `test_ui_users_login` |
| Token-Verwaltung (M20): Zugänge mit Rechten, „zuletzt benutzt“, entziehen | ✅ (seit E1) | `test_scoped_tokens` |
| S-7 Mitschnitt: stündliche MP3, Ordner, Bitrate, Löschfrist, Speicherplatz-Prüfung | ✅ | `test_archive.py`, Selbsttest |
| S-9 Export als ZIP (optional mit Jingles/Cart/Zeitplan-Dateien) | ✅ | `test_export.py`, Selbsttest |
| S-9 Import mit Pfad-Umschreibung (anderer Benutzerordner), Sicherung vorher, Übernahme beim Neustart | ✅ | `test_export_import_roundtrip_with_path_remap` |
| S-8 Einrichtungsassistent: Ausgabe + Testton, Musik-/Jingle-Ordner, Stream + Verbindungstest, Admin | ✅ | `test_ui_wizard_and_export` |

## Entscheidungen
- **Benutzer sind freiwillig.** Ohne Benutzer bleibt alles wie bisher, für den Ein-Personen-Betrieb gibt es keine zusätzliche Hürde.
- **Rollen = vorhandene Rechte-Stufen der Schnittstelle** (steuern, einstellen, Admin). So gilt für die Oberfläche und für externe Programme dieselbe Logik.
- **Sitzungen liegen nur im Speicher des Sendekerns.** Nach einem Neustart des Kerns (z. B. Update) meldet man sich neu an. Die Sendung läuft unabhängig davon weiter.
- **Ehrliche Grenze:** Die Anmeldung ist eine Bedien-Sperre mit Protokoll für den gemeinsamen Studio-Mac. Gegen jemanden, der unter demselben macOS-Benutzer an die Dateien geht, schützt sie nicht. Das steht so auch in der Anleitung.
- **Export ohne Musik und ohne Stream-Passwörter.** Musik ist zu groß und wird über die Pfad-Umschreibung wiedergefunden. Passwörter bleiben im Schlüsselbund.
- **Import erst beim Neustart.** So wird während der Sendung nie die Datenbank getauscht, und die alte wird vorher gesichert.

## Unterwegs gefunden und behoben
- **Mitschnitt:** Das Aufräumen lief direkt nach dem Öffnen der neuen Stundendatei. Der Tagesordner war in diesem Moment noch leer und wurde gelöscht, die Aufnahme dieser Stunde ging verloren. Jetzt wird vorher aufgeräumt und der aktuelle Tag nie angefasst.
- **Streams und Mitschnitt teilen sich das Programmsignal.** Bisher konnte nur eine Gruppe von Abgriffen registriert sein. Jetzt verwaltet jeder Nutzer seine eigenen, und das Abschalten der Streams beendet den Mitschnitt nicht mehr.
- **Testton** steht nicht im Sendeprotokoll.
- **Quellen-Dialog:** Ein Ladefehler öffnete eine modale Meldung. Bei einer kurzen Störung blockierte das die Bedienung, bis man sie wegklickte; im Test fiel das als Hänger auf. Jetzt steht der Fehler still im Dialog, der sich ohnehin regelmäßig aktualisiert.

## Datenübernahme
- Schema v6: Tabelle `users`. Vorher wird automatisch gesichert. Ohne angelegte Benutzer verhält sich Funkpult unverändert.
- Ein Import über ZIP sichert die bisherige Datenbank als `backups/…-vor-import.db`.

## Testumfang
- 136 automatische Tests (nach E5: 126).
- Der Selbsttest der fertigen App prüft zusätzlich:
  - Mitschnitt läuft und Datei wird geschrieben
  - ZIP-Export mit Medien, ZIP wieder einlesbar
  - Benutzer: ohne Anmeldung gesperrt, Anmeldung bedient, Protokoll mit Namen

## Nur auf deinem Mac prüfbar
- **Mitschnitt über Stunden:** Dateigröße bei 128 kbit/s etwa 58 MB pro Stunde, Löschfrist über Tage.
- **Umzug auf einen anderen Mac:** ZIP exportieren, auf dem Ziel importieren, Musikordner prüfen, Stream-Passwort neu eingeben.
- **Assistent:** Testton auf deinem Ausgabegerät, Verbindungstest mit deinem echten Server.

## Als Nächstes: E7 – Feinschliff und Abschlussprüfung (Phase 5)
- Offene Kleinigkeiten aus den Berichten, darunter:
  - Relay „einmal abspielen“
  - Datei aus dem Netz als Zeitplan-Aktion
  - Mikrofon über Musik
- Prüfung von S1–S15 Punkt für Punkt und der Datenübernahme aus 1.0.x
