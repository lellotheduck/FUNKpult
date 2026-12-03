import time

import numpy as np
import pytest

from conftest import make_tone

SR = 44100
BLOCK = 1024


def deck(path, start=0.0, **kw):
    from funkpult.core.engine import Deck
    from funkpult.core.sources import FileSource
    src = FileSource(str(path), SR, start, buffer_seconds=30)
    t0 = time.time()
    while not src.decoder_done and time.time() - t0 < 10:
        time.sleep(0.01)
    dur = kw.pop("duration", None)
    return Deck(source=src, info={"path": str(path), **kw.pop("info", {})}, sr=SR, start_s=start,
                duration_s=dur, **kw)


def run(engine, seconds):
    out = np.zeros((BLOCK, 2), np.float32)
    chunks = []
    for _ in range(int(seconds * SR / BLOCK)):
        engine.process(out, BLOCK)
        chunks.append(out.copy())
    return np.concatenate(chunks)


def events(engine):
    ev = []
    while engine.events:
        kind, d, _, _ = engine.events.popleft()
        ev.append((kind, d.info["path"].rsplit("/", 1)[-1] if d else None))
    return ev


@pytest.fixture()
def files(tmp_path):
    return {n: make_tone(tmp_path / f"{n}.wav", seconds=s, freq=f)
            for n, s, f in (("a", 2.0, 440), ("b", 1.0, 660), ("c", 1.5, 880))}


def test_gapless_sequence(files):
    from funkpult.core.engine import Engine
    e = Engine(SR)
    e.set_crossfade(0)
    e.play(deck(files["a"], duration=2.0))
    e.preload(deck(files["b"], duration=1.0))
    audio = run(e, 2.3)                       # b läuft jetzt
    e.preload(deck(files["c"], duration=1.5))
    audio = np.concatenate([audio, run(e, 2.7)])
    ev = events(e)
    assert [x for x in ev if x[0] == "started"] == [("started", "a.wav"), ("started", "b.wav"), ("started", "c.wav")]
    # lückenlos: zwischen 0,1 s und 4,4 s nie mehr als 2 ms Stille am Stück (Sinus-Nulldurchgänge erlaubt)
    silent = np.abs(audio[int(0.1 * SR):int(4.4 * SR), 0]) < 1e-4
    longest = max((len(r) for r in "".join("1" if s else "0" for s in silent).split("0")), default=0)
    assert longest < 0.002 * SR
    assert ("idle", None) in ev
    assert e.snapshot.state == "stopped"


def test_crossfade_overlaps(files):
    from funkpult.core.engine import Engine
    e = Engine(SR)
    e.set_crossfade(1.0)
    e.play(deck(files["a"], duration=2.0))
    e.preload(deck(files["c"], duration=1.5))
    run(e, 1.2)
    assert e.snapshot.current["path"].endswith("a.wav")     # 2-s-Titel: höchstens ¼ (0,5 s) überblenden
    run(e, 0.4)
    assert e.snapshot.current["path"].endswith("c.wav")
    assert e.snapshot.position < 0.3
    run(e, 3)
    kinds = [k for k, _ in events(e)]
    assert kinds.count("closed") >= 2


def test_short_track_is_not_buried_by_crossfade(files):
    """Ein 3-s-Intro bei 3 s Überblendung: Der Folgetitel darf nicht sofort darüber starten."""
    from funkpult.core.engine import Engine, overlap_s
    assert overlap_s(3.0, 3.0) == 0.75 and overlap_s(240.0, 3.0) == 3.0 and overlap_s(None, 3.0) == 3.0
    assert overlap_s(3.0, 0.0) == 0.0
    e = Engine(SR)
    e.set_crossfade(3.0)
    e.play(deck(files["a"], duration=2.0))
    e.preload(deck(files["c"], duration=1.5))
    run(e, 1.0)
    assert e.snapshot.current["path"].endswith("a.wav")
    run(e, 0.8)
    assert e.snapshot.current["path"].endswith("c.wav")


def test_no_xfade_for_jingles(files):
    from funkpult.core.engine import Engine
    e = Engine(SR)
    e.set_crossfade(1.5)
    e.play(deck(files["a"], duration=2.0))
    e.preload(deck(files["b"], duration=1.0, no_xfade=True))
    run(e, 1.5)
    assert e.snapshot.current["path"].endswith("a.wav")      # kein Crossfade in den Jingle
    run(e, 0.7)
    assert e.snapshot.current["path"].endswith("b.wav")


def test_hold_stops_after_current(files):
    from funkpult.core.engine import Engine
    e = Engine(SR)
    e.set_crossfade(0)
    e.play(deck(files["b"], duration=1.0))
    e.preload(deck(files["c"], duration=1.5))
    e.set_hold(True)
    run(e, 1.5)
    assert e.snapshot.state == "stopped"
    assert e.next_deck is not None                           # vorgeladen, aber nicht gestartet


def test_fade_out_on_stop_and_pause(files):
    from funkpult.core.engine import Engine
    e = Engine(SR)
    e.play(deck(files["a"], duration=2.0))
    run(e, 0.3)
    e.pause(True)
    a = run(e, 0.2)
    assert np.abs(a).max() == 0.0 and e.snapshot.state == "paused"
    e.pause(False)
    e.stop(0.2)
    a = run(e, 0.5)
    assert np.abs(a[-BLOCK:]).max() == 0.0
    assert ("closed", "a.wav") in events(e)


def test_taps_receive_program(files):
    from funkpult.core.engine import Engine
    from funkpult.core.ringbuffer import AudioRing
    e = Engine(SR)
    ring = AudioRing(SR * 5)
    e.set_taps([ring])
    e.play(deck(files["a"], duration=2.0))
    run(e, 1.0)
    assert ring.available() == int(1.0 * SR / BLOCK) * BLOCK


def test_broken_file_reports_error(tmp_path):
    from funkpult.core.sources import FileSource
    p = tmp_path / "kaputt.mp3"
    p.write_bytes(b"das ist kein audio")
    s = FileSource(str(p), SR)
    t0 = time.time()
    while not s.decoder_done and time.time() - t0 < 10:
        time.sleep(0.01)
    assert s.finished and s.error


def test_timer_clock_runs_in_realtime(files):
    from funkpult.core.engine import Engine
    from funkpult.core.output import TimerClock
    e = Engine(SR)
    clk = TimerClock(e)
    time.sleep(0.5)
    clk.close()
    played = e.snapshot.frames / SR
    assert 0.35 < played < 0.7


def test_hanging_device_falls_back_to_timer(monkeypatch):
    from funkpult.core import output
    from funkpult.core.engine import Engine
    closed = []

    class SlowClock:
        def __init__(self, engine, name):
            time.sleep(1.0)            # Treiber hängt

        def close(self):
            closed.append(True)

    monkeypatch.setattr(output, "DeviceClock", SlowClock)
    e = Engine(SR)
    om = output.OutputManager(e)
    t0 = time.time()
    om.open("Irgendein Gerät", timeout=0.3)
    assert time.time() - t0 < 0.8
    assert isinstance(om.clock, output.TimerClock) and "antwortet nicht" in om.status
    time.sleep(1.2)
    assert closed == [True]           # spät geöffnetes Gerät wurde wieder geschlossen
    om.close()


def _feed(ch, seconds, value=0.5):
    ch.write(np.full((int(seconds * SR), 2), value, np.float32))


def test_live_source_holds_program_and_resumes(files):
    """Live-Quelle übernimmt: Programm blendet aus und bleibt stehen, danach geht es an derselben Stelle weiter."""
    from funkpult.core.engine import Engine, LiveChannel
    e = Engine(SR)
    e.play(deck(files["a"], duration=2.0))
    mic = LiveChannel("mic", SR, target_s=0.1, max_s=0.5)
    e.set_live_channels([mic])
    run(e, 0.5)
    _feed(mic, 0.3)
    e.take_source("mic", fade=0.1)
    run(e, 0.2)
    pos_held = e.snapshot.position
    assert e.snapshot.held and e.snapshot.on_air == "mic"
    _feed(mic, 0.3)
    out = run(e, 0.25)
    assert e.snapshot.position == pos_held                       # Playlist steht
    assert np.allclose(out[-2000:, 0], 0.5, atol=1e-3)           # nur noch das Mikro
    e.take_source("", fade=0.1)
    out = run(e, 0.5)
    assert not e.snapshot.held and e.snapshot.position > pos_held + 0.3
    assert pos_held < 0.75                                       # ~0,5 s + Ausblenden
    assert np.abs(out[-2000:, 0]).max() > 0.1                    # Ton der Playlist wieder da


def test_live_over_program_ducks_music_not_mic(files):
    """Mikrofon über Musik: Programm läuft weiter und wird abgesenkt, das Mikrofon selbst nicht."""
    from funkpult.core.engine import Engine, LiveChannel
    e = Engine(SR)
    e.set_limiter(False)
    e.play(deck(files["a"], duration=2.0))
    mic = LiveChannel("mic", SR, target_s=0.05, max_s=0.5)
    e.set_live_channels([mic])
    before = run(e, 0.3)
    prog_peak = np.abs(before).max()
    e.live_over("mic", True, fade=0.01, duck=0.25)
    _feed(mic, 0.6)
    run(e, 0.3)
    pos = e.snapshot.position
    _feed(mic, 0.3)
    out = run(e, 0.2)
    assert e.snapshot.over == ("mic",) and not e.snapshot.held
    assert e.snapshot.position > pos + 0.15                     # Musik läuft weiter
    assert abs(e.snapshot.duck - 0.25) < 1e-3
    music = out[-3000:, 0] - 0.5                                  # Mikro = konstant 0,5, unabgesenkt
    assert np.abs(music).max() < 0.3 * prog_peak + 1e-3
    assert np.abs(music).max() > 0.15 * prog_peak                 # Musik noch hörbar
    e.live_over("mic", False, fade=0.05)
    run(e, 1.2)
    assert e.snapshot.over == () and e.snapshot.duck == 1.0 and not mic.over


def test_live_channel_drift_and_reprime():
    from funkpult.core.engine import Engine, LiveChannel
    e = Engine(SR)
    ch = LiveChannel("relay", SR, target_s=0.2, max_s=0.5)
    e.set_live_channels([ch])
    e.take_source("relay", fade=0.01)
    run(e, 0.05)
    assert not ch.primed                                          # erst vorpuffern
    _feed(ch, 1.0)                                                # zu viel (Eingang schneller)
    run(e, 0.05)
    assert ch.skips == 1 and ch.buffered_s() < 0.25               # auf Ziel-Latenz zurück
    run(e, 0.5)                                                   # läuft leer -> neu vorpuffern
    assert ch.underruns >= 1 and not ch.primed
    assert ch.peak >= 0.49


def test_overlay_ducks_program(files):
    from funkpult.core.engine import Engine
    e = Engine(SR)
    e.set_limiter(False)
    e.play(deck(files["a"], duration=2.0))
    before = run(e, 0.3)
    e.overlay(deck(files["b"], duration=1.0, info={"source": "cart"}), duck=0.25)
    out = run(e, 0.6)
    assert e.snapshot.overlays and e.snapshot.duck < 0.3
    ev = events(e)
    assert ("overlay_started", "b.wav") in ev
    run(e, 0.6)                                                   # Overlay zu Ende -> Absenkung lösen
    after = run(e, 1.0)
    assert not e.snapshot.overlays and ("overlay_closed", "b.wav") in events(e)
    assert e.snapshot.duck == 1.0 and np.abs(after).max() > 0.9 * np.abs(before).max()
    assert np.abs(out).max() > 0


def test_preview_player_never_on_air(files):
    """Vorhören läuft über einen eigenen Ausgang; Mithören des Programms wird dort stummgeschaltet."""
    import types
    from funkpult.core.output import PreviewPlayer
    streams = []

    class FakeStream:
        def __init__(self, dev, cb):
            self.dev, self.cb, self.closed = dev, cb, False
            streams.append(self)

        def stop(self):
            pass

        def close(self):
            self.closed = True

    pv = PreviewPlayer(SR, stream_factory=FakeStream)
    mon = types.SimpleNamespace(device_name="Kopfhörer", mute=False)
    pv.play(files["b"], 0.0, "Kopfhörer", 1.0, monitor=mon)
    assert mon.mute and pv.playing
    time.sleep(0.3)
    out = np.zeros((4096, 2), np.float32)
    streams[0].cb(out, 4096, None, None)
    assert np.abs(out).max() > 0.2 and pv.position > 0.09
    pv.stop()
    assert not mon.mute and streams[0].closed and not pv.playing
