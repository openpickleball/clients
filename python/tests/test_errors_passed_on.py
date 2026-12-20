# SPDX-License-Identifier: Apache-2.0
"""What the client passes on stays whole: the platform's errors and the HTTP library's."""

import asyncio
import time
import traceback

import httpcore2
import httpx2
import pytest

from calls import CODE, Read, open_client, player_client
from fake_server import RATINGS, Answer, FakeOpen
from openpickleball_client import OpenClient
from openpickleball_client.api.partner import get_partner_player_ratings


def find_club() -> None:
    raise ValueError("made-up club")


def functions(error: BaseException) -> list[str]:
    return [frame.name for frame in traceback.extract_tb(error.__traceback__)]


def files(error: BaseException) -> str:
    return "\n".join(frame.filename for frame in traceback.extract_tb(error.__traceback__))


def slow(fake: FakeOpen, timeout_seconds: float) -> OpenClient:
    fake.api_answers = [Answer(200, RATINGS, before=lambda: time.sleep(0.6))]
    return player_client(fake, timeout_seconds=timeout_seconds)


async def call(client: OpenClient) -> None:
    async with client:
        await get_partner_player_ratings.asyncio(CODE, client=client)


def test_an_error_beside_a_waiting_call_keeps_its_traceback(fake_open: FakeOpen) -> None:
    """The event loop ends the waiting call while it passes the platform's error on."""
    client = slow(fake_open, timeout_seconds=5)

    async def main() -> None:
        waiting = asyncio.create_task(call(client))
        await asyncio.sleep(0.1)
        find_club()
        await waiting

    with pytest.raises(ValueError, match="made-up club") as raised:
        asyncio.run(main())

    assert functions(raised.value)[-2:] == ["main", "find_club"]


@pytest.mark.parametrize("ending", ["cancelled", "timed out"])
def test_an_error_handled_while_a_call_goes_on_keeps_its_traceback(
    fake_open: FakeOpen, ending: str
) -> None:
    """The call starts before the platform's error, and ends while it is handled."""
    client = slow(fake_open, timeout_seconds=0.2 if ending == "timed out" else 5)

    with asyncio.Runner() as runner:
        loop = runner.get_loop()
        waiting = loop.create_task(call(client))
        runner.run(asyncio.sleep(0.1))
        try:
            find_club()
        except ValueError as error:
            if ending == "cancelled":
                waiting.cancel()
            with pytest.raises((httpx2.ReadTimeout, asyncio.CancelledError)) as raised:
                loop.run_until_complete(waiting)
            kept = error

    assert isinstance(raised.value, httpx2.ReadTimeout) == (ending == "timed out")
    assert functions(kept)[-1] == "find_club"


def test_a_refused_connection_keeps_the_librarys_details(read: Read) -> None:
    gone = FakeOpen()
    gone.close()

    with pytest.raises(httpx2.ConnectError) as raised:
        read(open_client(gone))

    cause = raised.value.__cause__
    assert "httpx2" in files(raised.value)
    assert isinstance(cause, httpcore2.ConnectError)
    assert raised.value.__context__ is cause
    assert "httpcore2" in files(cause)
    assert isinstance(cause.__context__, OSError)
    assert functions(cause.__context__)


def test_a_timeout_keeps_the_librarys_details(fake_open: FakeOpen, read: Read) -> None:
    with pytest.raises(httpx2.ReadTimeout) as raised:
        read(slow(fake_open, timeout_seconds=0.1))

    cause = raised.value.__cause__
    assert "httpx2" in files(raised.value)
    assert isinstance(cause, httpcore2.ReadTimeout)
    assert raised.value.__context__ is cause
    assert "httpcore2" in files(cause)
    assert isinstance(cause.__context__, TimeoutError)
    assert functions(cause.__context__)
