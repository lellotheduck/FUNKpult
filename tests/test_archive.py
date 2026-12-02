"""Mitschnitt (S-7): stündliche Dateien, Löschfrist, Abgriffe parallel zu Streams."""
import os
import time
from datetime import datetime

import numpy as np

from funkpult.core.archive import ArchiveRecorder, prune, segment_path


class FakeOutput:
    def __init__(self):
        self.groups = {}

    def set_taps_for(self, owner, rings):
        self.groups[owner] = list(rings)


def test_segment_names_and_prune(tmp_path):
    now = datetime(2026, 12, 2, 14, 5)
    p = segment_path(str(tmp_path), now)
    assert p.endswith(os.path.join("2026-12-02", "2026-12-02_14-00.mp3"))
    os.makedirs(os.path.dirname(p))
    open(p, "wb").close()
    assert segment_path(str(tmp_path), now).endswith("_14-00_2.mp3")         # Neustart in derselben Stunde
    old = tmp_path / "2026-10-01"
    old.mkdir()
    f = old / "2026-10-01_08-00.mp3"
    f.write_bytes(b"x")
    keep = old / "eigene-notiz.txt"                                           # fremde Dateien bleiben
    keep.write_text("x")
    t = time.time() - 40 * 86400
    os.utime(f, (t, t))
    assert prune(str(tmp_path), 30) == 1
    assert not f.exists() and keep.exists() and os.path.exists(p)


def test_recorder_writes_hourly_files(store, tmp_path):
    db, repo, settings = store
    from funkpult.core.engine import Engine
    eng = Engine(44100)
    out = FakeOutput()
    clock = {"t": datetime(2026, 12, 2, 13, 59, 58)}
    rec = ArchiveRecorder(settings, eng, out, now_fn=lambda: clock["t"])
    settings.update({"archive.enabled": True, "archive.folder": str(tmp_path), "archive.bitrate": 64})
    rec.sync()
    t0 = time.time()
    while not out.groups.get("archive") and time.time() - t0 < 5:
        time.sleep(0.02)
    ring = out.groups["archive"][0]
    tone = (0.3 * np.sin(np.arange(44100) / 44100 * 2 * np.pi * 440)).astype(np.float32)
    ring.write(np.stack([tone, tone], axis=1))
    time.sleep(0.6)
    clock["t"] = datetime(2026, 12, 2, 14, 0, 1)                             # Stundenwechsel
    ring.write(np.stack([tone, tone], axis=1))
    time.sleep(0.6)
    assert rec.status()["recording"]
    settings.update({"archive.enabled": False})
    rec.sync()
    assert out.groups["archive"] == []
    files = sorted(os.listdir(tmp_path / "2026-12-02"))
    assert files == ["2026-12-02_13-00.mp3", "2026-12-02_14-00.mp3"]
    from funkpult.core.media import read_metadata
    for f in files:
        assert (read_metadata(str(tmp_path / "2026-12-02" / f))["duration_ms"] or 0) > 300


def test_output_tap_groups_are_independent():
    from funkpult.core.engine import Engine
    from funkpult.core.output import OutputManager
    from funkpult.core.ringbuffer import AudioRing
    om = OutputManager(Engine(44100))
    a, b = AudioRing(100), AudioRing(100)
    om.set_extra_taps([a])
    om.set_taps_for("archive", [b])
    assert set(map(id, om.engine.taps)) == {id(a), id(b)}
    om.set_extra_taps([])                               # Streams aus -> Mitschnitt bleibt
    assert om.engine.taps == (b,)
