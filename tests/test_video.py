"""E8: Video-Stream – Programm-Ton + Bild der Quelle auf Sendung (sonst schwarz) an einen eigenen Server."""
import re
import socket
import subprocess
import threading
import time

import numpy as np
import pytest

from funkpult.core import video
from funkpult.core.media import FFMPEG
from funkpult.core.ringbuffer import AudioRing

needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg fehlt")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_helpers():
    assert video.parse_size("1920x1080") == (1920, 1080) and video.parse_size(" 1280 × 720 ") == (1280, 720)
    for bad in ("", "1281x720", "10x10", "abc"):
        with pytest.raises(video.VideoError):
            video.parse_size(bad)
    f = video.black_frame(4, 2)
    assert len(f) == video.frame_bytes(4, 2) == 12 and f[:8] == bytes([16]) * 8 and f[8:] == bytes([128]) * 4
    assert video.target_url("rtmp://srv/live/", "abc") == "rtmp://srv/live/abc"
    assert video.target_url("rtmp://srv/live", "") == "rtmp://srv/live"
    assert video.target_url("srt://srv:9000", "publish:radio") == "srt://srv:9000?streamid=publish:radio"
    assert video.target_url("srt://srv:9000?latency=200", "k") == "srt://srv:9000?latency=200&streamid=k"
    assert "geheim" not in video.redact("srt://srv:9000?streamid=geheim&passphrase=geheim")
    with pytest.raises(video.VideoError):
        video.check_url("http://srv/live")
    with pytest.raises(video.VideoError):
        video.check_url("rtmp://")
    assert video.check_url("rtmp://127.0.0.1/live") == "flv"
    assert video.TEST_DEVICE in video.list_video_devices()


def test_encoder_choice_and_fallback(monkeypatch):
    monkeypatch.setattr(video, "_caps", {"encoders": {"h264_videotoolbox", "libx264", "aac"}})
    monkeypatch.setattr(video.sys, "platform", "darwin")
    assert video.pick_encoder("auto") == "h264_videotoolbox"
    assert video.pick_encoder("auto", {"h264_videotoolbox"}) == "libx264"       # Rückfall
    assert video.pick_encoder("libx264") == "libx264"
    vs = video.VideoStreamer(None, FakeEngine(), FakeOutput())
    vs.encoder = "h264_videotoolbox"
    vs._fallback(("", "", "", "", 25, 0, 0, "h264_videotoolbox", 0), "x")    # fest gewählt: kein Rückfall
    assert vs._avoid == set()
    vs._fallback(("", "", "", "", 25, 0, 0, "auto", 0), "x")
    assert vs._avoid == {"h264_videotoolbox"}
    monkeypatch.setattr(video, "_caps", {"encoders": {"aac"}})
    with pytest.raises(video.VideoError):
        video.pick_encoder("auto")


def test_keychain_waiting_does_not_hang_silently(monkeypatch):
    monkeypatch.setattr(video, "KEY_TIMEOUT_S", 0.3)
    calls = []

    def slow(ref):
        calls.append(ref)
        time.sleep(2)
        return "x"
    vs = video.VideoStreamer(None, FakeEngine(), FakeOutput(), secret_fn=slow)
    with pytest.raises(video.VideoError, match="Schlüsselbund antwortet nicht"):
        vs._key("keyring:video-stream")
    vs2 = video.VideoStreamer(None, FakeEngine(), FakeOutput(), secret_fn=lambda ref: calls.append(ref) or "k")
    assert vs2._key("keyring:a") == "k" and vs2._key("keyring:a") == "k" and calls.count("keyring:a") == 1
    assert vs2._key("") == ""


def test_parse_avfoundation_list():
    text = """[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD-Kamera
[AVFoundation indev @ 0x1] [1] Blackmagic UltraStudio Recorder 3G
[AVFoundation indev @ 0x1] [2] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] Scarlett 2i2 USB
"""
    assert video.parse_avfoundation_list(text) == ["FaceTime HD-Kamera", "Blackmagic UltraStudio Recorder 3G"]


def test_settings_validation(store):
    from funkpult.data.settings import SettingsError
    _db, _repo, settings = store
    settings.update({"video.url": " rtmp://server/live ", "video.size": "1920x1080", "video.fps": 50})
    assert settings.get("video.url") == "rtmp://server/live" and settings.get("video.size") == "1920x1080"
    for bad in ({"video.url": "http://x"}, {"video.fps": 24}, {"video.size": "groß"}, {"video.encoder": "h265"}):
        with pytest.raises(SettingsError):
            settings.update(bad)


class FakeOutput:
    def __init__(self):
        self.taps = {}

    def set_taps_for(self, owner, rings):
        self.taps[owner] = list(rings)


class FakeEngine:
    sr = 48000


def frame_lumas(path):
    """Mittlere Helligkeit (Y) jedes Bildes."""
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", path, "-vf", "scale=64:36", "-f", "rawvideo",
                          "-pix_fmt", "gray", "-"], capture_output=True, timeout=60).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 64 * 36).mean(axis=1)


def stream_seconds(path, sel):
    err = subprocess.run([FFMPEG, "-hide_banner", "-i", path, "-map", f"0:{sel}", "-c", "copy", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=30).stderr
    h, m, sec = re.findall(r"time=(\d+):(\d+):([\d.]+)", err)[-1]
    return int(h) * 3600 + int(m) * 60 + float(sec)


def probe(path):
    out = subprocess.run([FFMPEG, "-v", "error", "-i", path, "-map", "0", "-c", "copy", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=30)
    info = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=30).stderr
    return out.returncode, info


@needs_ffmpeg
def test_video_stream_picture_follows_on_air_source(tmp_path):
    port = free_port()
    out = str(tmp_path / "empfang.flv")
    rx = subprocess.Popen([FFMPEG, "-v", "error", "-listen", "1", "-timeout", "20",
                           "-i", f"rtmp://127.0.0.1:{port}/live/geheim", "-c", "copy", "-y", out],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    time.sleep(0.5)
    vals = {"video.enabled": True, "video.url": f"rtmp://127.0.0.1:{port}/live", "video.key_ref": "ref",
            "video.size": "640x360", "video.fps": 25, "video.bitrate": 800, "video.audio_bitrate": 96,
            "video.encoder": "libx264", "video.audio_delay_ms": 0}
    settings = type("S", (), {"get": lambda self, k: vals[k]})()
    on_air = {"v": True}
    pics = lambda: [{"id": "s1", "name": "Dante", "device": video.TEST_DEVICE, "enabled": True,
                     "on_air": on_air["v"]}]
    output = FakeOutput()
    vs = video.VideoStreamer(settings, FakeEngine(), output, picture_sources=pics, secret_fn=lambda ref: "geheim")
    stop = threading.Event()

    def feed():                                   # Programm-Ton in Echtzeit (wie der Abzweig hinter der Engine)
        block = np.full((960, 2), 0.1, np.float32)
        t0, n = time.monotonic(), 0
        while not stop.is_set():
            for r in output.taps.get("video", []):
                r.write(block)
            n += 1
            time.sleep(max(0.0, t0 + n * 0.02 - time.monotonic()))
    th = threading.Thread(target=feed, daemon=True)
    try:
        # Bild-Gerät vorab starten, damit es zum Verbindungsaufbau schon liefert
        vs.sync()
        th.start()
        t0 = time.time()
        while vs.state != "verbunden" and time.time() - t0 < 20:
            time.sleep(0.1)
        assert vs.state == "verbunden", (vs.state, vs.error)
        t0 = time.time()
        while vs.status()["picture"] != "Dante" and time.time() - t0 < 10:
            time.sleep(0.1)
        time.sleep(3.0)
        on_air["v"] = False                       # Quelle geht von Sendung -> schwarz
        time.sleep(3.0)
        st = vs.status()
        assert st["picture"] == "schwarz" and st["bytes_sent"] > 0 and st["encoder"] == "libx264"
        assert "geheim" not in str(st)
    finally:
        stop.set()
        vs.stop()
        try:
            rx.wait(timeout=15)
        except subprocess.TimeoutExpired:
            rx.kill()
    assert output.taps["video"] == []
    rc, info = probe(out)
    assert rc == 0 and "h264" in info and "aac" in info and "640x360" in info, info
    va, vv = stream_seconds(out, "a"), stream_seconds(out, "v")
    assert abs(va - vv) < 0.25, (va, vv)          # Bild am Ton-Takt: kein Auseinanderlaufen
    y = frame_lumas(out)
    assert len(y) > 25 * 4, len(y)
    assert np.median(y[10:35]) > 40               # anfangs Testbild der Quelle auf Sendung
    assert np.median(y[-25:]) < 20                # am Ende schwarz (Y = 16)


@needs_ffmpeg
@pytest.mark.parametrize("delay_ms", [0, 400, -400])
def test_lip_sync_offset(tmp_path, delay_ms):
    """Klick im Ton und Bildwechsel passieren gleichzeitig. Im Empfang liegen sie genau um den eingestellten
    Versatz auseinander (0 = synchron; + = Ton später; − = Bild später)."""
    port = free_port()
    out = str(tmp_path / "versatz.flv")
    rx = subprocess.Popen([FFMPEG, "-v", "error", "-listen", "1", "-timeout", "20",
                           "-i", f"rtmp://127.0.0.1:{port}/live", "-c", "copy", "-y", out],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    vals = {"video.enabled": True, "video.url": f"rtmp://127.0.0.1:{port}/live", "video.key_ref": "",
            "video.size": "320x180", "video.fps": 25, "video.bitrate": 300, "video.audio_bitrate": 96,
            "video.encoder": "libx264", "video.audio_delay_ms": delay_ms}
    on_air = {"v": False}
    pics = lambda: [{"id": "s1", "name": "Dante", "device": video.TEST_DEVICE, "enabled": True,
                     "on_air": on_air["v"]}]
    output = FakeOutput()
    vs = video.VideoStreamer(type("S", (), {"get": lambda self, k: vals[k]})(), FakeEngine(), output,
                             picture_sources=pics)
    stop = threading.Event()
    click = threading.Event()

    def feed():                                   # Stille; auf Kommando 0,3 s Ton und gleichzeitig Bild an
        quiet, loud = np.zeros((960, 2), np.float32), np.full((960, 2), 0.8, np.float32)
        t0, n, left = time.monotonic(), 0, 0
        while not stop.is_set():
            if click.is_set() and not on_air["v"]:
                on_air["v"], left = True, 15
            block = loud if left > 0 else quiet
            left -= 1
            for r in output.taps.get("video", []):
                r.write(block)
            n += 1
            time.sleep(max(0.0, t0 + n * 0.02 - time.monotonic()))
    th = threading.Thread(target=feed, daemon=True)
    try:
        vs.sync()
        th.start()
        t0 = time.time()
        while vs.state != "verbunden" and time.time() - t0 < 20:
            time.sleep(0.1)
        assert vs.state == "verbunden", (vs.state, vs.error)
        assert vs.status()["audio_delay_ms"] == delay_ms
        t0 = time.time()                          # Testbild muss schon laufen, bevor geklickt wird
        while not (vs.captures.get(video.TEST_DEVICE) and vs.captures[video.TEST_DEVICE].frame()):
            assert time.time() - t0 < 10
            time.sleep(0.1)
        time.sleep(1.0)
        click.set()
        time.sleep(2.0)
    finally:
        stop.set()
        vs.stop()
        try:
            rx.wait(timeout=15)
        except subprocess.TimeoutExpired:
            rx.kill()
    pcm = subprocess.run([FFMPEG, "-v", "error", "-i", out, "-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "f32le",
                          "-"], capture_output=True, timeout=30).stdout
    a = np.abs(np.frombuffer(pcm, np.float32))
    t_audio = int(np.argmax(a > 0.3)) / 8000
    y = frame_lumas(out)
    t_video = int(np.argmax(y > 40)) / 25
    assert a.max() > 0.3 and y.max() > 40
    assert abs((t_audio - t_video) - delay_ms / 1000) < 0.1, (t_audio, t_video)


@needs_ffmpeg
def test_video_api_and_on_air_source_through_core(data_dir, monkeypatch):
    """Ganzer Weg im Kern: Soundkarten-Quelle mit Bild-Gerät geht auf Sendung -> ihr Bild im Video-Stream."""
    from funkpult.client import ClientError, CoreClient
    from funkpult.core import sourcemgr
    from funkpult.core.output import NO_DEVICE
    from funkpult.core.service import Core

    class FakeInput:                               # Soundkarte ohne echtes Gerät (CI hat keins)
        alive, opening, error = True, False, ""

        def close(self):
            pass
    monkeypatch.setattr(sourcemgr, "_default_capture", lambda kind, ch, cfg: FakeInput())
    port = free_port()
    rx = subprocess.Popen([FFMPEG, "-v", "error", "-listen", "1", "-timeout", "20",
                           "-i", f"rtmp://127.0.0.1:{port}/live/schluessel", "-c", "copy", "-f", "null", "-"],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    core = Core(api_port=0, device_override=NO_DEVICE)
    core.start()
    try:
        c = CoreClient(port=core.api.port)
        assert video.TEST_DEVICE in c.get("/devices/video")["devices"]
        with pytest.raises(ClientError):
            c.patch("/settings", {"video.key_ref": "fremder-verweis"})
        assert c.put("/video/key", {"key": "schluessel"}) == {"key": True}
        sid = c.post("/sources", {"kind": "input", "name": "Dante", "enabled": True,
                                  "config": {"device": "", "channels": [9, 10], "ready_mode": "manual",
                                             "video_device": video.TEST_DEVICE}})["id"]
        assert c.get(f"/sources")["sources"]
        c.patch("/settings", {"video.enabled": True, "video.url": f"rtmp://127.0.0.1:{port}/live",
                              "video.size": "640x360", "video.bitrate": 600, "video.encoder": "libx264"})
        t0 = time.time()
        while time.time() - t0 < 25:
            v = c.get("/video")
            if v["state"] == "verbunden" and v["picture"] == "Dante":
                break
            time.sleep(0.2)
        assert v["state"] == "verbunden" and v["picture"] == "Dante", v
        assert v["key"] is True and "schluessel" not in str(v) and "schluessel" not in str(c.get("/settings"))
        assert c.get("/status")["video"]["state"] == "verbunden"
        c.patch(f"/sources/{sid}", {"kind": "input", "name": "Dante", "enabled": False,
                                     "config": {"device": "", "channels": [9, 10], "ready_mode": "manual",
                                                "video_device": video.TEST_DEVICE}})
        t0 = time.time()
        while c.get("/video")["picture"] != "schwarz" and time.time() - t0 < 10:
            time.sleep(0.2)
        assert c.get("/video")["picture"] == "schwarz"
        c.patch("/settings", {"video.enabled": False})
        t0 = time.time()
        while c.get("/video")["state"] != "aus" and time.time() - t0 < 10:
            time.sleep(0.2)
        assert c.get("/video")["state"] == "aus"
    finally:
        core.shutdown()
        try:
            rx.wait(timeout=10)
        except subprocess.TimeoutExpired:
            rx.kill()
