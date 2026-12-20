# SPDX-License-Identifier: Apache-2.0
"""A call made while the platform handles an error of its own leaves that error alone."""

import asyncio
import time
import traceback
from collections.abc import Awaitable, Callable

import httpx2
import pytest

from calls import CODE, open_client, player_client
from fake_server import RATINGS, Answer, FakeOpen
from openpickleball_client import OpenClient
from openpickleball_client.api.partner import get_partner_player_ratings

SyncCall = Callable[[], object]
AsyncCall = Callable[[], Awaitable[object]]
Failed = (httpx2.TransportError, TimeoutError)


def find_club() -> None:
    raise ValueError("made-up club")


def find_player() -> None:
    raise KeyError("made-up player")


def handle(call: SyncCall, *, swallow: bool) -> None:
    """Handle two errors, one inside the other, and call OPEN on the way."""
    try:
        find_club()
    except ValueError:
        try:
            find_player()
        except KeyError:
            try:
                call()
            except Failed:
                if not swallow:
                    raise
            raise


async def handle_async(call: AsyncCall, *, swallow: bool) -> None:
    try:
        find_club()
    except ValueError:
        try:
            find_player()
        except KeyError:
            try:
                await call()
            except Failed:
                if not swallow:
                    raise
            raise


def functions(error: BaseException) -> list[str]:
    return [frame.name for frame in traceback.extract_tb(error.__traceback__)]


def assert_both_kept(player: BaseException | None) -> None:
    assert isinstance(player, KeyError)
    assert functions(player)[-1] == "find_player"
    club = player.__context__
    assert isinstance(club, ValueError)
    assert functions(club)[-1] == "find_club"


def assert_library_dropped_and_both_kept(error: BaseException) -> None:
    """Walk from the client's error to the platform's, which begins at the KeyError."""
    current: BaseException | None = error
    while current is not None and not isinstance(current, KeyError):
        files = [frame.filename for frame in traceback.extract_tb(current.__traceback__)]
        assert not [file for file in files if "httpx2" in file or "httpcore2" in file]
        current = current.__context__
    # A cancel comes from the event loop, and Python links no other error to it.
    if current is not None:
        assert_both_kept(current)


@pytest.fixture(params=["own token", "player token"])
def broken(request: pytest.FixtureRequest) -> OpenClient:
    """A client whose connection is refused, for the token or for the call."""
    gone = FakeOpen()
    gone.close()
    return open_client(gone) if request.param == "own token" else player_client(gone)


def test_a_refused_connection_leaves_the_callers_errors(broken: OpenClient) -> None:
    def call() -> None:
        get_partner_player_ratings.sync(CODE, client=broken)

    with broken:
        with pytest.raises(KeyError) as swallowed:
            handle(call, swallow=True)
        with pytest.raises(httpx2.ConnectError) as raised:
            handle(call, swallow=False)

    assert_both_kept(swallowed.value)
    assert_library_dropped_and_both_kept(raised.value)


def test_an_async_refused_connection_leaves_the_callers_errors(broken: OpenClient) -> None:
    async def call() -> None:
        async with broken:
            await get_partner_player_ratings.asyncio(CODE, client=broken)

    with pytest.raises(KeyError) as swallowed:
        asyncio.run(handle_async(call, swallow=True))
    with pytest.raises(httpx2.ConnectError) as raised:
        asyncio.run(handle_async(call, swallow=False))

    assert_both_kept(swallowed.value)
    assert_library_dropped_and_both_kept(raised.value)


def slow(fake: FakeOpen) -> OpenClient:
    fake.api_answers = [Answer(200, RATINGS, before=lambda: time.sleep(0.6)) for _ in range(2)]
    return player_client(fake, timeout_seconds=0.1)


def test_a_timeout_leaves_the_callers_errors(fake_open: FakeOpen) -> None:
    with slow(fake_open) as client:

        def call() -> None:
            get_partner_player_ratings.sync(CODE, client=client)

        with pytest.raises(KeyError) as swallowed:
            handle(call, swallow=True)
        with pytest.raises(httpx2.ReadTimeout) as raised:
            handle(call, swallow=False)

    assert_both_kept(swallowed.value)
    assert_library_dropped_and_both_kept(raised.value)


@pytest.mark.parametrize("limit", [0.05, 5.0], ids=["cancelled", "timed out"])
def test_an_async_call_that_is_ended_leaves_the_callers_errors(
    fake_open: FakeOpen, limit: float
) -> None:
    client = slow(fake_open)

    async def call() -> None:
        async with client, asyncio.timeout(limit):
            await get_partner_player_ratings.asyncio(CODE, client=client)

    with pytest.raises(KeyError) as swallowed:
        asyncio.run(handle_async(call, swallow=True))
    with pytest.raises(Failed) as raised:
        asyncio.run(handle_async(call, swallow=False))

    assert_both_kept(swallowed.value)
    assert_library_dropped_and_both_kept(raised.value)
