# Bericht Etappe E8 – Video-Stream mit Bild-Quelle (Dante AV)

## Auftrag
> „Wenn Dante kommt, soll es als zusätzliche Quelle dienen, dass man Ton und Bildsignal bekommt und das an den
> Stream weitergibt.“

Entscheidungen aus der Rückfrage:

| Frage | Antwort | Umsetzung |
|---|---|---|
| Wohin geht das Video? | eigener Server | RTMP/RTMPS (Owncast, MediaMTX, nginx-rtmp …). SRT nur, wenn das ffmpeg es kann (das eingebaute kann es nicht). |
| Bild, wenn Dante nicht auf Sendung ist? | schwarz | Der Video-Stream läuft weiter, mit Programm-Ton und schwarzem Bild. |
| Wie kommt das Bild in den Mac? | Decoder + Capture-Gerät | Jedes Gerät, das macOS als Kamera kennt (AVFoundation), ist als „Bild“ wählbar. |
| Wann bauen? | jetzt | Testbar ohne Dante über das eingebaute „Testbild (Funkpult)“ oder die Mac-Kamera. |

## Was gebaut wurde
- **Quelle mit Bild:** Eine Soundkarten-Quelle hat zusätzlich das Feld **„Bild“** (Liste der Bild-Geräte). Ton
  und Bild gehören so zu *einer* Quelle und gehen gemeinsam auf Sendung: Vorrang, Ein-/Ausschalten, Zeitplan-Befehle
  und „über das Programm legen“ gelten unverändert. In der Quellenleiste trägt sie ein 🎥.
- **Video-Stream** (*Streams → Video-Stream → Einrichten…*): Server-Adresse, Stream-Schlüssel (Schlüsselbund),
  Bildgröße, Bilder/s, Bitraten, Encoder (automatisch: Apple-Hardware VideoToolbox, sonst x264), **Ton verzögern**
  für Lippensynchronität (±1000 ms). Der Radio-Stream läuft unabhängig daneben.
- **Bild und Ton bleiben synchron:** Die Bilder werden im Takt des Tons erzeugt (pro `Abtastrate / Bildrate` Samples
  genau ein Bild). Die Kamera liefert in eigenem Takt, gesendet wird jeweils ihr neuestes Bild. So läuft nichts
  auseinander, auch wenn die Uhr der Soundkarte und die der Kamera leicht verschieden gehen.
- **Ausfälle:** Liefert das Bild-Gerät länger als 2 s nichts (abgesteckt), wird das Bild schwarz und Funkpult
  versucht alle 3 s neu. Bricht die Verbindung zum Server ab, verbindet Funkpult neu (2 s … 30 s Wartezeit).
  Bildraten, die das Gerät nicht mag, probiert Funkpult der Reihe nach durch.
- **Kamera-Freigabe:** `NSCameraUsageDescription` im App-Paket. Die Oberfläche löst die macOS-Abfrage beim Speichern
  der Quelle im Vordergrund aus (wie beim Mikrofon).
- **Schnittstelle:** `GET /video`, `PUT /video/key`, `GET /devices/video`, Einstellungen `video.*`.
  `video.key_ref` lässt sich, wie das Webhook-Token, nicht von außen umbiegen.

## Recherche: Dante-Video am Mac
- Audinate bietet Dante-Video-Empfang am Computer mit **Dante Studio** an, laut Hersteller für PCs/Windows. Eine
  Mac-Version habe ich nicht gefunden.
- Deshalb der Weg über **Dante-AV-Decoder → HDMI/SDI → Capture-Gerät**. Am Mac erscheint das Capture-Gerät als
  Kamera, das funktioniert herstellerunabhängig.
- Den **Ton** holt man am saubersten über die **Dante Virtual Soundcard** (Kanal-Paar in derselben Quelle) oder über
  den Audio-Eingang des Capture-Geräts. Weil Bild und Ton dann verschiedene Wege nehmen, gibt es „Ton verzögern“.

## Geprüft
- Das in der Mac-App eingebaute ffmpeg (imageio-ffmpeg 7.1, arm64) enthält AVFoundation, libx264,
  h264_videotoolbox sowie RTMP/RTMPS. **SRT fehlt.** Geprüft anhand der Programmdatei.
- Tests (`tests/test_video.py`, 10 Stück):
  - Hilfsfunktionen und Geräteliste.
  - Einstellungen werden geprüft.
  - Ende-zu-Ende an einen lokalen RTMP-Empfänger: Bild folgt der Quelle auf Sendung, danach schwarz; H.264 + AAC
    kommen an; Ton- und Bildlänge gleich.
  - **Lippensynchron-Messung:** Klick im Ton und Bildwechsel gleichzeitig. Im Empfang liegen sie bei 0 ms
    zusammen, bei +400 ms ist der Ton 0,4 s später, bei −400 ms das Bild. Toleranz 0,1 s, dreimal wiederholt stabil.
  - Ganzer Weg durch den Kern per Schnittstelle: Quelle mit Bild geht auf Sendung, Schlüssel bleibt geheim,
    Ausschalten beendet sauber.
- Oberflächen-Test: Bild-Liste im Quellen-Dialog, Video-Dialog speichern, Fehleingaben, Statuszeile.
- **Selbsttest** (läuft auch in der fertigen Mac-App): AVFoundation vorhanden, Testbild wird gelesen, Video-Stream
  mit Encoder „automatisch“ verbindet, H.264 + AAC kommen an.
- Beim Bauen gefunden und behoben: Mit „Ton verzögern“ konnte sich der Start verklemmen. ffmpeg wartet zuerst auf
  das erste Bild, Funkpult hing aber beim Schreiben des Ton-Vorlaufs. Jetzt schreiben Bild und Ton je ein eigener
  Thread.

- In der fertigen App gefunden: Der Video-Stream blieb dort stumm bei „verbinde“ stehen (aus dem Quelltext lief
  er). Auslöser war der Schlüsselbund: Ein Eintrag aus einem früheren, anders signierten Lauf lässt macOS erst um
  Erlaubnis fragen, und bis dahin wartete Funkpult ohne Meldung. Jetzt gilt beim Lesen des Schlüssels eine
  Zeitgrenze von 10 s, danach steht im Status „Schlüsselbund antwortet nicht – wartet macOS auf deine Erlaubnis?“.
  Kommt 15 s lang kein Programm-Ton, meldet der Video-Stream auch das, statt stumm zu warten.
- **Encoder-Rückfall:** Bei „automatisch“ nimmt Funkpult x264, wenn der Apple-Hardware-Encoder nicht startet oder
  nach 15 s nichts ausliefert (passiert z. B. in virtuellen Maschinen).

## Bitte auf deinem Mac prüfen
1. *Quellen… → + Soundkarte*: Unter „Bild“ erscheint deine Mac-Kamera. Erlauben, wenn macOS fragt.
2. Zum Ausprobieren ohne eigenen Server geht z. B. ein lokales Owncast oder MediaMTX. Ein Kurztest geht auch ohne
   Server: `ffmpeg -listen 1 -i rtmp://127.0.0.1:1935/live/test -c copy test.flv`, dann in Funkpult
   `rtmp://127.0.0.1:1935/live` und Schlüssel `test` eintragen.
3. Quelle einschalten → Bild der Kamera, ausschalten → schwarz.
4. Prozessorlast bei 1080p mit Encoder „automatisch“ (sollte dank Apple-Hardware gering sein).

## Grenzen und offene Punkte
- **SRT** nur mit einem ffmpeg, das SRT kann (z. B. aus Homebrew). Das eingebaute kann nur RTMP/RTMPS.
- **Kein Bild-Mischer:** Es gibt kein Logo, keine Einblendungen und keine Bild-in-Bild-Darstellung. Ohne Bild-Quelle
  ist das Bild schwarz, wie gewünscht.
- **Echte Dante-Hardware** und ein Capture-Gerät konnte ich nicht testen. Die Mac-Kamera nutzt denselben
  Programmweg (AVFoundation).
- Kamera-Freigabe für den Sendekern im Hintergrund: Die Abfrage wird über die Oberfläche ausgelöst. Falls macOS
  trotzdem nicht fragt, hilft *Systemeinstellungen → Datenschutz & Sicherheit → Kamera*. Bitte mitteilen, wenn das
  bei dir hakt.
