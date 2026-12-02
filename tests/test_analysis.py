import subprocess

import numpy as np
import pytest


def _song(path, lead=2, body=40, tail=8, end=3, gain_db=-6):
    """Stille – Hauptteil – leiser Ausklang – Stille (wie ein echter Titel mit Fade)."""
    from funkpult.core.media import FFMPEG
    graph = (f"[2:a]volume=-25dB,afade=t=out:st=0:d={tail},aformat=channel_layouts=stereo[q];"
             f"[1:a]aformat=channel_layouts=stereo,volume={gain_db}dB[m];[0:a][m][q][3:a]concat=n=4:v=0:a=1")
    subprocess.run([FFMPEG, "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={lead}",
                    "-f", "lavfi", "-i", f"sine=440:d={body}", "-f", "lavfi", "-i", f"sine=440:d={tail}",
                    "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={end}",
                    "-filter_complex", graph, str(path)], check=True)
    return str(path)


def test_analyze_cues_mix_and_loudness(tmp_path):
    from funkpult.core.analysis import analyze
    r = analyze(_song(tmp_path / "song.mp3"))
    assert abs(r["duration_ms"] - 53000) < 150
    assert 1800 <= r["cue_in_ms"] <= 2100
    assert 41500 <= r["mix_ms"] <= 43000 <= r["cue_out_ms"] + 1
    assert r["cue_out_ms"] <= 51000
    assert r["loudness_lufs"] is not None and -40 < r["loudness_lufs"] < -15
    assert r["true_peak_db"] is not None


def test_louder_file_measures_louder(tmp_path):
    from funkpult.core.analysis import analyze
    a = analyze(_song(tmp_path / "leise.mp3", gain_db=-12))
    b = analyze(_song(tmp_path / "laut.mp3", gain_db=0))
    assert 10 < b["loudness_lufs"] - a["loudness_lufs"] < 14


def test_short_jingle_has_no_early_mix(tmp_path):
    from conftest import make_tone
    from funkpult.core.analysis import analyze
    r = analyze(make_tone(tmp_path / "j.wav", 3.0))
    assert r["mix_ms"] == r["cue_out_ms"]


def test_silent_and_broken(tmp_path):
    import soundfile as sf
    from funkpult.core.analysis import AnalysisError, analyze
    p = tmp_path / "still.wav"
    sf.write(str(p), np.zeros((44100 * 2, 2), np.float32), 44100)
    r = analyze(str(p))
    assert r["analysis_error"] and r["duration_ms"] == 2000
    bad = tmp_path / "kaputt.mp3"
    bad.write_bytes(b"kein audio")
    with pytest.raises(AnalysisError):
        analyze(str(bad))


def test_service_updates_tracks(store, tmp_path):
    db, repo, settings = store
    from funkpult.core.analysis import ANALYSIS_VERSION, AnalysisService
    t = repo.ensure_track(_song(tmp_path / "s.mp3", body=31))
    bad = tmp_path / "b.mp3"
    bad.write_bytes(b"x")
    tb = repo.ensure_track(str(bad))
    svc = AnalysisService(repo)
    assert svc.run_once() == 2
    t = repo.track(t["id"])
    assert t["analysis_version"] == ANALYSIS_VERSION and t["cue_in_ms"] and t["content_hash"]
    assert repo.track(tb["id"])["status"] == "broken"
    assert svc.run_once() == 0      # nichts mehr zu tun
