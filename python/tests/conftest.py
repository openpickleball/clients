# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the Python layer's tests."""

from collections.abc import Iterator

import pytest

from calls import Read, read_async, read_sync
from fake_server import FakeOpen


@pytest.fixture
def fake_open() -> Iterator[FakeOpen]:
    fake = FakeOpen()
    yield fake
    fake.close()


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record each wait instead of waiting."""
    recorded: list[float] = []

    async def record(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr("openpickleball_client._client._sleep", recorded.append)
    monkeypatch.setattr("openpickleball_client._client._sleep_async", record)
    return recorded


@pytest.fixture(params=[read_sync, read_async], ids=["sync", "async"])
def read(request: pytest.FixtureRequest) -> Read:
    chosen: Read = request.param
    return chosen
