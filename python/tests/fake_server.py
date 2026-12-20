# SPDX-License-Identifier: Apache-2.0
"""A fake OPEN on a real local port, so the tests cover what is sent."""

import contextlib
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SECRET = "made-up client secret: 100%+1"
RATINGS: dict[str, Any] = {
    "code": "P-7K3M-QX9H",
    "profile_url": "https://app.example/players/P-7K3M-QX9H",
    "demonstration": True,
    "ratings": {},
}


@dataclass
class Answer:
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    # Runs before the answer is sent, for tests about several calls at once.
    before: Callable[[], object] | None = None
    # Sent as it is in place of the rest, for answers that are not valid HTTP.
    raw: bytes | None = None

    def content(self) -> bytes:
        if isinstance(self.body, bytes):
            return self.body
        return b"" if self.body is None else json.dumps(self.body).encode()


@dataclass
class Received:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    @property
    def is_token_request(self) -> bool:
        return self.path.endswith("/oauth/token/")


def refusal(status: int, code: str, **headers: str) -> Answer:
    body = {"code": code, "message": f"Refused: {code}.", "errors": []}
    return Answer(status, body, {name.replace("_", "-"): value for name, value in headers.items()})


class FakeOpen:
    """Gives the scripted answers in order, then the normal ones."""

    def __init__(self) -> None:
        self.token_answers: list[Answer] = []
        self.api_answers: list[Answer] = []
        self.received: list[Received] = []
        self.expires_in: Any = 3600
        self._lock = threading.Lock()
        self._tokens = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                headers = {name.lower(): value for name, value in self.headers.items()}
                request = Received(self.command, self.path, headers, self.rfile.read(length))
                answer = fake.answer(request)
                if answer.before:
                    answer.before()
                if answer.raw is not None:
                    self.wfile.write(answer.raw)
                    self.close_connection = True
                    return
                content = answer.content()
                self.send_response(answer.status)
                for name, value in answer.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                # A test about a timeout hangs up before its answer.
                with contextlib.suppress(ConnectionError):
                    self.wfile.write(content)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

            def log_message(self, format: str, *args: Any) -> None:
                """Keep the test output clean."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.01,))
        self._thread.start()

    def answer(self, request: Received) -> Answer:
        with self._lock:
            self.received.append(request)
            if request.is_token_request:
                if self.token_answers:
                    return self.token_answers.pop(0)
                self._tokens += 1
                return self.token(f"made-up-token-{self._tokens}")
            return self.api_answers.pop(0) if self.api_answers else Answer(200, RATINGS)

    def token(self, value: str, before: Callable[[], object] | None = None) -> Answer:
        body = {"access_token": value, "token_type": "Bearer", "expires_in": self.expires_in}
        return Answer(200, body, before=before)

    @property
    def token_requests(self) -> list[Received]:
        return [request for request in self.received if request.is_token_request]

    @property
    def api_requests(self) -> list[Received]:
        return [request for request in self.received if not request.is_token_request]

    @property
    def tokens_sent(self) -> list[str]:
        return [r.headers["authorization"].removeprefix("Bearer ") for r in self.api_requests]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
