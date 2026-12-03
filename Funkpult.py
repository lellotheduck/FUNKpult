#!/usr/bin/env python3
"""Einstiegspunkt der App.

  Funkpult              Oberfläche (startet bei Bedarf den Sendekern)
  Funkpult --core       Sendekern ohne Oberfläche (so startet ihn launchd)
  Funkpult --selftest   Selbsttest (für den automatischen Build)
  Funkpult --geraete    aktuelle Audiogeräte als JSON (intern: „Neu suchen“ im Quellen-Dialog)
  Funkpult --benutzer-zuruecksetzen
                        Notfall: alle Benutzer löschen (PIN vergessen) – danach ist die Bedienung
                        wieder ohne Anmeldung möglich. Im Terminal:
                        /Applications/Funkpult.app/Contents/MacOS/Funkpult --benutzer-zuruecksetzen
"""

import sys


def main() -> int:
    args = sys.argv[1:]
    if "--core" in args:
        from funkpult.core.service import run_core
        return run_core(args)
    if "--benutzer-zuruecksetzen" in args:
        from funkpult.data.db import open_database
        db = open_database()
        n = db.query_one("SELECT COUNT(*) AS n FROM users")["n"]
        db.execute("DELETE FROM users")
        db.audit("kommandozeile", "user.reset_all", "user", "", {"geloescht": n})
        db.close()
        print(f"{n} Benutzer gelöscht. Funkpult ist wieder ohne Anmeldung bedienbar "
              "(laufender Sendekern: Anmeldungen enden bei der nächsten Aktion).")
        return 0
    if "--geraete" in args:             # intern: aktuelle Geräteliste als JSON (siehe output.fresh_device_lists)
        import json
        from funkpult.core.output import list_input_devices, list_output_devices
        print(json.dumps({"inputs": list_input_devices(), "outputs": list_output_devices()}, ensure_ascii=False))
        return 0
    if "--selftest" in args:
        from funkpult.selftest import selftest
        return selftest(args)
    from funkpult.ui.app import run_ui
    return run_ui(args)


if __name__ == "__main__":
    sys.exit(main())
