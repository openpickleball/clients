# SPDX-License-Identifier: Apache-2.0
"""Keeps the client secret and the tokens out of logs and tracebacks.

Some error trackers save the repr of every local of every frame of a traceback.
So a secret is wrapped the moment it enters, and read again only inside the
expression that writes it into a header. This covers the package's own frames.
The HTTP library's can hold what it sends, and the README says what to do about it.
"""

import base64
import re
from urllib.parse import quote_plus

# What an Authorization header can carry. Checked here, since the HTTP
# library's own error would show the token.
_SENDABLE = re.compile(r"[\x21-\x7e]+")


class Secret:
    """A text that shows itself only to who asks for it by name."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(hidden)"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        return self._value == other._value

    def __hash__(self) -> int:
        return hash(self._value)


def token_secret(value: object) -> Secret | None:
    """Wrap a token, or return None when no header can carry it."""
    if isinstance(value, str) and _SENDABLE.fullmatch(value):
        return Secret(value)
    return None


def basic_secret(client_id: object, client_secret: object) -> Secret | None:
    """Wrap what HTTP Basic sends, or return None when it cannot be written.

    It never raises: this frame, and the error itself, would hold the secret.
    """
    if not isinstance(client_id, str) or not isinstance(client_secret, str):
        return None
    if not client_id or not client_secret:
        return None
    try:
        # RFC 6749, section 2.3.1: form-encode both before HTTP Basic.
        pair = f"{quote_plus(client_id)}:{quote_plus(client_secret)}"
    except UnicodeEncodeError:
        return None
    return Secret(base64.b64encode(pair.encode("ascii")).decode("ascii"))
