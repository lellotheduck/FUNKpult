"""Sendekern starten und überwachen lassen.

macOS (App-Version): launchd-Agent ~/Library/LaunchAgents/de.funkpult.core.plist
- RunAtLoad: Start bei der Anmeldung (abschaltbar über core.autostart)
- KeepAlive/SuccessfulExit=false: Neustart nach Absturz, nicht nach sauberem Beenden
Sonst (Entwicklung, Linux): Kern als eigenständiger Hintergrundprozess.
"""

from __future__ import annotations

import logging
import os
import plistlib
import subprocess
import sys
import time

from funkpult import paths

log = logging.getLogger("funkpult.launcher")

LABEL = "de.funkpult.core"


def app_command(*args: str) -> list[str]:
    """Funkpult selbst mit Argumenten aufrufen – als fertige App oder aus dem Quellcode."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return [sys.executable, os.path.join(root, "Funkpult.py"), *args]


def core_command() -> list[str]:
    return app_command("--core")


def plist_path() -> str:
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", f"{LABEL}.plist")


def use_launchd() -> bool:
    return sys.platform == "darwin" and getattr(sys, "frozen", False) and not os.environ.get("FUNKPULT_NO_LAUNCHD")


def _plist(autostart: bool) -> dict:
    env = {}
    if os.environ.get("FUNKPULT_DATA_DIR"):
        env["FUNKPULT_DATA_DIR"] = os.environ["FUNKPULT_DATA_DIR"]
    d = {
        "Label": LABEL,
        "ProgramArguments": core_command(),
        "RunAtLoad": bool(autostart),
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 5,
        "ProcessType": "Interactive",       # Audio braucht Echtzeit-Priorität
        "StandardOutPath": os.path.join(paths.log_dir(), "kern-stdout.log"),
        "StandardErrorPath": os.path.join(paths.log_dir(), "kern-stderr.log"),
    }
    if env:
        d["EnvironmentVariables"] = env
    return d


def _launchctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True)


def install_agent(autostart: bool = True) -> bool:
    """plist schreiben (bei geändertem Programmpfad neu laden). Gibt True zurück, wenn neu geladen."""
    p = plist_path()
    want = _plist(autostart)
    try:
        with open(p, "rb") as f:
            have = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException):
        have = None
    domain = f"gui/{os.getuid()}"
    if have == want:
        return False
    if have is not None:
        _launchctl("bootout", f"{domain}/{LABEL}")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        plistlib.dump(want, f)
    r = _launchctl("bootstrap", domain, p)
    if r.returncode != 0 and "already" not in (r.stderr or "").lower():
        log.warning("launchctl bootstrap: %s", r.stderr.strip())
    return True


def start_core(autostart: bool = True) -> None:
    if use_launchd():
        install_agent(autostart)
        _launchctl("kickstart", f"gui/{os.getuid()}/{LABEL}")
        return
    log_path = os.path.join(paths.log_dir(), "kern-stdout.log")
    with open(log_path, "ab") as out:
        subprocess.Popen(core_command(), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)


def stop_core_service() -> None:
    """Kern endgültig beenden (inkl. launchd-Agent entladen, damit er nicht neu startet)."""
    if use_launchd():
        _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")


def set_autostart(enabled: bool) -> None:
    if use_launchd():
        install_agent(enabled)


def ensure_core(client, timeout: float = 15.0, autostart: bool = True) -> bool:
    """Kern starten, falls er nicht läuft, und warten, bis die Schnittstelle antwortet."""
    if client.alive():
        return True
    start_core(autostart)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if client.alive():
            return True
        time.sleep(0.25)
    return False
