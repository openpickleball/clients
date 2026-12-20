# SPDX-License-Identifier: Apache-2.0
"""A path value that would turn a call into another operation."""

import asyncio

import pytest

from calls import open_client
from fake_server import Answer, FakeOpen
from openpickleball_client.api.partner import get_partner_player_ratings, void_partner_match


@pytest.mark.parametrize("code", ["", ".", ".."])
def test_refuses_a_path_value_that_names_another_path(fake_open: FakeOpen, code: str) -> None:
    async def read() -> None:
        async with open_client(fake_open) as client:
            await get_partner_player_ratings.asyncio(code, client=client)

    with pytest.raises(ValueError, match="path"):
        asyncio.run(read())
    with open_client(fake_open) as client, pytest.raises(ValueError, match="path"):
        void_partner_match.sync(code, client=client)

    assert fake_open.received == []


@pytest.mark.parametrize(
    ("code", "path"), [("...", "..."), (".a", ".a"), ("%2e%2e", "%252e%252e"), ("../x", "..%2Fx")]
)
def test_sends_any_other_path_value_as_one_part(fake_open: FakeOpen, code: str, path: str) -> None:
    fake_open.api_answers = [Answer(204)]
    with open_client(fake_open) as client:
        void_partner_match.sync(code, client=client)

    [request] = fake_open.api_requests
    assert request.path == f"/api/v1/partner/matches/{path}"
