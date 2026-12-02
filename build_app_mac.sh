#!/bin/bash
# Baut "Funkpult.app" (liegt danach in dist/). Vorher einmal
# "Funkpult starten.command" ausgeführt haben (legt .venv an).
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python ] || { echo "Bitte zuerst 'Funkpult starten.command' ausführen."; exit 1; }
.venv/bin/python -m pip install pyinstaller pillow || exit 1

EXTRA=()
# ffmpeg mit in die App packen. Liegt eine *statische* ffmpeg/ffprobe-Datei hier im
# Ordner, wird die genommen (läuft dann auf jedem Mac). Homebrew-ffmpeg funktioniert
# nur auf Macs, auf denen Homebrew-ffmpeg ebenfalls installiert ist.
for t in ffmpeg ffprobe; do
  for p in "./$t" "$(command -v $t)" /opt/homebrew/bin/$t /usr/local/bin/$t; do
    if [ -x "$p" ]; then EXTRA+=(--add-binary "$p:."); break; fi
  done
done

.venv/bin/pyinstaller --noconfirm --windowed --name Funkpult \
  --osx-bundle-identifier de.funkpult.app \
  --icon icon.png --add-data icon.png:. \
  --collect-all tkinterdnd2 --collect-all imageio_ffmpeg --collect-submodules funkpult \
  --collect-submodules keyring --copy-metadata keyring "${EXTRA[@]}" Funkpult.py || exit 1

echo
echo "Fertig: dist/Funkpult.app  – in den Programme-Ordner ziehen."
echo "Beim ersten Öffnen: Rechtsklick → Öffnen (App ist nicht von Apple signiert)."
