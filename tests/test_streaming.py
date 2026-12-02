import time

import numpy as np
import pytest

SR = 44100


def feed(worker, seconds):
    """Programm-PCM in Echtzeit in den Ringpuffer des Workers schreiben (wie die Engine)."""
    t = np.arange(SR // 10) / SR
    block = np.stack([0.2 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
    for _ in range(int(seconds * 10)):
        worker.ring.write(block)
        time.sleep(0.1)


def wait_for(cond, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture()
def server():
    from funkpult.devtools.fakeserver import FakeStreamServer
    s = FakeStreamServer(password="geheim")
    yield s
    s.close()


def cfg(server, **kw):
    base = {"id": "s1", "name": "Test", "protocol": "icecast", "host": "127.0.0.1", "port": server.port,
            "mount": "/live", "username": "source", "codec": "mp3", "bitrate": 128, "samplerate": 44100,
            "channels": 2, "station_name": "Funkpult Test", "genre": "Pop", "description": "", "url": "",
            "public": False}
    base.update(kw)
    return base


@pytest.mark.parametrize("codec", ["mp3", "aac", "opus", "ogg"])
def test_icecast_codecs(server, codec):
    from funkpult.core.streaming import StreamWorker
    w = StreamWorker(cfg(server, codec=codec), SR, password_getter=lambda: "geheim")
    assert wait_for(lambda: w.state == "verbunden")
    feed(w, 1.5)
    assert wait_for(lambda: server.bytes_received > 4000), (codec, server.bytes_received)
    src = server.sources[0]
    assert src["mount"] == "/live" and src["headers"]["ice-name"] == "Funkpult Test"
    assert src["headers"]["content-type"] in ("audio/mpeg", "audio/aac", "audio/ogg")
    w.stop()
    w.join()


def test_icecast_wrong_password_reports_error(server):
    from funkpult.core.streaming import StreamWorker
    w = StreamWorker(cfg(server), SR, password_getter=lambda: "falsch")
    assert wait_for(lambda: w.state == "getrennt" and "Anmeldung" in w.error)
    w.stop()


def test_reconnect_after_server_drop_and_titles(server):
    from funkpult.core.streaming import StreamWorker
    w = StreamWorker(cfg(server), SR, password_getter=lambda: "geheim")
    assert wait_for(lambda: w.state == "verbunden")
    w.set_title("Interpret - Titel ä")
    assert wait_for(lambda: server.titles == ["Interpret - Titel ä"])
    server.drop_sources()
    feed(w, 0.5)
    assert wait_for(lambda: len(server.sources) >= 2 and w.state == "verbunden", timeout=15)
    assert w.reconnects >= 1
    assert wait_for(lambda: server.titles[-1] == "Interpret - Titel ä")   # Titel nach Neuverbindung erneut
    w.stop()


@pytest.mark.parametrize("proto", ["shoutcast1", "shoutcast2"])
def test_shoutcast(server, proto):
    from funkpult.core.streaming import StreamWorker
    w = StreamWorker(cfg(server, protocol=proto, mount="1"), SR, password_getter=lambda: "geheim")
    assert wait_for(lambda: w.state == "verbunden")
    feed(w, 1.0)
    assert wait_for(lambda: server.bytes_received > 4000)
    assert server.sources[0]["protocol"] == proto
    w.set_title("Neuer Titel")
    assert wait_for(lambda: "Neuer Titel" in server.titles)
    w.stop()


def test_secret_store_roundtrip(data_dir):
    from funkpult.core import secrets
    ref = secrets.set_secret("test-stream", "s3cr3t!")
    assert ref and "s3cr3t" not in ref
    assert secrets.get_secret(ref) == "s3cr3t!"
    secrets.delete_secret(ref)
    assert secrets.get_secret(ref) == ""
