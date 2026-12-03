import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


@pytest.fixture(autouse=True)
def patient_client(monkeypatch):
    """Im Test 20 s statt 5 s auf den Kern warten: Die Intel-Macs bei GitHub stocken gelegentlich für
    mehrere Sekunden (langsame Anfragen protokolliert der Kern als „Langsame Anfrage …“).
    In der App bleibt es bei 5 s, damit die Oberfläche schnell meldet, wenn der Kern weg ist."""
    from funkpult import client
    orig = client.CoreClient.__init__

    def init(self, port=None, token=None, host="127.0.0.1", timeout=20.0):
        orig(self, port, token, host, max(timeout, 20.0))
    monkeypatch.setattr(client.CoreClient, "__init__", init)


@pytest.fixture(autouse=True)
def no_modal_dialogs(monkeypatch):
    """Meldungsfenster blockieren in der Testumgebung für immer (niemand klickt, und das Zeitlimit greift
    nicht, solange Tcl wartet) – so entstanden die stundenlangen CI-Läufe. Hier wird jedes Fenster
    abgefangen und der Test scheitert mit klarer Meldung. Tests, die einen Dialog erwarten, ersetzen
    die Funktion selbst (monkeypatch danach gewinnt)."""
    try:
        from tkinter import messagebox, simpledialog
    except ImportError:          # Python ohne tkinter: nichts zu tun
        yield
        return
    shown = []

    def fake(kind, answer):
        def f(*args, **kw):
            shown.append(f"{kind}: {' | '.join(str(a) for a in args)}")
            return answer
        return f
    for name, answer in (("showerror", "ok"), ("showwarning", "ok"), ("showinfo", "ok"), ("askyesno", False),
                         ("askokcancel", False), ("askyesnocancel", None), ("askquestion", "no"),
                         ("askretrycancel", False)):
        monkeypatch.setattr(messagebox, name, fake(name, answer))
    for name in ("askstring", "askinteger", "askfloat"):
        monkeypatch.setattr(simpledialog, name, fake(name, None))
    yield shown
    assert not shown, f"Unerwartetes Meldungsfenster im Test: {shown}"


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("FUNKPULT_DATA_DIR", str(d))
    return d


@pytest.fixture()
def store(data_dir):
    from funkpult.data.db import open_database
    from funkpult.data.repo import Repo
    from funkpult.data.settings import Settings

    db = open_database()
    yield db, Repo(db), Settings(db)
    db.close()


def make_tone(path, seconds=2.0, freq=440, sr=44100, channels=2):
    """Testdatei erzeugen (WAV über soundfile, sonst MP3 etc. über ffmpeg)."""
    import numpy as np

    path = str(path)
    if path.endswith(".wav"):
        import soundfile as sf
        t = np.arange(int(seconds * sr)) / sr
        x = (0.3 * np.sin(2 * np.pi * freq * t)).astype("float32")
        sf.write(path, np.stack([x] * channels, axis=1), sr)
    else:
        from funkpult.core.media import FFMPEG
        import subprocess
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={freq}:duration={seconds}", "-ac", str(channels), path], check=True)
    return path
