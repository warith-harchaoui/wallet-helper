"""The built-in transport of RemoteLedger, against a real local HTTP server.

The other remote tests route through a FastAPI ``TestClient``; this one sends
real requests, so the 200 / 404 / error-status mapping is checked on the wire.

Author
------
Warith HARCHAOUI, https://linkedin.com/in/warith-harchaoui
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wallet_helper.remote import RemoteLedger


class _Handler(BaseHTTPRequestHandler):
    """Answer by path: ``/ok`` echoes the body, ``/missing`` is 404, ``/boom`` is 500."""

    def _answer(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802 - the http.server hook name
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"null")
        if self.path == "/ok":
            self._answer(200, {"echo": body, "type": self.headers.get("Content-Type")})
        elif self.path == "/missing":
            self._answer(404, {"detail": "not stored"})
        else:
            self._answer(500, {"detail": "boom"})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Keep the test output quiet."""


@pytest.fixture()
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_200_returns_the_parsed_json_of_a_json_body(server: str) -> None:
    answer = RemoteLedger(server, timeout=5)._request("POST", "/ok", {"key": "k"})
    assert answer == {"echo": {"key": "k"}, "type": "application/json"}


def test_a_404_reads_as_not_stored(server: str) -> None:
    assert RemoteLedger(server, timeout=5)._request("POST", "/missing", {"key": "k"}) is None


def test_another_error_status_raises_oserror(server: str) -> None:
    with pytest.raises(OSError, match="500"):
        RemoteLedger(server, timeout=5)._request("POST", "/boom", {"key": "k"})
