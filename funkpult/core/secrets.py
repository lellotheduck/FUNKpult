"""Passwörter sicher ablegen (PDF S7): macOS-Schlüsselbund, sonst geschützte Datei.

In der Datenbank steht nur ein Verweis (secret_ref), nie das Passwort selbst.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys

from funkpult import paths

log = logging.getLogger("funkpult.secrets")
SERVICE = "Funkpult"


def _keyring():
    try:
        import keyring  # type: ignore
        kr = keyring.get_keyring()
        name = type(kr).__module__ + "." + type(kr).__name__
        if "fail" in name.lower() or "null" in name.lower():
            return None
        return keyring
    except Exception as e:
        log.debug("keyring nicht verfügbar: %s", e)
        return None


def _file_store_path() -> str:
    return os.path.join(paths.data_dir(), "secrets.json")


def _file_load() -> dict:
    try:
        with open(_file_store_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _file_save(data: dict) -> None:
    p = _file_store_path()
    paths.atomic_write(p, json.dumps(data))
    os.chmod(p, 0o600)


def backend_name() -> str:
    if sys.platform == "darwin":
        return "macOS-Schlüsselbund"
    return "Schlüsselbund" if _keyring() else "geschützte Datei (nur Besitzer lesbar)"


def set_secret(account: str, value: str) -> str:
    """Passwort speichern, Verweis zurückgeben."""
    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(SERVICE, account, value)
            return f"keyring:{account}"
        except Exception as e:
            log.warning("Schlüsselbund (keyring) nicht beschreibbar: %s", e)
    if sys.platform == "darwin":
        r = subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", SERVICE,
                            "-a", account, "-w", value], capture_output=True, text=True)
        if r.returncode == 0:
            return f"keychain:{account}"
        log.warning("macOS-Schlüsselbund nicht beschreibbar: %s", r.stderr.strip())
    data = _file_load()
    data[account] = value
    _file_save(data)
    return f"file:{account}"


def get_secret(ref: str) -> str:
    if not ref:
        return ""
    kind, _, account = ref.partition(":")
    try:
        if kind == "keyring":
            kr = _keyring()
            return (kr.get_password(SERVICE, account) or "") if kr else ""
        if kind == "keychain":
            r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
                               capture_output=True, text=True)
            return r.stdout.rstrip("\n") if r.returncode == 0 else ""
        if kind == "file":
            return _file_load().get(account, "")
    except Exception as e:
        log.error("Passwort nicht lesbar (%s): %s", ref, e)
    return ""


def delete_secret(ref: str) -> None:
    kind, _, account = (ref or "").partition(":")
    try:
        if kind == "keyring" and _keyring():
            _keyring().delete_password(SERVICE, account)
        elif kind == "keychain":
            subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", SERVICE, "-a", account],
                           capture_output=True)
        elif kind == "file":
            data = _file_load()
            data.pop(account, None)
            _file_save(data)
    except Exception as e:
        log.warning("Passwort nicht löschbar (%s): %s", ref, e)
