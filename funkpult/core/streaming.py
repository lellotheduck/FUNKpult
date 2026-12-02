"""Eingebautes Streaming an Icecast und Shoutcast.

Pro Ziel ein Worker (PDF 34.6): Stockt ein Server, betrifft das nur diesen Ausgang.
- Das Programm kommt als PCM aus einem Ringpuffer (Abzweig hinter der Engine).
- ffmpeg kodiert (MP3, AAC, Opus, Ogg Vorbis); den Server-Protokollteil erledigt Funkpult selbst.
- Bei Verbindungsfehlern: neu verbinden mit wachsender Wartezeit (2 s … 30 s).
"""

from __future__ import annotations

import base64
import logging
import socket
import subprocess
import threading
import time
import urllib.parse

import numpy as np

from funkpult import __version__
from funkpult.core import secrets
from funkpult.core.media import FFMPEG, NO_WINDOW
from funkpult.core.ringbuffer import AudioRing

log = logging.getLogger("funkpult.stream")

CODECS = {
    # codec: (ffmpeg-Argumente, Container, Content-Type)
    "mp3": (["-c:a", "libmp3lame"], "mp3", "audio/mpeg"),
    "aac": (["-c:a", "aac"], "adts", "audio/aac"),
    "opus": (["-c:a", "libopus"], "ogg", "audio/ogg"),
    "ogg": (["-c:a", "libvorbis"], "ogg", "audio/ogg"),
}
PROTOCOLS = ("icecast", "shoutcast1", "shoutcast2")
USER_AGENT = f"Funkpult/{__version__}"


class StreamError(Exception):
    pass


def _read_head(sock: socket.socket, limit: int = 8192) -> str:
    data = b""
    while b"\r\n\r\n" not in data and b"\n\n" not in data and len(data) < limit:
        chunk = sock.recv(1024)
        if not chunk:
            break
        data += chunk
        if data.startswith(b"OK2") and b"\r\n" in data:   # Shoutcast v1 antwortet kurz
            break
    return data.decode("latin-1", "replace")


def connect_source(cfg: dict, password: str, timeout: float = 10.0) -> socket.socket:
    """Als Quelle beim Server anmelden. Gibt den offenen Socket zurück oder wirft StreamError."""
    proto = cfg.get("protocol", "icecast")
    host, port = cfg["host"], int(cfg["port"])
    codec = cfg.get("codec", "mp3")
    ctype = CODECS[codec][2]
    br, sr, ch = int(cfg.get("bitrate", 128)), int(cfg.get("samplerate", 44100)), int(cfg.get("channels", 2))
    if proto == "icecast":
        sock = socket.create_connection((host, port), timeout=timeout)
        mount = cfg.get("mount") or "/stream"
        if not mount.startswith("/"):
            mount = "/" + mount
        auth = base64.b64encode(f"{cfg.get('username') or 'source'}:{password}".encode()).decode()
        headers = [
            f"PUT {urllib.parse.quote(mount)} HTTP/1.1", f"Host: {host}:{port}",
            f"Authorization: Basic {auth}", f"User-Agent: {USER_AGENT}", f"Content-Type: {ctype}",
            f"Ice-Public: {1 if cfg.get('public') else 0}",
            f"Ice-Name: {cfg.get('station_name', '')}", f"Ice-Description: {cfg.get('description', '')}",
            f"Ice-Genre: {cfg.get('genre', '')}", f"Ice-URL: {cfg.get('url', '')}",
            f"Ice-Audio-Info: bitrate={br};samplerate={sr};channels={ch}",
            "Expect: 100-continue", "", ""]
        sock.sendall("\r\n".join(headers).encode("utf-8"))
        head = _read_head(sock)
        status = head.split("\r\n", 1)[0]
        if " 100" in status or " 200" in status:
            sock.settimeout(timeout)
            return sock
        sock.close()
        if "Mountpoint in use" in head or " 409" in status:
            raise StreamError("Mountpoint ist belegt")
        if " 401" in status or " 403" in status:
            raise StreamError("Anmeldung abgelehnt – Benutzer/Passwort prüfen")
        raise StreamError(f"Server-Antwort: {status or 'keine'}")
    if proto in ("shoutcast1", "shoutcast2"):
        sock = socket.create_connection((host, port + 1), timeout=timeout)   # Quellport = Port + 1
        pw = password
        if proto == "shoutcast2":
            sid = (cfg.get("mount") or "1").strip("/") or "1"
            pw = f"{password}:#{sid}"
        sock.sendall((pw + "\r\n").encode("utf-8"))
        head = _read_head(sock)
        if not head.startswith("OK"):
            sock.close()
            raise StreamError("Anmeldung abgelehnt – Passwort prüfen" if "invalid" in head.lower()
                              else f"Server-Antwort: {head.strip()[:80] or 'keine'}")
        icy = [f"content-type:{ctype}", f"icy-name:{cfg.get('station_name', '')}",
               f"icy-genre:{cfg.get('genre', '')}", f"icy-url:{cfg.get('url', '')}",
               f"icy-pub:{1 if cfg.get('public') else 0}", f"icy-br:{br}", "", ""]
        sock.sendall("\r\n".join(icy).encode("utf-8"))
        sock.settimeout(timeout)
        return sock
    raise StreamError(f"Unbekanntes Protokoll: {proto}")


def send_metadata(cfg: dict, password: str, title: str, timeout: float = 5.0) -> None:
    """Titel an den Server schicken (Icecast-Admin bzw. Shoutcast admin.cgi)."""
    proto = cfg.get("protocol", "icecast")
    host, port = cfg["host"], int(cfg["port"])
    song = urllib.parse.quote(title)
    if proto == "icecast":
        if cfg.get("codec") in ("opus", "ogg"):
            return   # Ogg-Streams tragen Titel im Datenstrom; Admin-Update wird von Icecast abgelehnt
        mount = urllib.parse.quote(cfg.get("mount") or "/stream")
        path = f"/admin/metadata?mount={mount}&mode=updinfo&song={song}&charset=UTF-8"
        auth = base64.b64encode(f"{cfg.get('username') or 'source'}:{password}".encode()).decode()
        req = f"GET {path} HTTP/1.0\r\nHost: {host}:{port}\r\nAuthorization: Basic {auth}\r\nUser-Agent: {USER_AGENT}\r\n\r\n"
    else:
        # Shoutcast verlangt das Passwort im Aufruf (Protokollvorgabe, nur zum eigenen Server)
        sid = (cfg.get("mount") or "1").strip("/") or "1"
        pw = urllib.parse.quote(password)
        path = f"/admin.cgi?pass={pw}&mode=updinfo&song={song}" + (f"&sid={sid}" if proto == "shoutcast2" else "")
        req = f"GET {path} HTTP/1.0\r\nHost: {host}:{port}\r\nUser-Agent: Mozilla/5.0 ({USER_AGENT})\r\n\r\n"
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(req.encode("utf-8"))
        resp = s.recv(256).decode("latin-1", "replace")
    if " 200" not in resp.split("\r\n", 1)[0]:
        raise StreamError(f"Titel-Update abgelehnt: {resp.splitlines()[0] if resp else 'keine Antwort'}")


class StreamWorker:
    def __init__(self, cfg: dict, samplerate: int, password_getter=None):
        self.cfg = dict(cfg)
        self.sr = samplerate
        self.ring = AudioRing(samplerate * 10)
        self._pw = password_getter or (lambda: secrets.get_secret(self.cfg.get("secret_ref", "")))
        self.state = "startet"
        self.error = ""
        self.connected_since: float | None = None
        self.bytes_sent = 0
        self.reconnects = 0
        self.title = ""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"stream:{cfg.get('name')}", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- Status
    def status(self) -> dict:
        return {"id": self.cfg.get("id"), "name": self.cfg.get("name"), "state": self.state, "error": self.error,
                "connected_since": self.connected_since, "bytes_sent": self.bytes_sent,
                "reconnects": self.reconnects}

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float = 5.0) -> None:
        self._thread.join(timeout)

    def set_title(self, title: str) -> None:
        self.title = title
        if self.state == "verbunden":
            threading.Thread(target=self._send_title, args=(title,), daemon=True).start()

    def _send_title(self, title: str) -> None:
        try:
            send_metadata(self.cfg, self._pw(), title)
        except Exception as e:
            log.warning("[%s] Titel nicht übertragen: %s", self.cfg.get("name"), e)

    # ---------------------------------------------------------------- Ablauf
    def _encoder_cmd(self) -> list[str]:
        codec = self.cfg.get("codec", "mp3")
        args, fmt, _ = CODECS[codec]
        out_sr = int(self.cfg.get("samplerate", 44100))
        if codec == "opus":
            out_sr = 48000   # Opus arbeitet intern immer mit 48 kHz
        # -probesize/-analyzeduration: Rohformat ist bekannt; ohne diese Angaben puffert ffmpeg
        # bis zu 5 MB (~14 s) Eingabe, bevor es den ersten Ton ausgibt
        return [FFMPEG, "-nostdin", "-v", "error", "-probesize", "32", "-analyzeduration", "0",
                "-fflags", "nobuffer", "-f", "f32le", "-ar", str(self.sr), "-ac", "2", "-i", "-",
                "-ac", str(int(self.cfg.get("channels", 2))), "-ar", str(out_sr), *args,
                "-b:a", f"{int(self.cfg.get('bitrate', 128))}k", *(["-page_duration", "200000"] if fmt == "ogg" else []),
                "-f", fmt, "-flush_packets", "1", "-"]

    def _run(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            self.state, self.connected_since = "verbinde", None
            self.ring.skip(self.ring.available())        # keinen alten Stau senden
            try:
                if not FFMPEG:
                    raise StreamError("ffmpeg fehlt – Kodieren nicht möglich")
                sock = connect_source(self.cfg, self._pw())
            except (OSError, StreamError) as e:
                self.state, self.error = "getrennt", str(e)
                log.warning("[%s] Verbindung fehlgeschlagen: %s – neuer Versuch in %.0f s",
                            self.cfg.get("name"), e, backoff)
                if self._stop.wait(backoff):
                    break
                backoff = min(30.0, backoff * 2)
                self.reconnects += 1
                continue
            self.state, self.error, self.connected_since = "verbunden", "", time.time()
            log.info("[%s] verbunden mit %s:%s", self.cfg.get("name"), self.cfg.get("host"), self.cfg.get("port"))
            backoff = 2.0
            if self.title:
                threading.Thread(target=self._send_title, args=(self.title,), daemon=True).start()
            err = self._pump(sock)
            try:
                sock.close()
            except OSError:
                pass
            if self._stop.is_set():
                break
            self.state, self.error = "getrennt", err or "Verbindung beendet"
            log.warning("[%s] Verbindung verloren: %s", self.cfg.get("name"), self.error)
            self.reconnects += 1
            self._stop.wait(backoff)
        self.state = "aus"

    def _pump(self, sock: socket.socket) -> str:
        """PCM -> ffmpeg -> Server, bis Fehler oder Stopp."""
        enc = subprocess.Popen(self._encoder_cmd(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        result = {"err": ""}
        done = threading.Event()

        def sender():
            try:
                while not done.is_set():
                    data = enc.stdout.read1(16384) if hasattr(enc.stdout, "read1") else enc.stdout.read(4096)
                    if not data:
                        result["err"] = result["err"] or "Encoder beendet"
                        break
                    sock.sendall(data)
                    self.bytes_sent += len(data)
            except OSError as e:
                result["err"] = f"Senden fehlgeschlagen: {e}"
            finally:
                done.set()

        t = threading.Thread(target=sender, daemon=True)
        t.start()
        chunk = self.sr // 10
        tmp = np.zeros((chunk, 2), np.float32)
        try:
            while not done.is_set() and not self._stop.is_set():
                n = self.ring.read_into(tmp, chunk)
                if n == 0:
                    time.sleep(0.02)
                    continue
                enc.stdin.write(tmp[:n].tobytes())
                enc.stdin.flush()
        except (OSError, ValueError) as e:
            result["err"] = result["err"] or f"Encoder-Fehler: {e}"
        finally:
            done.set()
            try:
                enc.stdin.close()
            except OSError:
                pass
            try:
                enc.kill()
                enc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            t.join(timeout=3)
        return result["err"]


class StreamManager:
    """Hält die Worker passend zur Konfiguration in der Datenbank."""

    def __init__(self, repo, engine, output_manager):
        self.repo = repo
        self.engine = engine
        self.output = output_manager
        self.workers: dict[str, StreamWorker] = {}
        self._cfg: dict[str, dict] = {}
        self._rev = -1
        self.title = ""
        self._lock = threading.Lock()

    def sync(self, force: bool = False) -> None:
        if not force and self.repo.rev["streams"] == self._rev:
            return
        self._rev = self.repo.rev["streams"]
        wanted = {s["id"]: s for s in self.repo.streams() if s["enabled"] and s["host"]}
        with self._lock:
            for sid in list(self.workers):
                if sid not in wanted or wanted[sid] != self._cfg.get(sid):
                    self.workers.pop(sid).stop()
                    self._cfg.pop(sid, None)
            for sid, cfg in wanted.items():
                if sid not in self.workers:
                    w = StreamWorker(cfg, self.engine.sr)
                    w.set_title(self.title)
                    self.workers[sid] = w
                    self._cfg[sid] = cfg
            self.output.set_extra_taps([w.ring for w in self.workers.values()])

    def set_title(self, title: str) -> None:
        self.title = title
        with self._lock:
            for w in self.workers.values():
                w.set_title(title)

    def status(self) -> list[dict]:
        with self._lock:
            out = {sid: w.status() for sid, w in self.workers.items()}
        res = []
        for s in self.repo.streams():
            st = out.get(s["id"], {"state": "aus" if not s["enabled"] else "unvollständig", "error": "",
                                   "bytes_sent": 0, "reconnects": 0, "connected_since": None})
            res.append({**{k: s[k] for k in ("id", "name", "protocol", "host", "port", "mount", "codec",
                                             "bitrate", "enabled")}, **{k: v for k, v in st.items()
                                                                        if k not in ("id", "name")}})
        return res

    def close(self) -> None:
        with self._lock:
            for w in self.workers.values():
                w.stop()
            for w in self.workers.values():
                w.join(3)
            self.workers.clear()
