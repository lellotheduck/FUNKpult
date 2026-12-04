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
  - Ausklang (dort beginnt die Überblendung; bei kurzen Titeln wie Intros wird höchstens ein Viertel der Länge überblendet)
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

## Zeitplan (Tab „Zeitplan“) – wie RadioBOSS
Ein Ereignis **fügt seine Titel als geplante Einträge (⏰, orange) in die Playlist ein**. Du siehst also vorher,
was kommt. Nach dem Abspielen verschwinden die geplanten Einträge wieder. **Neu / Bearbeiten** öffnet den
Editor mit drei Bereichen:

| Bereich | Inhalt |
|---|---|
| **Was** | Name, Gruppe, Farbe. Aktionen, beliebig viele und der Reihe nach: Datei (auch mit Platzhaltern wie `news_?yyyy?mm?dd_?hh.mp3`), Ordner (zufällige, neueste, älteste, erste oder alle Dateien), M3U-Playlist, Zufallstitel eines Typs, **Generator** (Preset in die Playlist erzeugen, siehe unten), **Befehle** (Play, Stop, Pause, Weiter, Lautstärke, Zeitplan an/aus, Ereignis/Gruppe ein/aus, Playlist leeren). |
| **Wann** | Datum (oder ab sofort), einmalig oder jährlich. Uhrzeiten (`06:00, 18:30`) oder Stunden × Minuten (`6-21` × `0, 30`). Wochentage, Wochen im Monat (z. B. 2. und letzter Sonntag), „alle X Min., höchstens Y-mal“, Ablaufdatum (danach keine Starts mehr, deaktivieren oder löschen). Darunter erscheinen sofort die nächsten Termine. |
| **Wie** | Einfügen: nach dem laufenden Titel, nach den geplanten Titeln, ans Ende, geplante ersetzen oder Playlist ersetzen. Start **sofort** (mit Fade-Out) oder **nach dem laufenden Titel** (mit „max. warten“, danach sofort spielen oder verwerfen). Danach: Playlist an der Stelle fortsetzen, Titel von vorn oder nächster Titel. Außerdem: Sweeper davor, „Ende zur Startzeit“, mischen, Ereignisname als Streamtitel, nicht ausführen, wenn gestoppt bzw. wenn noch geplante Titel anstehen. **Über die Musik legen (Overlay):** Die Datei läuft über der Musik, die um X dB abgesenkt wird – z. B. Verkehrsmeldung über ein Musikbett. |

Weitere Bedienelemente im Tab:
- **ZEITPLAN AN/AUS** schaltet alle Ereignisse ab, auf Wunsch für X Minuten.
- **Gruppen ▾** schaltet ganze Gruppen, z. B. „Werbung“.
- **Tagesübersicht** zeigt alle Termine eines Tages als Balken. Überschneidungen sofortiger Ereignisse sind rot markiert.

Unten im Tab stehen die **letzten Ausführungen** mit Ergebnis: gespielt, übersprungen, verpasst, verworfen usw. Im Modus **MANUELL** werden fällige Ereignisse nur gesammelt und von Hand gestartet.

Sommerzeit ist berücksichtigt:
- Ein Termin um 02:30 am Umstellungstag im März löst um 03:00 einmal aus.
- Im Oktober löst er nur einmal aus, obwohl es 02:30 zweimal gibt.

**Stunden-Jingle:** Er ist aus der Hauptansicht verschwunden und steht unter **Funkpult → Einstellungen… (⌘,)** bzw. unter dem ⚙-Knopf.

## Generator (Tab „Generator“) – wie RadioBOSS
Der Generator stellt aus deiner Bibliothek eine Playlist zusammen – nach Regeln statt nach Zufall.

**1. Kategorien** (Knopf *Kategorien…*): Eine Kategorie sagt, *woraus* gewählt wird.
- Quelle: Dateityp (z. B. Musik), Ordner, Bibliotheksordner oder ganze Bibliothek
- Filter: Genre, Interpret, Jahr von/bis, Länge von/bis
- Auswahl: **zufällig** (gewichtet nach Priorität), **der Reihe nach** (merkt sich die Stelle, z. B. Hörbuch-Teile) oder **Serie** (pro Lauf ein Teil weiter)
- **Priorität** 0–100 plus Regeln, z. B. „Genre = NDW → +20“, „zuletzt gespielt vor Tagen > 30 → +10“. Unter 0 = gesperrt.
- „Wiederholungsschutz ignorieren“ für Jingles und Station-IDs (dann nur nie zweimal direkt hintereinander)

Bei Auswahl einer Kategorie zeigt die Liste, wie viele Titel und Interpreten sie gerade enthält.

**2. Presets** (*Neu* / *Bearbeiten*): Ein Preset ist die **Rotation**, z. B. „1 × Pop-Hits, 2 × Musik,
10 Minuten Musik, 1 × Station-ID“. Sie wird wiederholt, bis die gewünschte Dauer erreicht ist. Einträge können
„nur einmal am Anfang“ (Intro) oder „am Ende“ (Outro) stehen. Im Bereich **Wiederholungsschutz**:
- Gleicher Interpret / Titel / Album / Songtitel frühestens nach X Minuten
- „Nicht zur gleichen Zeit wie gestern“
- Interpreten werden zerlegt: „Calvin Harris feat. Rihanna“ sperrt auch Rihanna. „The Beatles“ = „Beatles“, „Beyoncé“ = „Beyonce“, ähnliche Schreibweisen ab einstellbarer Ähnlichkeit.
- **Verwandte Interpreten** (eine Gruppe pro Zeile), z. B. `Mark Forster, Lea`
- Berücksichtigt das Sendeprotokoll und die Titel, die schon in der Playlist stehen

Reichen die Titel nicht, **lockert der Generator die Regeln Schritt für Schritt** (Songtitel → Album → halbe
Sperrzeiten → nur Titelsperre) und schreibt jede Lockerung ins Protokoll unter der Vorschau. Gelockerte Titel
sind in der Vorschau gelb.

**3. Erzeugen:** Preset wählen, Dauer und ggf. Startzeit (z. B. `06:00` für morgen früh) → **Vorschau** →
**→ In die Playlist**. Einfügen ans Ende, nach dem laufenden Titel oder „alles danach ersetzen“. Erzeugte
Titel sind ganz normale Playlist-Einträge mit Überblendung.

**Automatisch:**
- **Auto-Nachfüllen** (unten im Tab): Reicht die Playlist nur noch X Minuten, hängt Funkpult Y Minuten aus dem Preset an. Nur im Modus AUTOMATIK und während gesendet wird.
- **Per Zeitplan:** Aktion „+ Generator“ im Ereignis-Editor, z. B. jeden Tag um 23:00 das Morgenprogramm ab 06:00 erzeugen.

**Sendezeiten (Dayparting):** In der Bibliothek Titel markieren → **Sendezeiten…** → im Raster (7 Tage × 24
Stunden) festlegen, wann sie laufen dürfen, z. B. ruhige Titel nur abends. Der Generator hält sich daran.
Titel mit Sendezeiten sind in der Bibliothek grün.

Genre, Jahr und Komponist liest Funkpult aus den Tags. Bei vorhandenen Bibliotheken passiert das einmalig beim
nächsten Abgleich; von Hand geänderte Angaben bleiben erhalten.

## Quellen und Live (Leiste „QUELLEN“ über der Playlist)
Funkpult kennt mehrere **Quellen** in einer **Prioritätenliste** – links bzw. oben steht, was Vorrang hat:

| Quelle | bereit, wenn … |
|---|---|
| **Soundkarten-Eingang** (z. B. Studio-Mikrofon, Mischpult) | ein Signal über der Schwelle anliegt (mit Ein- und Ausschaltverzögerung) – oder dauerhaft („immer“) |
| **Stream-Relay** (MP3/AAC/Ogg-Adresse, z. B. ein anderer Icecast-Mount oder Nachrichten als MP3 im Netz) | Daten ankommen; bricht die Verbindung ab, verbindet Funkpult selbst neu |
| **Zeitplan-Ereignisse** | gerade ein Ereignis spielt |
| **Playlist (Automatik)** | immer – das ist die Rückfallebene |

**Auf Sendung geht immer die höchste Quelle, die eingeschaltet und bereit ist.** Umgeschaltet wird mit
Überblendung. Übernimmt eine Live-Quelle, blendet die Playlist aus und **bleibt stehen**; danach geht es an
derselben Stelle weiter. Oben steht dann rot „🎙 LIVE: …“.

- **Klick auf eine Live-Quelle** in der Leiste schaltet sie ein oder aus.
- **Quellen…** öffnet die Liste: ▲/▼ ändert den Vorrang, *+ Soundkarte* / *+ Stream-Relay* legt neue an.
- **Zeitplan vor oder hinter Live?** Steht „Zeitplan-Ereignisse“ *über* der Live-Quelle, unterbrechen z. B. die
  Nachrichten die Live-Sendung, danach geht es live weiter. Steht er *darunter*, warten fällige Ereignisse und
  laufen sofort, wenn die Live-Quelle endet.
- Per Zeitplan: Befehle „Quelle einschalten/ausschalten“, z. B. 12:00 Netz-Nachrichten an, 12:05 aus.
- Jede Live-Phase steht im **Sendeprotokoll** (Art „live“).
- **Mikrofon-Freigabe:** Beim ersten Soundkarten-Eingang fragt macOS nach. Später unter *Systemeinstellungen →
  Datenschutz & Sicherheit → Mikrofon → Funkpult*. Hinweis: Da die Vorabversionen nicht von Apple signiert sind,
  kann macOS nach einem Update erneut fragen.

### Eingang und Kanäle auswählen (Focusrite, Dante, Mischpult)
Im Quellen-Dialog (*Quellen… → + Soundkarte* oder Doppelklick auf eine Soundkarte) wählst du beides aus Listen:
- **Eingang:** alle Audio-Eingänge des Macs, z. B. „Scarlett 2i2 USB“. **Neu suchen** fragt macOS erneut nach den
  Geräten – nötig, wenn du ein Interface erst nach dem Start von Funkpult angesteckt hast. Ist es neu, bietet
  Funkpult **„Sendekern jetzt neu starten“** an (1–2 s Pause, danach geht es an derselben Stelle weiter).
  Ein gespeichertes, gerade nicht angestecktes Gerät bleibt eingetragen und wird markiert.
- **Kanäle:** Stereo-Paare („1+2 (Stereo)“, „3+4 (Stereo)“ …) und Einzelkanäle („1 (Mono)“ …), passend zur
  Kanalzahl des Geräts. Ein Mono-Kanal wird auf beide Seiten gelegt.

Beispiele:
- **Focusrite (Scarlett) mit Mikrofon an Eingang 1:** Eingang „Scarlett …“, Kanäle „1 (Mono)“.
- **Dante:** Mit *Dante Virtual Soundcard* (oder Dante Via) erscheint Dante als normaler Eingang mit vielen Kanälen.
  Für ein Stereo-Signal das Paar wählen, auf das du es im Dante Controller geroutet hast, z. B. „9+10 (Stereo)“.
  Das **Bild** von Dante AV trägst du in derselben Quelle unter „Bild“ ein – siehe *Video-Stream* unten.

### Mikrofon über der Musik (Moderation ohne Ausblenden)
Im Quellen-Dialog hat jede Soundkarte bzw. jedes Relay die Einstellung **„Auf Sendung: über der Musik“**: Sobald das
Mikrofon Signal hat, läuft die Musik **weiter**, wird aber um den eingestellten Wert abgesenkt (Standard −12 dB) –
typisch für Moderation über das Intro. Ist das Mikrofon wieder still, kommt die Musik zurück. Die Playlist
bleibt dabei nicht stehen. Oben steht „🎙 … über der Musik“, in der Quellenleiste trägt die Quelle ein ⤵, im
Sendeprotokoll steht „(über Musik)“. Mit **„ersetzt die Musik“** verhält sich die Quelle wie bisher (Playlist hält an).

## Cart Wall (Knopf „🎛 Cart Wall“)
Ein eigenes Fenster mit Jingle-Tasten (4 × 6 je Seite, beliebig viele Seiten):
- **Klick** = abspielen, **nochmal** = ausblenden. Die Taste wird grün und zeigt die Restzeit.
- Die Tasten laufen **über** der Musik. Pro Taste einstellbar: Musik absenken um 0–30 dB, Schleife, Farbe,
  **Tastenkürzel** (z. B. F1 oder `q` – wirkt im Haupt- und Cart-Fenster, nicht beim Tippen in Feldern).
- **Belegen:** leere Taste anklicken oder eine Audiodatei aus dem Finder auf die Taste ziehen.
  Rechtsklick (bzw. ctrl-Klick) = bearbeiten, vorhören, leeren.
- Die Tasten sind vorgeladen und starten ohne Verzögerung. Jede gespielte Taste steht im Sendeprotokoll.

## Vorhören
**🎧** in der Bibliothek (und im Cart-Tasten-Dialog) spielt den Titel nur auf dem **Mithör-Ausgang** (Tab
„Audio“), sonst auf dem Standard-Ausgabegerät – nie auf Sendung. Läuft auf dem Mithör-Ausgang das Programm,
wird es dort währenddessen stummgeschaltet. Nochmal klicken = stopp.

## Mehrere Personen am Sender (Menü „Benutzer“)
Ohne Benutzer bedient jeder am Mac alles – wie bisher. Sobald unter **Benutzer → Benutzer verwalten…** (oder im
Tab „System“) Benutzer angelegt sind, gilt:
- Ohne Anmeldung kann nur **zugesehen** werden. Wer etwas bedient, wird nach Name und PIN gefragt.
- **Rollen:** *Moderation* (Wiedergabe, Playlist, Cart Wall, Quellen schalten), *Programmplanung* (zusätzlich
  Zeitplan, Generator, Bibliothek, Einstellungen), *Admin* (zusätzlich Benutzer, Zugänge, System). Der erste
  Benutzer ist immer Admin; mindestens ein Admin bleibt immer.
- Unten rechts steht, wer angemeldet ist – Klick darauf: abmelden, Benutzer wechseln, eigene PIN ändern.
- **Automatisch abmelden** nach 5–60 Minuten ohne Bedienung (Tab „System“).
- **Änderungsprotokoll** (Benutzer → Änderungsprotokoll…): wer hat wann was geändert, auch fehlgeschlagene Anmeldungen.
  Einträge älter als **1 Jahr** löscht Funkpult automatisch (Einstellung `audit.keep_days`, 0 = nie löschen).
- Nach 5 falschen PINs ist der Name 1 Minute gesperrt, bei weiteren Fehlversuchen zunehmend länger (höchstens 1 Stunde).
- **PIN vergessen und kein Admin mehr da?** Im Terminal:
  `/Applications/Funkpult.app/Contents/MacOS/Funkpult --benutzer-zuruecksetzen` – löscht alle Benutzer, danach
  geht es wieder ohne Anmeldung.

Ehrlicher Hinweis: Das ist eine Bedien-Sperre mit Protokoll für den gemeinsamen Studio-Mac – kein Schutz gegen
jemanden, der unter demselben macOS-Benutzer direkt an die Dateien geht. Die Sendung selbst läuft unabhängig von
An- und Abmeldungen weiter.

## Video-Stream: Bild und Ton an einen eigenen Server (Tab „Streams“)
Zusätzlich zum Radio-Stream kann Funkpult das Programm als **Video** an deinen eigenen Server schicken
(z. B. Owncast, MediaMTX, nginx-rtmp). Der Radio-Stream (Icecast/Shoutcast) läuft unverändert daneben.

- **Ton:** immer das Programm, also genau das, was auch im Radio läuft.
- **Bild:** von der Quelle, die gerade auf Sendung ist, wenn bei ihr ein Bild-Gerät eingetragen ist. Ist keine
  solche Quelle auf Sendung (z. B. Musik aus der Playlist), ist das Bild **schwarz**.
- Bild und Ton bleiben auch über viele Stunden synchron (die Bilder laufen im Takt des Tons).

**Einrichten**
1. *Streams → Video-Stream → Einrichten…*: Server-Adresse (`rtmp://…` oder `rtmps://…`), Stream-Schlüssel
   (liegt im Schlüsselbund), Bildgröße, Bilder/s, Bitraten. Encoder „automatisch“ nimmt die Apple-Hardware (kaum
   Prozessorlast).
2. *Quellen… → Soundkarte* (z. B. „Dante“): Eingang und Kanäle für den Ton wie gewohnt, dazu unter **„Bild“** das
   Bild-Gerät. In der Quellenleiste trägt die Quelle dann ein 🎥.
3. Beim ersten Mal fragt macOS nach der **Kamera-Freigabe** (ein Capture-Gerät gilt für macOS als Kamera). Später
   unter *Systemeinstellungen → Datenschutz & Sicherheit → Kamera → Funkpult*.

**Dante AV am Mac:** Für Dante-Video gibt es von Audinate keine Mac-Software (Dante Studio ist für Windows). Der Weg
ist deshalb: Dante-AV-Empfänger (Decoder) → HDMI oder SDI → **Capture-Gerät** (z. B. von Blackmagic, AJA oder Elgato)
→ erscheint am Mac als Kamera und damit in der Liste „Bild“. Den Stereoton holst du über die Dante Virtual
Soundcard in dieselbe Quelle (Kanal-Paar wählen) – oder über den Audio-Eingang des Capture-Geräts.

**Ausprobieren ohne Kamera:** In der Liste „Bild“ gibt es **„Testbild (Funkpult)“** – damit lässt sich der ganze Weg
bis zum Server testen.

Gut zu wissen:
- SRT (`srt://…`) geht nur, wenn das verwendete ffmpeg SRT kann. Das in Funkpult eingebaute kann es nicht, RTMP ja.
- **Lippensynchron:** Durch Decoder und Capture-Gerät kommt das Bild oft etwas später als der Ton. Unter
  *Einrichten… → „Ton verzögern (ms)“* gleichst du das aus (typisch 40–150 ms). Negative Werte verzögern stattdessen
  das Bild (höchstens ±1000 ms).

## Titel an eine Website schicken (Tab „Streams“ → Webhook)
Zusätzlich zur Titel-Datei kann Funkpult bei jedem Titelwechsel den aktuellen Titel an eine Adresse schicken
(Homepage-Widget, Chat-Bot, Player einer Website):
- **POST** (Standard): JSON, z. B. `{"event": "track", "display": "Interpret - Titel", "title": …, "artist": …, "source": "playlist"}`.
  Bei Live heißt `event` „live“, bei Stopp „stop“.
- **GET**: Platzhalter in der Adresse, z. B. `https://meine-seite.de/np.php?song={display}` – verfügbar sind
  `{display} {title} {artist} {source} {event}`.
- Optional ein **Token** (wird als `Authorization: Bearer …` gesendet und im Schlüsselbund abgelegt).
- „Speichern und testen“ schickt einen Probe-Titel. Ein langsamer oder ausgefallener Server hält die Sendung nie auf;
  Fehlschläge werden wiederholt und angezeigt. Lokale Dateipfade werden nie mitgeschickt.

## Fernbedienung im Browser (Handy, Tablet, zweiter Rechner)
Der Sendekern bringt eine kleine Bedien-Seite mit. Die Adresse steht im Tab **System** („Fernbedienung im Browser“,
mit *Öffnen* und *Kopieren*):
- Auf diesem Mac: `http://127.0.0.1:8737/`
- Vom Handy im selben WLAN: zuerst *System → „Im Netzwerk erreichbar“* einschalten, dann die angezeigte Adresse
  (z. B. `http://192.168.1.20:8737/`) im Browser öffnen.

Anmeldung mit **Name und PIN** (wenn Benutzer angelegt sind – es gelten dieselben Rollen) oder sonst mit einem
**Zugang (Token)**. Die Seite zeigt den laufenden Titel mit Restzeit und Als-Nächstes, Start/Pause/Stopp/Weiter,
die Quellen (Live-Quellen per Tipp ein/aus), die Cart Wall und die nächsten Playlist-Einträge.

Sicherheit: Die Seite lädt nichts von außen, das Token bleibt nur bis zum Schließen des Tabs gespeichert. Falsche
PINs sperren den Namen zunehmend länger (1, 2, 4 … Minuten, höchstens 1 Stunde), und zusätzlich wird ein Gerät,
das viele Namen durchprobiert, gesperrt. Die Verbindung ist **unverschlüsselt (http)** – nur im eigenen Netz
verwenden, nicht per Portfreigabe ins Internet stellen.

## Mitschnitt (Tab „Streams“, unten)
„Programm stündlich als MP3 mitschneiden“: Funkpult nimmt genau das auf, was gesendet wird (inkl. Live und Cart),
eine Datei pro Stunde: `Musik/Funkpult Mitschnitt/2026-12-02/2026-12-02_14-00.mp3`. Ordner, Bitrate und
**Löschfrist** (Standard 30 Tage) sind einstellbar; ältere Mitschnitte löscht Funkpult selbst. Bei weniger als
500 MB freiem Speicher pausiert der Mitschnitt mit Hinweis.

## Sender sichern und umziehen (Tab „System“)
- **Sender exportieren…** schreibt eine ZIP mit allem: Playlist, Bibliothek mit Analysen, Zeitplan, Generator,
  Quellen, Cart Wall, Streams, Benutzer, Protokoll – auf Wunsch mit Jingles, Cart- und Zeitplan-Dateien. Die Musik
  selbst bleibt draußen (zu groß); sie wird am Ziel über die Ordner wiedergefunden.
  **Stream-Passwörter sind nicht enthalten** (Schlüsselbund) – am neuen Mac unter „Streams“ neu eingeben.
- **Importieren…** zeigt, was in der ZIP steckt, und schlägt die Pfad-Umschreibung vor (z. B. anderer
  Benutzerordner `/Users/alt` → `/Users/neu`). Die bisherige Datenbank wird gesichert, dann startet der Sendekern
  neu und übernimmt den Import.
- Zusätzlich sichert Funkpult die Datenbank weiterhin **täglich automatisch** (14 Tage, `backups/`).

## Einrichtungsassistent (Datei → Einrichtungsassistent…)
Erscheint bei einer leeren Installation von selbst: Audio-Ausgang mit **Testton**, Musik- und Jingle-Ordner,
Stream mit **Verbindungstest**, optional ein Admin. Jeder Schritt lässt sich überspringen.

## Container (▣ in der Playlist)
Mehrere Einträge markieren und **▣** klicken: Sie werden zu einem **Container** – einem Block, der zusammenbleibt,
z. B. Nachrichten-Intro + Nachrichten + Wetter oder ein Werbeblock.
- Der Block wird nie getrennt: Einfügen mitten hinein landet dahinter, Verschieben und Mischen bewegt ihn als Ganzes.
- **Weiche Zeitmarken** und Ereignisse „nach dem laufenden Titel“ warten, bis der ganze Block durch ist.
  **Harte** Marken schneiden weiterhin pünktlich.
- **Weiter** (⏭) überspringt den Rest des Blocks.
- In der Playlist ist der Block mit ┏ ┃ ┗ und seinem Namen gekennzeichnet. ▣ auf einem Container: umbenennen oder auflösen.

## Zeitmarken (⏱ in der Playlist)
Mit dem Knopf **⏱** fügst du eine Zeitmarke mit Uhrzeit hinter dem markierten Eintrag ein:
- **weich:** Wenn die Uhrzeit erreicht ist, spielt der laufende Titel zu Ende. Danach geht es direkt **hinter** der Marke weiter, Titel dazwischen entfallen.
- **hart:** Zur Uhrzeit wird ausgeblendet, und es geht sofort hinter der Marke weiter.

Ist die Playlist zu früh dran, läuft sie einfach durch die Marke hindurch. Jede Marke löst pro Tag einmal aus.

In der Playlist steht an jeder Marke, ob die Playlist voraussichtlich **zu früh (−, grün)** oder **zu spät (+, rot)** dort ankommt. Titel, die eine Marke überspringen wird, sind als „entfällt“ markiert.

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
| Zeitplan | `GET/POST /api/v1/events`; `PATCH/DELETE /api/v1/events/{id}`; `POST /api/v1/events/{id}/run`; `GET /api/v1/events/preview?date=JJJJ-MM-TT` (Tagesübersicht mit Konflikten); `GET/PATCH /api/v1/events/groups` `{"name", "enabled"}`; `PUT /api/v1/scheduler` `{"enabled": false, "off_minutes": 30}` | lesen/Einstellungen/steuern |
| Zeitmarke | `POST /api/v1/playlist/items` `{"kind": "marker", "time": "11:00", "mode": "hard"}` | steuern |
| Streams | `GET/POST /api/v1/streams`; `PATCH/DELETE /api/v1/streams/{id}` | lesen/Einstellungen |
| Protokoll | `GET /api/v1/history?from=&to=&limit=`; `GET /api/v1/history.csv` | lesen |
| Geräte, Log | `GET /api/v1/devices`; `GET /api/v1/devices/rescan` (frisch suchen); `GET /api/v1/devices/video` (Bild-Geräte); `GET /api/v1/log?lines=300` | lesen |
| Video-Stream | `GET /api/v1/video` (Zustand, Bild-Quelle); Einstellungen `video.*` per `PATCH /api/v1/settings`; `PUT /api/v1/video/key` `{"key"}` (Schlüsselbund) | lesen/Einstellungen |
| Bibliothek | `GET /api/v1/library?q=&type=&status=&order=&limit=&offset=`; `GET /api/v1/library/stats`; `PATCH /api/v1/library/tracks/{id}` (Typ, Tags, Cue-Punkte, `daypart` `{"0": [6, 7, …]}` = Mo 6–8 Uhr); `PATCH /api/v1/library/tracks` `{"ids": [...], "file_type": …}`; `POST /api/v1/library/scan`; `GET/POST /api/v1/library/roots`; `PATCH/DELETE /api/v1/library/roots/{id}` | lesen/steuern/Einstellungen |
| Generator | `GET /api/v1/generator` (Kategorien, Presets, Grundwerte); `POST/PATCH/DELETE /api/v1/generator/categories[/{id}]`; `GET /api/v1/generator/categories/{id}/tracks`; `POST/PATCH/DELETE /api/v1/generator/presets[/{id}]`; `POST /api/v1/generator/preview` `{"preset", "target_minutes", "start": "06:00", "placement", "seed"}` → Titel + `token`; `POST /api/v1/generator/apply` `{"token"}` oder `{"preset", …}` | lesen/Einstellungen/steuern |
| Benutzer | `POST /api/v1/auth/login` `{"name", "pin"}` → Sitzungs-Token (statt eines festen Tokens); `POST /api/v1/auth/logout`; `GET /api/v1/auth/me`; `POST /api/v1/auth/pin`; `GET/POST /api/v1/users`, `PATCH/DELETE /api/v1/users/{id}`; `GET /api/v1/audit` | Admin |
| Betrieb | `POST /api/v1/system/export` `{"path", "include_media"}`; `POST /api/v1/system/import/check` `{"path"}`; `POST /api/v1/system/import` `{"path", "path_map": [[alt, neu]]}`; `POST /api/v1/system/testtone`; `POST /api/v1/streams/test` | Admin/steuern |
| Quellen | `GET /api/v1/sources` (mit Zustand und Pegel); `POST /api/v1/sources` `{"name", "kind": "input"\|"relay", "config": {"device"\|"url", "channels", "video_device", "mode", "ready_mode", "threshold_db", "on_delay_s", "off_delay_s", "fade_s", "gain_db"}}`; `PATCH/DELETE /api/v1/sources/{id}`; `PUT /api/v1/sources/order` `{"ids": [...]}` (oben = Vorrang); **`POST /api/v1/sources/{id oder Name}/on` bzw. `/off`** | lesen/Einstellungen/steuern |
| Cart Wall | `GET /api/v1/cart`; `PUT /api/v1/cart/buttons` `{"page_id", "slot", "path", "label", "color", "mode", "duck_db", "hotkey"}`; `POST /api/v1/cart/buttons/{id}/play`; `POST /api/v1/cart/stop`; `POST/PATCH/DELETE /api/v1/cart/pages[/{id}]` | lesen/Einstellungen/steuern |
| Vorhören | `POST /api/v1/pfl` `{"track_id"}` oder `{"path"}`; `DELETE /api/v1/pfl` | steuern |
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
Was Funkpult speichert und ins Netz sendet (und was nicht): [`docs/DATENSCHUTZ.md`](docs/DATENSCHUTZ.md).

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
