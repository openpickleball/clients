# SPDX-License-Identifier: Apache-2.0
"""No frame of this package holds a secret: some error trackers save every local.

The HTTP library's frames can hold what it was sending. They are in the traceback
of its own errors, which the client passes on whole, and the README says so.
"""

import base64
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any

import httpx2
import pytest

import openpickleball_client
from calls import Read, open_client, player_client
from fake_server import RATINGS, SECRET, Answer, FakeOpen, refusal
from openpickleball_client import OpenClient, OpenError

PACKAGE = str(Path(openpickleball_client.__file__).parent)
PLAYER_TOKEN = "made-up-player-token"
PASSWORD = "made-up-password"
BASIC = base64.b64encode(b"made-up-id:made-up+client+secret%3A+100%25%2B1").decode()
PRIVATE = (SECRET, "made-up+client+secret", BASIC, "made-up-token-", PLAYER_TOKEN, PASSWORD)


def chain(error: BaseException) -> list[BaseException]:
    """The error and every one behind it, suppressed ones too."""
    found: list[BaseException] = []
    waiting: list[BaseException | None] = [error]
    while waiting:
        current = waiting.pop()
        if current is not None and current not in found:
            found.append(current)
            waiting += [current.__cause__, current.__context__]
    return found


def own_frames(tb: TracebackType | None) -> TracebackType | None:
    """Skip this suite's own frames, which hold the made-up secrets on purpose."""
    while tb and "/tests/" in tb.tb_frame.f_code.co_filename:
        tb = tb.tb_next
    return tb


def saved_by_an_error_tracker(error: BaseException) -> str:
    """Every frame of an error the client raises, and its own frames of any other."""
    passed_on = isinstance(error, httpx2.HTTPError)
    saved: list[str] = []
    for one in chain(error):
        shown = traceback.TracebackException(
            type(one), one, own_frames(one.__traceback__), capture_locals=True
        )
        if passed_on:
            shown.stack[:] = [frame for frame in shown.stack if frame.filename.startswith(PACKAGE)]
            assert shown.stack or one is not error
        saved += [*shown.format(chain=False), repr(one.args), repr(vars(one))]
    return "\n".join(saved)


def assert_private(error: BaseException) -> None:
    saved = saved_by_an_error_tracker(error)
    for private in PRIVATE:
        assert private not in saved


def not_found(fake: FakeOpen) -> None:
    fake.api_answers = [refusal(404, "not_found")]


def two_401s(fake: FakeOpen) -> None:
    fake.api_answers = [refusal(401, "unauthorized"), refusal(401, "unauthorized")]


def odd_body(fake: FakeOpen) -> None:
    fake.api_answers = [Answer(200, b"<html>")]


def slow_api(fake: FakeOpen) -> None:
    fake.api_answers = [Answer(200, RATINGS, before=lambda: time.sleep(0.6))]


def token_error(fake: FakeOpen) -> None:
    fake.token_answers = [Answer(401, {"error": "invalid_client"})]


def unsendable_token(fake: FakeOpen) -> None:
    fake.token_answers = [fake.token("made-up-token-\n")]


def slow_token(fake: FakeOpen) -> None:
    fake.token_answers = [Answer(200, {}, before=lambda: time.sleep(0.6))]


Break = Callable[[FakeOpen], None]
API_FAILURES = [not_found, two_401s, odd_body, slow_api]
TOKEN_FAILURES = [token_error, unsendable_token, slow_token]


@pytest.mark.parametrize("break_it", [*API_FAILURES, *TOKEN_FAILURES])
def test_no_frame_holds_the_secret_or_a_token(
    fake_open: FakeOpen, read: Read, break_it: Break
) -> None:
    break_it(fake_open)

    with pytest.raises((OpenError, httpx2.TimeoutException)) as raised:
        read(open_client(fake_open, timeout_seconds=0.2))

    assert_private(raised.value)


@pytest.mark.parametrize("break_it", API_FAILURES)
def test_no_frame_holds_a_players_token(fake_open: FakeOpen, read: Read, break_it: Break) -> None:
    break_it(fake_open)

    with pytest.raises((OpenError, httpx2.TimeoutException)) as raised:
        read(player_client(fake_open, PLAYER_TOKEN, timeout_seconds=0.2))

    assert_private(raised.value)


def test_no_frame_holds_what_was_being_written(
    fake_open: FakeOpen, read: Read, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that fails comes while the header is being sent."""

    def write(self: object, buffer: bytes, timeout: float | None = None) -> None:
        raise httpx2.WriteTimeout("The write took too long.")

    async def write_async(self: object, buffer: bytes, timeout: float | None = None) -> None:
        raise httpx2.WriteTimeout("The write took too long.")

    monkeypatch.setattr("httpcore2._backends.sync.SyncStream.write", write)
    monkeypatch.setattr("httpcore2._backends.anyio.AnyIOStream.write", write_async)

    with pytest.raises(httpx2.WriteTimeout) as raised:
        read(open_client(fake_open))

    assert_private(raised.value)


CREDENTIALS = {"client_id": "a", "client_secret": SECRET, "scopes": ["ratings:read"]}


@pytest.mark.parametrize(
    "options",
    [
        CREDENTIALS | {"base_url": "http://api.example"},
        CREDENTIALS | {"base_url": f"https://someone:{PASSWORD}@api.example"},
        CREDENTIALS | {"base_url": f"https://someone:{PASSWORD}@api.example:port"},
        CREDENTIALS | {"max_wait_seconds": -1},
        CREDENTIALS | {"timeout_seconds": 0},
        CREDENTIALS | {"scopes": []},
        CREDENTIALS | {"client_id": None},
        CREDENTIALS | {"access_token": PLAYER_TOKEN},
        {"access_token": PLAYER_TOKEN, "base_url": "http://api.example"},
        {"access_token": f"{PLAYER_TOKEN}\n"},
        # No text with half a character in it can be sent.
        CREDENTIALS | {"client_secret": f"{SECRET}\ud800"},
        CREDENTIALS | {"client_secret": SECRET.encode()},
        {"access_token": PLAYER_TOKEN.encode()},
    ],
)
def test_no_frame_of_a_refused_option_holds_a_secret(options: dict[str, Any]) -> None:
    with pytest.raises(ValueError) as raised:  # noqa: PT011 (the messages differ by case)
        OpenClient(**options)

    assert_private(raised.value)


def test_no_attribute_of_the_client_shows_a_secret(fake_open: FakeOpen, read: Read) -> None:
    for client in (open_client(fake_open), player_client(fake_open, PLAYER_TOKEN)):
        read(client)
        shown = repr(client) + repr(vars(client)) + repr(vars(client._tokens))
        for private in PRIVATE:
            assert private not in shown
