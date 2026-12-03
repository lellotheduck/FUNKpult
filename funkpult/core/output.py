"""Takt und Ausgabe: Soundkarte oder Zeitgeber, dazu ein optionaler Mithör-Ausgang.

Fällt das Ausgabegerät aus (z. B. BlackHole entfernt, Kopfhörer abgezogen), übernimmt
automatisch ein Zeitgeber den Takt. Die Sendung an Icecast läuft dadurch weiter.
"""

from __future__ import annotations

import logging
import threading
import time

import numpy as np

from funkpult.core.engine import CHANNELS, Engine
from funkpult.core.ringbuffer import AudioRing

log = logging.getLogger("funkpult.output")

NO_DEVICE = "(kein Gerät)"


def list_output_devices() -> list[dict]:
    try:
        import sounddevice as sd
        apis = sd.query_hostapis()
        out = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] > 0:
                out.append({"index": i, "name": f"{d['name']}  [{apis[d['hostapi']]['name']}]",
                            "channels": d["max_output_channels"]})
        return out
    except Exception as e:  # PortAudio fehlt / kein Audio-System
        log.warning("Audiogeräte nicht abfragbar: %s", e)
        return []


def list_input_devices() -> list[dict]:
    try:
        import sounddevice as sd
        apis = sd.query_hostapis()
        return [{"index": i, "name": f"{d['name']}  [{apis[d['hostapi']]['name']}]",
                 "channels": d["max_input_channels"]}
                for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
    except Exception as e:
        log.warning("Eingabegeräte nicht abfragbar: %s", e)
        return []


def fresh_device_lists(timeout: float = 15.0) -> dict:
    """Geräteliste aus einem frischen Prozess.

    PortAudio liest die Geräte nur einmal beim Start ein: Eine später angesteckte Soundkarte (z. B. Focusrite)
    oder eine später gestartete Dante Virtual Soundcard sieht der laufende Kern nicht. Ein eigener kurzer Prozess
    sieht sie – ohne das laufende Audio anzufassen.
    """
    import json
    import subprocess
    from funkpult.core.launcher import app_command
    r = subprocess.run(app_command("--geraete"), capture_output=True, text=True, timeout=timeout,
                       stdin=subprocess.DEVNULL)
    line = next((ln for ln in reversed(r.stdout.splitlines()) if ln.startswith("{")), "")
    if r.returncode != 0 or not line:
        raise RuntimeError((r.stderr or r.stdout or "keine Ausgabe").strip()[-300:])
    return json.loads(line)


def input_device_index(name: str):
    if not name:
        return None  # Standard-Eingang
    for d in list_input_devices():
        if d["name"] == name:
            return d["index"]
    raise LookupError(f"Eingabegerät nicht gefunden: {name}")


def _device_index(name: str):
    if not name:
        return None  # Standardgerät
    for d in list_output_devices():
        if d["name"] == name:
            return d["index"]
    raise LookupError(f"Ausgabegerät nicht gefunden: {name}")


class TimerClock:
    """Takt ohne Soundkarte (reiner Streamingbetrieb, Tests, Ausfall des Geräts)."""

    def __init__(self, engine: Engine, blocksize: int = 1024):
        self.engine = engine
        self.blocksize = blocksize
        self._stop = threading.Event()
        self._buf = np.zeros((blocksize, CHANNELS), np.float32)
        self._thread = threading.Thread(target=self._run, name="timer-clock", daemon=True)
        self._thread.start()

    def _run(self):
        period = self.blocksize / self.engine.sr
        t_next = time.monotonic()
        while not self._stop.is_set():
            self.engine.process(self._buf, self.blocksize)
            t_next += period
            delay = t_next - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1.0:        # weit zurück (z. B. Rechner war im Ruhezustand)
                t_next = time.monotonic()

    def close(self):
        self._stop.set()
        self._thread.join(timeout=2)


class DeviceClock:
    def __init__(self, engine: Engine, device_name: str, blocksize: int = 1024):
        import sounddevice as sd

        self.engine = engine
        self.failed = threading.Event()
        self.xruns = 0

        def cb(outdata, frames, time_info, status):
            if status.output_underflow:
                self.xruns += 1
            engine.process(outdata, frames)

        self.stream = sd.OutputStream(
            samplerate=engine.sr, channels=CHANNELS, dtype="float32", device=_device_index(device_name),
            blocksize=blocksize, latency="high", callback=cb, finished_callback=self.failed.set)
        self.stream.start()

    def close(self):
        self.failed.clear()
        try:
            self.stream.stop()
            self.stream.close()
        except Exception as e:
            log.debug("Stream schließen: %s", e)


class MonitorOutput:
    """Mithören auf einem zweiten Gerät. Läuft mit eigenem Takt, gleicht Drift durch Auslassen aus."""

    def __init__(self, engine: Engine, device_name: str, volume: float = 0.8, blocksize: int = 1024):
        import sounddevice as sd

        self.ring = AudioRing(engine.sr * 2)
        self.volume = volume
        self.mute = False
        target = blocksize * 4

        def cb(outdata, frames, time_info, status):
            av = self.ring.available()
            if av > target * 3:                 # Mithör-Gerät läuft langsamer: aufholen
                self.ring.skip(av - target)
            k = self.ring.read_into(outdata, frames)
            if k < frames:
                outdata[k:] = 0.0
            if self.mute:                       # Vorhören läuft auf diesem Gerät
                outdata.fill(0.0)
            elif self.volume != 1.0:
                outdata *= self.volume

        self.stream = sd.OutputStream(samplerate=engine.sr, channels=CHANNELS, dtype="float32",
                                      device=_device_index(device_name), blocksize=blocksize,
                                      latency="high", callback=cb)
        self.device_name = device_name
        self.stream.start()

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception as e:
            log.debug("Mithören schließen: %s", e)


class PreviewPlayer:
    """Vorhören (PFL): eine Datei nur auf dem Mithör-Gerät abspielen – geht nie auf Sendung.

    Gerät: der Mithör-Ausgang, sonst das Standard-Ausgabegerät. Läuft auf dem Mithör-Gerät gleichzeitig das
    Programm, wird es dort während des Vorhörens stummgeschaltet."""

    def __init__(self, samplerate: int, stream_factory=None):
        self.sr = samplerate
        self.source = None
        self.stream = None
        self.path = ""
        self.start = 0.0
        self.frames = 0
        self.volume = 0.8
        self.muted_monitor: MonitorOutput | None = None
        self._factory = stream_factory or self._sd_stream

    def _sd_stream(self, device_name: str, callback):
        import sounddevice as sd
        st = sd.OutputStream(samplerate=self.sr, channels=CHANNELS, dtype="float32",
                             device=_device_index(device_name), blocksize=1024, latency="high", callback=callback)
        st.start()
        return st

    def play(self, path: str, start: float = 0.0, device_name: str = "", volume: float = 0.8,
             monitor: MonitorOutput | None = None) -> None:
        from funkpult.core.sources import FileSource
        self.stop()
        src = FileSource(path, self.sr, start, buffer_seconds=4.0)
        self.source, self.path, self.start, self.frames, self.volume = src, path, float(start), 0, volume

        def cb(outdata, frames, time_info, status):
            s = self.source
            k = s.ring.read_into(outdata, frames) if s is not None else 0
            if k < frames:
                outdata[k:] = 0.0
            if self.volume != 1.0:
                outdata *= self.volume
            self.frames += k

        if monitor is not None and monitor.device_name == device_name:
            monitor.mute = True
            self.muted_monitor = monitor
        try:
            self.stream = self._factory(device_name, cb)
        except Exception:
            self.stop()
            raise

    @property
    def playing(self) -> bool:
        return self.source is not None and not self.source.finished

    @property
    def position(self) -> float:
        return self.start + self.frames / self.sr

    def tick(self) -> None:
        """Regelmäßig aufrufen: zu Ende gespielte Vorschau aufräumen."""
        if self.source is not None and self.source.finished:
            self.stop()

    def stop(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception as e:
                log.debug("Vorhören schließen: %s", e)
            self.stream = None
        if self.source is not None:
            self.source.close()
            self.source = None
        if self.muted_monitor is not None:
            self.muted_monitor.mute = False
            self.muted_monitor = None
        self.path = ""

    def status(self) -> dict:
        return {"playing": self.playing, "path": self.path, "position": round(self.position, 1) if self.path else 0}


class OutputManager:
    """Hält genau einen Takt am Laufen und wechselt bei Gerätefehlern auf den Zeitgeber."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self.clock = None
        self.monitor: MonitorOutput | None = None
        self.device_name = ""
        self.status = "aus"
        self.error = ""
        self._lock = threading.Lock()
        self._tap_groups: dict[str, tuple] = {}

    def open(self, device_name: str, timeout: float = 8.0) -> None:
        """Gerät öffnen. Hängt der Treiber, übernimmt nach `timeout` der Ersatztakt (Kern blockiert nie)."""
        with self._lock:
            self._close_clock()
            self.device_name = device_name
            if device_name == NO_DEVICE:
                self.clock = TimerClock(self.engine)
                self.status, self.error = "nur Streaming (kein Gerät)", ""
                return
            result: dict = {}

            def attempt():
                try:
                    result["clock"] = DeviceClock(self.engine, device_name)
                except Exception as e:     # Gerät fehlt, belegt, Treiberfehler …
                    result["error"] = e

            t = threading.Thread(target=attempt, name="device-open", daemon=True)
            t.start()
            t.join(timeout)
            if t.is_alive():
                self.clock = TimerClock(self.engine)
                self.status, self.error = "Ersatztakt (Gerät antwortet nicht)", f"keine Antwort nach {timeout:.0f} s"
                log.error("Ausgabegerät '%s' antwortet nicht – Sendung läuft mit Ersatztakt weiter",
                          device_name or "Standard")

                def discard():               # spätes Ergebnis verwerfen, damit nie zwei Takte laufen
                    t.join()
                    late = result.get("clock")
                    if late is not None:
                        late.close()
                threading.Thread(target=discard, daemon=True).start()
                return
            if "clock" in result:
                self.clock = result["clock"]
                self.status, self.error = "Gerät", ""
                log.info("Ausgabe auf Gerät: %s", device_name or "Standard")
            else:
                e = result.get("error")
                self.clock = TimerClock(self.engine)
                self.status, self.error = "Ersatztakt (Gerät fehlt)", str(e)
                log.error("Ausgabegerät nicht nutzbar (%s) – Sendung läuft mit Ersatztakt weiter", e)

    def watch(self) -> None:
        """Regelmäßig vom Kern aufgerufen: Geräteausfall erkennen, später erneut versuchen."""
        clk = self.clock
        if isinstance(clk, DeviceClock) and clk.failed.is_set():
            log.error("Ausgabegerät ausgefallen – wechsle auf Ersatztakt")
            with self._lock:
                self._close_clock()
                self.clock = TimerClock(self.engine)
                self.status, self.error = "Ersatztakt (Gerät ausgefallen)", "Gerät ausgefallen"
            self._retry_at = time.monotonic() + 15
        elif isinstance(clk, TimerClock) and self.device_name != NO_DEVICE and self.status.startswith("Ersatz"):
            if time.monotonic() >= getattr(self, "_retry_at", 0):
                self._retry_at = time.monotonic() + 15
                try:
                    names = [d["name"] for d in list_output_devices()]
                    if (self.device_name in names) or (not self.device_name and names):
                        log.info("Ausgabegerät wieder da – wechsle zurück")
                        self.open(self.device_name)
                except Exception as e:
                    log.debug("Gerät erneut prüfen: %s", e)

    def set_monitor(self, device_name: str, volume: float) -> None:
        with self._lock:
            if self.monitor:
                self.monitor.close()
                self.monitor = None
            if device_name:
                try:
                    self.monitor = MonitorOutput(self.engine, device_name, volume)
                except Exception as e:
                    log.error("Mithör-Gerät nicht nutzbar: %s", e)
            self._update_taps()

    def set_extra_taps(self, rings) -> None:
        self.set_taps_for("streams", rings)

    def set_taps_for(self, owner: str, rings) -> None:
        """Abgriffe des Programms je Nutzer (Streams, Mitschnitt …) – jeder ersetzt nur seine eigenen."""
        with self._lock:
            groups = dict(self._tap_groups)
            groups[owner] = tuple(rings)
            self._tap_groups = groups
        self._update_taps()

    def _update_taps(self) -> None:
        taps = [r for g in self._tap_groups.values() for r in g]
        if self.monitor:
            taps.append(self.monitor.ring)
        self.engine.set_taps(taps)

    def _close_clock(self) -> None:
        if self.clock is not None:
            self.clock.close()
            self.clock = None

    def close(self) -> None:
        with self._lock:
            self._close_clock()
            if self.monitor:
                self.monitor.close()
                self.monitor = None
