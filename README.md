# Funkpult

Einfache Playout-Software (ähnlich RadioBoss) für **macOS** (läuft auch unter Windows/Linux):
Audiodateien in eine Playlist laden, sie werden nacheinander gespielt – lückenlos oder mit
Crossfade. Die Ausgabe geht auf ein wählbares Audiogerät, das du in **BUTT** als Quelle nimmst.

## Funktionen
- Titel werden **genau in der Reihenfolge gespielt, in der du sie hineinlädst**
- **Ablagefeld** unter der Playlist: Dateien (oder ganze Ordner) aus dem Finder hineinziehen →
  werden **unten an die Liste angehängt** (Klick auf das Feld öffnet die Dateiauswahl)
- **Zeitplan / Stunden-Jingle**: eine Datei z. B. jede volle Stunde einspielen –
  mit Fade-Out davor und Fade-In ins normale Programm danach (siehe unten)
- Playlist: Dateien/Ordner hinzufügen, Drag & Drop (aus dem Finder und innerhalb der Liste),
  Reihenfolge ändern (▲▼ oder ziehen), mischen, entfernen (Entf/⌫), M3U laden/speichern
- Play / Pause / Stop / Vor / Zurück, Doppelklick startet einen Titel, Leertaste = Pause
- Lückenlose Übergänge oder Crossfade (0–15 s), Endlosschleife, „Nach aktuellem Titel stoppen“
- Spulen, Restzeit-Anzeige (rot in den letzten 10 s), VU-Meter
- **Ausgabe → BUTT** (z. B. BlackHole) und zusätzlich **Mithören** auf Lautsprecher/Kopfhörer
  mit eigenem Pegel
- **Titel-Datei** `nowplaying.txt` mit „Interpret - Titel“ → BUTT schickt den Songtitel an den Server
- Defekte Dateien werden rot markiert und übersprungen
- Playlist und Einstellungen bleiben beim Beenden (auch ⌘Q) erhalten
- **Formate:** MP3, WAV (16/24/32 Bit), AIFF, FLAC, M4A/AAC, ALAC (Apple Lossless), WMA,
  OGG, Opus, CAF, MP2, AC3, MKA, WavPack, APE u. v. m. – ffmpeg wird automatisch mitinstalliert,
  Homebrew ist nicht nötig

## Installation auf dem Mac – fertige App (DMG)
1. Passende DMG nehmen: **`Funkpult-AppleSilicon.dmg`** (Macs mit M1/M2/M3/M4) oder
   **`Funkpult-Intel.dmg`** (ältere Intel-Macs). Welcher Chip? → Apple-Menü  → „Über diesen Mac“.
   Download: GitHub-Repository → rechts **Releases** → neueste Version → *Assets*.
   (Die DMGs werden bei jedem Upload automatisch neu gebaut und dort abgelegt.)
2. DMG öffnen, **Funkpult** auf **Programme** ziehen.
3. Erster Start: Funkpult öffnen → Hinweis „nicht verifiziert“ mit *Fertig* schließen →
   **Systemeinstellungen → Datenschutz & Sicherheit → „Dennoch öffnen“**. Danach startet die
   App ganz normal. (Die App ist nicht bei Apple notarisiert, daher dieser einmalige Schritt.)

## Installation auf dem Mac – aus dem Quellcode
1. **Python 3 von python.org** installieren: https://www.python.org/downloads/macos/
   („macOS 64-bit universal2 installer“). Dieses Python bringt die nötige Oberfläche (Tk) mit.
   *(Das vorinstallierte Apple-Python ist dafür zu alt. Mit Homebrew geht auch:
   `brew install python python-tk`.)*
2. **BlackHole 2ch** installieren (virtuelles Audiokabel, kostenlos):
   https://existential.audio/blackhole/ – oder mit Homebrew: `brew install blackhole-2ch`.
   Danach den Mac neu starten.
3. Ordner `Funkpult` z. B. nach *Dokumente* kopieren und
   **`Funkpult starten.command`** doppelklicken.
   - Meldet macOS „kann nicht geöffnet werden“: **Rechtsklick → Öffnen → Öffnen**
     (bei neueren macOS-Versionen: Systemeinstellungen → Datenschutz & Sicherheit →
     „Dennoch öffnen“).
   - Beim ersten Start werden die Pakete automatisch installiert (ca. 1 Minute,
     Internet nötig). Danach startet er in Sekunden.
4. Optional eine richtige App bauen: Im Terminal `./build_app_mac.sh` ausführen →
   `dist/Funkpult.app` in den Programme-Ordner ziehen. Beim ersten Öffnen ebenfalls
   Rechtsklick → Öffnen.

## Verbindung zu BUTT (Mac)
1. **Funkpult** → *Ausgabe (→ BUTT)*: **`BlackHole 2ch [Core Audio]`**,
   Samplerate **44100** → **Übernehmen**.
2. **Funkpult** → *Mithören*: deine Lautsprecher oder Kopfhörer wählen, damit du selbst
   hörst, was läuft. (Der Ton geht ja an BlackHole und nicht mehr an die Lautsprecher.)
3. **BUTT** → Settings → **Audio** → Audio Device: **`BlackHole 2ch`**, Channel: Stereo,
   Samplerate: 44100 Hz.
   - macOS fragt beim ersten Mal, ob BUTT auf das **Mikrofon** zugreifen darf → **Erlauben**
     (BlackHole zählt als Mikrofon). Falls versehentlich abgelehnt: Systemeinstellungen →
     Datenschutz & Sicherheit → Mikrofon → BUTT einschalten, BUTT neu starten.
4. **Songtitel:** BUTT → Settings → **Stream** → *Update song name from file* → Datei
   `Dokumente/Funkpult/nowplaying.txt` auswählen (Pfad steht auch im Feld
   „Titel-Datei für BUTT“ im Funkpult).
5. Pegel prüfen: Der VU-Meter in BUTT muss sich bewegen, sobald im Funkpult etwas läuft.

### Alternative: „Loopback“ (Rogue Amoeba) statt BlackHole
Wer die App **Loopback** hat, kann sie genauso verwenden – zwei Möglichkeiten:

**A) Loopback-Gerät als Ausgang (empfohlen)**
1. In Loopback ein neues virtuelles Gerät anlegen (z. B. „Radio“) und als Quelle
   **„Pass-Thru“** hinzufügen. Damit erscheint „Radio“ auch als Ausgabegerät.
2. Funkpult → Ausgabe: **`Radio [Core Audio]`** → Übernehmen.
   Mithören wie gewohnt über den Mithör-Ausgang (oder in Loopback einen Monitor einrichten).
3. BUTT → Audio Device: **`Radio`**.

**B) Loopback greift den Player direkt ab**
1. Funkpult → Ausgabe: deine Lautsprecher (dann hörst du direkt mit, Mithören auf „(aus)“).
2. In Loopback ein Gerät anlegen und als Quelle die **Anwendung** hinzufügen:
   bei der gebauten App „Funkpult“, beim Start über das `.command`-Skript heißt der
   Prozess **„Python“**.
3. BUTT → Audio Device: das Loopback-Gerät.
   Nachteil: Ändert man im Player die Lautstärke oder kommen System-Töne über Python,
   landen diese mit im Stream – Variante A ist sauberer.

Unter **Windows** gibt es zusätzlich „WASAPI-Loopback“ (nimmt *alles* auf, was der PC
abspielt, inkl. Systemtöne). Ob BUTT das anbietet, hängt von der Version ab – sauberer ist
ein virtuelles Kabel (VB-CABLE), das nur den Player überträgt.

**Wichtig:** In den macOS-Systemeinstellungen → Ton muss BlackHole **nicht** als Ausgabe
eingestellt werden – der Funkpult spielt direkt dorthin, alle anderen Mac-Töne
(Benachrichtigungen etc.) landen so nicht im Stream.

## Zeitplan / Stunden-Jingle
Rechts im Tab **⏰ Zeitplan**:
1. Jingle-Datei in das Feld **„Jingle-Datei“** ziehen (oder anklicken).
2. **Wie oft:** z. B. *stündlich* (außerdem alle 5/10/15/20/30 Minuten, alle 2/3/4/6/12 Stunden, täglich).
3. **Zur Minute:** 0 = volle Stunde (10:00, 11:00, 12:00 …), 30 = jeweils halb usw.
4. **Nur von … bis … Uhr:** z. B. 6 bis 22 → nur 6:00 … 21:00. 0 bis 24 = rund um die Uhr.
   Bei *täglich* ist „von“ die Uhrzeit (z. B. von 10 → jeden Tag 10:00).
5. **Zeitpunkt:**
   - **genau zur Uhrzeit** – laufender Titel wird ausgeblendet, Jingle startet pünktlich.
   - **nach dem laufenden Titel** – der Titel, der zur Terminzeit läuft, spielt zu Ende,
     dann kommt der Jingle (ohne Lücke), danach geht es mit dem **nächsten Titel** der
     Playlist weiter. Oben steht dann „Jingle nach diesem Titel“.
     **Max. warten:** Dauert der Titel länger (z. B. ein 1-Stunden-Mix), wird nach so vielen
     Minuten doch ausgeblendet (0 = unbegrenzt warten).
6. **Fade-Out davor** (Standard 3 s) und **Fade-In danach** (Standard 3 s) – für „genau zur Uhrzeit“.
7. **Danach weiter:** *Stelle* = das unterbrochene Lied läuft genau dort weiter, wo das
   Ausblenden begann; *Titelanfang* = Lied von vorn; *nächster Titel* = mit dem nächsten Lied weiter.

Ablauf bei stündlich, Minute 0, „genau zur Uhrzeit“:
```
09:59:57  laufendes Lied wird über 3 s ausgeblendet
10:00:00  Jingle startet
(Ende)    Lied läuft an der unterbrochenen Stelle weiter und wird über 3 s eingeblendet
```
Ablauf „nach dem laufenden Titel“: 10:58 beginnt ein 4-Minuten-Titel → läuft bis 11:02 zu Ende
→ Jingle → nächster Titel. Um 12:00 wieder genauso.

Oben rechts steht immer, wann der nächste Jingle kommt. **„▶ Jetzt testen“** spielt den
Ablauf sofort ab. Ist die Wiedergabe gestoppt oder pausiert, wird der Termin ausgelassen.
Solange der Funkpult läuft, verhindert er automatisch, dass der Mac in den Ruhezustand geht
(der Bildschirm darf ausgehen). Den Deckel eines MacBooks trotzdem nicht zuklappen.

## Windows / Linux
- Windows: Python von python.org installieren, `start_windows.bat` doppelklicken.
  Virtuelles Kabel: VB-CABLE (https://vb-audio.com/Cable/) → im Player „CABLE Input“,
  in BUTT „CABLE Output“. `build_exe_windows.bat` baut eine `.exe`.
- Linux: `pip install -r requirements.txt` und `python3 funkpult.py`; als Kabel einen
  PulseAudio-Null-Sink verwenden, in BUTT dessen „Monitor“.

## Bedienung
| Aktion | Wie |
|---|---|
| Titel sofort starten | Doppelklick / Enter |
| Pause / Fortsetzen | Leertaste oder Button |
| Nächster Titel | ⏭ (blendet kurz über) |
| Spulen | Fortschrittsbalken ziehen |
| Reihenfolge ändern | Titel mit der Maus ziehen oder ▲▼ |
| Dateien hinzufügen / Playlist speichern | ⌘O / ⌘S |

Grün = läuft gerade, blau = kommt als Nächstes. Der Ausgabestream läuft immer weiter
(bei Stopp/Pause = Stille), BUTT verliert die Quelle also nie.

## Dateien
- `funkpult.py` – Oberfläche
- `audio_engine.py` – Dekodierung, Mischer, Crossfade, Ausgabe, Mithören
- Einstellungen: `~/Library/Application Support/Funkpult/config.json`
