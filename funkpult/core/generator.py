"""Playlist-Generator wie RadioBOSS (PDF Kap. 9), Algorithmus nach PDF 9.8.

- Ein **Preset** ist eine Rotation aus Kategorien (je Eintrag Menge in Titeln oder Minuten).
- Eine **Kategorie** wählt Titel aus einer Quelle (ganze Bibliothek, Dateityp, Ordner, Bibliotheksordner)
  mit Filtern (Genre, Jahr, Länge, Interpret) und Prioritätsregeln.
- **Auswahl**: gewichtete Zufallsauswahl (Gewicht = Priorität), harte Regeln (Sendezeiten, Sperrzeiten)
  und stufenweise **Lockerung** statt eines beliebigen Titels; jede Lockerung steht im Protokoll.
- **Wiederholungsschutz**: Interpret (auch „feat.“-Partner einzeln, verwandte Interpreten, ähnliche
  Schreibweisen), Titel, Album, Songtitel (ohne Remix-Zusatz), „nicht zur gleichen Zeit wie gestern“ –
  gegen Sendeprotokoll, bereits geplante Playlist und das gerade Erzeugte.
- **Deterministisch**: gleicher Seed → gleiche Playlist (für Tests und Support).

Geschwindigkeit: Interpreten werden einmal pro Lauf zu Gruppen zusammengefasst, die Sperrzeiten über
sortierte Zeitlisten (binäre Suche) geprüft und Titel per gewichteter Stichprobe gezogen; nur wenn die
Stichproben scheitern, wird die ganze Kategorie durchsucht. 24 h aus 5000 Titeln dauern so < 1 s.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import unicodedata
from bisect import bisect_right, insort
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from itertools import accumulate

from funkpult.core.engine import overlap_s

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
    "matching_threshold": 0.92,  # Ähnlichkeit, ab der Namen als gleich gelten (1.0 = nur exakt)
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
NO_RELAX = ("streng", "der Reihe nach", "ohne Wiederholungsschutz")
SAMPLE_TRIES = 48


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


class _Times:
    """Schlüssel -> sortierte Zeitpunkte (Sekunden); Frage: lief etwas innerhalb ±Fenster?"""

    def __init__(self):
        self.d: dict = defaultdict(list)

    def add(self, key, ts: float) -> None:
        insort(self.d[key], ts)

    def near(self, key, ts: float, window_s: float) -> bool:
        lst = self.d.get(key)
        if not lst or window_s <= 0:
            return False
        i = bisect_right(lst, ts - window_s)
        return i < len(lst) and lst[i] < ts + window_s


@dataclass
class GenResult:
    items: list = field(default_factory=list)      # dicts: track, at, category, relax
    log: list = field(default_factory=list)
    duration_s: float = 0.0
    error: str = ""
    start: datetime | None = None
    preset_name: str = ""
    series: dict = field(default_factory=dict)     # Kategorie -> neue Serienposition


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
    def _daypart(t: dict) -> dict | None:
        dp = t.get("daypart") or ""
        if not dp:
            return None
        try:
            m = json.loads(dp)
        except ValueError:
            return None
        return {int(k): set(v) for k, v in m.items()} if isinstance(m, dict) else None

    @classmethod
    def daypart_ok(cls, t: dict, at: datetime) -> bool:
        m = t["_dp"] if "_dp" in t else cls._daypart(t)
        if not m:
            return True
        hours = m.get(at.weekday())
        return hours is None or at.hour in hours

    def priority(self, t: dict, cat: dict, at: datetime) -> float:
        p = float(cat.get("base_priority", 50))
        for rule in cat.get("priority_rules") or []:
            if self._rule_matches(t, rule, at):
                p += float(rule.get("delta", 0))
        if p < 0:
            return -1.0
        if self._aging:
            if t.get("last_played_at"):
                try:
                    age = (at.astimezone() - datetime.fromisoformat(t["last_played_at"])).total_seconds() / 86400
                    p *= 1.0 + min(max(age, 0.0), 30.0) / 30.0      # bis doppeltes Gewicht nach 30 Tagen
                except (ValueError, TypeError):
                    pass
            else:
                p *= 2.0                                             # nie gespielt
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
            if op == "=":
                return s == v or (v != "" and v in s and field_ == "genre")
            if op == "contains":
                return v in s
            return v not in s
        else:
            return False
        try:
            v = float(val)
        except (TypeError, ValueError):
            return False
        return {"<": x < v, "<=": x <= v, ">": x > v, ">=": x >= v, "=": x == v, "!=": x != v}.get(op, False)

    # ------------------------------------------------------ Interpretengruppen
    def _group(self, key: str) -> str:
        """Interpret -> Gruppe (verwandte Interpreten und ähnliche Schreibweisen fallen zusammen)."""
        g = self._groups.get(key)
        if g is not None:
            return g
        rel = self._related.get(key)
        g = f"~{rel}" if rel is not None else key
        th = self._threshold
        if rel is None and th < 1.0 and len(key) >= 6:
            digits = re.findall(r"\d+", key)
            for other in self._buckets.get(key[:1], ()):       # nur Gruppen-Erste vergleichen (keine Ketten)
                if abs(len(other) - len(key)) > max(2, len(key) * (1.0 - th) * 2):
                    continue
                if re.findall(r"\d+", other) != digits:       # „Artist 1“ ≠ „Artist 10“, „Blink 182“ ≠ „Blink“
                    continue
                sm = SequenceMatcher(None, key, other)
                if sm.real_quick_ratio() >= th and sm.quick_ratio() >= th and sm.ratio() >= th:
                    g = self._groups[other]
                    break
        if g == key:
            self._buckets[key[:1]].append(key)
        self._groups[key] = g
        return g

    def _features(self, t: dict) -> dict:
        groups = frozenset(self._group(k) for k in artist_keys(t.get("artist") or "", self._split_amp))
        return {"id": t.get("id"), "groups": groups, "album": _norm(t.get("album") or ""),
                "title": title_key(t.get("title") or "", self._ignore_remix)}

    def _remember(self, f: dict, ts: float) -> None:
        self._t_track.add(f["id"], ts)
        for g in f["groups"]:
            self._t_artist.add(g, ts)
            if f["album"]:
                self._t_album.add((f["album"], g), ts)
        if f["title"]:
            self._t_title.add(f["title"], ts)

    def _violates(self, c: dict, ts: float, rules: dict) -> bool:
        half = 0.5 if rules.get("half") else 1.0
        if self._t_track.near(c["id"], ts, rules["track_min"] * 60 * half):
            return True
        am, alm = rules["artist_min"] * 60 * half, rules["album_min"] * 60 * half
        for g in c["_f"]["groups"]:
            if self._t_artist.near(g, ts, am):
                return True
            if c["_f"]["album"] and self._t_album.near((c["_f"]["album"], g), ts, alm):
                return True
        if c["_f"]["title"] and self._t_title.near(c["_f"]["title"], ts, rules["title_min"] * 60 * half):
            return True
        if rules.get("not_same_time_yesterday") and self._t_track.near(
                c["id"], ts - 86400, rules.get("yesterday_window_min", 60) * 60):
            return True
        return False

    # --------------------------------------------------------------- Ablauf
    def generate(self, preset: dict, start: datetime | None = None, target_minutes: float | None = None,
                 seed: int | None = None, planned: list[tuple[dict, datetime]] | None = None,
                 commit: bool = True) -> GenResult:
        """Playlist erzeugen. `planned`: Titel, die schon in der Playlist anstehen (Playlist-Fenster).
        commit=False (Vorschau): Serienpositionen erst mit `commit(res)` weiterschalten."""
        from funkpult.data.repo import NO_XFADE_TYPES
        st = {**DEFAULT_SETTINGS, **(preset.get("settings") or {})}
        self._split_amp = bool(st["split_ampersand"])
        self._ignore_remix = bool(st["ignore_remix"])
        self._threshold = float(st["matching_threshold"])
        self._aging = bool(st["aging_bonus"])
        self._groups: dict[str, str] = {}
        self._buckets: dict[str, list] = defaultdict(list)
        self._related: dict[str, int] = {}
        for gi, grp in enumerate(st.get("related_artists") or []):
            for name in grp:
                for k in artist_keys(name, self._split_amp):
                    self._related[k] = gi
        self._t_track, self._t_artist, self._t_album, self._t_title = _Times(), _Times(), _Times(), _Times()

        rng = random.Random(seed)
        start = start or self.now()
        target = target_minutes if target_minutes is not None else preset.get("target_minutes")
        res = GenResult(start=start, preset_name=preset.get("name", ""))
        rotation = [r for r in preset.get("rotation") or [] if r.get("category_id")]
        if not rotation:
            res.error = "Rotation ist leer"
            return res

        def sec(at: datetime) -> float:
            return (at - start).total_seconds()

        # Historie zuerst: so landen bekannte Schreibweisen vorn in den Interpretengruppen
        if st["use_history"]:
            horizon = max(st["track_min"], st["artist_min"], st["album_min"], st["title_min"],
                          (24 * 60 + st["yesterday_window_min"]) if st["not_same_time_yesterday"] else 0)
            since = (start - timedelta(minutes=horizon + 5)).astimezone().isoformat()
            for h in self.repo.history_since(since):
                try:
                    at = datetime.fromisoformat(h["aired_at"]).astimezone().replace(tzinfo=None)
                except (ValueError, TypeError):
                    continue
                self._remember(self._features({"id": h["track_id"], "artist": h.get("artist_snapshot"),
                                               "album": h.get("album"), "title": h.get("title_snapshot")}), sec(at))
        for t, at in planned or []:
            if t.get("id"):
                self._remember(self._features(t), sec(at))

        cats, pools = {}, {}
        for r in rotation:
            cid = r["category_id"]
            if cid in cats:
                continue
            cat = self.repo.category(cid)
            if not cat:
                res.log.append(f"⚠ Kategorie fehlt (gelöscht?): {cid}")
                continue
            cats[cid] = cat
            pool, weights = [], []
            for c in self.candidates(cat, st):
                w = self.priority(c, cat, start)
                if w < 0:
                    continue                                   # Priorität < 0 = gesperrt
                c["_f"] = self._features(c)
                c["_dp"] = self._daypart(c)
                pool.append(c)
                weights.append(w)
            if pool and sum(weights) <= 0:
                weights = [1.0] * len(pool)
            pools[cid] = (pool, weights, list(accumulate(weights)))
            if not pool:
                res.log.append(f"⚠ Kategorie „{cat['name']}“ enthält keine passenden Titel")

        overlap = float(self.crossfade_s)
        t = start
        series_moves: dict[str, int] = {}
        last_id = [None]

        def add(track, cat_name, level):
            nonlocal t
            res.items.append({"track": track, "at": t, "category": cat_name, "relax": level})
            self._remember(track["_f"], sec(t))
            last_id[0] = track["id"]
            secs = self.play_seconds(track)
            ov = 0.0 if track.get("file_type") in NO_XFADE_TYPES else overlap_s(secs, overlap)
            t += timedelta(seconds=max(1.0, secs - ov))

        def pick(cid, at) -> tuple[dict | None, str]:
            cat = cats[cid]
            pool, weights, cum = pools[cid]
            if not pool:
                return None, ""
            sel = cat.get("selection", "random")
            if sel in ("in_order", "series"):
                avail = [c for c in pool if self.daypart_ok(c, at)]
                if not avail:
                    return None, ""
                pos = series_moves.get(cid, int(cat.get("series_position") or 0))
                if sel == "in_order":
                    series_moves[cid] = pos + 1
                else:
                    series_moves.setdefault(cid, pos)
                return avail[pos % len(avail)], "der Reihe nach"
            ts = sec(at)
            if cat.get("ignore_norepeat"):
                levels = [("ohne Wiederholungsschutz", dict(RELAX_LEVELS[-1][1]))]
            else:
                levels = RELAX_LEVELS
            for name, over in levels:
                rules = {**st, **over}
                no_twice = cat.get("ignore_norepeat") and len(pool) > 1

                def ok(c):
                    return (self.daypart_ok(c, at) and not self._violates(c, ts, rules)
                            and not (no_twice and c["id"] == last_id[0]))
                for _ in range(SAMPLE_TRIES):                         # gewichtete Stichprobe
                    c = rng.choices(pool, cum_weights=cum, k=1)[0]
                    if ok(c):
                        return c, name
                idx = [k for k, c in enumerate(pool) if ok(c)]       # sonst: vollständig suchen
                if idx:
                    w = [weights[k] for k in idx]
                    k = rng.choices(idx, weights=w if sum(w) > 0 else None, k=1)[0]
                    return pool[k], name
            return None, ""

        def run_slot(r) -> bool:
            cid = r["category_id"]
            if cid not in cats:
                return True
            unit, need = r.get("unit", "tracks"), float(r.get("amount", 1))
            cat_name = cats[cid]["name"]
            guard = 0
            while need > 0 and guard < 2000:
                guard += 1
                c, level = pick(cid, t)
                if c is None:
                    res.log.append(f"⚠ {t:%H:%M} „{cat_name}“: kein passender Titel gefunden – übersprungen")
                    if st["on_error"] == "empty":
                        res.error = f"Kategorie „{cat_name}“ konnte nicht gefüllt werden"
                        return False
                    return True
                if level not in NO_RELAX:
                    res.log.append(f"ℹ {t:%H:%M} „{cat_name}“: Regeln gelockert ({level})")
                secs = self.play_seconds(c)
                add(c, cat_name, level)
                need -= (secs / 60.0) if unit == "minutes" else 1
            return True

        def reached() -> bool:
            return target is not None and (t - start).total_seconds() / 60.0 >= float(target)

        outros = [r for r in rotation if r.get("outro")]
        body = [r for r in rotation if not r.get("outro")]
        first_pass, passes = True, 0
        while True:
            passes += 1
            before = len(res.items)
            for r in body:
                if r.get("only_once") and not first_pass:
                    continue
                if reached():
                    break
                if not run_slot(r):
                    res.items = []
                    return res
            first_pass = False
            if target is None or reached() or passes > 5000:
                break
            if len(res.items) == before:
                res.log.append("⚠ Rotation liefert keine Titel mehr – Kategorien prüfen")
                break
        for r in outros:
            run_slot(r)

        # Serienpositionen merken (nächster Lauf beginnt mit dem nächsten Teil)
        for cid, pos in series_moves.items():
            sel = cats[cid].get("selection")
            if sel == "in_order":
                res.series[cid] = pos
            elif sel == "series" and (cats[cid].get("source") or {}).get("advance", True):
                res.series[cid] = pos + 1
        if commit:
            self.commit(res)
        for it in res.items:
            for k in ("_f", "_dp"):
                it["track"].pop(k, None)
        res.duration_s = (t - start).total_seconds()
        relaxed = sum(1 for i in res.items if i["relax"] not in NO_RELAX)
        res.log.insert(0, f"{len(res.items)} Titel, {res.duration_s / 3600:.2f} h, {relaxed} mit gelockerten Regeln")
        return res

    def commit(self, res: GenResult) -> None:
        for cid, pos in res.series.items():
            self.repo.set_series_position(cid, pos)
