#!/bin/bash
# Doppelklick im Finder startet den Funkpult (macOS).
cd "$(dirname "$0")" || exit 1

# Bestes Python mit funktionierendem Tk (>= 8.6) suchen.
# Empfohlen: Python von python.org (bringt Tk mit).
pick_python() {
  for p in /Library/Frameworks/Python.framework/Versions/3.*/bin/python3 \
           /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    command -v "$p" >/dev/null 2>&1 || continue
    if "$p" -c 'import sys,tkinter; sys.exit(0 if sys.version_info>=(3,9) and tkinter.TkVersion>=8.6 else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}

if [ ! -x .venv/bin/python ]; then
  PY=$(pick_python)
  if [ -z "$PY" ]; then
    osascript -e 'display dialog "Kein passendes Python gefunden.\n\nBitte Python 3 von python.org installieren (macOS 64-bit universal2 installer) und danach erneut starten." buttons {"OK"} with icon caution' >/dev/null
    open "https://www.python.org/downloads/macos/"
    exit 1
  fi
  echo "Erster Start: richte Python-Umgebung ein (mit $PY) ..."
  "$PY" -m venv .venv || exit 1
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt || exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1 && [ ! -x /opt/homebrew/bin/ffmpeg ] && [ ! -x /usr/local/bin/ffmpeg ]; then
  echo "Hinweis: ffmpeg nicht gefunden – MP3/WAV/FLAC/OGG gehen trotzdem."
  echo "Für M4A/AAC:  brew install ffmpeg"
fi

exec .venv/bin/python funkpult.py
