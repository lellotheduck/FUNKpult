import os
import time
from datetime import date, datetime

import pytest

from funkpult.core.scheduler import (TriggerError, describe, expand_placeholders, expired, next_fire, occurrences,
                                     resolve_path, seconds_late, validate_insert_rule, validate_trigger)

D = datetime


def S(**kw):
    return {"type": "schedule", **kw}


def test_times_and_weekdays():
    t = S(times=["06:00", "18:30"], weekdays=[0, 1, 2, 3, 4])           # Mo–Fr
    assert next_fire(t, D(2026, 12, 4, 19, 0)) == D(2026, 12, 7, 6, 0)  # Fr abends -> Mo früh
    assert next_fire(t, D(2026, 12, 7, 6, 0)) == D(2026, 12, 7, 18, 30)
    assert "Mo–Fr" in describe(t)


def test_hours_x_minutes_like_radioboss_time_editor():
    t = S(hours=[10, 11], minutes=[15, 35, 55])
    occ = occurrences(t, D(2026, 12, 2), D(2026, 12, 3))
    assert [o.strftime("%H:%M") for o in occ] == ["10:15", "10:35", "10:55", "11:15", "11:35", "11:55"]


def test_weeks_of_month_second_and_last_sunday():
    t = S(times=["09:00"], weekdays=[6], weeks=[2, -1])
    occ = occurrences(t, D(2026, 12, 1), D(2027, 1, 1))
    assert [o.day for o in occ] == [13, 27]                              # Dez. 2026: 2. und letzter Sonntag


def test_repeat_every_and_max():
    t = S(times=["20:00"], repeat_every_min=15, repeat_max=3)
    occ = occurrences(t, D(2026, 12, 2), D(2026, 12, 3))
    assert [o.strftime("%H:%M") for o in occ] == ["20:00", "20:15", "20:30", "20:45"]
    t2 = S(times=["23:00"], repeat_every_min=20)                          # ohne Max: bis Tagesende
    assert len(occurrences(t2, D(2026, 12, 2), D(2026, 12, 3))) == 3


def test_once_yearly_and_expiry():
    once = S(date="2026-12-24", once=True, times=["18:00"])
    assert next_fire(once, D(2026, 12, 2)) == D(2026, 12, 24, 18, 0)
    assert next_fire(once, D(2026, 12, 24, 18, 0)) is None
    assert expired(once, date(2026, 12, 25)) and not expired(once, date(2026, 12, 24))
    yearly = S(date="2026-12-31", every_year=True, times=["23:59"])
    assert next_fire(yearly, D(2027, 1, 1)) == D(2027, 12, 31, 23, 59)
    until = S(times=["08:00"], until="2026-12-05", expiry_action="disable")
    assert next_fire(until, D(2026, 12, 5, 9)) is None and expired(until, date(2026, 12, 6))
    start = S(times=["08:00"], date="2026-12-10")
    assert next_fire(start, D(2026, 12, 2)) == D(2026, 12, 10, 8, 0)


def test_validation_messages():
    with pytest.raises(TriggerError, match="Uhrzeit"):
        validate_trigger(S())
    with pytest.raises(TriggerError, match="ungültig"):
        validate_trigger(S(times=["25:00"]))
    with pytest.raises(TriggerError, match="Datum"):
        validate_trigger(S(times=["10:00"], once=True))
    assert validate_trigger({"interval_min": 60})["type"] == "interval"


def test_placeholders():
    w = D(2026, 12, 1, 14, 5)
    assert expand_placeholders("/News/news_?yyyy?mm?dd_?hh.mp3", w) == "/News/news_20261201_14.mp3"
    assert expand_placeholders("x_?yy-?nn-?wd-?wk", w) == "x_26-05-02-49"
    assert expand_placeholders("n_?dd?+1d", w) == "n_02"                 # Verschiebung um einen Tag
    assert expand_placeholders("n_?hh?-1h", w) == "n_13"
    assert expand_placeholders("m_?mm?+1m", D(2026, 1, 31)) == "m_02"


def test_resolve_with_wildcard(tmp_path):
    a = tmp_path / "news_20261201_14_alt.mp3"
    b = tmp_path / "news_20261201_14_neu.mp3"
    a.write_bytes(b"1")
    time.sleep(0.01)
    b.write_bytes(b"2")
    os.utime(a, (time.time() - 100, time.time() - 100))
    got = resolve_path(str(tmp_path / "news_?yyyy?mm?dd_?hh?any.mp3"), D(2026, 12, 1, 14))
    assert got == str(b)
    assert resolve_path(str(tmp_path / "fehlt_?yyyy.mp3"), D(2026, 12, 1)) is None


@pytest.fixture()
def berlin():
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Berlin"
    time.tzset()
    yield
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def test_dst_spring_gap_not_missed(berlin):
    t = S(times=["02:30"])
    nf = next_fire(t, D(2026, 3, 29, 1, 0))           # 29.03.2026: 02:00 -> 03:00
    assert nf == D(2026, 3, 29, 2, 30)
    now = D(2026, 3, 29, 3, 0, 1)                      # erste Wanduhrzeit nach der Lücke
    assert now >= nf and seconds_late(nf, now) < 60    # löst aus, gilt NICHT als verpasst
    assert next_fire(t, nf) == D(2026, 3, 30, 2, 30)  # danach genau ein Termin pro Tag


def test_dst_autumn_double_hour_once(berlin):
    t = S(times=["02:30"])
    nf = next_fire(t, D(2026, 10, 25, 1, 0))           # 25.10.2026: 03:00 -> 02:00
    assert nf == D(2026, 10, 25, 2, 30)
    after = next_fire(t, nf)
    assert after == D(2026, 10, 26, 2, 30)             # die zweite 02:30 löst nicht erneut aus


def test_insert_rule_compat():
    r = validate_insert_rule({"when": "after_track", "resume": "next"})
    assert r["wait"] == "after_track" and r["position"] == "after_current" and r["when"] == "after_track"
    assert validate_insert_rule({})["wait"] == "immediate"
    with pytest.raises(TriggerError):
        validate_insert_rule({"position": "irgendwo"})
