"""Minimaler Icecast-/Shoutcast-Nachbau für Tests und den Selbsttest der App.

Er nimmt Quellen an, zählt die empfangenen Bytes und merkt sich Titel-Updates.
"""

from __future__ import annotations

import base64
import socket
import threading
import urllib.parse


class FakeStreamServer:
    def __init__(self, password: str = "geheim", user: str = "source"):
        self.password = password
        self.user = user
        self.sources: list[dict] = []
        self.titles: list[str] = []
        self.rejected = 0
        self._stop = threading.Event()
        self.main, self.src = self._bind_pair()
        self.port = self.main.getsockname()[1]
        for s in (self.main, self.src):
            threading.Thread(target=self._accept, args=(s,), daemon=True).start()

    @staticmethod
    def _bind_pair():
        for _ in range(50):
            a = socket.socket()
            a.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            a.bind(("127.0.0.1", 0))
            port = a.getsockname()[1]
            b = socket.socket()
            b.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                b.bind(("127.0.0.1", port + 1))     # Shoutcast-Quellport = Port + 1
            except OSError:
                a.close()
                b.close()
                continue
            a.listen(8)
            b.listen(8)
            a.settimeout(0.5)                       # accept() prüft regelmäßig, ob geschlossen wurde
            b.settimeout(0.5)
            return a, b
        raise RuntimeError("Keine freien Ports")

    @property
    def bytes_received(self) -> int:
        return sum(s["bytes"] for s in self.sources)

    def close(self):
        self._stop.set()
        for s in (self.main, self.src):
            try:
                s.shutdown(socket.SHUT_RDWR)     # weckt ein wartendes accept() (close allein tut das nicht)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def drop_sources(self):
        """Alle Quellverbindungen hart trennen (Test der Wiederverbindung)."""
        for s in self.sources:
            try:
                s["sock"].shutdown(socket.SHUT_RDWR)
                s["sock"].close()
            except OSError:
                pass

    def _accept(self, lsock):
        while not self._stop.is_set():
            try:
                c, _ = lsock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            c.settimeout(None)
            target = self._handle_shoutcast if lsock is self.src else self._handle_http
            threading.Thread(target=target, args=(c,), daemon=True).start()

    @staticmethod
    def _read_head(c) -> bytes:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = c.recv(1024)
            if not chunk:
                break
            data += chunk
        return data

    def _receive(self, c, info, rest: bytes):
        info["bytes"] += len(rest)
        while not self._stop.is_set():
            try:
                d = c.recv(65536)
            except OSError:
                break
            if not d:
                break
            info["bytes"] += len(d)
        info["open"] = False

    def _handle_http(self, c):
        head = self._read_head(c)
        text, _, rest = head.partition(b"\r\n\r\n")
        lines = text.decode("latin-1").split("\r\n")
        method, path = (lines[0].split(" ") + ["", ""])[:2]
        hdr = {}
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            hdr[k.strip().lower()] = v.strip()
        expected = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        if method == "GET" and path.startswith("/admin"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
            ok = hdr.get("authorization") == expected or q.get("pass", [""])[0] == self.password
            if ok and "song" in q:
                self.titles.append(q["song"][0])
            c.sendall(b"HTTP/1.0 200 OK\r\n\r\n<ok/>" if ok else b"HTTP/1.0 401 Unauthorized\r\n\r\n")
            c.close()
            return
        if method in ("PUT", "SOURCE"):
            if hdr.get("authorization") != expected:
                self.rejected += 1
                c.sendall(b"HTTP/1.1 401 Unauthorized\r\n\r\n")
                c.close()
                return
            c.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
            info = {"protocol": "icecast", "mount": path, "headers": hdr, "bytes": 0, "open": True, "sock": c}
            self.sources.append(info)
            self._receive(c, info, rest)
            return
        c.sendall(b"HTTP/1.0 404 Not Found\r\n\r\n")
        c.close()

    def _handle_shoutcast(self, c):
        line = b""
        while not line.endswith(b"\n"):
            ch = c.recv(1)
            if not ch:
                c.close()
                return
            line += ch
        pw = line.decode("utf-8").strip()
        base, _, sid = pw.partition(":#")
        if base != self.password:
            self.rejected += 1
            c.sendall(b"invalid password\r\n")
            c.close()
            return
        c.sendall(b"OK2\r\nicy-caps:11\r\n\r\n")
        head = self._read_head(c)
        text, _, rest = head.partition(b"\r\n\r\n")
        info = {"protocol": "shoutcast2" if sid else "shoutcast1", "sid": sid, "bytes": 0, "open": True,
                "headers": dict(ln.split(":", 1) for ln in text.decode("latin-1").split("\r\n") if ":" in ln),
                "sock": c}
        self.sources.append(info)
        self._receive(c, info, rest)
