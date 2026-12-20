# SPDX-License-Identifier: Apache-2.0
"""The client the generated calls send through."""

import asyncio
import ipaddress
import math
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self
from weakref import WeakKeyDictionary

import httpx2

from . import _tokens
from ._errors import OpenError, OpenRateLimitError, error_from
from ._tokens import Credentials, Token, TokenStore, is_sendable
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
        self._credentials = _credentials(client_id, client_secret, scopes, access_token)
        self._access_token = access_token
        self._base_url = _checked_base_url(base_url)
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
        self._async_http: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx2.AsyncClient] = (
            WeakKeyDictionary()
        )

    def __repr__(self) -> str:
        return f"OpenClient(base_url={str(self._base_url)!r})"

    def close(self) -> None:
        """Close the connections of the sync calls."""
        with self._lock:
            http, self._http = self._http, None
        if http:
            http.close()

    async def aclose(self) -> None:
        """Close the connections this event loop's async calls opened."""
        with self._lock:
            http = self._async_http.pop(asyncio.get_running_loop(), None)
        if http:
            await http.aclose()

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
        built = self._built(http, request, token)
        try:
            response = http.send(built)
        finally:
            _forget_credentials(built)
        return _checked(response)

    async def _send_once_async(
        self, request: dict[str, Any], attempts: "_Attempts"
    ) -> httpx2.Response:
        http = self._async_client()
        attempts.sent_with = None
        token = self._access_token or await self._tokens.get_async(
            attempts.rejected, lambda: self._ask_for_token_async(http)
        )
        attempts.sent_with = token
        built = self._built(http, request, token)
        try:
            response = await http.send(built)
        finally:
            _forget_credentials(built)
        return _checked(response)

    def _ask_for_token(self, http: httpx2.Client) -> Token:
        request, asked_at = self._token_request(http), _tokens.now()
        try:
            response = http.send(request)
        finally:
            _forget_credentials(request)
        return Token.from_response(response, asked_at)

    async def _ask_for_token_async(self, http: httpx2.AsyncClient) -> Token:
        request, asked_at = self._token_request(http), _tokens.now()
        try:
            response = await http.send(request)
        finally:
            _forget_credentials(request)
        return Token.from_response(response, asked_at)

    def _token_request(self, http: httpx2.Client | httpx2.AsyncClient) -> httpx2.Request:
        if self._credentials is None:
            raise RuntimeError("A player's access token is never replaced.")
        headers, form = self._credentials.token_request()
        return http.build_request("POST", "/oauth/token/", headers=headers, data=form)

    def _built(
        self, http: httpx2.Client | httpx2.AsyncClient, request: dict[str, Any], token: str
    ) -> httpx2.Request:
        built = http.build_request(**request)
        if _origin(built.url) != _origin(self._base_url):
            raise ValueError("A request must stay on the base URL's origin.")
        built.headers["Authorization"] = f"Bearer {token}"
        return built

    def _sync_client(self) -> httpx2.Client:
        with self._lock:
            if self._http is None:
                self._http = httpx2.Client(**self._http_options())
            return self._http

    def _async_client(self) -> httpx2.AsyncClient:
        loop = asyncio.get_running_loop()
        with self._lock:
            http = self._async_http.get(loop)
            if http is None:
                http = self._async_http[loop] = httpx2.AsyncClient(**self._http_options())
            return http

    def _http_options(self) -> dict[str, Any]:
        return {
            "base_url": self._base_url,
            "headers": {"User-Agent": USER_AGENT, "Accept": "application/json"},
            "timeout": self._timeout,
            # A redirect could take the secret or the token somewhere else.
            "follow_redirects": False,
        }


@dataclass
class _Attempts:
    """What one call may still do: one new token, and one wait."""

    max_wait: float
    can_renew: bool
    waited: bool = False
    rejected: str | None = None
    sent_with: str | None = None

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


def _forget_credentials(request: httpx2.Request) -> None:
    """The HTTP library's errors carry the request, so take the secret off it."""
    request.headers.pop("Authorization", None)


def _origin(url: httpx2.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host, url.port


def _credentials(
    client_id: str | None,
    client_secret: str | None,
    scopes: Iterable[str] | None,
    access_token: str | None,
) -> Credentials | None:
    if access_token is not None:
        if client_id is not None or client_secret is not None or scopes is not None:
            raise ValueError("Give access_token, or a client ID, secret, and scopes, not both.")
        if not is_sendable(access_token):
            raise ValueError("access_token is empty or holds a space, a line break, or other text.")
        return None
    if not client_id or not client_secret:
        raise ValueError("Give client_id, client_secret, and scopes, or access_token.")
    if isinstance(scopes, str):
        raise ValueError('scopes must be a list, such as ["ratings:read"].')  # noqa: TRY004
    named = tuple(scopes or ())
    if not named:
        raise ValueError("Name at least one scope: OPEN has no default scopes.")
    return Credentials(client_id, client_secret, named)


def _checked_base_url(base_url: str) -> httpx2.URL:
    # No message repeats the URL, which could hold a password.
    try:
        url = httpx2.URL(base_url.rstrip("/"))
    except httpx2.InvalidURL:
        raise ValueError("base_url is not a URL.") from None
    if url.userinfo or url.query or url.fragment:
        raise ValueError("base_url must have no user name, password, query, or fragment.")
    secure = url.scheme == "https" or (url.scheme == "http" and _is_this_machine(url.host))
    if not secure or not url.host:
        raise ValueError("base_url must start with https://, except on this machine.")
    return url


def _is_this_machine(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
