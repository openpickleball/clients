# SPDX-License-Identifier: Apache-2.0
"""An answer that is not valid HTTP can hold a token, and the library's errors quote it."""

import gzip
import traceback

import httpx2
import pytest

from calls import Read, open_client, player_client
from fake_server import Answer, FakeOpen
from openpickleball_client import OpenError
from tracebacks import chain, own_frames

PRIVATE = "made-up-private"
BODY = b'{"access_token":"made-up-private","expires_in":600,"secret":"made-up-private"}'
HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
ANSWERS = {
    "not in chunks": HEAD + b"Transfer-Encoding: chunked\r\n\r\n" + BODY + b"\r\n",
    "cut short": HEAD + b"Content-Length: 500\r\n\r\n" + BODY,
    "not a header": HEAD + b"made-up-private\r\n\r\n",
    "not compressed": HEAD
    + b"Content-Encoding: gzip\r\nContent-Length: %d\r\n\r\n" % len(BODY)
    + BODY,
    "compressed badly": HEAD
    + b"Content-Encoding: gzip\r\nConnection: close\r\n\r\n"
    + gzip.compress(BODY)[:-8]
    + b"made-up-private",
}


def everything_saved(error: BaseException) -> str:
    saved: list[str] = []
    for one in chain(error):
        shown = traceback.TracebackException(
            type(one), one, own_frames(one.__traceback__), capture_locals=True
        )
        saved += [*shown.format(chain=False), repr(one.args), repr(vars(one))]
    return "\n".join(saved)


@pytest.mark.parametrize("raw", ANSWERS.values(), ids=ANSWERS)
@pytest.mark.parametrize("asked", ["token", "call"])
def test_a_broken_answer_is_not_quoted(
    fake_open: FakeOpen, read: Read, asked: str, raw: bytes
) -> None:
    if asked == "token":
        fake_open.token_answers = [Answer(raw=raw)]
        client = open_client(fake_open)
    else:
        fake_open.api_answers = [Answer(raw=raw)]
        client = player_client(fake_open)

    with pytest.raises(httpx2.TransportError) as raised:
        read(client)

    assert type(raised.value) is httpx2.RemoteProtocolError
    assert str(raised.value) == "OPEN's answer broke off or was not valid HTTP."
    assert chain(raised.value) == [raised.value]
    assert PRIVATE not in everything_saved(raised.value)


def test_a_broken_answer_keeps_the_callers_error(fake_open: FakeOpen, read: Read) -> None:
    fake_open.token_answers = [Answer(raw=ANSWERS["not in chunks"])]
    handled = KeyError("made-up player")

    def call_while_handling() -> None:
        try:
            raise handled
        except KeyError:
            read(open_client(fake_open))

    with pytest.raises(httpx2.RemoteProtocolError) as raised:
        call_while_handling()

    # Both ways: the event loop of asyncio.run starts inside the handler.
    assert chain(raised.value) == [raised.value, handled]


@pytest.mark.parametrize(
    "lifetime", ["1" + "0" * 400, "1e400", "NaN", "Infinity", '"soon"', "true"]
)
def test_a_token_with_an_unusable_lifetime_is_not_read(
    fake_open: FakeOpen, read: Read, lifetime: str
) -> None:
    body = f'{{"access_token":"{PRIVATE}","expires_in":{lifetime}}}'
    fake_open.token_answers = [Answer(200, body.encode())]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert (raised.value.status, raised.value.code) == (200, None)
    assert chain(raised.value) == [raised.value]
    assert PRIVATE not in everything_saved(raised.value)
