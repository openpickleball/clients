# SPDX-License-Identifier: Apache-2.0
"""Gets, keeps, and replaces the access token.

Calls at the same time share one token request, and its failure. Each raises an
error of its own for it. The failure is not kept: the next call asks again.
"""

import asyncio
import math
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any

import httpx2

from ._errors import copy_for_one_caller, error_from, unexpected_answer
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
        except (RecursionError, ValueError):
            return None
        if not isinstance(body, dict):
            return None
        value, named = token_secret(body.get("access_token")), body.get("expires_in")
        # An error from here on must not find the token in this frame.
        del body
        if value is None:
            return None
        if named is None:
            return cls(value, None)
        lifetime = _seconds(named)
        if lifetime is None:
            return None
        return cls(value, asked_at + lifetime - min(_MARGIN_SECONDS, lifetime * _MARGIN_SHARE))


def _seconds(value: object) -> float | None:
    """A finite number, or None. JSON can hold numbers that no float can."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        seconds = float(value)
    except OverflowError:
        return None
    return seconds if math.isfinite(seconds) else None


@dataclass(frozen=True)
class _Failure:
    """Why a token request gave no token, for every call that waited for it."""

    error: Exception
    # Python puts what the thread was handling behind the error. That is no
    # other caller's business, so then only the thread itself gets the cause.
    private: bool = False

    def for_one_caller(self, *, asked: bool) -> Exception:
        return copy_for_one_caller(self.error, with_cause=asked or not self.private)


class TokenStore:
    """The current token of a client ID and secret."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: Token | None = None
        self._waiting: Future[Token | _Failure | None] | None = None
        # Tasks belong to one event loop, so each loop shares its own request.
        # Only while it runs: a task holds its loop, and a loop must be free to go.
        self._tasks: dict[asyncio.AbstractEventLoop, asyncio.Task[Token | _Failure]] = {}

    def get(self, rejected: Secret | None, ask: Callable[[], Token]) -> Secret:
        """Return a token that is not the rejected one, asking for it if needed."""
        while True:
            with self._lock:
                token = self._usable(rejected)
                if token:
                    return token.value
                waiting = self._waiting
                if waiting is None:
                    mine = self._waiting = Future[Token | _Failure | None]()
            shared = waiting.result() if waiting else self._ask(mine, ask)
            if isinstance(shared, _Failure):
                raise shared.for_one_caller(asked=waiting is None)
            # None: the thread that asked was interrupted, so ask again.
            if shared:
                return shared.value

    def _ask(
        self, mine: "Future[Token | _Failure | None]", ask: Callable[[], Token]
    ) -> Token | _Failure:
        private = sys.exception() is not None
        outcome: Token | _Failure | None = None
        try:
            outcome = ask()
        except Exception as error:  # noqa: BLE001 (each caller raises its own)
            outcome = _Failure(error, private)
        finally:
            with self._lock:
                self._token = outcome if isinstance(outcome, Token) else None
                self._waiting = None
            mine.set_result(outcome)
        return outcome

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
        shared = await asyncio.shield(task)
        if isinstance(shared, _Failure):
            raise shared.for_one_caller(asked=False)
        return shared.value

    def _forget_task(self, task: asyncio.Task[Token | _Failure]) -> None:
        with self._lock:
            # The next call may have started another one already.
            if self._tasks.get(task.get_loop()) is task:
                del self._tasks[task.get_loop()]

    async def _ask_async(self, ask: Callable[[], Awaitable[Token]]) -> Token | _Failure:
        try:
            token = await ask()
        except Exception as error:  # noqa: BLE001 (each caller raises its own)
            return _Failure(error)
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
