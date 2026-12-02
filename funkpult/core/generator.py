"""Playlist-Generator wie RadioBOSS (PDF Kap. 9), Algorithmus nach PDF 9.8.

- Ein **Preset** ist eine Rotation aus Kategorien (je Eintrag Menge in Titeln oder Minuten).
- Eine **Kategorie** wählt Titel aus einer Quelle (ganze Bibliothek, Dateityp, Ordner, Bibliotheksordner)
  mit Filtern (Genre, Jahr, Länge, Interpret) und Prioritätsregeln.
- **Auswahl**: gewichtete Zufallsauswahl (Gewicht = Priorität), harte Regeln (Sendezeiten, Sperrzeiten)
  und stufenweise **Lockerung** statt eines beliebigen Titels; jede Lockerung steht im Protokoll.
- **Wiederholungsschutz**: Interpret (auch „feat.“-Partner einzeln, verwandte Interpreten), Titel, Album,
  Songtitel (ohne Remix-Zusatz), „nicht zur gleichen Zeit wie gestern“ – gegen Sendeprotokoll,
  bereits geplante Playlist und das gerade Erzeugte.
- **Deterministisch**: gleicher Seed → gleiche Playlist (für Tests und Support).
"""

from __future__ import annotations

import difflib
import logging
import os
import random
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta

log = logging.getLogger("funkpult.generator")

DEFAULT_SETTINGS = {
    "artist_min": 60,          # Interpret frühestens nach X Minuten wieder
    "track_min": 240,          # gleicher Titel
    "album_min": 60,
    "title_min": 120,          # gleicher Songtitel (auch Cover/Remix)
    "not_same_time_yesterday": True,
    "yesterday_window_min": 60,
    "ignore_remix": True,
    "split_ampersand": False,  # „A & B“ als zwei Interpreten behandeln
    "related_artists": [],     # [["Prince", "The Artist"], …]
    "matching_threshold": 0.92,  # Ähnlichkeit, ab der Namen als gleich gelten
    "use_history": True,
    "on_error": "skip",        # skip | empty
    "filter_unplayable": True,
    "aging_bonus": True,       # lange nicht gespielte Titel bevorzugen
}

RELAX_LEVELS = [
    ("streng", {}),
    ("Songtitel gelockert", {"title_min": 0}),
    ("Album gelockert", {"title_min": 0, "album_min": 0}),
    ("Sperrzeiten halbiert", {"title_min": 0, "album_min": 0, "half": True}),
    ("nur Titelsperre", {"title_min": 0, "album_min": 0, "artist_min": 0, "not_same_time_yesterday": False}),
    ("ohne Wiederholungsschutz", {"title_min": 0, "album_min": 0, "artist_min": 0, "track_min": 0,
                                  "not_same_time_yesterday": False}),
]


# ================================================================ Normalisierung
def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(r"^the\s+", "", s.strip())
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_SPLIT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|vs\.?|with|x)\s+|\s*,\s*", re.I)


def artist_keys(artist: str, split_ampersand: bool = False) -> set[str]:
    """„A feat. B, C“ -> {a, b, c}"""
    parts = _SPLIT.split(artist or "")
    if split_ampersand:
        parts = [p for x in parts for p in re.split(r"\s+(?:&|und|and)\s+", x)]
    keys = {_norm(p) for p in parts}
    keys.discard("")
    return keys


def title_key(title: str, ignore_remix: bool = True) -> str:
    t = title or ""
    if ignore_remix:
        t = re.sub(r"[\(\[].*?[\)\]]", "", t)
        t = re.sub(r"\s+-\s+.*(remix|mix|edit|version|live).*$", "", t, flags=re.I)
    return _norm(t)


@dataclass
class Played:
    track_id: str
    at: datetime
    artists: set
    album: str
    title: str


@dataclass
class GenResult:
    items: list = field(default_factory=list)      # dicts: track, at, category
    log: list = field(default_factory=list)
    duration_s: float = 0.0
    error: str = ""


# ================================================================ Generator
class Generator:
    def __init__(self, repo, crossfade_s: float = 0.0, now_fn=datetime.now):
        self.repo = repo
        self.crossfade_s = crossfade_s
        self.now = now_fn

    # ---------------------------------------------------------- Kandidaten
    def candidates(self, cat: dict, settings: dict) -> list[dict]:
        src = cat.get("source") or {}
        kind = src.get("kind", "type")
        sql, args = "SELECT * FROM tracks WHERE status='ok'", []
        if kind == "type":
            sql += " AND file_type=?"
            args.append(src.get("file_type", "music"))
        elif kind == "folder":
            folder = os.path.abspath(src.get("path", "")).rstrip(os.sep) + os.sep
            sql += " AND path LIKE ?"
            args.append(folder + "%")
        elif kind == "root":
            sql += " AND root_id=?"
            args.append(src.get("root_id", ""))
        elif kind == "tracks":
            ids = list(src.get("ids") or [])
            if not ids:
                return []
            sql += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        # kind == "all": ganze Bibliothek
        f = cat.get("filters") or {}
        if f.get("genre"):
            sql += " AND genre LIKE ?"
            args.append(f"%{f['genre']}%")
        if f.get("artist"):
            sql += " AND artist LIKE ?"
            args.append(f"%{f['artist']}%")
        if f.get("year_min"):
            sql += " AND year>=?"
            args.append(int(f["year_min"]))
        if f.get("year_max"):
            sql += " AND year<=?"
            args.append(int(f["year_max"]))
        rows = [dict(r) for r in self.repo.db.query(sql + " ORDER BY path", args)]
        min_s, max_s = f.get("min_sec"), f.get("max_sec")
        out = []
        for r in rows:
            d = self.play_seconds(r)
            if min_s and d and d < float(min_s):
                continue
            if max_s and d and d > float(max_s):
                continue
            if settings.get("filter_unplayable") and not os.path.exists(r["path"]):
                continue
            out.append(r)
        return out

    @staticmethod
    def play_seconds(t: dict) -> float:
        end = t.get("cue_out_ms") or t.get("duration_ms") or 0
        return max(0.0, (end - (t.get("cue_in_ms") or 0)) / 1000.0)

    # --------------------------------------------------------------- Regeln
    @staticmethod
    def daypart_ok(t: dict, at: datetime) -> bool:
        dp = t.get("daypart") or ""
        if not dp:
            return True
        try:
            import json
            m = json.loads(dp)
        except ValueError:
            return True
        hours = m.get(str(at.weekday()))
        return hours is None or at.hour in hours

    def priority(self, t: dict, cat: dict, at: datetime) -> float:
        p = float(cat.get("base_priority", 50))
        for rule in cat.get("priority_rules") or []:
            if self._rule_matches(t, rule, at):
                p += float(rule.get("delta", 0))
        if p < 0:
            return -1.0
        if self._aging and t.get("last_played_at"):
            try:
                age_days = (at.astimezone() - datetime.fromisoformat(t["last_played_at"])).total_seconds() / 86400
                p *= 1.0 + min(max(age_days, 0.0), 30.0) / 30.0      # bis doppeltes Gewicht nach 30 Tagen
            except (ValueError, TypeError):
                pass
        elif self._aging:
            p *= 2.0                                                  # nie gespielt
        return p

    @staticmethod
    def _rule_matches(t: dict, rule: dict, at: datetime) -> bool:
        field_, op, val = rule.get("field"), rule.get("op", "="), rule.get("value")
        if field_ == "last_played_days":
            if not t.get("last_played_at"):
                x = 10 ** 6
            else:
                try:
                    x = (at.astimezone() - datetime.fromisoformat(t["last_played_at"])).total_seconds() / 86400
                except (ValueError, TypeError):
                    return False
        elif field_ == "added_days":
            try:
                x = (at.astimezone() - datetime.fromisoformat(t["added_at"])).total_seconds() / 86400
            except (ValueError, TypeError, KeyError):
                return False
        elif field_ == "play_count":
            x = t.get("play_count") or 0
        elif field_ == "year":
            x = t.get("year")
            if x is None:
                return False
        elif field_ in ("genre", "artist", "title", "album"):
            s = (t.get(field_) or "").lower()
            v = str(val or "").lower()
            return (v in s) if op in ("=", "contains") else (v not in s)
        else:
            return False
        try:
            v = float(val)
        except (TypeError, ValueError):
            return False
        return {"<": x < v, "<=": x <= v, ">": x > v, ">=": x >= v, "=": x == v}.get(op, False)

    def _same_artist(self, a: set, b: set) -> bool:
        if not a or not b:
            return False
        if a & b:
            return True
        groups = self._related
        for x in a:
            for y in b:
                gx, gy = groups.get(x), groups.get(y)
                if gx is not None and gx == gy:
                    return True
                if self._threshold < 1.0 and difflib.SequenceMatcher(None, x, y).ratio() >= self._threshold:
                    return True
        return False

    def violates(self, c: dict, at: datetime, recent: list[Played], rules: dict) -> bool:
        half = 0.5 if rules.get("half") else 1.0
        tm = rules["track_min"] * half
        am = rules["artist_min"] * half
        alm = rules["album_min"] * half
        tim = rules["title_min"] * half
        akeys = c["_artists"]
        for p in recent:
            dt = abs((at - p.at).total_seconds()) / 60.0
            if tm and p.track_id == c["id"] and dt < tm:
                return True
            if am and dt < am and self._same_artist(akeys, p.artists):
                return True
            if alm and dt < alm and c["_album"] and c["_album"] == p.album and self._same_artist(akeys, p.artists):
                return True
            if tim and dt < tim and c["_title"] and c["_title"] == p.title:
                return True
            if rules.get("not_same_time_yesterday") and p.track_id == c["id"]:
                d = (at - timedelta(days=1) - p.at).total_seconds() / 60.0
                if abs(d) < rules.get("yesterday_window_min", 60):
                    return True
        return False

    # --------------------------------------------------------------- Ablauf
    def _played(self, t: dict, at: datetime) -> Played:
        return Played(t["id"], at, artist_keys(t.get("artist", ""), self._split_amp),
                      _norm(t.get("album") or ""), title_key(t.get("title") or "", self._ignore_remix))

    def generate(self, preset: dict, start: datetime | None = None, target_minutes: float | None = None,
                 seed: int | None = None, planned: list[tuple[dict, datetime]] | None = None) -> GenResult:
        """Playlist erzeugen. `planned`: Titel, die schon in der Playlist anstehen (Playlist-Fenster)."""
        st = {**DEFAULT_SETTINGS, **(preset.get("settings") or {})}
        self._split_amp = bool(st["split_ampersand"])
        self._ignore_remix = bool(st["ignore_remix"])
        self._threshold = float(st["matching_threshold"])
        self._aging = bool(st["aging_bonus"])
        self._related = {}
        for gi, group in enumerate(st.get("related_artists") or []):
            for name in group:
                for k in artist_keys(name, self._split_amp):
                    self._related[k] = gi
        rng = random.Random(seed)
        start = start or self.now()
        target = target_minutes if target_minutes is not None else preset.get("target_minutes")
        res = GenResult()
        rotation = [r for r in preset.get("rotation") or [] if r.get("category_id")]
        if not rotation:
            res.error = "Rotation ist leer"
            return res
        cats, cands = {}, {}
        for r in rotation:
            cid = r["category_id"]
            if cid in cats:
                continue
            cat = self.repo.category(cid)
            if not cat:
                res.log.append(f"⚠ Kategorie fehlt (gelöscht?): {cid}")
                continue
            cats[cid] = cat
            lst = self.candidates(cat, st)
            for c in lst:
                c["_artists"] = artist_keys(c.get("artist", ""), self._split_amp)
                c["_album"] = _norm(c.get("album") or "")
                c["_title"] = title_key(c.get("title") or "", self._ignore_remix)
            cands[cid] = lst
            if not lst:
                res.log.append(f"⚠ Kategorie „{cat['name']}“ enthält keine passenden Titel")
        # Historie: Sendeprotokoll + bereits geplante Titel
        recent: list[Played] = []
        horizon = max(st["track_min"], st["artist_min"], st["album_min"], st["title_min"],
                      (24 * 60 + st["yesterday_window_min"]) if st["not_same_time_yesterday"] else 0)
        if st["use_history"]:
            since = (start - timedelta(minutes=horizon + 5)).astimezone().isoformat()
            for h in self.repo.history_since(since):
                try:
                    at = datetime.fromisoformat(h["aired_at"]).astimezone().replace(tzinfo=None)
                except (ValueError, TypeError):
                    continue
                recent.append(Played(h["track_id"], at, artist_keys(h.get("artist_snapshot") or "", self._split_amp),
                                     _norm(h.get("album") or ""), title_key(h.get("title_snapshot") or "",
                                                                            self._ignore_remix)))
        for t, at in planned or []:
            if t.get("id"):
                recent.append(self._played(t, at))

        overlap = float(self.crossfade_s)
        t = start
        first_pass = True
        outros = [r for r in rotation if r.get("outro")]
        body = [r for r in rotation if not r.get("outro")]
        series_moves: dict[str, int] = {}

        def add(track, cat_name, level):
            nonlocal t
            res.items.append({"track": track, "at": t, "category": cat_name, "relax": level})
            recent.append(self._played(track, t))
            from funkpult.data.repo import NO_XFADE_TYPES
            ov = 0.0 if track.get("file_type") in NO_XFADE_TYPES else overlap
            t += timedelta(seconds=max(1.0, self.play_seconds(track) - ov))

        def pick(cid, at) -> tuple[dict | None, str]:
            cat = cats[cid]
            pool = [c for c in cands.get(cid, []) if self.daypart_ok(c, at)]
            if not pool:
                return None, ""
            sel = cat.get("selection", "random")
            if sel in ("in_order", "series"):
                pos = series_moves.get(cid, int(cat.get("series_position") or 0))
                c = pool[pos % len(pool)]
                if sel == "in_order":
                    series_moves[cid] = pos + 1
                else:
                    series_moves.setdefault(cid, pos)
                return c, "der Reihe nach"
            levels = [("ohne Wiederholungsschutz", {})] if cat.get("ignore_norepeat") else RELAX_LEVELS
            for name, over in levels:
                rules = {**st, **over} if not cat.get("ignore_norepeat") else {
                    **st, "track_min": 0, "artist_min": 0, "album_min": 0, "title_min": 0,
                    "not_same_time_yesterday": False}
                ok = [c for c in pool if not self.violates(c, at, recent, rules)]
                if cat.get("ignore_norepeat") and len(ok) > 1 and recent:
                    ok = [c for c in ok if c["id"] != recent[-1].track_id] or ok   # nicht 2× direkt hintereinander
                weights = [self.priority(c, cat, at) for c in ok]
                ok = [c for c, w in zip(ok, weights) if w >= 0]
                weights = [w for w in weights if w >= 0]
                if ok:
                    total = sum(weights)
                    if total <= 0:
                        return rng.choice(ok), name
                    return rng.choices(ok, weights=weights, k=1)[0], name
            return None, ""

        def run_slot(r) -> bool:
            cid = r["category_id"]
            if cid not in cats:
                return True
            unit, amount = r.get("unit", "tracks"), float(r.get("amount", 1))
            need = amount
            cat_name = cats[cid]["name"]
            guard = 0
            while need > 0 and guard < 500:
                guard += 1
                c, level = pick(cid, t)
                if c is None:
                    res.log.append(f"⚠ {t:%H:%M} „{cat_name}“: kein passender Titel gefunden – übersprungen")
                    if st["on_error"] == "empty":
                        res.error = f"Kategorie „{cat_name}“ konnte nicht gefüllt werden"
                        return False
                    return True
                if level not in ("streng", "der Reihe nach", "ohne Wiederholungsschutz"):
                    res.log.append(f"ℹ {t:%H:%M} „{cat_name}“: Regeln gelockert ({level})")
                secs = self.play_seconds(c)
                add(c, cat_name, level)
                need -= (secs / 60.0) if unit == "minutes" else 1
            return True

        passes = 0
        while True:
            passes += 1
            for r in body:
                if r.get("only_once") and not first_pass:
                    continue
                if target is not None and (t - start).total_seconds() / 60.0 >= float(target):
                    break
                if not run_slot(r):
                    res.items = []
                    return res
            first_pass = False
            if target is None or (t - start).total_seconds() / 60.0 >= float(target) or passes > 5000:
                break
            if not res.items:
                res.log.append("⚠ Kein einziger Titel – Kategorien prüfen")
                break
        for r in outros:
            run_slot(r)
        # Serienpositionen merken (nächster Lauf beginnt mit dem nächsten Teil)
        for cid, pos in series_moves.items():
            sel = cats[cid].get("selection")
            if sel == "in_order":
                self.repo.set_series_position(cid, pos)
            elif sel == "series" and (cats[cid].get("source") or {}).get("advance", True):
                self.repo.set_series_position(cid, pos + 1)
        res.duration_s = (t - start).total_seconds()
        relaxed = sum(1 for i in res.items if i["relax"] not in ("streng", "der Reihe nach", "ohne Wiederholungsschutz"))
        res.log.insert(0, f"{len(res.items)} Titel, {res.duration_s / 3600:.2f} h, {relaxed} mit gelockerten Regeln")
        return res
