# SPDX-License-Identifier: Apache-2.0
"""Gets, keeps, and replaces the access token.

Calls at the same time share one token request, and its failure. The failure
is not kept: the next call asks again.
"""

import asyncio
import base64
import re
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from urllib.parse import quote_plus
from weakref import WeakKeyDictionary

import httpx2

from ._errors import error_from, unexpected_answer

now = time.monotonic
# What an Authorization header can carry. Checked here, since the HTTP
# library's own error would show the token.
_TOKEN = re.compile(r"[\x21-\x7e]+")
# How long before its end a token is replaced: a minute, or a tenth of a
# short token's life.
_MARGIN_SECONDS = 60.0
_MARGIN_SHARE = 0.1


def is_sendable(token: str) -> bool:
    return _TOKEN.fullmatch(token) is not None


@dataclass(frozen=True)
class Credentials:
    client_id: str
    client_secret: str = field(repr=False)
    scopes: tuple[str, ...]

    def token_request(self) -> tuple[dict[str, str], dict[str, str]]:
        """The headers and the form of a client credentials request."""
        # RFC 6749, section 2.3.1: form-encode both before HTTP Basic.
        pair = f"{quote_plus(self.client_id)}:{quote_plus(self.client_secret)}"
        basic = base64.b64encode(pair.encode("ascii")).decode("ascii")
        form = {"grant_type": "client_credentials", "scope": " ".join(self.scopes)}
        return {"Authorization": f"Basic {basic}"}, form


@dataclass(frozen=True)
class Token:
    value: str = field(repr=False)
    # None when OPEN did not say how long the token lasts.
    replace_at: float | None

    @classmethod
    def from_response(cls, response: httpx2.Response, asked_at: float) -> "Token":
        if not response.is_success:
            raise error_from(response)
        try:
            body = response.json()
        except ValueError:
            body = None
        value = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(value, str) or not is_sendable(value):
            raise unexpected_answer(response)
        lifetime = body.get("expires_in")
        if isinstance(lifetime, bool) or not isinstance(lifetime, int | float):
            return cls(value, None)
        return cls(value, asked_at + lifetime - min(_MARGIN_SECONDS, lifetime * _MARGIN_SHARE))


class TokenStore:
    """The current token of a client ID and secret."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: Token | None = None
        self._waiting: Future[Token | None] | None = None
        # Tasks belong to one event loop, so each loop shares its own request.
        self._tasks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Task[Token]] = (
            WeakKeyDictionary()
        )

    def get(self, rejected: str | None, ask: Callable[[], Token]) -> str:
        """Return a token that is not the rejected one, asking for it if needed."""
        while True:
            with self._lock:
                token = self._usable(rejected)
                if token:
                    return token.value
                waiting = self._waiting
                if waiting is None:
                    mine = self._waiting = Future[Token | None]()
            if waiting is None:
                return self._ask(mine, ask).value
            shared = waiting.result()
            # None: the thread that asked was interrupted, so ask again.
            if shared:
                return shared.value

    def _ask(self, mine: "Future[Token | None]", ask: Callable[[], Token]) -> Token:
        token: Token | None = None
        failure: Exception | None = None
        try:
            token = ask()
        except Exception as error:
            failure = error
            raise
        finally:
            with self._lock:
                self._token = token
                self._waiting = None
            if failure:
                mine.set_exception(failure)
            else:
                mine.set_result(token)
        return token

    async def get_async(self, rejected: str | None, ask: Callable[[], Awaitable[Token]]) -> str:
        loop = asyncio.get_running_loop()
        with self._lock:
            token = self._usable(rejected)
            if token:
                return token.value
            task = self._tasks.get(loop)
            if task is None or task.done():
                task = self._tasks[loop] = loop.create_task(self._ask_async(ask))
                # Read the error even when every call that waited was cancelled.
                task.add_done_callback(lambda done: done.cancelled() or done.exception())
        # A cancelled call must not cancel the request others wait for.
        return (await asyncio.shield(task)).value

    async def _ask_async(self, ask: Callable[[], Awaitable[Token]]) -> Token:
        token = await ask()
        with self._lock:
            self._token = token
        return token

    def _usable(self, rejected: str | None) -> Token | None:
        token = self._token
        if token:
            old = token.replace_at is not None and now() >= token.replace_at
            if old or token.value == rejected:
                self._token = None
        return self._token
