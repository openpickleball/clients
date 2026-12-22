# SPDX-License-Identifier: Apache-2.0
"""The built Python package against a real sandbox. sandbox/run.py starts it."""

import asyncio
import datetime
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx2
import pytest

import openpickleball_client
from openpickleball_client import OpenClient, OpenError, OpenRateLimitError
from openpickleball_client.api.partner import (
    get_partner_match,
    get_partner_player_ratings,
    submit_partner_match,
)
from openpickleball_client.models import (
    GameScoreIn,
    MatchFormat,
    MatchSubmissionIn,
    MatchSubmissionInMatchTypeType0,
    PlayerRefIn,
)

BASE_URL = os.environ["OPEN_BASE_URL"]
CLIENT_ID = os.environ["CLIENT_ID"]
CLIENT_SECRET = os.environ["CLIENT_SECRET"]
PLAYER = os.environ["PLAYER"]
OPPONENT = os.environ["OPPONENT"]

normal = pytest.mark.skipif("LOW_LIMITS" in os.environ, reason="needs the normal limits")
throttled = pytest.mark.skipif("LOW_LIMITS" not in os.environ, reason="needs the low limits")


def open_client(*scopes: str, **options: Any) -> OpenClient:
    settings: dict[str, Any] = {"client_secret": CLIENT_SECRET, "base_url": BASE_URL} | options
    return OpenClient(client_id=CLIENT_ID, scopes=scopes, **settings)


@pytest.fixture
def client() -> Iterator[OpenClient]:
    with open_client("ratings:read", "matches:read", "matches:write") as opened:
        yield opened


def match(external_id: str, **changes: Any) -> MatchSubmissionIn:
    body = MatchSubmissionIn(
        external_id=external_id,
        played_on=datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(days=2),
        format_=MatchFormat.SINGLES,
        match_type=MatchSubmissionInMatchTypeType0.LEAGUE,
        team_a=[PlayerRefIn(code=PLAYER)],
        team_b=[PlayerRefIn(code=OPPONENT)],
        # Not the README's score: with the same date it would be the same match.
        games=[GameScoreIn(team_a=11, team_b=5)],
    )
    for name, value in changes.items():
        setattr(body, name, value)
    return body


def revoke(token: str) -> None:
    answer = httpx2.post(
        f"{BASE_URL}/oauth/revoke_token/", auth=(CLIENT_ID, CLIENT_SECRET), data={"token": token}
    )
    assert answer.status_code == 200


def current_token(client: OpenClient) -> str:
    token = client._tokens._token
    assert token
    return token.value.reveal()


def readme_examples() -> list[str]:
    readme = Path(os.environ["README"]).read_text(encoding="utf-8")
    return re.findall(r"```python\n(.*?)```", readme, re.DOTALL)


def run_example(code: str) -> str:
    done = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert done.returncode == 0
    return done.stdout


@normal
def test_the_readme_reads_a_rating_in_under_ten_lines() -> None:
    code = readme_examples()[0]
    assert len([line for line in code.splitlines() if line.strip()]) < 10

    assert re.search(r"singles \d\.\d+ reliability \d", run_example(code))


@normal
def test_the_readme_works_from_top_to_bottom() -> None:
    """Each example goes on from the ones before, as a reader would."""
    examples = readme_examples()
    assert len(examples) == 3
    name = "my-league-match-1"
    assert name in examples[1]
    code = "\n".join(examples).replace(name, f"python-readme-{uuid.uuid4()}")

    shown = run_example(code)

    assert re.search(r"^M-\S+ \w+$", shown, re.MULTILINE)
    # The last example sends the same match once more, to show an error.
    assert re.search(r"^409 duplicate_match ", shown, re.MULTILINE)
    assert re.search(r"^external_id duplicate_external_id ", shown, re.MULTILINE)


def test_names_the_version_of_the_package() -> None:
    assert openpickleball_client.__version__ == version("openpickleball-client")


@normal
def test_reads_a_rating(client: OpenClient) -> None:
    ratings = get_partner_player_ratings.sync(PLAYER, client=client)

    assert ratings.code == PLAYER
    # False from the day OPEN ratings are official.
    assert isinstance(ratings.demonstration, bool)
    assert 0 <= ratings.ratings["singles"].reliability <= 100


@normal
def test_reads_a_rating_async() -> None:
    async def read() -> str:
        async with open_client("ratings:read") as client:
            return (await get_partner_player_ratings.asyncio(PLAYER, client=client)).code

    assert asyncio.run(read()) == PLAYER


@normal
def test_submits_a_match_once(client: OpenClient) -> None:
    body = match(f"python-{uuid.uuid4()}")

    answer = submit_partner_match.sync_detailed(client=client, body=body)

    assert answer.status_code == 201
    assert answer.parsed
    assert answer.parsed.external_id == body.external_id
    assert get_partner_match.sync(answer.parsed.code, client=client).code == answer.parsed.code
    with pytest.raises(OpenError) as raised:
        submit_partner_match.sync(client=client, body=body)
    assert (raised.value.status, raised.value.code) == (409, "duplicate_match")
    assert [error.field for error in raised.value.errors] == ["external_id"]


@normal
def test_400_for_a_scope_that_does_not_exist() -> None:
    with open_client("made:up") as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(PLAYER, client=client)

    assert (raised.value.status, raised.value.code) == (400, "invalid_scope")


@normal
def test_401_for_a_wrong_secret() -> None:
    wrong = open_client("ratings:read", client_secret="made-up-wrong-secret")
    with wrong as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(PLAYER, client=client)

    assert (raised.value.status, raised.value.code) == (401, "invalid_client")
    assert "made-up-wrong-secret" not in repr(raised.value) + str(raised.value)


@normal
def test_401_for_a_token_the_platform_gave_is_not_tried_again(client: OpenClient) -> None:
    get_partner_player_ratings.sync(PLAYER, client=client)
    token = current_token(client)
    revoke(token)

    with OpenClient(access_token=token, base_url=BASE_URL) as own, pytest.raises(OpenError) as bad:
        get_partner_player_ratings.sync(PLAYER, client=own)

    assert (bad.value.status, bad.value.code) == (401, "unauthorized")


@normal
def test_a_revoked_token_is_replaced(client: OpenClient) -> None:
    get_partner_player_ratings.sync(PLAYER, client=client)
    old = current_token(client)
    revoke(old)

    assert get_partner_player_ratings.sync(PLAYER, client=client).code == PLAYER
    assert current_token(client) != old


@normal
def test_403_for_a_missing_scope() -> None:
    with open_client("matches:read") as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(PLAYER, client=client)

    assert (raised.value.status, raised.value.code) == (403, "insufficient_scope")


@normal
def test_404_for_an_unknown_code(client: OpenClient) -> None:
    with pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync("P-0000-0000", client=client)

    assert (raised.value.status, raised.value.code) == (404, "not_found")


@normal
def test_413_for_a_body_that_is_too_large(client: OpenClient) -> None:
    body = match("python-too-large", location="x" * 3_000_000)
    with pytest.raises(OpenError) as raised:
        submit_partner_match.sync(client=client, body=body)

    assert (raised.value.status, raised.value.code) == (413, "too_large")


@normal
def test_422_names_the_invalid_field(client: OpenClient) -> None:
    body = match("python-too-old", played_on=datetime.date(2020, 1, 1))
    with pytest.raises(OpenError) as raised:
        submit_partner_match.sync(client=client, body=body)

    assert raised.value.status == 422
    assert [(error.field, error.code) for error in raised.value.errors] == [
        ("body.played_on", "too_old")
    ]


@throttled
def test_429_raises_past_the_limit_and_else_waits_once() -> None:
    with open_client("ratings:read", max_wait_seconds=0) as hasty:
        # Two fit in a minute. A new minute may begin once on the way, so two
        # more may fit, and the fifth never does.
        with pytest.raises(OpenRateLimitError) as raised:
            [get_partner_player_ratings.sync(PLAYER, client=hasty) for _ in range(5)]
        refused = time.monotonic()
        assert raised.value.code == "throttled"
        assert raised.value.retry_after
        assert 1 <= raised.value.retry_after <= 60

    with open_client("ratings:read") as patient:
        # From the refusal on: the minute may end before this call begins.
        assert get_partner_player_ratings.sync(PLAYER, client=patient).code == PLAYER
        assert time.monotonic() - refused >= raised.value.retry_after - 1
