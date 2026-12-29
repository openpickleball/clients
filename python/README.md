# openpickleball-client

The Python client for the [OPEN partner API](https://partner.openpb.org/). It gives your platform typed calls, and takes care of access tokens, waiting after a 429, and errors.

**Pilot ratings only.** No official OPEN rating is live. Pilot ratings are unofficial and can change. Confirmed matches sent during the pilot carry over and count toward official ratings. Sandbox matches never do. Every rating the API serves today is a pilot rating. Show the label "Pilot rating" and the rating's reliability beside it, and never present it as an official OPEN rating. [What the pilot means](https://partner.openpb.org/#the-pilot) says more.

**For servers only.** It sends your client secret. Never put the secret in a browser or a mobile app.

## Install

```bash
pip install openpickleball-client
```

It needs Python 3.11 or newer. Its version is the version of the OPEN API release it was built from.

## Read a rating

You need a client ID and secret. The [partner sandbox](https://partner.openpb.org/guides/sandbox/) runs on your own machine and gives you both, with made-up players. Set `OPEN_BASE_URL` (such as `http://localhost:8000`), `CLIENT_ID`, `CLIENT_SECRET`, and `PLAYER` (an OPEN Code) to what it prints.

```python
import os
from openpickleball_client import OpenClient
from openpickleball_client.api.partner import get_partner_player_ratings

url = os.environ["OPEN_BASE_URL"]
key, secret = os.environ["CLIENT_ID"], os.environ["CLIENT_SECRET"]
client = OpenClient(client_id=key, client_secret=secret, scopes=["ratings:read"], base_url=url)
player = get_partner_player_ratings.sync(os.environ["PLAYER"], client=client)
for name, rating in player.ratings.additional_properties.items():
    print(name, rating.rating, "reliability", rating.reliability, "demo", rating.demonstration)
```

Always show a rating's reliability beside it. The [integration guide](https://partner.openpb.org/guides/integration/#showing-open-ratings) has all the display rules.

In production, leave out `base_url`.

## Calls

Each operation is a module named by its operation ID, in `openpickleball_client.api.partner` or `openpickleball_client.api.log_in_with_open`. The [API reference](https://partner.openpb.org/api/) lists them. Each module has four functions:

| Function | What it returns |
| --- | --- |
| `sync` | The answer, typed. `None` when the answer has no body. |
| `asyncio` | The same, for `await`. |
| `sync_detailed`, `asyncio_detailed` | A `Response` with `status_code`, `headers`, and the answer in `parsed`. |

The types are in `openpickleball_client.models`.

### Send a match

This needs the `matches:write` scope, so the example makes a client with it. Set `EVENT` to your Event's OPEN Code, and `PLAYER` and `OPPONENT` to the OPEN Codes of two players. The sandbox prints all three.

```python
import datetime
from openpickleball_client.api.partner import submit_partner_match
from openpickleball_client.models import GameScoreIn, MatchFormat, MatchSubmissionIn, PlayerRefIn

client = OpenClient(client_id=key, client_secret=secret, scopes=["matches:write"], base_url=url)
match = MatchSubmissionIn(
    external_id="my-league-match-1",
    event=os.environ["EVENT"],
    played_on=datetime.date.today() - datetime.timedelta(days=1),
    format_=MatchFormat.SINGLES,
    team_a=[PlayerRefIn(code=os.environ["PLAYER"])],
    team_b=[PlayerRefIn(code=os.environ["OPPONENT"])],
    games=[GameScoreIn(team_a=11, team_b=7)],
)
recorded = submit_partner_match.sync(client=client, body=match)
print(recorded.code, recorded.status)
```

The date played must be within the last 30 days. Give each match an `external_id` of its own: it is how OPEN knows a match it already has. You can also name a player by `platform_player_id`, your own ID for them, once it is linked.

### Good to know

OPEN may add a value to an answer's enum at any time. A value this version does not know arrives as plain text or a number, so handle unknown values.

One client can serve many threads, or many asyncio tasks. Make one and keep it, so its token is used again. Use it in a `with` or `async with` block, or call `close()` or `await aclose()`, to close its connections.

## Tokens

With `client_id`, `client_secret`, and `scopes`, the client asks for an access token, uses it again, and replaces it shortly before it expires. After a 401 it gets one new token and sends the request once more.

For a player who used Log in with OPEN, pass the player's token instead: `OpenClient(access_token=token)`. The client never refreshes that one. Refresh it yourself, where you store it.

## Waiting after a 429

The client waits the seconds OPEN asks for, once for each call, up to `max_wait_seconds` (60 by default). After a second 429, or when the wait is longer, it raises `OpenRateLimitError`. With `max_wait_seconds=0` it never waits.

Nothing else is sent again. After a timeout or a server error, OPEN may or may not have handled the request. The integration guide's [Idempotency](https://partner.openpb.org/guides/integration/#idempotency) section says what to do:

- **A match.** Send it again with the same `external_id`, within 30 days of the date played. OPEN never records it twice. An `errors` item with the code `duplicate_external_id` means the first request was recorded.
- **A correction or a void.** Do not repeat it before you read the match. The first one voids it, so its status, and its `correction`, tell you whether OPEN has it.

## Errors

```python
from openpickleball_client import OpenError, OpenRateLimitError

try:
    recorded = submit_partner_match.sync(client=client, body=match)
except OpenRateLimitError as error:
    print("Try again in", error.retry_after, "seconds")
except OpenError as error:
    print(error.status, error.code, error.message)
    for detail in error.errors:
        print(detail.field, detail.code, detail.message)
```

Compare `code`, never `message`. The [error codes](https://partner.openpb.org/error-codes/) page lists them. `code` is `None` when the answer was not OPEN's, such as a proxy's error page. The token endpoint's errors use the same type.

`code` is also `None` for a success answer whose JSON this client cannot read.

A request that cannot be sent, or is too slow, raises [httpx2](https://pypi.org/project/httpx2/)'s own error, an `httpx2.TransportError`. `timeout_seconds` (30 by default) is the limit for each step of a request: connecting, sending, and each wait for more of the answer. A whole call can take longer. When the token request is what failed, the first error is usually in `__cause__`. An answer that breaks off or is not valid HTTP raises an `httpx2.RemoteProtocolError` with no more detail, since the detail can quote a token. A connection that is reset gives another `httpx2.TransportError`.

An option that does not fit, or a path value that is empty, `.`, or `..`, raises `ValueError` before anything is sent.

This client's own errors, log lines, and `repr` never show your secret or a token. Neither do its own variables in a traceback.

**Check your error tracker.** Some record the local variables of every frame in a traceback. When a request cannot be sent, is too slow, or is cancelled, or when the connection fails part way through the answer, the traceback has the HTTP library's own frames. Their variables can hold the request or the answer, with a token or your secret in it. Set the tracker to record no local variables. That is the surer choice. The other is to leave out those of `httpx2`, `httpcore2`, `h11`, and `anyio`. Keep the secret out of your own variables too.

## License

Apache-2.0. Some generated code comes from openapi-python-client's templates, under the MIT License. See `THIRD_PARTY_NOTICES`.

Report a problem in the [clients repository](https://github.com/openpickleball/clients/issues). Never put a real secret or real player data in an issue.
