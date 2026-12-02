import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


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
