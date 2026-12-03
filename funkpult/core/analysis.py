"""Voranalyse der Titel im Hintergrund (Idee „Track Prep“ von Radiologik, PDF 37.1).

Ein ffmpeg-Durchlauf pro Titel liefert:
- echte Dauer (aus den dekodierten Samples, nicht aus den Tags – behebt C14)
- Cue-In / Cue-Out: Stille am Anfang und Ende wird übersprungen
- Mix-Punkt: ab hier klingt der Titel aus; der nächste darf starten
- Lautheit (EBU R128, integriert) und True Peak für die Lautheitsangleichung

Die Hüllkurve wird blockweise aus dem Datenstrom berechnet; der Speicherbedarf ist unabhängig
von der Titellänge.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import tempfile
import threading

import numpy as np

from funkpult.core import media
from funkpult.data.db import now_iso

log = logging.getLogger("funkpult.analysis")

ANALYSIS_VERSION = 1
ENV_SR = 11025               # Abtastrate für die Hüllkurve
WIN_MS = 10                  # Fenster für den Pegelverlauf (10 ms = genaue Schnittpunkte)
SILENCE_DB = -45.0           # darunter gilt als Stille (Anfang/Ende)
OUTRO_DROP_DB = 15.0         # Mix-Punkt: Pegel liegt so weit unter dem typischen Pegel des Titels
MAX_MIX_MS = 15000           # höchstens so lange vor dem Ende darf der Mix-Punkt liegen
MIN_LEN_FOR_MIX_MS = 30000   # kurze Elemente (Jingles) bekommen keinen vorgezogenen Mix-Punkt


class AnalysisError(Exception):
    pass


def _nice():
    try:
        os.nice(10)          # Analyse soll die Sendung nie ausbremsen
    except OSError:
        pass


def analyze(path: str, timeout: float = 900.0) -> dict:
    if not media.FFMPEG:
        raise AnalysisError("ffmpeg fehlt")
    graph = (f"[0:a:0]asplit=2[a][b];[a]ebur128=peak=true:framelog=verbose[x];"
             f"[b]aformat=sample_fmts=flt:channel_layouts=mono,aresample={ENV_SR}[y]")
    cmd = [media.FFMPEG, "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-i", path,
           "-filter_complex", graph, "-map", "[x]", "-f", "null", "-", "-map", "[y]", "-f", "f32le", "pipe:1"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL,
                                creationflags=media.NO_WINDOW,
                                preexec_fn=_nice if sys.platform != "win32" else None)
        win = int(ENV_SR * WIN_MS / 1000)
        levels: list[float] = []
        carry = np.zeros(0, np.float32)
        total = 0
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            while True:
                data = proc.stdout.read(win * 4 * 1000)
                if not data:
                    break
                x = np.frombuffer(data[: len(data) - len(data) % 4], np.float32)
                total += len(x)
                x = np.concatenate([carry, x]) if len(carry) else x
                n = len(x) // win
                if n:
                    blocks = x[: n * win].reshape(n, win)
                    rms = np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-12)
                    levels.extend((20 * np.log10(rms)).tolist())
                carry = x[n * win:].copy()
            proc.wait()
        finally:
            timer.cancel()
        err.seek(0)
        log_text = err.read().decode("utf-8", "replace")
    if proc.returncode != 0 or total == 0:
        tail = log_text.strip().splitlines()[-1:] or ["keine Audiodaten"]
        raise AnalysisError(f"nicht analysierbar: {tail[0][:200]}")

    duration_ms = int(total / ENV_SR * 1000)
    lv = np.array(levels) if levels else np.array([-120.0])
    loud = np.nonzero(lv > SILENCE_DB)[0]
    if len(loud):
        cue_in_ms = int(loud[0]) * WIN_MS
        cue_out_ms = min(duration_ms, (int(loud[-1]) + 1) * WIN_MS)
    else:
        cue_in_ms, cue_out_ms = 0, duration_ms
    mix_ms = cue_out_ms
    if len(loud) and cue_out_ms - cue_in_ms >= MIN_LEN_FOR_MIX_MS:
        body = lv[loud[0]:loud[-1] + 1]
        ref = float(np.percentile(body, 90))
        above = np.nonzero(lv[: int(loud[-1]) + 1] >= ref - OUTRO_DROP_DB)[0]
        if len(above):
            mix_ms = min(cue_out_ms, (int(above[-1]) + 1) * WIN_MS)
        mix_ms = max(mix_ms, cue_out_ms - MAX_MIX_MS)

    lufs = peak = None
    summary = log_text[log_text.rfind("Summary:"):] if "Summary:" in log_text else log_text
    m = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summary)
    if m and m.group(1) != "-inf":
        lufs = float(m.group(1))
    m = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summary, re.S)
    if m and m.group(1) != "-inf":
        peak = float(m.group(1))
    res = {"duration_ms": duration_ms, "cue_in_ms": cue_in_ms, "cue_out_ms": cue_out_ms, "mix_ms": mix_ms,
           "loudness_lufs": lufs, "true_peak_db": peak, "analysis_version": ANALYSIS_VERSION,
           "analyzed_at": now_iso(), "analysis_error": ""}
    if not len(loud):
        res["analysis_error"] = "Datei ist (fast) still"
    return res


class AnalysisService:
    """Analysiert im Hintergrund – zuerst die Titel, die bald in der Playlist drankommen."""

    def __init__(self, repo, planner=None):
        self.repo = repo
        self.planner = planner
        self.current = ""
        self.done = 0
        self.failed = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="analysis", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Anhalten und auf den Thread warten – danach darf die Datenbank geschlossen werden."""
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)

    def _prefer(self) -> list[str]:
        if not self.planner:
            return []
        try:
            return [i["track_id"] for i in self.planner.items() if i.get("track_id")][:200]
        except Exception:
            return []

    def run_once(self, limit: int = 5) -> int:
        from funkpult.core.library import content_hash
        batch = self.repo.tracks_to_analyze(ANALYSIS_VERSION, limit, self._prefer())
        for t in batch:
            if self._stop.is_set():
                break
            self.current = t["path"]
            upd: dict = {}
            try:
                if not os.path.exists(t["path"]):
                    self.repo.update_track_meta(t["id"], {"status": "missing"})
                    continue
                if not t["title"] and not t["artist"]:
                    meta = media.read_metadata(t["path"])
                    upd.update({k: v for k, v in meta.items() if v not in (None, "") and k != "status"})
                if not t["content_hash"]:
                    upd["content_hash"] = content_hash(t["path"])
                upd.update(analyze(t["path"]))
                self.done += 1
            except AnalysisError as e:
                upd.update({"status": "broken", "analysis_error": str(e), "analysis_version": ANALYSIS_VERSION})
                self.failed += 1
                log.warning("Analyse %s: %s", t["path"], e)
            except Exception as e:
                upd.update({"analysis_error": str(e)[:300], "analysis_version": ANALYSIS_VERSION})
                self.failed += 1
                log.exception("Analyse fehlgeschlagen: %s", t["path"])
            if self._stop.is_set():
                break                   # beim Beenden nichts mehr schreiben (Datenbank wird geschlossen)
            self.repo.update_track_meta(t["id"], upd)
        self.current = ""
        return len(batch)

    def _run(self) -> None:
        self._stop.wait(2.0)
        while not self._stop.is_set():
            try:
                n = self.run_once()
            except Exception:
                log.exception("Analyse-Schleife")
                n = 0
            self._stop.wait(0.2 if n else 5.0)
