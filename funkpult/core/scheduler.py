"""Zeitplan-Modell (nach RadioBOSS, PDF Kap. 10).

Auslöser-Typen:
- "interval": alle N Minuten zur Minute M in einem Stundenfenster (Stunden-Jingle, aus 1.0 übernommen)
- "schedule": wie der RadioBOSS-Ereignisdialog –
    date (Startdatum bzw. Datum bei einmalig), once, every_year,
    times ["HH:MM", …] ODER hours [..] × minutes [..] (Zeiteditor),
    weekdays [0=Mo … 6=So], weeks [1..5, -1 = letzte] (Wochen im Monat),
    repeat_every_min / repeat_max (Wiederholung nach jeder Startzeit),
    until + expiry_action (disable | delete | stop)

Zeiten sind lokale Wanduhrzeit (naive datetime). Sommerzeit:
- März-Lücke: ein Termin 02:30 löst um 03:00 einmal aus (gilt nicht als verpasst).
- Oktober doppelte Stunde: jeder Termin löst nur einmal aus.
"""

from __future__ import annotations

import glob
import os
import re
from datetime import date, datetime, time, timedelta

INTERVAL_LABELS = {
    5: "alle 5 Minuten", 10: "alle 10 Minuten", 15: "alle 15 Minuten", 20: "alle 20 Minuten",
    30: "alle 30 Minuten", 60: "stündlich", 120: "alle 2 Stunden", 180: "alle 3 Stunden",
    240: "alle 4 Stunden", 360: "alle 6 Stunden", 720: "alle 12 Stunden", 1440: "täglich",
}
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
WEEK_LABELS = {1: "1.", 2: "2.", 3: "3.", 4: "4.", 5: "5.", -1: "letzte"}
EXPIRY_ACTIONS = ("stop", "disable", "delete")
MAX_DAYS_AHEAD = 400


class TriggerError(ValueError):
    pass


# ============================================================== Validierung
def _parse_date(v, field) -> str | None:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        raise TriggerError(f"{field}: Datum im Format JJJJ-MM-TT erwartet") from None


def _parse_time(v) -> str:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(v).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise TriggerError(f"Uhrzeit ungültig: {v!r} (HH:MM erwartet)")
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}" + (f":{int(m.group(3)):02d}" if m.group(3) else "")


def _int_list(v, lo, hi, field, allow=()) -> list[int]:
    try:
        out = sorted({int(x) for x in (v or [])})
    except (TypeError, ValueError):
        raise TriggerError(f"{field}: Zahlen erwartet") from None
    for x in out:
        if not (lo <= x <= hi or x in allow):
            raise TriggerError(f"{field}: {x} liegt außerhalb {lo}–{hi}")
    return out


def validate_trigger(trig: dict) -> dict:
    t = dict(trig or {})
    typ = t.get("type", "interval")
    if typ == "interval":
        try:
            t = {"type": "interval", "interval_min": int(t.get("interval_min", 60)), "minute": int(t.get("minute", 0)),
                 "from_hour": int(t.get("from_hour", 0)), "to_hour": int(t.get("to_hour", 24))}
        except (TypeError, ValueError):
            raise TriggerError("Auslöser enthält ungültige Zahlen") from None
        if t["interval_min"] not in INTERVAL_LABELS:
            raise TriggerError("Intervall muss eines von 5,10,15,20,30,60,120,180,240,360,720,1440 Minuten sein")
        if not 0 <= t["minute"] <= 59:
            raise TriggerError("Minute muss zwischen 0 und 59 liegen")
        if not (0 <= t["from_hour"] <= 23 and 1 <= t["to_hour"] <= 24 and t["to_hour"] > t["from_hour"]):
            raise TriggerError("Zeitfenster ungültig (von 0–23, bis 1–24, bis > von)")
        return t
    if typ != "schedule":
        raise TriggerError(f"Unbekannter Auslöser-Typ: {typ}")
    out = {
        "type": "schedule",
        "date": _parse_date(t.get("date"), "Datum"),
        "once": bool(t.get("once", False)),
        "every_year": bool(t.get("every_year", False)),
        "times": sorted({_parse_time(x) for x in (t.get("times") or [])}),
        "hours": _int_list(t.get("hours"), 0, 23, "Stunden"),
        "minutes": _int_list(t.get("minutes"), 0, 59, "Minuten"),
        "weekdays": _int_list(t.get("weekdays"), 0, 6, "Wochentage"),
        "weeks": _int_list(t.get("weeks"), 1, 5, "Wochen im Monat", allow=(-1,)),
        "repeat_every_min": int(t.get("repeat_every_min") or 0),
        "repeat_max": int(t.get("repeat_max") or 0),
        "until": _parse_date(t.get("until"), "Ablaufdatum"),
        "expiry_action": t.get("expiry_action") or "stop",
    }
    if not out["times"] and not (out["hours"] and out["minutes"]):
        raise TriggerError("Mindestens eine Uhrzeit angeben (Uhrzeitliste oder Stunden und Minuten)")
    if (out["once"] or out["every_year"]) and not out["date"]:
        raise TriggerError("Für „einmalig“ bzw. „jährlich“ wird ein Datum gebraucht")
    if out["repeat_every_min"] < 0 or out["repeat_max"] < 0:
        raise TriggerError("Wiederholung darf nicht negativ sein")
    if out["expiry_action"] not in EXPIRY_ACTIONS:
        raise TriggerError(f"expiry_action aus {EXPIRY_ACTIONS} wählen")
    return out


# ================================================================ Berechnung
def _week_of_month_ok(d: date, weeks: list[int]) -> bool:
    if not weeks:
        return True
    nth = (d.day - 1) // 7 + 1
    last = (d + timedelta(days=7)).month != d.month
    return nth in weeks or (-1 in weeks and last)


def _day_allowed(t: dict, d: date) -> bool:
    start = date.fromisoformat(t["date"]) if t.get("date") else None
    if t.get("until") and d > date.fromisoformat(t["until"]):
        return False
    if t["once"]:
        return d == start
    if t["every_year"]:
        return (d.month, d.day) == (start.month, start.day) and d >= start
    if start and d < start:
        return False
    if t["weekdays"] and d.weekday() not in t["weekdays"]:
        return False
    return _week_of_month_ok(d, t["weeks"])


def _times_for_day(t: dict, d: date) -> list[datetime]:
    base: set[tuple[int, int, int]] = set()
    for s in t["times"]:
        parts = [int(x) for x in s.split(":")]
        base.add((parts[0], parts[1], parts[2] if len(parts) > 2 else 0))
    for h in t["hours"]:
        for m in t["minutes"]:
            base.add((h, m, 0))
    out = set()
    day_end = datetime.combine(d, time()) + timedelta(days=1)
    step = t["repeat_every_min"]
    for h, m, s in base:
        dt = datetime.combine(d, time(h, m, s))
        out.add(dt)
        if step > 0:
            k = 1
            while True:
                if t["repeat_max"] and k > t["repeat_max"]:
                    break
                nxt = dt + timedelta(minutes=step * k)
                if nxt >= day_end:
                    break
                out.add(nxt)
                k += 1
    return sorted(out)


def next_fire(trig: dict, after: datetime) -> datetime | None:
    """Nächster Termin echt nach `after` (oder None, wenn keiner mehr kommt)."""
    t = validate_trigger(trig)
    if t["type"] == "interval":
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
    d = after.date()
    horizon = MAX_DAYS_AHEAD + (366 * 2 if t["every_year"] else 0)
    for _ in range(horizon):
        if t.get("until") and d > date.fromisoformat(t["until"]):
            return None
        if _day_allowed(t, d):
            for dt in _times_for_day(t, d):
                if dt > after:
                    return dt
        d += timedelta(days=1)
    return None


def occurrences(trig: dict, start: datetime, end: datetime, limit: int = 2000) -> list[datetime]:
    out = []
    cur = start - timedelta(microseconds=1)
    while len(out) < limit:
        nf = next_fire(trig, cur)
        if nf is None or nf >= end:
            break
        out.append(nf)
        cur = nf
    return out


def expired(trig: dict, today: date) -> bool:
    t = validate_trigger(trig)
    if t["type"] != "schedule":
        return False
    if t.get("until") and today > date.fromisoformat(t["until"]):
        return True
    if t["once"] and t["date"] and today > date.fromisoformat(t["date"]):
        return True
    return False


def seconds_late(nf: datetime, now: datetime) -> float:
    """Wie spät ist es gegenüber dem Termin – Sommerzeit-fest.

    Fällt der Termin in die Zeitumstellungslücke (gibt es lokal nicht), gilt er als pünktlich.
    """
    try:
        if datetime.fromtimestamp(nf.timestamp()) != nf:     # Zeit existiert lokal nicht (März-Lücke)
            return 0.0
        return now.timestamp() - nf.timestamp()
    except (OverflowError, OSError, ValueError):
        return (now - nf).total_seconds()


# ============================================================ Beschreibung
def _ranges(nums: list[int], names=None) -> str:
    if not nums:
        return ""
    names = names or [str(n) for n in range(0, 60)]
    out, start, prev = [], nums[0], nums[0]
    for n in nums[1:] + [None]:
        if n is not None and n == prev + 1:
            prev = n
            continue
        out.append(names[start] if start == prev else f"{names[start]}–{names[prev]}")
        if n is not None:
            start = prev = n
    return ", ".join(out)


def describe(trig: dict) -> str:
    try:
        t = validate_trigger(trig)
    except TriggerError as e:
        return f"ungültig: {e}"
    if t["type"] == "interval":
        s = INTERVAL_LABELS[t["interval_min"]]
        if t["interval_min"] >= 60:
            s += f" zur Minute {t['minute']:02d}"
        if (t["from_hour"], t["to_hour"]) != (0, 24):
            s += f", {t['from_hour']}–{t['to_hour']} Uhr"
        return s
    parts = []
    if t["once"]:
        parts.append(f"einmalig am {date.fromisoformat(t['date']):%d.%m.%Y}")
    elif t["every_year"]:
        parts.append(f"jährlich am {date.fromisoformat(t['date']):%d.%m.}")
    else:
        parts.append(_ranges(t["weekdays"], WEEKDAYS) if t["weekdays"] else "täglich")
        if t["weeks"]:
            parts.append(", ".join(WEEK_LABELS[w] for w in t["weeks"]) + " Woche")
    if t["times"]:
        tl = t["times"]
        parts.append(", ".join(x[:5] for x in tl[:4]) + (f" … ({len(tl)} Zeiten)" if len(tl) > 4 else "") + " Uhr")
    if t["hours"] and t["minutes"]:
        parts.append(f"Std. {_ranges(t['hours'])} zu Min. {', '.join(f'{m:02d}' for m in t['minutes'])}")
    if t["repeat_every_min"]:
        parts.append(f"dann alle {t['repeat_every_min']} Min." + (f" (max. {t['repeat_max']}×)" if t["repeat_max"] else ""))
    if t["date"] and not (t["once"] or t["every_year"]):
        parts.append(f"ab {date.fromisoformat(t['date']):%d.%m.%Y}")
    if t["until"]:
        parts.append(f"bis {date.fromisoformat(t['until']):%d.%m.%Y}")
    return " · ".join(p for p in parts if p)


# ============================================================ Platzhalter
_OFFSET = re.compile(r"\?([+-]\d+)([ymdhn])")
_TOKENS = [("?yyyy", "%Y"), ("?yy", "%y"), ("?mm", "%m"), ("?dd", "%d"), ("?hh", "%H"), ("?hp", "%I"),
           ("?nn", "%M"), ("?wk", "%V")]


def _shift(when: datetime, n: int, unit: str) -> datetime:
    if unit == "y":
        try:
            return when.replace(year=when.year + n)
        except ValueError:            # 29. Februar
            return when.replace(year=when.year + n, day=28)
    if unit == "m":
        y, m = divmod(when.month - 1 + n, 12)
        day = min(when.day, [31, 29 if (when.year + y) % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m])
        return when.replace(year=when.year + y, month=m + 1, day=day)
    return when + {"d": timedelta(days=n), "h": timedelta(hours=n), "n": timedelta(minutes=n)}[unit]


def expand_placeholders(text: str, when: datetime) -> str:
    """Datums-/Zeitplatzhalter wie in RadioBOSS ersetzen (?yyyy ?mm ?dd ?hh ?nn ?wd ?wk ?any, ?+1d …)."""
    if "?" not in text:
        return text
    for m in _OFFSET.finditer(text):
        when = _shift(when, int(m.group(1)), m.group(2))
    text = _OFFSET.sub("", text).replace("?noeval", "")
    text = text.replace("?wd", f"{when.isoweekday():02d}").replace("?dw", f"{when.isoweekday():02d}")
    for tok, fmt in _TOKENS:
        text = text.replace(tok, when.strftime(fmt))
    return text.replace("?any", "*")


def resolve_path(pattern: str, when: datetime) -> str | None:
    """Platzhalter einsetzen; bei Joker (?any) die neueste passende Datei nehmen."""
    path = expand_placeholders(pattern, when)
    if "*" in path:
        hits = [p for p in glob.glob(path) if os.path.isfile(p)]
        return max(hits, key=os.path.getmtime) if hits else None
    return path if os.path.exists(path) else None


# ============================================================ Einfügeregel
INSERT_POSITIONS = ("after_current", "replace_all", "replace_scheduled", "after_scheduled", "end")
PLAY_MODES = ("normal", "pause_playlist")


def validate_insert_rule(rule: dict) -> dict:
    """Einfügeregel. Altes Format (when/resume von 1.0/E1) wird verstanden."""
    r = dict(rule or {})
    wait = r.get("wait") or ("after_track" if r.get("when") == "after_track" else "immediate")
    out = {
        "position": r.get("position", "after_current"),
        "wait": wait,
        "when": "after_track" if wait == "after_track" else "exact",      # Kompatibilität (Anzeige, Tests)
        "fade_out": float(r.get("fade_out", 3.0)),
        "fade_in": float(r.get("fade_in", 3.0)),
        "resume": r.get("resume", "position"),
        "max_wait_min": int(r.get("max_wait_min", 15) or 0),
        "on_timeout": r.get("on_timeout", "play_now"),
        "as_scheduled": bool(r.get("as_scheduled", True)),
        "shuffle": bool(r.get("shuffle", False)),
        "end_at_start": bool(r.get("end_at_start", False)),
        "sweeper": r.get("sweeper") or None,
        "send_name_as_title": bool(r.get("send_name_as_title", False)),
        "skip_if_stopped": bool(r.get("skip_if_stopped", True)),
        "skip_if_scheduled_pending": bool(r.get("skip_if_scheduled_pending", False)),
        "overlay": bool(r.get("overlay", False)),          # über die Musik legen statt einfügen
        "duck_db": float(r.get("duck_db", -10.0)),         # Musik darunter absenken (0 = gar nicht)
    }
    if out["wait"] not in ("immediate", "after_track"):
        raise TriggerError("wait muss 'immediate' oder 'after_track' sein")
    if out["position"] not in INSERT_POSITIONS:
        raise TriggerError(f"position aus {INSERT_POSITIONS} wählen")
    if out["resume"] not in ("position", "start", "next"):
        raise TriggerError("resume muss 'position', 'start' oder 'next' sein")
    if out["on_timeout"] not in ("play_now", "delete"):
        raise TriggerError("on_timeout muss 'play_now' oder 'delete' sein")
    if out["sweeper"] is not None:
        sw = out["sweeper"]
        if not isinstance(sw, dict) or not sw.get("folder"):
            raise TriggerError("sweeper braucht einen Ordner")
        out["sweeper"] = {"folder": str(sw["folder"]), "max_sec": float(sw.get("max_sec", 15))}
    out["fade_out"] = max(0.0, min(15.0, out["fade_out"]))
    out["fade_in"] = max(0.0, min(15.0, out["fade_in"]))
    out["max_wait_min"] = max(0, min(240, out["max_wait_min"]))
    out["duck_db"] = max(-40.0, min(0.0, out["duck_db"]))
    return out
