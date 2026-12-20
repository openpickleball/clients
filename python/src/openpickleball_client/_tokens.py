# SPDX-License-Identifier: Apache-2.0
"""Gets, keeps, and replaces the access token.

Calls at the same time share one token request, and its failure. The failure
is not kept: the next call asks again.
"""

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

import httpx2

from ._errors import error_from, unexpected_answer
from ._secrets import Secret, token_secret

now = time.monotonic
# How long before its end a token is replaced: a minute, or a tenth of a
# short token's life.
_MARGIN_SECONDS = 60.0
_MARGIN_SHARE = 0.1


@dataclass(frozen=True)
class Credentials:
    # The client ID and secret, as HTTP Basic sends them.
    basic: Secret
    scopes: tuple[str, ...]

    def form(self) -> dict[str, str]:
        """The form of a client credentials request."""
        return {"grant_type": "client_credentials", "scope": " ".join(self.scopes)}


@dataclass(frozen=True)
class Token:
    value: Secret
    # None when OPEN did not say how long the token lasts.
    replace_at: float | None

    @classmethod
    def from_response(cls, response: httpx2.Response, asked_at: float) -> "Token":
        if not response.is_success:
            raise error_from(response)
        # This frame can raise, so the answer's body stays in the other one.
        token = cls._read(response, asked_at)
        if token is None:
            raise unexpected_answer(response)
        return token

    @classmethod
    def _read(cls, response: httpx2.Response, asked_at: float) -> "Token | None":
        try:
            body: Any = response.json()
        except ValueError:
            return None
        value = token_secret(body.get("access_token")) if isinstance(body, dict) else None
        if value is None:
            return None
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
        # Only while it runs: a task holds its loop, and a loop must be free to go.
        self._tasks: dict[asyncio.AbstractEventLoop, asyncio.Task[Token]] = {}

    def get(self, rejected: Secret | None, ask: Callable[[], Token]) -> Secret:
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

    async def get_async(
        self, rejected: Secret | None, ask: Callable[[], Awaitable[Token]]
    ) -> Secret:
        loop = asyncio.get_running_loop()
        with self._lock:
            token = self._usable(rejected)
            if token:
                return token.value
            task = self._tasks.get(loop)
            if task is None or task.done():
                task = self._tasks[loop] = loop.create_task(self._ask_async(ask))
                task.add_done_callback(self._forget_task)
        # A cancelled call must not cancel the request others wait for.
        return (await asyncio.shield(task)).value

    def _forget_task(self, task: asyncio.Task[Token]) -> None:
        with self._lock:
            # The next call may have started another one already.
            if self._tasks.get(task.get_loop()) is task:
                del self._tasks[task.get_loop()]
        # Read the error even when every call that waited was cancelled.
        if not task.cancelled():
            task.exception()

    async def _ask_async(self, ask: Callable[[], Awaitable[Token]]) -> Token:
        token = await ask()
        with self._lock:
            self._token = token
        return token

    def _usable(self, rejected: Secret | None) -> Token | None:
        token = self._token
        if token:
            old = token.replace_at is not None and now() >= token.replace_at
            if old or token.value == rejected:
                self._token = None
        return self._token
