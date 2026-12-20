# @openpickleball/client

The TypeScript client for the [OPEN partner API](https://partner.openpb.org/). It gives your platform typed calls, and takes care of access tokens, waiting after a 429, and errors.

**Demonstration ratings only.** No OPEN rating is live. Every rating the API serves today is a demonstration rating. Do not show it to players as an OPEN rating.

**For servers only.** It sends your client secret. Never put the secret in a browser or a mobile app.

## Install

```bash
npm install @openpickleball/client
```

It needs Node 22.18 or newer, and is an ES module. Its version is the version of the OPEN API release it was built from.

## Read a rating

You need a client ID and secret. The [partner sandbox](https://partner.openpb.org/guides/sandbox/) runs on your own machine and gives you both, with made-up players. Set `OPEN_BASE_URL` (such as `http://localhost:8000`), `CLIENT_ID`, `CLIENT_SECRET`, and `PLAYER` (an OPEN Code) to what it prints.

```ts
import { createOpenClient } from "@openpickleball/client";

const { CLIENT_ID = "", CLIENT_SECRET = "", OPEN_BASE_URL = "", PLAYER = "" } = process.env;
const credentials = { clientId: CLIENT_ID, clientSecret: CLIENT_SECRET, scopes: ["ratings:read"] };
const open = createOpenClient({ ...credentials, baseUrl: OPEN_BASE_URL });
const params = { path: { code: PLAYER } };
const { data } = await open.GET("/api/v1/partner/players/{code}/ratings", { params });
for (const [format, rating] of Object.entries(data.ratings)) {
  console.log(format, rating.rating, "reliability", rating.reliability, "(demonstration)");
}
```

Always show a rating's reliability beside it. The [integration guide](https://partner.openpb.org/guides/integration/#showing-open-ratings) has all the display rules.

In production, leave out `baseUrl`.

## Calls

Call an operation by its method and path, as the [API reference](https://partner.openpb.org/api/) writes them: `open.GET`, `open.POST`, `open.PUT`, `open.PATCH`, and `open.DELETE`. Each returns `data`, typed, and `response`, for the status and the headers. `data` is `undefined` when the answer has no body. To send a match:

```ts
const { data: recorded } = await open.POST("/api/v1/partner/matches", {
  body: {
    external_id: "my-league-match-1",
    event: "E-7K3M-QX9H",
    played_on: "2026-12-01",
    format: "singles",
    team_a: [{ platform_player_id: "my-player-1" }],
    team_b: [{ platform_player_id: "my-player-2" }],
    games: [{ team_a: 11, team_b: 7 }],
  },
});
```

The types are exported as `components`, such as `components["schemas"]["MatchSubmissionIn"]`.

OPEN may add a value to an answer's enum at any time, so those fields are typed as any text or number. Handle unknown values.

Make one client and keep it, so its token is used again. To cancel a call, pass `signal` beside `params`.

## Tokens

With `clientId`, `clientSecret`, and `scopes`, the client asks for an access token, uses it again, and replaces it shortly before it expires. After a 401 it gets one new token and sends the request once more.

For a player who used Log in with OPEN, pass the player's token instead: `createOpenClient({ accessToken })`. The client never refreshes that one. Refresh it yourself, where you store it.

## Waiting after a 429

The client waits the seconds OPEN asks for, once for each call, up to `maxWaitSeconds` (60 by default). After a second 429, or when the wait is longer, it throws `OpenRateLimitError`. With `maxWaitSeconds: 0` it never waits.

Nothing else is sent again. After a timeout, OPEN may or may not have handled the request. Before you send a match again, read it by its `external_id`.

## Errors

```ts
import { OpenError, OpenRateLimitError } from "@openpickleball/client";

try {
  await open.POST("/api/v1/partner/matches", { body });
} catch (error) {
  if (error instanceof OpenRateLimitError) {
    console.log("Try again in", error.retryAfter, "seconds");
  } else if (error instanceof OpenError) {
    console.log(error.status, error.code, error.message, error.errors);
  } else {
    throw error;
  }
}
```

Compare `code`, never `message`. The [error codes](https://partner.openpb.org/error-codes/) page lists them. `code` is `undefined` when the answer was not OPEN's, such as a proxy's error page. The token endpoint's errors use the same type.

A request that cannot be sent, or takes longer than `timeoutSeconds` (30 by default), throws `fetch`'s own error: a `TypeError`, or a `DOMException` named `TimeoutError`.

No error or printed client holds your secret or a token, and the client writes no logs.

## License

Apache-2.0.

Report a problem in the [clients repository](https://github.com/openpickleball/clients/issues). Never put a real secret or real player data in an issue.
