# SPDX-License-Identifier: Apache-2.0
"""Callers that share a token request each get an error of their own."""

import asyncio
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import httpcore2
import httpx2
import pytest

from calls import CODE, open_client
from fake_server import Answer, FakeOpen
from openpickleball_client import OpenClient, OpenError, OpenRateLimitError
from openpickleball_client.api.partner import get_partner_player_ratings
from tracebacks import chain

BROKEN = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nmade-up\r\n"


def functions(error: BaseException) -> list[str]:
    return [frame.name for frame in traceback.extract_tb(error.__traceback__)]


def find(name: str) -> None:
    raise KeyError(name)


def in_thread(client: OpenClient, name: str | None) -> BaseException:
    """Call OPEN, while handling an error of the platform's own if one is named."""
    try:
        if name:
            find(name)
    except KeyError:
        return in_thread(client, None)
    try:
        get_partner_player_ratings.sync(CODE, client=client)
    except (httpx2.HTTPError, OpenError) as error:
        return error
    raise AssertionError("The call went through.")


async def in_task(client: OpenClient, name: str | None) -> BaseException:
    try:
        if name:
            find(name)
    except KeyError:
        return await in_task(client, None)
    try:
        await get_partner_player_ratings.asyncio(CODE, client=client)
    except (httpx2.HTTPError, OpenError) as error:
        return error
    raise AssertionError("The call went through.")


def fail_for_two(
    fake: FakeOpen, way: str, answer: Answer, names: tuple[str | None, str | None]
) -> tuple[BaseException, BaseException]:
    """The errors of the one that asks, and of the one that waits for its answer."""
    answer.before = lambda: time.sleep(0.4)
    fake.token_answers = [answer]
    slow = answer.status == 200 and answer.raw is None
    client = open_client(fake, timeout_seconds=0.3 if slow else 5)

    if way == "threads":
        with client, ThreadPoolExecutor(2) as pool:
            first = pool.submit(in_thread, client, names[0])
            time.sleep(0.1)
            second = pool.submit(in_thread, client, names[1])
            errors = first.result(), second.result()
    else:

        async def both() -> tuple[BaseException, BaseException]:
            async with client:
                return await asyncio.gather(in_task(client, names[0]), in_task(client, names[1]))

        errors = asyncio.run(both())
    assert len(fake.token_requests) == 1
    return errors


@pytest.fixture(params=["threads", "tasks"])
def way(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (Answer(200, {}), httpx2.ReadTimeout),
        (Answer(raw=BROKEN), httpx2.RemoteProtocolError),
        (Answer(401, {"error": "invalid_client"}), OpenError),
        (Answer(429, {"code": "rate_limited"}, {"Retry-After": "90"}), OpenRateLimitError),
    ],
    ids=["slow", "broken", "refused", "too many"],
)
def test_each_caller_gets_an_error_with_only_its_own_behind_it(
    fake_open: FakeOpen, way: str, answer: Answer, kind: type[Exception]
) -> None:
    first, second = fail_for_two(fake_open, way, answer, ("first", "second"))

    assert first is not second
    assert type(first) is type(second) is kind
    assert str(first) == str(second)
    assert first.args == second.args
    for error, name in ((first, "first"), (second, "second")):
        assert isinstance(error.__context__, KeyError)
        assert error.__context__.args == (name,)
        assert functions(error.__context__)[-1] == "find"
        names = [one.args[0] for one in chain(error) if isinstance(one, KeyError)]
        assert set(names) == {name}


def test_a_shared_timeout_keeps_the_librarys_error_as_its_cause(
    fake_open: FakeOpen, way: str
) -> None:
    first, second = fail_for_two(fake_open, way, Answer(200, {}), (None, None))

    original = first.__cause__
    assert first is not second
    assert original is second.__cause__
    assert isinstance(original, httpx2.ReadTimeout)
    assert "send" in functions(original)
    assert isinstance(original.__cause__, httpcore2.ReadTimeout)
    assert original.__context__ is original.__cause__
    assert functions(original.__cause__)
