# SPDX-License-Identifier: Apache-2.0
"""A success answer whose JSON is not what the document says."""

import copy
from typing import Any

import pytest

from calls import Read, open_client
from fake_server import RATINGS, Answer, FakeOpen
from openpickleball_client import OpenError
from openpickleball_client.api.partner import list_webhook_endpoints

PRIVATE = "made-up-private-text"
RATING = {
    "rating": 3.5,
    "reliability": 10.0,
    "reliability_level": "low",
    "demonstration": True,
    "established": False,
    "imported_reliability": None,
    "last_played": None,
    "matches_played": None,
    "official": False,
    "provisional": True,
    "spec_version": "1",
    "updated_at": "2026-12-01T00:00:00Z",
}
WITHOUT_LEVEL = {name: value for name, value in RATING.items() if name != "reliability_level"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        [],
        None,
        5,
        PRIVATE,
        [PRIVATE],
        {"code": PRIVATE},
        {**RATINGS, "ratings": PRIVATE},
        {**RATINGS, "ratings": [PRIVATE]},
        {**RATINGS, "ratings": {"singles": None}},
        {**RATINGS, "ratings": {"singles": WITHOUT_LEVEL}},
        {**RATINGS, "ratings": {"singles": {**RATING, "updated_at": PRIVATE}}},
        {**RATINGS, "ratings": {"singles": {**RATING, "updated_at": 5}}},
    ],
)
def test_json_that_does_not_fit_raises_open_error(
    fake_open: FakeOpen, read: Read, body: Any
) -> None:
    content = b"null" if body is None else body
    fake_open.api_answers = [Answer(200, copy.deepcopy(content))]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    error = raised.value
    assert (error.status, error.code, error.errors) == (200, None, [])
    assert PRIVATE not in str(error) + repr(error)
    # The reason behind it would hold the body.
    assert error.__cause__ is None
    assert error.__context__ is None


@pytest.mark.parametrize("body", [{}, {"items": PRIVATE}, {"items": [{"code": PRIVATE}]}, [5]])
def test_a_list_that_does_not_fit_raises_open_error(fake_open: FakeOpen, body: Any) -> None:
    fake_open.api_answers = [Answer(200, body)]
    with open_client(fake_open) as client, pytest.raises(OpenError) as raised:
        list_webhook_endpoints.sync(client=client)

    assert raised.value.status == 200
    assert PRIVATE not in str(raised.value)


def test_json_that_fits_still_comes_through(fake_open: FakeOpen, read: Read) -> None:
    fake_open.api_answers = [Answer(200, {**RATINGS, "ratings": {"singles": RATING}})]

    assert read(open_client(fake_open)).ratings["singles"].reliability_level == "low"
