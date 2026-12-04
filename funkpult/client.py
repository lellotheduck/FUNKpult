"""Client für die Steuer-Schnittstelle des Sendekerns (genutzt von der Oberfläche)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from funkpult import paths


def _make_opener() -> urllib.request.OpenerDirector:
    """Einmal gebauter Opener nur für http, ohne Proxy.

    build_opener() je Anfrage lud jedes Mal den kompletten Zertifikatsspeicher (rund 20 ms Rechenzeit) – bei
    mehreren Abfragen pro Sekunde bremste das Oberfläche und Kern spürbar. Der Kern spricht nur http.
    """
    op = urllib.request.OpenerDirector()
    for h in (urllib.request.ProxyHandler({}), urllib.request.HTTPHandler(),
              urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        op.add_handler(h)
    return op


_OPENER = _make_opener()


class ClientError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail or code)
        self.status, self.code, self.detail = status, code, detail


class CoreClient:
    def __init__(self, port: int | None = None, token: str | None = None, host: str = "127.0.0.1",
                 timeout: float = 5.0):
        self.host = host
        self._port = port
        self._token = token
        self.timeout = timeout
        self.session: str | None = None      # Anmeldung eines Benutzers (überschreibt den lokalen Zugang)
        self.user: dict | None = None

    @property
    def port(self) -> int:
        if self._port:
            return self._port
        try:
            with open(os.path.join(paths.data_dir(), "core-port"), encoding="utf-8") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return 8737

    def set_session(self, token: str | None, user: dict | None = None) -> None:
        self.session, self.user = token, (user if token else None)

    @property
    def token(self) -> str:
        if self.session:
            return self.session
        if self._token:
            return self._token
        try:
            with open(paths.token_path(), encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None,
                raw: bool = False):
        url = f"http://{self.host}:{self.port}/api/v1{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with _OPENER.open(req, timeout=timeout or self.timeout) as r:   # nie über einen Proxy
                payload = r.read()
                if raw:
                    return payload
                return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as e:
            try:
                info = json.loads(e.read() or b"{}")
            except ValueError:
                info = {}
            raise ClientError(e.code, info.get("error", "HTTP"), info.get("detail", str(e))) from None
        except (urllib.error.URLError, OSError) as e:
            if os.environ.get("FUNKPULT_STACKS_ON_TIMEOUT") and "timed out" in str(e):
                # Tests: Kern läuft im selben Prozess – zeigen, wo er gerade steckt
                import logging
                from funkpult.core.planner import thread_stacks
                logging.getLogger("funkpult.client").error("Zeitüberschreitung bei %s %s. Threads:\n%s",
                                                           method, path, thread_stacks())
            raise ClientError(0, "NICHT_ERREICHBAR", f"Sendekern nicht erreichbar ({e})") from None

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body or {}, **kw)

    def patch(self, path, body, **kw):
        return self.request("PATCH", path, body, **kw)

    def put(self, path, body, **kw):
        return self.request("PUT", path, body, **kw)

    def delete(self, path, body=None, **kw):
        return self.request("DELETE", path, body, **kw)

    def alive(self) -> bool:
        try:
            return bool(self.get("/health", timeout=1.0).get("ok"))
        except ClientError:
            return False
