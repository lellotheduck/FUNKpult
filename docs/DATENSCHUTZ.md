# Datenschutz – was Funkpult speichert und sendet

Stand: Funkpult 2.0 (Branch `neuaufbau`). Diese Seite beschreibt die Software. Für die Daten deiner Hörerinnen und
Hörer bei deinem Stream-Anbieter gilt dessen Erklärung.

## Kurz
- Funkpult **meldet nichts nach Hause**: keine Telemetrie, keine Nutzungsstatistik, keine Absturzberichte und keine
  automatische Update-Prüfung.
- Netzwerkverbindungen gibt es nur zu Zielen, die **du selbst eingetragen** hast: Stream-Server, Webhook-Adresse,
  Stream-Relays. Die Steuer-Schnittstelle ist standardmäßig nur auf diesem Mac erreichbar.
- Alle Daten liegen lokal auf deinem Mac, unter `~/Library/Application Support/Funkpult/`. Passwörter und Tokens
  liegen im macOS-Schlüsselbund.

## Was lokal gespeichert wird

| Daten | Wo | Wie lange |
|---|---|---|
| Playlist, Bibliothek (Pfade, Tags, Analysewerte), Zeitplan, Generator, Quellen, Cart Wall, Einstellungen | Datenbank `funkpult.db` | bis du sie änderst oder löschst |
| **Sendeprotokoll**: gespielte Titel mit Zeit, Dauer und Quelle | Datenbank | unbegrenzt (Nachweis z. B. für die GEMA); exportierbar als CSV |
| **Benutzer**: Name, Rolle, Zeit der letzten Anmeldung. Die PIN liegt nur als gesalzener Hash vor (PBKDF2), nie im Klartext | Datenbank | bis zum Löschen des Benutzers |
| **Änderungsprotokoll**: wer wann was geändert hat, fehlgeschlagene Anmeldungen. Bei Anmeldungen aus dem Netz wird die **IP-Adresse** des Geräts vermerkt | Datenbank | 1 Jahr, danach automatisch gelöscht (einstellbar unter `audit.keep_days`, 0 = nie) |
| Anmelde-Sitzungen (Browser-Fernbedienung, Oberfläche) | nur im Arbeitsspeicher des Sendekerns | bis Abmelden, Ablauf oder Neustart |
| Stream-Passwörter, Webhook-Token, Stream-Schlüssel des Video-Servers | macOS-Schlüsselbund | bis zum Löschen in Funkpult |
| Zugänge (Tokens) für die Schnittstelle | Datenbank, nur als Hash | bis zum Entziehen |
| Tägliche Sicherung der Datenbank | `backups/` | 14 Tage; Sicherungen vor einem Schema-Update bleiben, bis du sie löschst |
| Protokolldatei (Log): Abläufe, Fehler, Titel, Anmeldungen | `logs/` | rotierend, höchstens etwa 55 MB (10 × 5 MB) |
| Mitschnitt des Programms (wenn eingeschaltet) | eingestellter Ordner | Löschfrist, Standard 30 Tage |
| Titel-Datei (Now Playing) | eingestellte Datei | wird bei jedem Titelwechsel überschrieben |

Die Browser-Fernbedienung legt ihr Anmelde-Token nur im **Sitzungsspeicher des Browser-Tabs** ab
(`sessionStorage`). Es ist weg, sobald der Tab geschlossen wird. Cookies setzt sie nicht.

## Was Funkpult ins Netz sendet

| Wohin | Was | Wann |
|---|---|---|
| **Stream-Server** (Icecast/Shoutcast), von dir eingetragen | dein Programm als Audio, Titel und Interpret, Sendername und -beschreibung, Zugangsdaten | während der Sendung |
| **Webhook-Adresse** (wenn eingeschaltet) | Ereignis, Anzeige-Titel, Titel, Interpret, Quelle, Zeitpunkt, „Funkpult“ und die Versionsnummer, optional dein Token. **Keine Dateipfade** | bei jedem Titelwechsel |
| **Video-Server** (wenn eingeschaltet), von dir eingetragen | dein Programm als Video: Ton und Bild der Quelle auf Sendung (sonst schwarz), Stream-Schlüssel | während der Video-Stream eingeschaltet ist |
| **Stream-Relays**, von dir eingetragen | eine normale Abruf-Anfrage, wie bei einem Webradio-Player | während die Quelle eingeschaltet ist |

## Kamera und Mikrofon
- Funkpult greift nur auf Eingänge und Bild-Geräte zu, die du in einer Quelle eingetragen hast, und nur solange die
  Quelle eingeschaltet ist (Bild-Geräte zusätzlich nur, solange der Video-Stream läuft).
- Bilder und Ton werden nicht gespeichert. Ausnahme: der Mitschnitt, wenn du ihn einschaltest (nur Ton).

## Was Funkpult aus dem Netz annimmt
- Die **Steuer-Schnittstelle** und die **Browser-Fernbedienung** hören auf Port 8737. Standardmäßig nur auf diesem Mac,
  im Netzwerk erst nach *System → „Im Netzwerk erreichbar“*.
- Zugriff nur mit Zugang (Token im Header) oder mit Name und PIN. Fehlversuche werden gesperrt und protokolliert.
- Die Verbindung ist **unverschlüsselt (http)**. Deshalb gilt: nur im eigenen Netz verwenden und nicht per
  Portfreigabe ins Internet stellen. Für Zugriff von unterwegs eignet sich ein VPN zum Studio-Netz.

## Daten löschen
- Einzelne Benutzer, Zugänge, Streams, Mitschnitte: in Funkpult.
- Alles: Funkpult beenden und den Ordner `~/Library/Application Support/Funkpult/` löschen. Die Einträge im
  Schlüsselbund heißen „Funkpult“; du findest sie in der Schlüsselbundverwaltung.
- Die Daten von Version 1.0.x (`config.json`) liest Funkpult 2.0 nur einmal. Die Datei wird nie verändert.
