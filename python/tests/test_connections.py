# SPDX-License-Identifier: Apache-2.0
"""What the client holds open between calls, and where its connections go."""

import asyncio
import gc
import weakref

import pytest

from calls import CODE, Read, open_client
from fake_server import FakeOpen
from openpickleball_client import OpenClient
from openpickleball_client.api.partner import get_partner_player_ratings


async def read_without_closing(client: OpenClient) -> "weakref.ref[asyncio.AbstractEventLoop]":
    await get_partner_player_ratings.asyncio(CODE, client=client)
    return weakref.ref(asyncio.get_running_loop())


def test_keeps_no_finished_event_loop_alive(fake_open: FakeOpen) -> None:
    client = open_client(fake_open)

    # Each run asks for a token again, so both the token's task and the
    # connections belong to its loop. Nothing closes the client in between.
    loops = []
    for _ in range(3):
        client._tokens._token = None
        loops.append(asyncio.run(read_without_closing(client)))
    gc.collect()

    assert len(fake_open.token_requests) == 3
    assert [loop() for loop in loops] == [None, None, None]


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
@pytest.mark.filterwarnings("ignore::ResourceWarning")
def test_lets_go_of_a_loop_that_was_only_closed(fake_open: FakeOpen) -> None:
    """Unlike asyncio.run, a bare close tells nobody, so the next call looks."""
    client = open_client(fake_open)
    loop = asyncio.new_event_loop()
    closed = loop.run_until_complete(read_without_closing(client))
    loop.close()
    del loop

    asyncio.run(read_without_closing(client))
    gc.collect()

    assert closed() is None


@pytest.mark.parametrize("name", ["http_proxy", "HTTP_PROXY", "all_proxy"])
def test_this_machines_requests_go_through_no_proxy(
    fake_open: FakeOpen, read: Read, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A proxy would read the secret: plain http is for this machine only."""
    proxy = FakeOpen()
    try:
        for other in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(other, raising=False)
        monkeypatch.setenv(name, proxy.base_url)
        read(open_client(fake_open))
    finally:
        proxy.close()

    assert proxy.received == []
    assert len(fake_open.received) == 2
