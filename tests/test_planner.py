import json
import time
from datetime import datetime, timedelta

import numpy as np
import pytest

from conftest import make_tone

SR = 44100
BLOCK = 1024


class Sim:
    """Engine + Planer mit simulierter Uhr: die Uhrzeit folgt den gespielten Samples."""

    def __init__(self, repo, settings, start=datetime(2026, 12, 2, 10, 59, 50)):
        from funkpult.core.engine import Engine
        from funkpult.core.planner import Planner
        self.engine = Engine(SR)
        self.t0 = start
        self.tracks = []
        self.planner = Planner(self.engine, repo, settings, now_fn=self.now,
                               on_track=lambda info: self.tracks.append(info and info.get("path", "").rsplit("/", 1)[-1]))
        self.out = np.zeros((BLOCK, 2), np.float32)
        self.audio = []

    def now(self):
        return self.t0 + timedelta(seconds=self.engine.snapshot.frames / SR)

    def _wait_decoders(self):
        decks = list(self.engine._decks) + ([self.engine.next_deck] if self.engine.next_deck else [])
        for d in decks:
            t = time.time()
            while (d.source.ring.available() < BLOCK * 2 and not d.source.decoder_done
                   and time.time() - t < 3):
                time.sleep(0.001)

    def advance(self, seconds):
        self.planner.tick()
        for k in range(int(seconds * SR / BLOCK)):
            self._wait_decoders()
            self.engine.process(self.out, BLOCK)
            self.audio.append(self.out.copy())
            if k % 2 == 1:
                self.planner.tick()
        self.planner.tick()

    @property
    def playing(self):
        cur = self.engine.snapshot.current
        return cur and cur["path"].rsplit("/", 1)[-1]


@pytest.fixture()
def setup(store, tmp_path):
    db, repo, settings = store
    f = {"A": make_tone(tmp_path / "A.wav", 6.0, 440), "B": make_tone(tmp_path / "B.wav", 3.0, 660),
         "C": make_tone(tmp_path / "C.wav", 3.0, 550), "J": make_tone(tmp_path / "J.wav", 1.5, 880)}
    pid = repo.main_playlist_id(settings)
    repo.add_items(pid, [repo.ensure_track(f[k])["id"] for k in "ABC"])
    for t in repo.db.query("SELECT id, path FROM tracks"):
        from funkpult.core.media import read_metadata
        repo.update_track_meta(t["id"], read_metadata(t["path"]))
    settings.update({"playback.crossfade": 0.0, "silence.enabled": False})
    return db, repo, settings, f


def add_event(repo, path, when="exact", resume="position", fade_out=1.0, fade_in=1.0, max_wait=15, minute=0):
    return repo.save_event({"name": "Jingle", "trigger": {"type": "interval", "interval_min": 60, "minute": minute,
                                                          "from_hour": 0, "to_hour": 24},
                            "actions": [{"type": "file", "path": path}],
                            "insert_rule": {"when": when, "fade_out": fade_out, "fade_in": fade_in,
                                            "resume": resume, "max_wait_min": max_wait}})


def test_playlist_plays_in_order_and_logs_history(setup):
    db, repo, settings, f = setup
    settings.update({"playback.loop": False})
    sim = Sim(repo, settings)
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(12.5)
    assert sim.tracks[:3] == ["A.wav", "B.wav", "C.wav"]
    assert sim.engine.snapshot.state == "stopped"
    hist = repo.history()
    assert [h["path_snapshot"].rsplit("/", 1)[-1] for h in reversed(hist)] == ["A.wav", "B.wav", "C.wav"]
    assert all(h["ended_at"] for h in hist)
    assert abs(hist[-1]["played_ms"] - 6000) < 100
    assert repo.track_by_path(f["A"])["play_count"] == 1


def test_loop_restarts_playlist(setup):
    db, repo, settings, f = setup
    sim = Sim(repo, settings)
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(12.5)
    assert sim.playing == "A.wav"


def test_event_exact_fades_plays_jingle_and_resumes_position(setup):
    db, repo, settings, f = setup
    add_event(repo, f["J"], when="exact", resume="position", fade_out=1.0, fade_in=1.0)
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 57))   # Termin 11:00:00 in 3 s
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.5)
    assert sim.planner.mode == "idle" and sim.playing == "A.wav"
    sim.advance(1.0)                                   # 10:59:59.5 -> Fade-Out läuft seit 10:59:59
    assert sim.planner.mode == "fading"
    sim.advance(0.7)                                   # 11:00:00.2
    assert sim.playing == "J.wav" and sim.planner.mode == "event"
    sim.advance(1.6)                                   # Jingle (1,5 s) zu Ende
    assert sim.playing == "A.wav" and sim.planner.mode == "idle"
    pos = sim.engine.snapshot.position
    assert 2.0 <= pos <= 2.6                           # weiter ab ca. 2,0 s (Beginn des Fade-Outs)
    runs = repo.event_runs()
    assert runs[0]["status"] == "gespielt"


def test_event_after_track_waits_then_next_title(setup):
    db, repo, settings, f = setup
    add_event(repo, f["J"], when="after_track")
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 58))  # Termin in 2 s, A läuft 6 s
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.0)
    assert sim.planner.mode == "waiting" and sim.playing == "A.wav"
    assert sim.engine.next_deck.info["source"] == "event"
    sim.advance(3.5)                                    # A endet bei 6 s -> Jingle
    assert sim.playing == "J.wav"
    sim.advance(1.6)
    assert sim.playing == "B.wav" and sim.planner.mode == "idle"
    assert sim.tracks[:3] == ["A.wav", "J.wav", "B.wav"]
    # lückenlos: keine längere Stille rund um die Übergänge
    a = np.concatenate(sim.audio)[int(5.5 * SR):int(7.8 * SR), 0]
    runs = "".join("1" if abs(x) < 1e-4 else "0" for x in a).split("0")
    assert max(len(r) for r in runs) < 0.005 * SR


def test_event_after_track_max_wait_forces_fade(setup):
    db, repo, settings, f = setup
    add_event(repo, f["J"], when="after_track", max_wait=1, fade_out=0.5)
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.5)
    assert sim.planner.mode == "waiting"
    sim.planner.waiting_since -= timedelta(minutes=2)   # Wartezeit überschritten
    sim.advance(1.0)
    assert sim.playing == "J.wav"


def test_event_skipped_when_stopped_and_missed_when_late(setup):
    db, repo, settings, f = setup
    add_event(repo, f["J"])
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 59))
    sim.advance(2.0)
    assert repo.event_runs()[0]["status"] == "übersprungen"
    sim.t0 += timedelta(hours=1, minutes=5)            # Rechner „schlief“ über 12:00 hinweg
    sim.advance(0.2)
    assert repo.event_runs()[0]["status"] == "verpasst"


def test_manual_mode_queues_events(setup):
    db, repo, settings, f = setup
    eid = add_event(repo, f["J"])
    settings.update({"playback.mode": "manual"})
    sim = Sim(repo, settings, start=datetime(2026, 12, 2, 10, 59, 58))
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.0)
    assert sim.playing == "A.wav"
    assert [m["event_id"] for m in sim.planner.status()["manual_queue"]] == [eid]
    sim.planner.call(sim.planner.cmd_run_event, eid)
    sim.advance(1.5)
    assert sim.playing == "J.wav"


def test_recover_from_journal(setup):
    db, repo, settings, f = setup
    sim = Sim(repo, settings)
    items = repo.items(repo.main_playlist_id(settings))
    msg = sim.planner.recover({"clean": False, "state": "playing", "item_id": items[1]["id"], "position": 2.0},
                              None)
    sim.advance(0.3)
    assert msg == "fortgesetzt" and sim.playing == "B.wav"
    assert 1.0 <= sim.engine.snapshot.position <= 1.5


def test_recover_safe_mode_skips_suspect_title(setup):
    db, repo, settings, f = setup
    sim = Sim(repo, settings)
    items = repo.items(repo.main_playlist_id(settings))
    sim.planner.recover({"clean": False, "state": "playing", "item_id": items[0]["id"], "position": 2.0},
                        "3 Abstürze in 10 Minuten")
    sim.advance(0.3)
    assert sim.playing == "B.wav"


def test_missing_and_broken_files_are_skipped(setup, tmp_path):
    db, repo, settings, f = setup
    pid = repo.main_playlist_id(settings)
    broken = tmp_path / "kaputt.mp3"
    broken.write_bytes(b"kein audio")
    repo.clear_playlist(pid)
    repo.add_items(pid, [repo.ensure_track(str(tmp_path / "fehlt.mp3"))["id"],
                         repo.ensure_track(str(broken))["id"], repo.ensure_track(f["B"])["id"]])
    sim = Sim(repo, settings)
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(1.0)
    assert sim.playing == "B.wav"


def test_silence_skips_to_next(setup, tmp_path):
    db, repo, settings, f = setup
    import soundfile as sf
    quiet = str(tmp_path / "still.wav")
    sf.write(quiet, np.zeros((SR * 8, 2), np.float32), SR)
    pid = repo.main_playlist_id(settings)
    repo.add_items(pid, [repo.ensure_track(quiet)["id"]], position=0)
    settings.update({"silence.enabled": True, "silence.seconds": 1.0})
    sim = Sim(repo, settings)
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(0.5)
    assert sim.playing == "still.wav"
    sim.advance(2.0)
    assert sim.playing == "A.wav"


def test_next_fire_dst_and_windows():
    from funkpult.core.scheduler import next_fire, describe
    trig = {"type": "interval", "interval_min": 60, "minute": 0, "from_hour": 6, "to_hour": 22}
    assert next_fire(trig, datetime(2026, 12, 2, 21, 0)) == datetime(2026, 12, 3, 6, 0)
    assert next_fire(trig, datetime(2026, 12, 2, 9, 59, 59)) == datetime(2026, 12, 2, 10, 0)
    q = {"type": "interval", "interval_min": 15, "minute": 5, "from_hour": 0, "to_hour": 24}
    assert next_fire(q, datetime(2026, 12, 2, 10, 6)) == datetime(2026, 12, 2, 10, 20)
    assert "stündlich" in describe(trig)


# ------------------------------------------------------------------ Etappe E2
def _padded(path, lead=1.0, body=4.0, tail=1.5, freq=440, amp=0.3):
    """Titel mit Stille vorne und hinten."""
    import soundfile as sf
    t = np.arange(int(body * SR)) / SR
    x = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sig = np.concatenate([np.zeros(int(lead * SR), np.float32), x, np.zeros(int(tail * SR), np.float32)])
    sf.write(str(path), np.stack([sig, sig], 1), SR)
    return str(path)


def _analyzed(repo, path):
    from funkpult.core.analysis import analyze
    t = repo.ensure_track(path)
    repo.update_track_meta(t["id"], analyze(path))
    return repo.track(t["id"])


def test_cue_points_skip_silence(store, tmp_path):
    db, repo, settings = store
    settings.update({"playback.crossfade": 0.0, "silence.enabled": False, "playback.loop": False})
    a = _analyzed(repo, _padded(tmp_path / "a.wav", 1.0, 3.0, 1.5, 440))
    b = _analyzed(repo, _padded(tmp_path / "b.wav", 1.0, 3.0, 1.5, 660))
    assert 900 <= a["cue_in_ms"] <= 1000 and 3900 <= a["cue_out_ms"] <= 4100
    pid = repo.main_playlist_id(settings)
    repo.add_items(pid, [a["id"], b["id"]])
    sim = Sim(repo, settings)
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(0.2)
    assert sim.engine.snapshot.position >= 0.9          # startet nach der Stille
    sim.advance(3.1)
    assert sim.playing == "b.wav"                       # Ende vor der Schluss-Stille
    audio = np.concatenate(sim.audio)[int(0.3 * SR):int(5.5 * SR), 0]
    runs = "".join("1" if abs(v) < 1e-4 else "0" for v in audio).split("0")
    assert max(len(r) for r in runs) < 0.03 * SR        # keine Lücke zwischen den Titeln (< 30 ms)


def test_loudness_normalisation(store, tmp_path):
    db, repo, settings = store
    settings.update({"playback.crossfade": 0.0, "silence.enabled": False, "loudness.enabled": True,
                     "loudness.target_lufs": -20.0})
    quiet = _analyzed(repo, _padded(tmp_path / "q.wav", 0.1, 3.0, 0.1, amp=0.03))
    loud = _analyzed(repo, _padded(tmp_path / "l.wav", 0.1, 3.0, 0.1, amp=0.3))
    sim = Sim(repo, settings)
    gq, gl = sim.planner._gain_for(quiet), sim.planner._gain_for(loud)
    assert gq > 1.0 > gl or (gq > gl)
    # Ergebnis: beide Titel etwa gleich laut (±1,5 dB)
    lq = 20 * np.log10(0.03 * gq)
    ll = 20 * np.log10(0.3 * gl)
    assert abs(lq - ll) < 1.5
    settings.update({"loudness.enabled": False})
    assert sim.planner._gain_for(quiet) == 1.0


def test_track_list_random_without_repeat(store, tmp_path):
    db, repo, settings = store
    settings.update({"playback.crossfade": 0.0, "silence.enabled": False})
    jdir = tmp_path / "Jingles"
    jdir.mkdir()
    for k in range(4):
        t = repo.ensure_track(make_tone(jdir / f"j{k}.wav", 0.4, 300 + 100 * k))
        repo.update_track_meta(t["id"], {"file_type": "jingle", "duration_ms": 400})
    pid = repo.main_playlist_id(settings)
    repo.clear_playlist(pid)
    repo.add_items(pid, [None], kind="track_list", payloads=[{"source": "type", "file_type": "jingle"}])
    repo.add_items(pid, [None], kind="comment", payloads=[{"text": "Hinweis für Moderation"}])
    sim = Sim(repo, settings)
    sim.planner.call(sim.planner.cmd_play)
    sim.advance(3.5)
    played = [p for p in sim.tracks if p]
    assert len(played) >= 6 and all(p.startswith("j") for p in played)
    for k in range(len(played) - 1):
        assert played[k] != played[k + 1]                   # nie zweimal direkt hintereinander


def test_limiter_prevents_clipping(tmp_path):
    from funkpult.core.engine import Engine
    from test_engine import deck, run
    loud = _padded(tmp_path / "laut.wav", 0.0, 1.0, 0.0, amp=0.9)
    e = Engine(SR)
    e.set_volume(2.0)                                       # 0,9 x 2 = 1,8 -> ohne Limiter massiv übersteuert
    e.play(deck(loud, duration=1.0))
    a = run(e, 0.8)
    assert np.abs(a[int(0.1 * SR):]).max() <= 0.95
    assert e.limiter_active < -5                            # Limiter regelt sichtbar herunter
    e2 = Engine(SR)
    e2.set_volume(2.0)
    e2.set_limiter(False)
    e2.play(deck(loud, duration=1.0))
    assert np.abs(run(e2, 0.5)).max() >= 0.99              # ohne Limiter: hart begrenzt
