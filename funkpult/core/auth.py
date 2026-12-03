"""Benutzer, Rollen und Sitzungen (M17).

- Solange **kein** Benutzer angelegt ist, bedient jeder am Mac alles (wie bisher).
- Sobald es Benutzer gibt, darf die Oberfläche ohne Anmeldung nur **zusehen**; bedient wird nach Anmeldung mit
  Name und PIN. Jede Änderung steht mit dem Namen im Änderungsprotokoll.
- Rollen entsprechen den Rechte-Stufen der Schnittstelle:
  Moderation = steuern (Wiedergabe, Playlist, Cart, Quellen schalten),
  Programmplanung = zusätzlich einstellen (Zeitplan, Generator, Bibliothek, Einstellungen),
  Admin = zusätzlich Benutzer, Zugänge, System.

Grenze (ehrlich): Das ist eine Bedien-Sperre mit Protokoll, kein Schutz gegen jemanden, der unter demselben
macOS-Benutzer direkt an die Dateien geht.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

ROLES = {
    "moderation": ("Moderation", ["read", "control"]),
    "programm": ("Programmplanung", ["read", "control", "settings"]),
    "admin": ("Admin", ["read", "control", "settings", "admin"]),
}
PBKDF2_ROUNDS = 200_000
MIN_PIN = 4
MAX_FAILS = 5
LOCK_S = 60.0
LOCK_MAX_S = 3600.0    # jede weitere Sperre dauert doppelt so lange, höchstens eine Stunde


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return f"pbkdf2${PBKDF2_ROUNDS}${salt.hex()}${h.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        algo, rounds, salt, h = stored.split("$")
        if algo != "pbkdf2":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(calc.hex(), h)
    except (ValueError, TypeError):
        return False


def check_pin_rules(pin: str) -> str | None:
    if not isinstance(pin, str) or len(pin) < MIN_PIN:
        return f"PIN bzw. Passwort braucht mindestens {MIN_PIN} Zeichen"
    if len(pin) > 128:
        return "PIN bzw. Passwort ist zu lang"
    return None


class SessionStore:
    """Sitzungen im Speicher des Sendekerns (nach einem Neustart neu anmelden). Gleitender Ablauf."""

    def __init__(self, hours_fn=lambda: 12.0):
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}      # sha256(token) -> Sitzung
        self._fails: dict[str, list[float]] = {}
        self._until: dict[str, float] = {}         # Name -> gesperrt bis (monotonic)
        self._strikes: dict[str, int] = {}         # Anzahl Sperren seit der letzten erfolgreichen Anmeldung
        self.hours_fn = hours_fn

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, user: dict) -> str:
        token = "s_" + secrets.token_hex(24)
        with self._lock:
            self._sessions[self._key(token)] = {"user_id": user["id"], "created": time.time(),
                                                "last": time.monotonic()}
        return token

    def get(self, token: str) -> dict | None:
        k = self._key(token)
        with self._lock:
            s = self._sessions.get(k)
            if s is None:
                return None
            if time.monotonic() - s["last"] > float(self.hours_fn()) * 3600:
                del self._sessions[k]
                return None
            s["last"] = time.monotonic()
            return dict(s)

    def revoke(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(self._key(token), None)

    def revoke_user(self, user_id: str) -> None:
        with self._lock:
            for k in [k for k, s in self._sessions.items() if s["user_id"] == user_id]:
                del self._sessions[k]

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)

    # ------------------------------------------------- Fehlversuche je Name
    def locked(self, name: str) -> float:
        """Restsekunden der Sperre (0 = frei)."""
        key = name.strip().lower()
        with self._lock:
            return max(0.0, self._until.get(key, 0.0) - time.monotonic())

    def fail(self, name: str) -> None:
        """Fehlversuch. Nach MAX_FAILS Versuchen in LOCK_S Sekunden wird gesperrt – 1, 2, 4 … Minuten (max. 1 h),
        damit sich eine kurze PIN auch über das Netzwerk nicht durchprobieren lässt."""
        key = name.strip().lower()
        now = time.monotonic()
        with self._lock:
            fails = [t for t in self._fails.get(key, []) if now - t < LOCK_S] + [now]
            if len(fails) >= MAX_FAILS:
                strikes = self._strikes.get(key, 0) + 1
                self._strikes[key] = strikes
                self._until[key] = now + min(LOCK_MAX_S, LOCK_S * 2 ** (strikes - 1))
                fails = []
            self._fails[key] = fails

    def ok(self, name: str) -> None:
        key = name.strip().lower()
        with self._lock:
            self._fails.pop(key, None)
            self._strikes.pop(key, None)
            self._until.pop(key, None)
