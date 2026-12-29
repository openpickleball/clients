# @openpickleball/client

The TypeScript client for the [OPEN partner API](https://partner.openpb.org/). It gives your platform typed calls, and takes care of access tokens, waiting after a 429, and errors.

**Pilot ratings only.** No official OPEN rating is live. Pilot ratings are unofficial and can change. Confirmed matches sent during the pilot carry over and count toward official ratings. Sandbox matches never do. Every rating the API serves today is a pilot rating. Show the label "Pilot rating" and the rating's reliability beside it, and never present it as an official OPEN rating. [What the pilot means](https://partner.openpb.org/#the-pilot) says more.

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
for (const [name, rating] of Object.entries(data.ratings)) {
  console.log(name, rating.rating, "reliability", rating.reliability, "demo", rating.demonstration);
}
```

Always show a rating's reliability beside it. The [integration guide](https://partner.openpb.org/guides/integration/#showing-open-ratings) has all the display rules.

In production, leave out `baseUrl`.

If you run Node with `NODE_USE_ENV_PROXY=1`, add `localhost` to `NO_PROXY`. Otherwise Node sends the sandbox requests, and the secret in them, to your proxy.

## Calls

Call an operation by its method and path, as the [API reference](https://partner.openpb.org/api/) writes them: `open.GET`, `open.POST`, `open.PUT`, `open.PATCH`, and `open.DELETE`. Each returns `data`, typed, and `response`, for the status and the headers. `data` is `undefined` when the answer has no body.

### Send a match

This needs the `matches:write` scope, so the example makes a client with it. Set `EVENT` to your Event's OPEN Code, and `PLAYER` and `OPPONENT` to the OPEN Codes of two players. The sandbox prints all three.

```ts
import type { components } from "@openpickleball/client";

const { EVENT = "", OPPONENT = "" } = process.env;
const sender = createOpenClient({
  ...credentials,
  scopes: ["matches:write"],
  baseUrl: OPEN_BASE_URL,
});
const yesterday = new Date(Date.now() - 24 * 60 * 60 * 1000);
const body: components["schemas"]["MatchSubmissionIn"] = {
  external_id: "my-league-match-1",
  event: EVENT,
  played_on: yesterday.toISOString().slice(0, 10),
  format: "singles",
  team_a: [{ code: PLAYER }],
  team_b: [{ code: OPPONENT }],
  games: [{ team_a: 11, team_b: 7 }],
};
const { data: recorded } = await sender.POST("/api/v1/partner/matches", { body });
console.log(recorded.code, recorded.status);
```

The date played must be within the last 30 days. Give each match an `external_id` of its own: it is how OPEN knows a match it already has. You can also name a player by `platform_player_id`, your own ID for them, once it is linked.

### Good to know

The types are exported as `components`, such as `components["schemas"]["MatchSubmissionIn"]`.

OPEN may add a value to an answer's enum at any time, so those fields are typed as any text or number. Handle unknown values.

Make one client and keep it, so its token is used again. To cancel a call, pass `signal` beside `params`.

## Tokens

With `clientId`, `clientSecret`, and `scopes`, the client asks for an access token, uses it again, and replaces it shortly before it expires. After a 401 it gets one new token and sends the request once more.

For a player who used Log in with OPEN, pass the player's token instead: `createOpenClient({ accessToken })`. The client never refreshes that one. Refresh it yourself, where you store it.

## Waiting after a 429

The client waits the seconds OPEN asks for, once for each call, up to `maxWaitSeconds` (60 by default). After a second 429, or when the wait is longer, it throws `OpenRateLimitError`. With `maxWaitSeconds: 0` it never waits.

Nothing else is sent again. After a timeout or a server error, OPEN may or may not have handled the request. The integration guide's [Idempotency](https://partner.openpb.org/guides/integration/#idempotency) section says what to do:

- **A match.** Send it again with the same `external_id`, within 30 days of the date played. OPEN never records it twice. An `errors` item with the code `duplicate_external_id` means the first request was recorded.
- **A correction or a void.** Do not repeat it before you read the match. The first one voids it, so its status, and its `correction`, tell you whether OPEN has it.

## Errors

```ts
import { OpenError, OpenRateLimitError } from "@openpickleball/client";

try {
  await sender.POST("/api/v1/partner/matches", { body });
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

A request that cannot be sent, or takes longer than `timeoutSeconds` (30 by default), throws `fetch`'s own error: a `TypeError`, or a `DOMException` named `TimeoutError`. When the token request is what failed, the first error is in `cause`. An answer that is not valid HTTP throws a `TypeError` with no more detail, since the detail can quote a token. An answer that breaks off gives a `TypeError` too, `fetch`'s own or the client's. A body over OPEN's size limit can give `fetch`'s instead of the 413.

An option that does not fit, or a path value that is empty, `.`, or `..`, throws a `TypeError` before anything is sent.

No error or printed client shows your secret or a token, and the client writes no logs.

**Check your error tracker.** Some record the local variables of every function in a stack. This client's variables can hold the token or your secret. Set the tracker to record no local variables.

## License

Apache-2.0.

Report a problem in the [clients repository](https://github.com/openpickleball/clients/issues). Never put a real secret or real player data in an issue.
