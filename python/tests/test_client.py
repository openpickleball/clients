# SPDX-License-Identifier: Apache-2.0
"""The hand-written layer, through the generated calls."""

import asyncio
import base64
import copy
import logging
import pickle
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qs

import httpx2
import pytest

import openpickleball_client
from fake_server import RATINGS, SECRET, Answer, FakeOpen, refusal
from openpickleball_client import OpenClient, OpenError, OpenRateLimitError
from openpickleball_client._tokens import Token, TokenStore
from openpickleball_client.api.partner import (
    get_partner_player_ratings,
    rotate_webhook_secret,
    update_webhook_endpoint,
    void_partner_match,
)
from openpickleball_client.models import (
    PlayerRatingsOut,
    WebhookEndpointSecretOut,
    WebhookEndpointUpdateIn,
)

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


@pytest.fixture(params=[read_sync, read_async], ids=["sync", "async"])
def read(request: pytest.FixtureRequest) -> Read:
    chosen: Read = request.param
    return chosen


# Options


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"client_id": "a", "client_secret": "b"},
        {"client_id": "a", "scopes": ["ratings:read"]},
        {"client_id": "a", "client_secret": "b", "scopes": []},
        {"client_id": "a", "client_secret": "b", "scopes": "ratings:read"},
        {"client_id": "", "client_secret": "b", "scopes": ["ratings:read"]},
        {"access_token": ""},
        {"access_token": "t", "client_id": "a", "client_secret": "b", "scopes": ["ratings:read"]},
        {"access_token": "t", "scopes": ["ratings:read"]},
        {"access_token": "t", "max_wait_seconds": -1},
        {"access_token": "t", "timeout_seconds": 0},
        {"access_token": "t", "max_wait_seconds": float("nan")},
    ],
)
def test_refuses_options_that_do_not_fit(options: dict[str, Any]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 (the messages differ by case)
        OpenClient(**options)


@pytest.mark.parametrize(
    "base_url",
    [
        "http://api.example",
        "http://localhost.example",
        "http://127.0.0.1.example",
        "ftp://localhost",
        "api.openpb.org",
        "https://",
        "https://someone:hunter2@api.example",
        "https://api.example/?a=b",
        "https://api.example/#x",
    ],
)
def test_refuses_a_base_url_a_secret_must_not_go_to(base_url: str) -> None:
    with pytest.raises(ValueError, match="base_url") as raised:
        OpenClient(access_token="t", base_url=base_url)
    assert "hunter2" not in str(raised.value)


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.example",
        "https://api.example/open/",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://127.1.2.3",
        "http://[::1]:8000",
    ],
)
def test_accepts_https_and_this_machine(base_url: str) -> None:
    OpenClient(access_token="t", base_url=base_url)


def test_uses_production_when_no_base_url_is_given() -> None:
    assert repr(OpenClient(access_token="t")) == "OpenClient(base_url='https://api.openpb.org')"


def test_keeps_a_path_in_the_base_url(fake_open: FakeOpen, read: Read) -> None:
    read(open_client(fake_open, base_url=f"{fake_open.base_url}/open/"))

    paths = [request.path for request in fake_open.received]
    assert paths == ["/open/oauth/token/", f"/open/api/v1/partner/players/{CODE}/ratings"]


# Tokens


def test_gets_a_token_and_reads(fake_open: FakeOpen, read: Read) -> None:
    ratings = read(open_client(fake_open, scopes=["ratings:read", "matches:read"]))

    assert ratings.code == CODE
    assert ratings.demonstration is True
    [token_request] = fake_open.token_requests
    assert token_request.method == "POST"
    assert parse_qs(token_request.body.decode()) == {
        "grant_type": ["client_credentials"],
        "scope": ["ratings:read matches:read"],
    }
    scheme, _, value = token_request.headers["authorization"].partition(" ")
    assert scheme == "Basic"
    # Form-encoded before Base64 (RFC 6749, section 2.3.1).
    assert base64.b64decode(value) == b"made-up-id:made-up+client+secret%3A+100%25%2B1"
    assert fake_open.tokens_sent == ["made-up-token-1"]


def test_names_itself_and_its_version(fake_open: FakeOpen, read: Read) -> None:
    read(open_client(fake_open))

    agents = {request.headers["user-agent"] for request in fake_open.received}
    assert agents == {f"openpickleball-client-python/{openpickleball_client.__version__}"}


def test_reuses_its_token(fake_open: FakeOpen) -> None:
    with open_client(fake_open) as client:
        for _ in range(3):
            get_partner_player_ratings.sync(CODE, client=client)

    assert len(fake_open.token_requests) == 1


@pytest.mark.parametrize(("expires_in", "later", "requests"), [(60, 50, 1), (60, 56, 2)])
def test_replaces_a_short_token_shortly_before_it_expires(
    fake_open: FakeOpen,
    monkeypatch: pytest.MonkeyPatch,
    expires_in: int,
    later: int,
    requests: int,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("openpickleball_client._tokens.now", lambda: now[0])
    fake_open.expires_in = expires_in
    with open_client(fake_open) as client:
        get_partner_player_ratings.sync(CODE, client=client)
        now[0] += later
        get_partner_player_ratings.sync(CODE, client=client)

    assert len(fake_open.token_requests) == requests


@pytest.mark.parametrize(("later", "requests"), [(3500, 1), (3545, 2)])
def test_replaces_a_one_hour_token_a_minute_early(
    fake_open: FakeOpen, monkeypatch: pytest.MonkeyPatch, later: int, requests: int
) -> None:
    now = [1000.0]
    monkeypatch.setattr("openpickleball_client._tokens.now", lambda: now[0])
    with open_client(fake_open) as client:
        get_partner_player_ratings.sync(CODE, client=client)
        now[0] += later
        get_partner_player_ratings.sync(CODE, client=client)

    assert len(fake_open.token_requests) == requests


@pytest.mark.parametrize("expires_in", [None, "soon", True])
def test_keeps_a_token_with_no_readable_lifetime(fake_open: FakeOpen, expires_in: Any) -> None:
    fake_open.expires_in = expires_in
    with open_client(fake_open) as client:
        get_partner_player_ratings.sync(CODE, client=client)
        get_partner_player_ratings.sync(CODE, client=client)

    assert len(fake_open.token_requests) == 1


def test_threads_ask_for_one_token(fake_open: FakeOpen) -> None:
    fake_open.token_answers = [fake_open.token("shared", before=lambda: time.sleep(0.2))]
    with open_client(fake_open) as client, ThreadPoolExecutor(8) as pool:
        calls = [
            pool.submit(get_partner_player_ratings.sync, CODE, client=client) for _ in range(8)
        ]
        assert all(call.result().code == CODE for call in calls)

    assert len(fake_open.token_requests) == 1
    assert fake_open.tokens_sent == ["shared"] * 8


def gather(client: OpenClient, count: int) -> list[PlayerRatingsOut | BaseException]:
    async def run() -> list[PlayerRatingsOut | BaseException]:
        async with client:
            calls = [get_partner_player_ratings.asyncio(CODE, client=client) for _ in range(count)]
            return await asyncio.gather(*calls, return_exceptions=True)

    return asyncio.run(run())


def test_async_calls_ask_for_one_token(fake_open: FakeOpen) -> None:
    fake_open.token_answers = [fake_open.token("shared", before=lambda: time.sleep(0.2))]

    results = gather(open_client(fake_open), 8)

    assert all(isinstance(result, PlayerRatingsOut) for result in results)
    assert len(fake_open.token_requests) == 1


def test_a_failed_token_request_is_shared_and_then_forgotten(fake_open: FakeOpen) -> None:
    slow = Answer(500, b"", before=lambda: time.sleep(0.2))
    fake_open.token_answers = [slow]
    client = open_client(fake_open)

    with client, ThreadPoolExecutor(4) as pool:
        calls = [
            pool.submit(get_partner_player_ratings.sync, CODE, client=client) for _ in range(4)
        ]
        assert all(isinstance(call.exception(), OpenError) for call in calls)
        assert len(fake_open.token_requests) == 1
        assert get_partner_player_ratings.sync(CODE, client=client).code == CODE


def test_a_failed_async_token_request_is_forgotten(fake_open: FakeOpen) -> None:
    fake_open.token_answers = [Answer(500, b"", before=lambda: time.sleep(0.2))]
    client = open_client(fake_open)

    async def run() -> None:
        async with client:
            calls = [get_partner_player_ratings.asyncio(CODE, client=client) for _ in range(4)]
            results = await asyncio.gather(*calls, return_exceptions=True)
            assert all(isinstance(result, OpenError) for result in results)
            assert len(fake_open.token_requests) == 1
            ratings = await get_partner_player_ratings.asyncio(CODE, client=client)
            assert ratings.code == CODE

    asyncio.run(run())


def test_a_cancelled_call_does_not_take_the_token_from_others(fake_open: FakeOpen) -> None:
    fake_open.token_answers = [fake_open.token("shared", before=lambda: time.sleep(0.2))]

    async def run() -> None:
        async with open_client(fake_open) as client:
            first = asyncio.ensure_future(get_partner_player_ratings.asyncio(CODE, client=client))
            second = asyncio.ensure_future(get_partner_player_ratings.asyncio(CODE, client=client))
            await asyncio.sleep(0.05)
            first.cancel()
            assert (await second).code == CODE
            assert first.cancelled()

    asyncio.run(run())
    assert len(fake_open.token_requests) == 1


def test_an_interrupted_thread_does_not_take_the_token_from_others() -> None:
    store = TokenStore()
    asking = threading.Event()

    def interrupted() -> Token:
        asking.set()
        time.sleep(0.2)
        raise KeyboardInterrupt

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(store.get, None, interrupted)
        asking.wait()
        second = pool.submit(store.get, None, lambda: Token("mine", None))

        assert second.result() == "mine"
        assert isinstance(first.exception(), KeyboardInterrupt)


def test_one_client_works_in_one_event_loop_after_another(fake_open: FakeOpen) -> None:
    client = open_client(fake_open)

    async def run() -> str:
        async with client:
            return (await get_partner_player_ratings.asyncio(CODE, client=client)).code

    assert [asyncio.run(run()), asyncio.run(run())] == [CODE, CODE]
    assert len(fake_open.token_requests) == 1
    with client:
        assert get_partner_player_ratings.sync(CODE, client=client).code == CODE


# 401


def test_after_a_401_gets_a_new_token_and_sends_once_more(fake_open: FakeOpen, read: Read) -> None:
    fake_open.api_answers = [refusal(401, "unauthorized")]

    assert read(open_client(fake_open)).code == CODE
    assert fake_open.tokens_sent == ["made-up-token-1", "made-up-token-2"]


def test_a_second_401_is_an_error(fake_open: FakeOpen, read: Read) -> None:
    fake_open.api_answers = [refusal(401, "unauthorized"), refusal(401, "unauthorized")]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert (raised.value.status, raised.value.code) == (401, "unauthorized")
    assert len(fake_open.api_requests) == 2


def test_never_replaces_a_players_token(fake_open: FakeOpen, read: Read) -> None:
    fake_open.api_answers = [refusal(401, "unauthorized")]

    with pytest.raises(OpenError) as raised:
        read(player_client(fake_open))

    assert raised.value.status == 401
    assert fake_open.tokens_sent == ["player-token"]
    assert fake_open.token_requests == []


def test_uses_the_token_another_call_already_got(fake_open: FakeOpen) -> None:
    both_sent = threading.Barrier(2)
    fake_open.api_answers = [
        Answer(200, RATINGS),
        *[Answer(401, b"", before=both_sent.wait) for _ in range(2)],
    ]
    with open_client(fake_open) as client, ThreadPoolExecutor(2) as pool:
        get_partner_player_ratings.sync(CODE, client=client)
        calls = [
            pool.submit(get_partner_player_ratings.sync, CODE, client=client) for _ in range(2)
        ]
        assert [call.result().code for call in calls] == [CODE, CODE]

    assert len(fake_open.token_requests) == 2
    assert sorted(fake_open.tokens_sent) == ["made-up-token-1"] * 3 + ["made-up-token-2"] * 2


def test_sends_the_same_body_again(fake_open: FakeOpen) -> None:
    fake_open.api_answers = [
        refusal(401, "unauthorized"),
        refusal(429, "throttled", Retry_After="0"),
    ]
    body = WebhookEndpointUpdateIn(url="https://platform.example/hook")
    fake_open.api_answers.append(refusal(422, "invalid"))
    with open_client(fake_open) as client, pytest.raises(OpenError):
        update_webhook_endpoint.sync("W-1", client=client, body=body)

    bodies = [request.body for request in fake_open.api_requests]
    assert len(bodies) == 3
    assert bodies[0] == bodies[1] == bodies[2] != b""


# 429


def test_waits_once_after_a_429(fake_open: FakeOpen, read: Read, waits: list[float]) -> None:
    fake_open.api_answers = [refusal(429, "throttled", Retry_After="7")]

    assert read(open_client(fake_open)).code == CODE
    assert waits == [7]
    assert len(fake_open.token_requests) == 1


def test_waits_for_a_player_token_too(fake_open: FakeOpen, read: Read, waits: list[float]) -> None:
    fake_open.api_answers = [refusal(429, "throttled", Retry_After="7")]

    assert read(player_client(fake_open)).code == CODE
    assert waits == [7]


def test_a_second_429_is_an_error(fake_open: FakeOpen, read: Read, waits: list[float]) -> None:
    fake_open.api_answers = [refusal(429, "throttled", Retry_After=after) for after in ("7", "8")]

    with pytest.raises(OpenRateLimitError) as raised:
        read(open_client(fake_open))

    assert raised.value.retry_after == 8
    assert waits == [7]


@pytest.mark.parametrize(
    ("header", "read_as"),
    [
        (None, None),
        ("", None),
        ("soon", None),
        ("-1", None),
        ("1.5", None),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        ("1" * 5000, None),
        ("61", 61),
    ],
)
def test_does_not_wait_when_it_cannot_or_may_not(
    fake_open: FakeOpen, read: Read, waits: list[float], header: str | None, read_as: int | None
) -> None:
    fake_open.api_answers = [
        refusal(429, "throttled", **({} if header is None else {"Retry_After": header}))
    ]

    with pytest.raises(OpenRateLimitError) as raised:
        read(open_client(fake_open))

    assert raised.value.retry_after == read_as
    assert waits == []


@pytest.mark.parametrize(("limit", "expected"), [(0, []), (120, [61])])
def test_the_platform_sets_the_wait_limit(
    fake_open: FakeOpen, waits: list[float], limit: int, expected: list[float]
) -> None:
    fake_open.api_answers = [refusal(429, "throttled", Retry_After="61")]
    with open_client(fake_open, max_wait_seconds=limit) as client:
        if expected:
            get_partner_player_ratings.sync(CODE, client=client)
        else:
            with pytest.raises(OpenRateLimitError):
                get_partner_player_ratings.sync(CODE, client=client)

    assert waits == expected


def test_waits_for_the_token_endpoint_too(
    fake_open: FakeOpen, read: Read, waits: list[float]
) -> None:
    fake_open.token_answers = [refusal(429, "throttled", Retry_After="3")]

    assert read(open_client(fake_open)).code == CODE
    assert waits == [3]
    assert len(fake_open.token_requests) == 2


def test_one_call_waits_once_in_all(fake_open: FakeOpen, read: Read, waits: list[float]) -> None:
    fake_open.token_answers = [refusal(429, "throttled", Retry_After="3")]
    fake_open.api_answers = [refusal(429, "throttled", Retry_After="4")]

    with pytest.raises(OpenRateLimitError) as raised:
        read(open_client(fake_open))

    assert raised.value.retry_after == 4
    assert waits == [3]


@pytest.mark.parametrize("first", ["401", "429"])
def test_handles_one_401_and_one_429_in_either_order(
    fake_open: FakeOpen, read: Read, waits: list[float], first: str
) -> None:
    answers = [refusal(401, "unauthorized"), refusal(429, "throttled", Retry_After="2")]
    fake_open.api_answers = answers if first == "401" else answers[::-1]

    assert read(open_client(fake_open)).code == CODE
    assert waits == [2]
    assert fake_open.tokens_sent[-1] == "made-up-token-2"
    assert len(fake_open.token_requests) == 2


# Errors


def test_an_error_has_its_status_code_message_and_errors(fake_open: FakeOpen, read: Read) -> None:
    body = {
        "code": "a_code_from_next_year",
        "message": "Not today.",
        "errors": [
            {
                "field": "external_id",
                "code": "duplicate",
                "message": "Sent.",
                "existing_code": "M-1",
            }
        ],
    }
    fake_open.api_answers = [Answer(409, body)]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    error = raised.value
    assert not isinstance(error, OpenRateLimitError)
    assert (error.status, error.code, error.message) == (409, "a_code_from_next_year", "Not today.")
    [detail] = error.errors
    assert (detail.field, detail.code, detail.message) == ("external_id", "duplicate", "Sent.")
    assert detail.existing_code == "M-1"
    assert str(error) == "409 a_code_from_next_year: Not today. (external_id: Sent.)"


@pytest.mark.parametrize("status", [400, 403, 404, 413, 418, 422, 429, 500, 502, 503])
@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html>Bad gateway</html>",
        b"[]",
        b'"text"',
        b"{}",
        b"\xff\xfe",
        b'{"code": 5}',
        b"null",
    ],
)
def test_an_answer_with_no_error_body_still_raises(
    fake_open: FakeOpen, status: int, body: bytes
) -> None:
    fake_open.api_answers = [Answer(status, body)]
    with open_client(fake_open) as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(CODE, client=client)

    error = raised.value
    assert (error.status, error.code, error.errors) == (status, None, [])
    assert str(status) in str(error)
    assert "html" not in str(error)
    assert len(fake_open.api_requests) == 1


@pytest.mark.parametrize(
    "errors", [None, "x", [1], [{"field": "a"}], [{"field": 1, "code": 2, "message": 3}]]
)
def test_keeps_the_code_when_the_field_errors_are_odd(fake_open: FakeOpen, errors: Any) -> None:
    fake_open.api_answers = [Answer(422, {"code": "c", "message": "m", "errors": errors})]
    with open_client(fake_open) as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(CODE, client=client)

    assert (raised.value.code, raised.value.message, raised.value.errors) == ("c", "m", [])


@pytest.mark.parametrize("status", [301, 302, 307, 308, 304])
def test_does_not_follow_a_redirect(fake_open: FakeOpen, read: Read, status: int) -> None:
    fake_open.api_answers = [Answer(status, None, {"Location": f"{fake_open.base_url}/elsewhere"})]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert raised.value.status == status
    assert len(fake_open.api_requests) == 1


def test_does_not_follow_a_redirect_with_the_secret(fake_open: FakeOpen, read: Read) -> None:
    fake_open.token_answers = [Answer(307, None, {"Location": f"{fake_open.base_url}/elsewhere"})]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert raised.value.status == 307
    assert fake_open.api_requests == []


@pytest.mark.parametrize("status", [400, 401])
def test_an_oauth_error_uses_the_same_type(fake_open: FakeOpen, read: Read, status: int) -> None:
    body = {"error": "invalid_client", "error_description": "Wrong."}
    fake_open.token_answers = [Answer(status, body)]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    error = raised.value
    assert (error.status, error.code, error.message) == (status, "invalid_client", "Wrong.")
    assert len(fake_open.token_requests) == 1
    assert fake_open.api_requests == []


def test_an_oauth_error_needs_no_description(fake_open: FakeOpen) -> None:
    fake_open.token_answers = [Answer(400, {"error": "invalid_scope"})]
    with open_client(fake_open) as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(CODE, client=client)

    assert raised.value.code == "invalid_scope"
    assert "400" in raised.value.message


def test_the_token_endpoint_can_answer_an_api_error(fake_open: FakeOpen) -> None:
    fake_open.token_answers = [refusal(413, "too_large")]
    with open_client(fake_open) as client, pytest.raises(OpenError) as raised:
        get_partner_player_ratings.sync(CODE, client=client)

    assert (raised.value.status, raised.value.code) == (413, "too_large")


@pytest.mark.parametrize(
    "body",
    [b"", b"<html>", {}, [], {"access_token": ""}, {"access_token": 5}, {"access_token": "a\nb"}],
)
def test_a_token_answer_with_no_usable_token_raises(
    fake_open: FakeOpen, read: Read, body: Any
) -> None:
    fake_open.token_answers = [Answer(200, body)]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert (raised.value.status, raised.value.code) == (200, None)
    assert fake_open.api_requests == []


@pytest.mark.parametrize("body", [b"", b"<html>Sign in to the wifi</html>"])
def test_a_success_that_is_not_json_raises(fake_open: FakeOpen, read: Read, body: bytes) -> None:
    fake_open.api_answers = [Answer(200, body)]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert (raised.value.status, raised.value.code) == (200, None)


def test_a_success_status_the_document_does_not_name_raises(
    fake_open: FakeOpen, read: Read
) -> None:
    fake_open.api_answers = [Answer(206, RATINGS)]

    with pytest.raises(OpenError) as raised:
        read(open_client(fake_open))

    assert raised.value.status == 206


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_sends_nothing_again_after_a_server_error(
    fake_open: FakeOpen, read: Read, status: int
) -> None:
    fake_open.api_answers = [Answer(status, b"", {"Retry-After": "0"})]

    with pytest.raises(OpenError):
        read(open_client(fake_open))

    assert len(fake_open.api_requests) == 1


def test_sends_nothing_again_after_a_timeout(fake_open: FakeOpen, read: Read) -> None:
    fake_open.api_answers = [Answer(200, RATINGS, before=lambda: time.sleep(0.6))]

    with pytest.raises(httpx2.TimeoutException):
        read(open_client(fake_open, timeout_seconds=0.2))

    assert len(fake_open.api_requests) == 1


def test_a_refused_connection_is_the_http_librarys_error(read: Read) -> None:
    gone = FakeOpen()
    gone.close()

    with pytest.raises(httpx2.ConnectError):
        read(open_client(gone))


def test_errors_survive_pickling_and_copying() -> None:
    detail = openpickleball_client.OpenFieldError("f", "c", "m")
    for error in (OpenError(409, "c", "m", [detail]), OpenRateLimitError(429, None, "m", [], 5)):
        for twin in (pickle.loads(pickle.dumps(error)), copy.copy(error)):  # noqa: S301
            assert type(twin) is type(error)
            assert vars(twin) == vars(error)
            assert str(twin) == str(error)


# The generated calls


def test_a_call_with_no_answer_body_returns_none(fake_open: FakeOpen) -> None:
    fake_open.api_answers = [Answer(204), Answer(204)]
    with open_client(fake_open) as client:
        void_partner_match.sync("M-1", client=client)
        detailed = void_partner_match.sync_detailed("M-1", client=client)

    assert (detailed.status_code, detailed.parsed) == (204, None)


def test_an_optional_body_left_out_is_not_sent(fake_open: FakeOpen) -> None:
    fake_open.api_answers = [Answer(204)]
    with open_client(fake_open) as client:
        void_partner_match.sync("M-1", client=client)

    [request] = fake_open.api_requests
    assert request.body == b""
    assert "content-type" not in request.headers


def test_keeps_values_and_fields_it_does_not_know(fake_open: FakeOpen, read: Read) -> None:
    rating = {
        "rating": 3.5,
        "reliability": 10.0,
        "reliability_level": "a_level_from_next_year",
        "demonstration": False,
        "established": False,
        "imported_reliability": None,
        "last_played": None,
        "matches_played": None,
        "official": True,
        "provisional": True,
        "spec_version": "1",
        "updated_at": "2026-12-01T00:00:00Z",
        "new_field": 5,
    }
    body = {**RATINGS, "demonstration": False, "ratings": {"triples": rating}}
    fake_open.api_answers = [Answer(200, body)]

    ratings = read(open_client(fake_open))

    assert ratings.demonstration is False
    assert ratings.ratings["triples"].reliability_level == "a_level_from_next_year"
    assert ratings.ratings["triples"]["new_field"] == 5


def test_a_code_cannot_leave_its_place_in_the_path(fake_open: FakeOpen) -> None:
    with open_client(fake_open) as client:
        get_partner_player_ratings.sync("//evil.example/x?y#z", client=client)

    [request] = fake_open.api_requests
    assert request.path == ("/api/v1/partner/players/%2F%2Fevil.example%2Fx%3Fy%23z/ratings")


def test_the_token_goes_to_no_other_origin(fake_open: FakeOpen) -> None:
    with open_client(fake_open) as client, pytest.raises(ValueError, match="base URL"):
        client._request(method="get", url="http://127.0.0.1:1/elsewhere")


# Secrets


def everything_shown(error: BaseException) -> str:
    """What a log, an error tracker, or a person sees of an error."""
    seen: list[str] = []
    waiting: list[BaseException | None] = [error]
    while waiting:
        current = waiting.pop()
        if current is None:
            continue
        seen += [repr(current), str(current), repr(current.args), repr(vars(current))]
        seen += traceback.format_exception(current)
        request = getattr(current, "_request", None)
        if request is not None:
            seen.append(repr(request.headers.raw))
        waiting += [current.__cause__, current.__context__]
    return "\n".join(seen)


Break = Callable[[FakeOpen], None]


def break_token(fake: FakeOpen) -> None:
    fake.token_answers = [Answer(401, {"error": "invalid_client"})]


def break_token_shape(fake: FakeOpen) -> None:
    fake.token_answers = [fake.token("made-up-token-\n")]


def break_api(fake: FakeOpen) -> None:
    fake.api_answers = [refusal(401, "unauthorized"), refusal(401, "unauthorized")]


def break_limit(fake: FakeOpen) -> None:
    fake.api_answers = [refusal(429, "throttled")]


def break_json(fake: FakeOpen) -> None:
    fake.api_answers = [Answer(200, b"<html>")]


def slow_token(fake: FakeOpen) -> None:
    fake.token_answers = [Answer(200, {}, before=lambda: time.sleep(0.6))]


def slow_api(fake: FakeOpen) -> None:
    fake.api_answers = [Answer(200, RATINGS, before=lambda: time.sleep(0.6))]


@pytest.mark.parametrize(
    "break_it",
    [break_token, break_token_shape, break_api, break_limit, break_json, slow_token, slow_api],
)
def test_no_error_or_log_shows_a_secret(
    fake_open: FakeOpen, read: Read, caplog: pytest.LogCaptureFixture, break_it: Break
) -> None:
    caplog.set_level(logging.DEBUG)
    break_it(fake_open)
    client = open_client(fake_open, timeout_seconds=0.2)

    with pytest.raises((OpenError, httpx2.HTTPError)) as raised:
        read(client)

    basic = fake_open.token_requests[0].headers["authorization"].removeprefix("Basic ")
    shown = "\n".join([everything_shown(raised.value), caplog.text, repr(client), str(client)])
    for private in (SECRET, "made-up+client+secret", basic, "made-up-token-"):
        assert private not in shown


@pytest.mark.parametrize("token", ["player-token\n", "player token", "player-tokén"])
def test_refuses_a_token_no_header_can_carry_without_showing_it(token: str) -> None:
    with pytest.raises(ValueError, match="access_token") as raised:
        OpenClient(access_token=token)

    assert "player" not in everything_shown(raised.value)


def test_a_secret_with_any_character_is_sent_whole(fake_open: FakeOpen, read: Read) -> None:
    read(open_client(fake_open, client_secret="é:\n%"))

    [request] = fake_open.token_requests
    value = base64.b64decode(request.headers["authorization"].removeprefix("Basic "))
    assert value == b"made-up-id:%C3%A9%3A%0A%25"


def test_types_are_what_the_calls_return(fake_open: FakeOpen) -> None:
    # mypy checks this test: each line fails there if a call may return None.
    with open_client(fake_open) as client:
        code: str = get_partner_player_ratings.sync(CODE, client=client).code
        rotate: Callable[..., WebhookEndpointSecretOut] = rotate_webhook_secret.sync

    assert code == CODE
    assert callable(rotate)
