# SPDX-License-Identifier: Apache-2.0
"""The errors a call raises, and how they are read from an answer.

Nothing here keeps the request, the raw body, or the HTTP library's response:
an error ends up in logs, and those could hold a token.
"""

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx2

# A longer number is no wait anyone means, and Python refuses to read a very long one.
_SECONDS = re.compile(r"[0-9]{1,9}")

Answer = TypeVar("Answer")


@dataclass(frozen=True)
class OpenFieldError:
    """One invalid input: where it is, what kind of error, and a message."""

    field: str
    code: str
    message: str
    # The earlier match's OPEN Code, on a duplicate you may know about.
    existing_code: str | None = None


class OpenError(Exception):
    """OPEN refused the request, or answered something this client cannot read.

    ``code`` is stable, so compare it, not ``message``. It is None when the
    answer had no OPEN error in it, such as a proxy's error page. A code newer
    than this client is kept as it is.
    """

    def __init__(
        self, status: int, code: str | None, message: str, errors: list[OpenFieldError]
    ) -> None:
        super().__init__(status, code, message, errors)
        self.status = status
        self.code = code
        self.message = message
        self.errors = errors

    def __str__(self) -> str:
        label = f"{self.status} {self.code}" if self.code else str(self.status)
        details = "; ".join(f"{error.field}: {error.message}" for error in self.errors)
        return f"{label}: {self.message}" + (f" ({details})" if details else "")


class OpenRateLimitError(OpenError):
    """Too many requests (429), after the one wait the client does for you.

    ``retry_after`` is the number of seconds to wait, or None when OPEN did
    not say.
    """

    def __init__(
        self,
        status: int,
        code: str | None,
        message: str,
        errors: list[OpenFieldError],
        retry_after: int | None,
    ) -> None:
        super().__init__(status, code, message, errors)
        # Exception is rebuilt from its args when it is pickled or copied.
        self.args = (status, code, message, errors, retry_after)
        self.retry_after = retry_after


def error_from(response: httpx2.Response) -> OpenError:
    """Read an API error, an OAuth error, or an answer with neither."""
    try:
        body = response.json()
    except (RecursionError, ValueError):
        body = None
    if not isinstance(body, dict):
        body = {}
    # The token endpoint's own errors have OAuth's names (RFC 6749, section 5.2).
    code = _text(body.get("code")) or _text(body.get("error"))
    message = (
        _text(body.get("message"))
        or _text(body.get("error_description"))
        or f"OPEN answered {response.status_code} with no error message."
    )
    errors = _field_errors(body.get("errors"))
    if response.status_code == 429:
        return OpenRateLimitError(429, code, message, errors, _retry_after(response))
    return OpenError(response.status_code, code, message, errors)


def unexpected_answer(response: httpx2.Response) -> OpenError:
    """The error for a success answer that is not one the API documents."""
    message = f"OPEN answered {response.status_code} with a body this client cannot read."
    return OpenError(response.status_code, None, message, [])


def broken_answer(request: httpx2.Request) -> httpx2.RemoteProtocolError:
    """The error in place of one from the HTTP library that can quote the answer.

    Raise it outside the except block, so that Python does not link the other.
    """
    message = "OPEN's answer broke off or was not valid HTTP."
    return httpx2.RemoteProtocolError(message, request=request)


def copy_for_one_caller(error: Exception, *, with_cause: bool) -> Exception:
    """The failure of a shared request, as an error that only one caller raises.

    Python writes the caller's traceback and context on an error it raises, so
    one error for all would mix up what the callers were doing.
    """
    own = copy.copy(error)
    if isinstance(own, OpenError):
        own.errors = [*own.errors]
    # These two are the client's own, and have nothing more to tell.
    if with_cause and not isinstance(error, OpenError | httpx2.RemoteProtocolError):
        own.__cause__ = error
    return own


def read_json(response: httpx2.Response) -> Any:
    """Read a success answer's body, which a proxy may have replaced."""
    try:
        return response.json()
    except (RecursionError, ValueError):
        pass
    raise unexpected_answer(response)


def read_list(response: httpx2.Response) -> list[Any]:
    """Read a list. An empty object would otherwise pass for an empty one."""
    items = read_json(response)
    if isinstance(items, list):
        return items
    raise unexpected_answer(response)


def read_answer(response: httpx2.Response, read: Callable[[httpx2.Response], Answer]) -> Answer:
    """Read a success answer, and raise OpenError when its JSON does not fit."""
    try:
        return read(response)
    except (ArithmeticError, AttributeError, LookupError, RecursionError, TypeError, ValueError):
        # What the generated types raise on JSON of another shape.
        pass
    # Raised here, so that the reason, which holds the body, does not come along.
    raise unexpected_answer(response)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _field_errors(value: object) -> list[OpenFieldError]:
    errors: list[OpenFieldError] = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        field, code, message = item.get("field"), item.get("code"), item.get("message")
        if isinstance(field, str) and isinstance(code, str) and isinstance(message, str):
            errors.append(OpenFieldError(field, code, message, _text(item.get("existing_code"))))
    return errors


def _retry_after(response: httpx2.Response) -> int | None:
    value = response.headers.get("Retry-After", "").strip()
    return int(value) if _SECONDS.fullmatch(value) else None
