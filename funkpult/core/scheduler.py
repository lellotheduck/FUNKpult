"""Zeitberechnung für Ereignisse.

Etappe E1 kennt den Auslöser-Typ „interval“ (übernommen aus dem Jingle-Zeitplan von 1.0.x).
Etappe E3 ergänzt Uhrzeitlisten, Wochentage, Wochen im Monat usw. – das Format ist dafür offen.

Zeiten sind lokale Wanduhrzeit (naive datetime). Zur Sommerzeit-Umstellung:
- Lücke im März (02:00–03:00 gibt es nicht): ein Termin 02:30 löst um 03:00 genau einmal aus.
- Doppelte Stunde im Oktober: jeder Termin löst nur einmal aus.
"""

from __future__ import annotations

from datetime import datetime, timedelta

INTERVAL_LABELS = {
    5: "alle 5 Minuten", 10: "alle 10 Minuten", 15: "alle 15 Minuten", 20: "alle 20 Minuten",
    30: "alle 30 Minuten", 60: "stündlich", 120: "alle 2 Stunden", 180: "alle 3 Stunden",
    240: "alle 4 Stunden", 360: "alle 6 Stunden", 720: "alle 12 Stunden", 1440: "täglich",
}


class TriggerError(ValueError):
    pass


def validate_trigger(trig: dict) -> dict:
    t = dict(trig or {})
    if t.get("type", "interval") != "interval":
        raise TriggerError(f"Auslöser-Typ wird noch nicht unterstützt: {t.get('type')}")
    try:
        t = {"type": "interval",
             "interval_min": int(t.get("interval_min", 60)),
             "minute": int(t.get("minute", 0)),
             "from_hour": int(t.get("from_hour", 0)),
             "to_hour": int(t.get("to_hour", 24))}
    except (TypeError, ValueError):
        raise TriggerError("Auslöser enthält ungültige Zahlen") from None
    if t["interval_min"] not in INTERVAL_LABELS:
        raise TriggerError("Intervall muss eines von 5,10,15,20,30,60,120,180,240,360,720,1440 Minuten sein")
    if not 0 <= t["minute"] <= 59:
        raise TriggerError("Minute muss zwischen 0 und 59 liegen")
    if not (0 <= t["from_hour"] <= 23 and 1 <= t["to_hour"] <= 24 and t["to_hour"] > t["from_hour"]):
        raise TriggerError("Zeitfenster ungültig (von 0–23, bis 1–24, bis > von)")
    return t


def next_fire(trig: dict, after: datetime) -> datetime | None:
    """Nächster Termin echt nach `after`."""
    t = validate_trigger(trig)
    interval, minute = t["interval_min"], t["minute"]
    offset = minute % interval if interval < 60 else minute
    day0 = after.replace(hour=0, minute=0, second=0, microsecond=0)
    for d in range(0, 3):
        base = day0 + timedelta(days=d)
        slot = base + timedelta(hours=t["from_hour"], minutes=offset)
        end = base + timedelta(hours=t["to_hour"])
        while slot < end:
            if slot > after:
                return slot
            slot += timedelta(minutes=interval)
    return None


def describe(trig: dict) -> str:
    try:
        t = validate_trigger(trig)
    except TriggerError as e:
        return f"ungültig: {e}"
    s = INTERVAL_LABELS[t["interval_min"]]
    if t["interval_min"] >= 60:
        s += f" zur Minute {t['minute']:02d}"
    if (t["from_hour"], t["to_hour"]) != (0, 24):
        s += f", {t['from_hour']}–{t['to_hour']} Uhr"
    return s


def validate_insert_rule(rule: dict) -> dict:
    r = dict(rule or {})
    out = {
        "when": r.get("when", "exact"),
        "fade_out": float(r.get("fade_out", 3.0)),
        "fade_in": float(r.get("fade_in", 3.0)),
        "resume": r.get("resume", "position"),
        "max_wait_min": int(r.get("max_wait_min", 15)),
    }
    if out["when"] not in ("exact", "after_track"):
        raise TriggerError("when muss 'exact' oder 'after_track' sein")
    if out["resume"] not in ("position", "start", "next"):
        raise TriggerError("resume muss 'position', 'start' oder 'next' sein")
    out["fade_out"] = max(0.0, min(15.0, out["fade_out"]))
    out["fade_in"] = max(0.0, min(15.0, out["fade_in"]))
    out["max_wait_min"] = max(0, min(240, out["max_wait_min"]))
    return out
