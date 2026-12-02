#!/usr/bin/env python3
"""Einstiegspunkt der App.

  Funkpult              Oberfläche (startet bei Bedarf den Sendekern)
  Funkpult --core       Sendekern ohne Oberfläche (so startet ihn launchd)
  Funkpult --selftest   Selbsttest (für den automatischen Build)
"""

import sys


def main() -> int:
    args = sys.argv[1:]
    if "--core" in args:
        from funkpult.core.service import run_core
        return run_core(args)
    if "--selftest" in args:
        from funkpult.selftest import selftest
        return selftest(args)
    from funkpult.ui.app import run_ui
    return run_ui(args)


if __name__ == "__main__":
    sys.exit(main())
