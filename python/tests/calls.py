# SPDX-License-Identifier: Apache-2.0
"""Clients for the fake OPEN, and one call in both ways a platform can make it."""

import asyncio
from collections.abc import Callable
from typing import Any

from fake_server import SECRET, FakeOpen
from openpickleball_client import OpenClient
from openpickleball_client.api.partner import get_partner_player_ratings
from openpickleball_client.models import PlayerRatingsOut

CODE = "P-7K3M-QX9H"


def open_client(fake: FakeOpen, **options: Any) -> OpenClient:
    settings: dict[str, Any] = {
        "client_id": "made-up-id",
        "client_secret": SECRET,
        "scopes": ["ratings:read"],
        "base_url": fake.base_url,
    }
    return OpenClient(**settings | options)


def player_client(fake: FakeOpen, token: str = "player-token", **options: Any) -> OpenClient:
    return OpenClient(access_token=token, base_url=fake.base_url, **options)


def read_sync(client: OpenClient) -> PlayerRatingsOut:
    with client:
        return get_partner_player_ratings.sync(CODE, client=client)


def read_async(client: OpenClient) -> PlayerRatingsOut:
    async def read() -> PlayerRatingsOut:
        async with client:
            return await get_partner_player_ratings.asyncio(CODE, client=client)

    return asyncio.run(read())


Read = Callable[[OpenClient], PlayerRatingsOut]
