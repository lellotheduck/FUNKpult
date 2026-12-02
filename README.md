# Funkpult 2.0 (Vorabversion)

Radioautomation für **macOS**: Ein **Sendekern** läuft im Hintergrund rund um die Uhr, spielt deine Playlist,
führt Ereignisse aus (z. B. den Stunden-Jingle) und sendet **direkt an Icecast oder Shoutcast**.
Die Oberfläche ist das Bedienpult. Schließt du sie oder stürzt sie ab, läuft die Sendung weiter.

> Diese Anleitung gilt für den Branch `neuaufbau`. Die stabile Version 1.0.x liegt auf `main`.
> Konzept und Etappen: [`docs/neuaufbau/`](docs/neuaufbau/).

## Installation
1. Neueste **Vorabversion** unter *Releases* öffnen und `Funkpult-AppleSilicon.dmg` (M1–M4) bzw.
   `Funkpult-Intel.dmg` laden.
2. DMG öffnen, **Funkpult** nach **Programme** ziehen (eine vorhandene 1.0-App wird ersetzt).
3. Erster Start: Systemeinstellungen → Datenschutz & Sicherheit → „Dennoch öffnen“
   (die App ist nicht bei Apple notarisiert).

**Beim ersten Start** übernimmt Funkpult automatisch die Daten von Version 1.0:
- Playlist in gleicher Reihenfolge
- Stunden-Jingle als Ereignis
- Audio-Einstellungen

Danach zeigt Funkpult einen kurzen Bericht. Die alte Datei `config.json` bleibt unverändert.

## So arbeitet Funkpult 2.0

| Teil | Aufgabe |
|---|---|
| **Sendekern** | Spielt, plant, streamt. Startet bei der Anmeldung automatisch (abschaltbar) und wird von macOS nach einem Absturz neu gestartet. Er macht dann am selben Titel und an derselben Stelle weiter. |
| **Oberfläche** | Bedienung. Kann geschlossen werden, die Sendung läuft weiter. Menü *Sendekern → Sendekern beenden* stoppt alles. |
| **Schnittstelle** | Externe Programme steuern Wiedergabe, Playlist und Einstellungen (siehe unten). |

Weitere Schutzfunktionen:
- **Sicherer Modus:** Stürzt der Kern 3-mal innerhalb von 10 Minuten ab, wird der verdächtige Titel übersprungen und oben ein roter Hinweis angezeigt.
- **Stille-Erkennung:** Nach 20 Sekunden Stille geht es zum nächsten Titel. Passiert das öfter, spielt die Musik aus dem Notfall-Ordner.
- **Ausfall des Audio-Geräts:** Fällt das Gerät weg (z. B. BlackHole entfernt), läuft der Stream mit einem Ersatztakt weiter.
- **Ruhezustand** wird verhindert, solange der Kern läuft.

## Musikbibliothek (Tab „Bibliothek“)
- **Ordner…** → Musikordner hinzufügen und Typ wählen: Musik, Jingle, Station-ID, Sweeper, Werbung, Nachrichten oder Sonstiges. Funkpult liest die Ordner samt Unterordnern ein und gleicht sie alle 10 Minuten ab („Jetzt einlesen“ sofort).
- **Titel erkennt Funkpult am Klang, nicht am Dateinamen.** Umbenannte, verschobene oder neu getaggte Dateien werden wiedererkannt. Abspielzähler, Sendeprotokoll und Playlist-Einträge bleiben erhalten.
- **Voranalyse** im Hintergrund, für jeden Titel einmal:
  - echte Länge
  - Stille am Anfang und Ende (wird übersprungen)
  - Ausklang (dort beginnt die Überblendung)
  - Lautheit nach EBU R128

  Grau dargestellte Titel sind noch nicht analysiert.
- Suche nach Titel, Interpret, Album, Genre oder Dateiname, Filter nach Typ und „fehlt/defekt“.
- **→ Ans Ende** / **→ Als Nächstes** übernimmt markierte Titel in die Playlist (Doppelklick = ans Ende).
  Mit **Typ ▾** änderst du den Typ der markierten Titel.

Jingles, Station-IDs, Sweeper, Werbung und Nachrichten werden nie überblendet. Sie stehen sauber zwischen
den Titeln.

**In der Playlist** gibt es zusätzlich:
- **💬 Kommentar:** eine Notiz, die nicht gespielt wird
- **🎲 Zufallstitel:** ein Platzhalter. Er spielt bei jedem Durchlauf einen anderen Titel eines Typs (z. B. „Jingle“) oder aus einem Ordner, zufällig ohne direkte Wiederholung oder der Reihe nach.

**Lautstärke angleichen** (Tab „Audio“, aus Wunsch optional, Standard aus):
- Alle Titel werden auf eine Ziel-Lautheit gebracht, für Webradio üblich −16 LUFS.
- Dabei hebt Funkpult keine Spitze über −1 dBTP und höchstens um 10 dB an.
- Der **Schutz-Limiter** (Standard an) verhindert Übersteuerung am Ausgang.

## Senden (Tab „Streams“)
*Neu* → Server-Typ (Icecast, Shoutcast v1, Shoutcast v2), Host, Port, Mount bzw. Stream-ID, Passwort,
Format (MP3, AAC, Opus, Ogg) und Bitrate eintragen → „Stream aktiv“.

- Mehrere Ziele gleichzeitig sind möglich.
- Bei Verbindungsabbruch verbindet Funkpult automatisch neu (nach 2 bis 30 Sekunden).
- Der Titel wird an den Server übertragen.
- Passwörter liegen im **macOS-Schlüsselbund**, nicht in der Datenbank.
- BUTT und BlackHole sind nicht mehr nötig. Der Audio-Ausgang (Tab „Audio“) bleibt als Option fürs Mithören.

## Ereignisse (Tab „⏰ Ereignisse“)
Ein Ereignis spielt eine Datei zu festen Zeiten. Einstellbar sind:
- **wie oft:** alle 5 Minuten bis täglich
- **zur Minute**
- **Zeitfenster:** von … bis … Uhr
- **Zeitpunkt:** *genau zur Uhrzeit* (mit Fade-Out) oder *nach dem laufenden Titel* (mit „max. warten“)
- **Fade-In** und **danach weiter:** an der Stelle, von vorn oder nächster Titel

Im Modus **MANUELL** (Knopf neben den Transporttasten) werden fällige Ereignisse nur gesammelt und von Hand gestartet.
Den vollständigen RadioBOSS-Zeitplan und die Zeitmarken bringt Etappe E3.

## Sendeprotokoll (Tab „Protokoll“)
Jeder gespielte Titel wird festgehalten: Zeit, Dauer und Quelle (Playlist, Ereignis, Notfall). Mit „Als CSV
exportieren“ bekommst du die Liste z. B. für die GEMA-Meldung.

## Externe Steuerung (Schnittstelle)
- Standardmäßig ist die Schnittstelle **nur auf diesem Mac** erreichbar. Unter *System → „Im Netzwerk erreichbar“* gibst du sie im Netzwerk frei. Das wirkt nach einem Neustart des Kerns.
- Unter *System → „Zugang anlegen…“* erzeugst du einen Schlüssel (Token) mit Rechten: **lesen**, **steuern**, **Einstellungen** oder **Verwaltung**. Der Schlüssel wird nur einmal angezeigt.
- Der Schlüssel gehört **immer in den Header**. Steht er in der URL, wird die Anfrage abgelehnt.
- Nach 10 Fehlversuchen wird die Absender-IP für 5 Minuten gesperrt.

```bash
curl -H "Authorization: Bearer fp_DEINTOKEN" http://MAC-ADRESSE:8737/api/v1/status
```

```bash
curl -X POST -H "Authorization: Bearer fp_DEINTOKEN" http://MAC-ADRESSE:8737/api/v1/player/next
```

```bash
curl -X PATCH -H "Authorization: Bearer fp_DEINTOKEN" -H "Content-Type: application/json" \
     -d '{"playback.crossfade": 2.5}' http://MAC-ADRESSE:8737/api/v1/settings
```

| Bereich | Aufruf | Recht |
|---|---|---|
| Lebenszeichen | `GET /api/v1/health` | – |
| Zustand (läuft, als Nächstes, Pegel, Streams, Ereignisse) | `GET /api/v1/status` | lesen |
| Wiedergabe | `POST /api/v1/player/play` (optional `{"item_id": …}`), `pause`, `stop`, `next`, `prev`, `seek` `{"position": s}`, `stop_after` `{"enabled": true}` | steuern |
| Playlist | `GET /api/v1/playlist`; `POST /api/v1/playlist/items` `{"paths": [...], "position": n}`; `DELETE /api/v1/playlist/items` `{"ids": [...]}`; `POST /api/v1/playlist/move` `{"ids": [...], "to": n}`; `POST /api/v1/playlist/clear`, `/shuffle` | lesen/steuern |
| Einstellungen | `GET /api/v1/settings`; `PATCH /api/v1/settings` `{"schlüssel": wert}` | lesen/Einstellungen |
| Ereignisse | `GET/POST /api/v1/events`; `PATCH/DELETE /api/v1/events/{id}`; `POST /api/v1/events/{id}/run` | lesen/Einstellungen/steuern |
| Streams | `GET/POST /api/v1/streams`; `PATCH/DELETE /api/v1/streams/{id}` | lesen/Einstellungen |
| Protokoll | `GET /api/v1/history?from=&to=&limit=`; `GET /api/v1/history.csv` | lesen |
| Geräte, Log | `GET /api/v1/devices`; `GET /api/v1/log?lines=300` | lesen |
| Bibliothek | `GET /api/v1/library?q=&type=&status=&order=&limit=&offset=`; `GET /api/v1/library/stats`; `PATCH /api/v1/library/tracks/{id}` (Typ, Tags, Cue-Punkte); `PATCH /api/v1/library/tracks` `{"ids": [...], "file_type": …}`; `POST /api/v1/library/scan`; `GET/POST /api/v1/library/roots`; `PATCH/DELETE /api/v1/library/roots/{id}` | lesen/steuern/Einstellungen |
| Playlist-Sondereinträge | `POST /api/v1/playlist/items` mit `{"track_ids": [...]}`, `{"kind": "comment", "text": …}` oder `{"kind": "track_list", "source": "type", "file_type": "jingle", "mode": "random"}`; `"position": "next"` = nach dem laufenden Titel | steuern |
| Verwaltung | `GET/POST /api/v1/tokens`; `DELETE /api/v1/tokens/{id}`; `POST /api/v1/system/backup`, `/restart`, `/shutdown` | Verwaltung |

Wichtige Einstellungs-Schlüssel:
- `playback.mode` (`auto` oder `manual`)
- `playback.crossfade`
- `playback.loop`
- `audio.volume`
- `audio.device`
- `silence.enabled`
- `emergency.folder`
- `nowplaying.file`
- `loudness.enabled`, `loudness.target_lufs`, `loudness.include_jingles`
- `audio.limiter`

Die Quellenwahl und die Prioritätenliste (Sendeplan, Live-Eingang, MP3-Stream) kommen mit Etappe E5 in die
Schnittstelle.

## Daten und Sicherung
Alles liegt in `~/Library/Application Support/Funkpult/`:

| Datei/Ordner | Inhalt |
|---|---|
| `funkpult.db` | SQLite-Datenbank |
| `backups/` | tägliche Sicherung, 14 Tage aufbewahrt, plus eine Sicherung vor jedem Datenbank-Update |
| `logs/funkpult.log` | Protokoll des Sendekerns |
| `journal.json` | Wiederanlauf-Stand |

## Entwicklung
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
```

```bash
.venv/bin/python -m pytest -q tests
```

```bash
.venv/bin/python Funkpult.py
```

```bash
.venv/bin/python Funkpult.py --core --console
```

```bash
.venv/bin/python Funkpult.py --selftest
```

Der erste Befehl richtet die Umgebung ein, der zweite führt die Tests aus. Die übrigen starten die Oberfläche (die den Kern bei Bedarf selbst startet), den Kern allein im Vordergrund und den Selbsttest. Der Build läuft über GitHub Actions (`.github/workflows/build-mac.yml`): Tests unter Linux und macOS, App bauen, Selbsttest der fertigen App, DMG, Vorabversion.
