# SPDX-License-Identifier: Apache-2.0
"""The client the generated calls send through."""

import asyncio
import ipaddress
import math
import sys
import threading
import time
from collections.abc import AsyncGenerator, Iterable
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

import httpx2

from . import _tokens
from ._errors import OpenError, OpenRateLimitError, error_from
from ._secrets import Secret, basic_secret, token_secret
from ._tokens import Credentials, Token, TokenStore
from ._version import __version__

DEFAULT_BASE_URL = "https://api.openpb.org"
USER_AGENT = f"openpickleball-client-python/{__version__}"

_sleep = time.sleep
_sleep_async = asyncio.sleep


class OpenClient:
    """A connection to OPEN, with your application's or a player's token.

    Give ``client_id``, ``client_secret``, and ``scopes``, and the client gets
    and replaces its own token. Or give ``access_token``, a player's token from
    Log in with OPEN: the client never replaces that one, so refresh it
    yourself.

    ``max_wait_seconds`` is the longest wait after a 429 the client does for
    you, once for each call. ``timeout_seconds`` is the HTTP library's limit on
    each step of a request: connecting, sending, and waiting for data.

    One client can serve many threads, or many asyncio tasks. Use ``with`` or
    ``async with``, or ``close()`` and ``aclose()``, to close its connections.
    """

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        scopes: Iterable[str] | None = None,
        access_token: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        max_wait_seconds: float = 60.0,
        timeout_seconds: float = 30.0,
    ) -> None:
        # Wrapped and dropped before anything below can raise: this frame's
        # locals would be in the traceback. A base URL can hold a password.
        given_secret, given_token = client_secret is not None, access_token is not None
        basic = basic_secret(client_id, client_secret)
        self._access_token = token_secret(access_token)
        url = Secret(base_url) if isinstance(base_url, str) else None
        del client_secret, access_token, base_url
        if given_token:
            if client_id is not None or given_secret or scopes is not None:
                raise ValueError("Give access_token, or a client ID, secret, and scopes, not both.")
            if self._access_token is None:
                raise ValueError("access_token is empty or holds something no header can carry.")
            self._credentials = None
        else:
            if not client_id or not given_secret:
                raise ValueError("Give client_id, client_secret, and scopes, or access_token.")
            self._credentials = _credentials(basic, scopes)
        self._base_url = _checked_base_url(url)
        if not max_wait_seconds >= 0:
            raise ValueError("max_wait_seconds must be 0 or more.")
        if not (timeout_seconds > 0 and math.isfinite(timeout_seconds)):
            raise ValueError("timeout_seconds must be more than 0.")
        self._max_wait = max_wait_seconds
        self._timeout = timeout_seconds
        self._tokens = TokenStore()
        self._lock = threading.Lock()
        self._http: httpx2.Client | None = None
        # An async connection belongs to the event loop that opened it.
        self._async_http: dict[asyncio.AbstractEventLoop, _OpenHttp] = {}

    def __repr__(self) -> str:
        # A traceback shows a client whose options were refused, with no URL yet.
        return f"OpenClient(base_url={str(getattr(self, '_base_url', ''))!r})"

    def close(self) -> None:
        """Close the connections of the sync calls."""
        with self._lock:
            http, self._http = self._http, None
        if http:
            http.close()

    async def aclose(self) -> None:
        """Close the connections this event loop's async calls opened."""
        with self._lock:
            opened = self._async_http.pop(asyncio.get_running_loop(), None)
        if opened:
            await opened.keeper.aclose()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    # The generated calls use the two methods below. They are not public.

    def _request(self, **request: Any) -> httpx2.Response:
        attempts = _Attempts(self._max_wait, can_renew=self._credentials is not None)
        while True:
            try:
                return self._send_once(request, attempts)
            except OpenError as error:
                failure = error
            wait = attempts.wait_after(failure)
            if wait is None:
                raise failure
            if wait:
                _sleep(wait)

    async def _request_async(self, **request: Any) -> httpx2.Response:
        attempts = _Attempts(self._max_wait, can_renew=self._credentials is not None)
        while True:
            try:
                return await self._send_once_async(request, attempts)
            except OpenError as error:
                failure = error
            wait = attempts.wait_after(failure)
            if wait is None:
                raise failure
            if wait:
                await _sleep_async(wait)

    def _send_once(self, request: dict[str, Any], attempts: "_Attempts") -> httpx2.Response:
        http = self._sync_client()
        attempts.sent_with = None
        token = self._access_token or self._tokens.get(
            attempts.rejected, lambda: self._ask_for_token(http)
        )
        attempts.sent_with = token
        return _checked(_send(http, self._built(http, request, token)))

    async def _send_once_async(
        self, request: dict[str, Any], attempts: "_Attempts"
    ) -> httpx2.Response:
        http = await self._async_client()
        attempts.sent_with = None
        token = self._access_token or await self._tokens.get_async(
            attempts.rejected, lambda: self._ask_for_token_async(http)
        )
        attempts.sent_with = token
        return _checked(await _send_async(http, self._built(http, request, token)))

    def _ask_for_token(self, http: httpx2.Client) -> Token:
        request, asked_at = self._token_request(http), _tokens.now()
        return Token.from_response(_send(http, request), asked_at)

    async def _ask_for_token_async(self, http: httpx2.AsyncClient) -> Token:
        request, asked_at = self._token_request(http), _tokens.now()
        return Token.from_response(await _send_async(http, request), asked_at)

    def _token_request(self, http: httpx2.Client | httpx2.AsyncClient) -> httpx2.Request:
        if self._credentials is None:
            raise RuntimeError("A player's access token is never replaced.")
        form = self._credentials.form()
        request = http.build_request("POST", "/oauth/token/", data=form)
        request.headers["Authorization"] = f"Basic {self._credentials.basic.reveal()}"
        return request

    def _built(
        self, http: httpx2.Client | httpx2.AsyncClient, request: dict[str, Any], token: Secret
    ) -> httpx2.Request:
        built = http.build_request(**request)
        if _origin(built.url) != _origin(self._base_url):
            raise ValueError("A request must stay on the base URL's origin.")
        built.headers["Authorization"] = f"Bearer {token.reveal()}"
        return built

    def _sync_client(self) -> httpx2.Client:
        with self._lock:
            if self._http is None:
                self._http = httpx2.Client(**self._http_options())
            return self._http

    async def _async_client(self) -> httpx2.AsyncClient:
        loop = asyncio.get_running_loop()
        opened = self._async_http.get(loop)
        if opened is None:
            keeper = self._keep_open(loop)
            http = await anext(keeper)
            with self._lock:
                # Open connections hold their loop, so let go of the closed ones.
                for other in [other for other in self._async_http if other.is_closed()]:
                    del self._async_http[other]
                opened = self._async_http[loop] = _OpenHttp(http, keeper)
        return opened.http

    async def _keep_open(
        self, loop: asyncio.AbstractEventLoop
    ) -> AsyncGenerator[httpx2.AsyncClient]:
        """Hold one loop's connections until aclose(), or until the loop ends.

        asyncio.run closes every generator the loop still has, and so these
        connections too when nobody closed the client. Nothing here waits
        before the yield, so two tasks cannot both open one.
        """
        http = httpx2.AsyncClient(**self._http_options())
        try:
            yield http
        finally:
            with self._lock:
                self._async_http.pop(loop, None)
            await http.aclose()

    def _http_options(self) -> dict[str, Any]:
        return {
            "base_url": self._base_url,
            "headers": {"User-Agent": USER_AGENT, "Accept": "application/json"},
            "timeout": self._timeout,
            # A redirect could take the secret or the token somewhere else.
            "follow_redirects": False,
            # Plain http is for this machine only, where a proxy from the
            # environment would read the secret.
            "trust_env": self._base_url.scheme == "https",
        }


@dataclass(frozen=True)
class _OpenHttp:
    """An event loop's connections, and the generator that closes them."""

    http: httpx2.AsyncClient
    keeper: AsyncGenerator[httpx2.AsyncClient]


@dataclass
class _Attempts:
    """What one call may still do: one new token, and one wait."""

    max_wait: float
    can_renew: bool
    waited: bool = False
    rejected: Secret | None = None
    sent_with: Secret | None = None

    def wait_after(self, error: OpenError) -> float | None:
        """Seconds to wait before the request is sent again, or None to give up."""
        if isinstance(error, OpenRateLimitError):
            if self.waited or error.retry_after is None or error.retry_after > self.max_wait:
                return None
            self.waited = True
            return error.retry_after
        # No token was sent when the token endpoint itself answered 401.
        if error.status == 401 and self.can_renew and self.sent_with and not self.rejected:
            self.rejected = self.sent_with
            return 0
        return None


def _checked(response: httpx2.Response) -> httpx2.Response:
    if not response.is_success:
        raise error_from(response)
    return response


def _send(http: httpx2.Client, request: httpx2.Request) -> httpx2.Response:
    handled = sys.exception()
    try:
        return http.send(request)
    except BaseException as error:
        _forget_frames(error, handled)
        raise
    finally:
        _forget_credentials(request)


async def _send_async(http: httpx2.AsyncClient, request: httpx2.Request) -> httpx2.Response:
    handled = sys.exception()
    try:
        return await http.send(request)
    except BaseException as error:
        _forget_frames(error, handled)
        raise
    finally:
        _forget_credentials(request)


def _forget_credentials(request: httpx2.Request) -> None:
    """The HTTP library's errors carry the request, so take the secret off it."""
    request.headers.pop("Authorization", None)


def _forget_frames(error: BaseException, handled: BaseException | None) -> None:
    """Drop the HTTP library's frames: their locals hold the bytes it was writing.

    The errors and their messages stay, so the reason is not lost. Python links
    these errors to the one the platform was handling when it called. That one,
    and every error behind it, is the platform's, so the walk stops there. An
    error can be behind itself, so each one is done once.
    """
    seen = {id(handled)}
    waiting: list[BaseException | None] = [error]
    while waiting:
        current = waiting.pop()
        if current is not None and id(current) not in seen:
            seen.add(id(current))
            current.__traceback__ = None
            waiting += [current.__cause__, current.__context__]


def _origin(url: httpx2.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host, url.port


def _credentials(basic: Secret | None, scopes: Iterable[str] | None) -> Credentials:
    if basic is None:
        raise ValueError(
            "client_id and client_secret must be text that can be sent, and not empty."
        )
    if isinstance(scopes, str):
        raise ValueError('scopes must be a list, such as ["ratings:read"].')  # noqa: TRY004
    named = tuple(scopes or ())
    if not named:
        raise ValueError("Name at least one scope: OPEN has no default scopes.")
    return Credentials(basic, named)


def _checked_base_url(base_url: Secret | None) -> httpx2.URL:
    # No message repeats the URL, which could hold a password.
    url = _parsed_url(base_url) if base_url else None
    if url is None:
        raise ValueError("base_url is not a URL.")
    if url.userinfo or url.query or url.fragment:
        # Its repr hides a password, but not a user name or a query.
        del url
        raise ValueError("base_url must have no user name, password, query, or fragment.")
    secure = url.scheme == "https" or (url.scheme == "http" and _is_this_machine(url.host))
    if not secure or not url.host:
        raise ValueError("base_url must start with https://, except on this machine.")
    return url


def _parsed_url(base_url: Secret) -> httpx2.URL | None:
    try:
        return httpx2.URL(base_url.reveal().rstrip("/"))
    except httpx2.InvalidURL:
        return None


def _is_this_machine(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
