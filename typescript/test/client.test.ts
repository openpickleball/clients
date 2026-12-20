// SPDX-License-Identifier: Apache-2.0
// The hand-written layer, through the typed calls.

import assert from "node:assert/strict";
import { type TestContext, test } from "node:test";
import { inspect } from "node:util";
import { clock } from "../src/clock.ts";
import {
  createOpenClient,
  type OpenClientOptions,
  OpenError,
  OpenRateLimitError,
  VERSION,
} from "../src/index.ts";
import { type FakeOpen, RATINGS, refusal, SECRET, startFakeOpen } from "./fake-server.ts";

const CODE = "P-7K3M-QX9H";

interface Limits {
  baseUrl?: string;
  maxWaitSeconds?: number;
  timeoutSeconds?: number;
}

function openClient(fake: FakeOpen, limits: Limits = {}, clientSecret = SECRET) {
  return createOpenClient({
    clientId: "made-up-id",
    clientSecret,
    scopes: ["ratings:read"],
    baseUrl: fake.baseUrl,
    ...limits,
  });
}

function playerClient(fake: FakeOpen) {
  return createOpenClient({ accessToken: "player-token", baseUrl: fake.baseUrl });
}

async function read(client: ReturnType<typeof openClient>, signal?: AbortSignal) {
  const { data } = await client.GET("/api/v1/partner/players/{code}/ratings", {
    params: { path: { code: CODE } },
    ...(signal && { signal }),
  });
  return data;
}

async function caught(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise;
  } catch (error) {
    return error;
  }
  return assert.fail("The call must fail.");
}

async function refused(promise: Promise<unknown>): Promise<OpenError> {
  const error = await caught(promise);
  assert.ok(error instanceof OpenError, inspect(error));
  return error;
}

async function limited(promise: Promise<unknown>): Promise<OpenRateLimitError> {
  const error = await caught(promise);
  assert.ok(error instanceof OpenRateLimitError, inspect(error));
  return error;
}

/** Record each wait instead of waiting. */
function recordWaits(context: TestContext): number[] {
  const waits: number[] = [];
  context.mock.method(clock, "sleep", async (seconds: number) => {
    waits.push(seconds);
  });
  return waits;
}

function setTime(context: TestContext): { now: number } {
  const time = { now: 1000 };
  context.mock.method(clock, "now", () => time.now);
  return time;
}

const pause = (milliseconds: number) => new Promise((resolve) => setTimeout(resolve, milliseconds));

// Options

test("refuses options that do not fit", () => {
  const credentials = { clientId: "a", clientSecret: "b", scopes: ["ratings:read"] };
  const wrong: object[] = [
    {},
    { clientId: "a", clientSecret: "b" },
    { clientId: "a", scopes: ["ratings:read"] },
    { ...credentials, scopes: [] },
    { ...credentials, scopes: "ratings:read" },
    { ...credentials, clientId: "" },
    { accessToken: "" },
    { accessToken: "t", ...credentials },
    { accessToken: "t", scopes: ["ratings:read"] },
    { accessToken: "t", maxWaitSeconds: -1 },
    { accessToken: "t", maxWaitSeconds: Number.NaN },
    { accessToken: "t", timeoutSeconds: 0 },
    { accessToken: "t", timeoutSeconds: Number.POSITIVE_INFINITY },
    // A longer timer than JavaScript has would fire at once.
    { accessToken: "t", timeoutSeconds: 3_000_000 },
  ];
  for (const options of wrong) {
    assert.throws(() => createOpenClient(options as OpenClientOptions), TypeError);
  }
});

test("refuses a base URL a secret must not go to", () => {
  for (const baseUrl of [
    "http://api.example",
    "http://localhost.example",
    "http://127.0.0.1.example",
    "ftp://localhost",
    "api.openpb.org",
    "https://",
    "https://someone:hunter2@api.example",
    "https://api.example/?a=b",
    "https://api.example/#x",
  ]) {
    assert.throws(
      () => createOpenClient({ accessToken: "t", baseUrl }),
      (error: unknown) =>
        error instanceof TypeError &&
        error.message.includes("baseUrl") &&
        !inspect(error).includes("hunter2"),
      baseUrl,
    );
  }
});

test("accepts https and this machine", () => {
  for (const baseUrl of [
    "https://api.example",
    "https://api.example/open/",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://127.1.2.3",
    "http://[::1]:8000",
  ]) {
    createOpenClient({ accessToken: "t", baseUrl });
  }
});

test("uses production when no base URL is given", async (context) => {
  const fetched = context.mock.method(globalThis, "fetch", async () => Response.json(RATINGS));

  await read(createOpenClient({ accessToken: "t" }));

  const request = fetched.mock.calls[0]?.arguments as unknown as [Request];
  assert.equal(request[0].url, `https://api.openpb.org/api/v1/partner/players/${CODE}/ratings`);
});

test("keeps a path in the base URL", async (context) => {
  const fake = await startFakeOpen(context);

  await read(openClient(fake, { baseUrl: `${fake.baseUrl}/open/` }));

  assert.deepEqual(
    fake.received.map((request) => request.path),
    ["/open/oauth/token/", `/open/api/v1/partner/players/${CODE}/ratings`],
  );
});

// Tokens

test("gets a token and reads", async (context) => {
  const fake = await startFakeOpen(context);
  const client = createOpenClient({
    clientId: "made-up-id",
    clientSecret: SECRET,
    scopes: ["ratings:read", "matches:read"],
    baseUrl: fake.baseUrl,
  });

  const ratings = await read(client);

  assert.equal(ratings.code, CODE);
  assert.equal(ratings.demonstration, true);
  const [request] = fake.tokenRequests();
  assert.equal(request?.method, "POST");
  assert.deepEqual(Object.fromEntries(new URLSearchParams(request?.body)), {
    grant_type: "client_credentials",
    scope: "ratings:read matches:read",
  });
  assert.match(request?.headers["content-type"] ?? "", /^application\/x-www-form-urlencoded/);
  const [scheme, value] = (request?.headers.authorization ?? "").split(" ");
  assert.equal(scheme, "Basic");
  // Form-encoded before Base64 (RFC 6749, section 2.3.1).
  assert.equal(atob(value ?? ""), "made-up-id:made-up+client+secret%3A+100%25%2B1");
  assert.deepEqual(fake.tokensSent(), ["made-up-token-1"]);
});

test("names itself and its version", async (context) => {
  const fake = await startFakeOpen(context);

  await read(openClient(fake));

  const agents = new Set(fake.received.map((request) => request.headers["user-agent"]));
  assert.deepEqual([...agents], [`openpickleball-client-typescript/${VERSION}`]);
});

test("reuses its token", async (context) => {
  const fake = await startFakeOpen(context);
  const client = openClient(fake);

  await read(client);
  await read(client);
  await read(client);

  assert.equal(fake.tokenRequests().length, 1);
});

for (const [expiresIn, later, requests] of [
  [60, 50, 1],
  [60, 56, 2],
  [3600, 3500, 1],
  [3600, 3545, 2],
] as const) {
  test(`a ${expiresIn} second token after ${later} seconds: ${requests} requests`, async (context) => {
    const fake = await startFakeOpen(context);
    const time = setTime(context);
    fake.expiresIn = expiresIn;
    const client = openClient(fake);

    await read(client);
    time.now += later;
    await read(client);

    assert.equal(fake.tokenRequests().length, requests);
  });
}

test("keeps a token that names no lifetime", async (context) => {
  for (const expiresIn of [null, undefined]) {
    const fake = await startFakeOpen(context);
    fake.expiresIn = expiresIn;
    const client = openClient(fake);

    await read(client);
    await read(client);

    assert.equal(fake.tokenRequests().length, 1);
  }
});

test("calls at the same time ask for one token", async (context) => {
  const fake = await startFakeOpen(context);
  fake.tokenAnswers = [fake.token("shared", () => pause(100))];
  const client = openClient(fake);

  await Promise.all(Array.from({ length: 8 }, () => read(client)));

  assert.equal(fake.tokenRequests().length, 1);
  assert.deepEqual(new Set(fake.tokensSent()), new Set(["shared"]));
});

test("a failed token request is shared and then forgotten", async (context) => {
  const fake = await startFakeOpen(context);
  fake.tokenAnswers = [{ status: 500, before: () => pause(100) }];
  const client = openClient(fake);

  const results = await Promise.allSettled(Array.from({ length: 4 }, () => read(client)));

  assert.ok(results.every((result) => result.status === "rejected"));
  assert.equal(fake.tokenRequests().length, 1);
  assert.equal((await read(client)).code, CODE);
});

test("a cancelled call does not take the token from others", async (context) => {
  const fake = await startFakeOpen(context);
  fake.tokenAnswers = [fake.token("shared", () => pause(200))];
  const client = openClient(fake);
  const controller = new AbortController();

  const first = caught(read(client, controller.signal));
  const second = read(client);
  await pause(50);
  controller.abort();

  assert.equal(((await first) as Error).name, "AbortError");
  assert.equal(fake.apiRequests().length, 0);
  assert.equal((await second).code, CODE);
  assert.equal(fake.tokenRequests().length, 1);
});

for (const status of [401, 429]) {
  test(`a cancel whose reason is an OpenError ${status} is no answer of OPEN`, async (context) => {
    const fake = await startFakeOpen(context);
    const client = openClient(fake);
    await read(client);
    fake.apiAnswers = [{ before: () => pause(300) }];
    const controller = new AbortController();
    const reason =
      status === 429
        ? new OpenRateLimitError(429, "made_up", "The platform's own.", [], 0)
        : new OpenError(401, "made_up", "The platform's own.");

    const cancelled = caught(read(client, controller.signal));
    await pause(50);
    controller.abort(reason);

    assert.equal(await cancelled, reason);
    // The token was good, so the next call uses it again.
    assert.equal((await read(client)).code, CODE);
    assert.equal(fake.tokenRequests().length, 1);
  });
}

// 401

test("after a 401 gets a new token and sends once more", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [refusal(401, "unauthorized")];

  assert.equal((await read(openClient(fake))).code, CODE);
  assert.deepEqual(fake.tokensSent(), ["made-up-token-1", "made-up-token-2"]);
});

test("a second 401 is an error", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [refusal(401, "unauthorized"), refusal(401, "unauthorized")];

  const error = await refused(read(openClient(fake)));

  assert.deepEqual([error.status, error.code], [401, "unauthorized"]);
  assert.equal(fake.apiRequests().length, 2);
});

test("never replaces a player's token", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [refusal(401, "unauthorized")];

  assert.equal((await refused(read(playerClient(fake)))).status, 401);
  assert.deepEqual(fake.tokensSent(), ["player-token"]);
  assert.equal(fake.tokenRequests().length, 0);
});

test("uses the token another call already got", async (context) => {
  const fake = await startFakeOpen(context);
  const client = openClient(fake);
  await read(client);
  // The second refusal arrives after the first call has its new token.
  fake.apiAnswers = [
    { status: 401, before: () => pause(50) },
    { status: 401, before: () => pause(250) },
  ];

  await Promise.all([read(client), read(client)]);

  assert.equal(fake.tokenRequests().length, 2);
  assert.deepEqual(fake.tokensSent().sort(), [
    ...Array.from({ length: 3 }, () => "made-up-token-1"),
    ...Array.from({ length: 2 }, () => "made-up-token-2"),
  ]);
});

test("sends the same body again", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [
    refusal(401, "unauthorized"),
    refusal(429, "throttled", { "Retry-After": "0" }),
    refusal(422, "invalid"),
  ];

  await refused(
    openClient(fake).PATCH("/api/v1/partner/webhooks/{code}", {
      params: { path: { code: "W-1" } },
      body: { url: "https://platform.example/hook" },
    }),
  );

  const sent = fake.apiRequests();
  assert.equal(sent.length, 3);
  for (const request of sent) {
    assert.equal(request.method, "PATCH");
    assert.equal(request.body, '{"url":"https://platform.example/hook"}');
    assert.equal(request.headers["content-type"], "application/json");
  }
});

// 429

test("waits once after a 429", async (context) => {
  for (const make of [openClient, playerClient]) {
    const fake = await startFakeOpen(context);
    const waits = recordWaits(context);
    fake.apiAnswers = [refusal(429, "throttled", { "Retry-After": "7" })];

    assert.equal((await read(make(fake))).code, CODE);
    assert.deepEqual(waits, [7]);
    context.mock.restoreAll();
  }
});

test("a second 429 is an error", async (context) => {
  const fake = await startFakeOpen(context);
  const waits = recordWaits(context);
  fake.apiAnswers = ["7", "8"].map((after) => refusal(429, "throttled", { "Retry-After": after }));

  assert.equal((await limited(read(openClient(fake)))).retryAfter, 8);
  assert.deepEqual(waits, [7]);
});

for (const [header, readAs] of [
  [undefined, undefined],
  ["", undefined],
  ["soon", undefined],
  ["-1", undefined],
  ["1.5", undefined],
  ["Wed, 21 Oct 2026 07:28:00 GMT", undefined],
  ["1".repeat(5000), undefined],
  ["61", 61],
] as const) {
  test(`does not wait for Retry-After ${header?.slice(0, 30)}`, async (context) => {
    const fake = await startFakeOpen(context);
    const waits = recordWaits(context);
    fake.apiAnswers = [
      refusal(429, "throttled", header === undefined ? {} : { "Retry-After": header }),
    ];

    assert.equal((await limited(read(openClient(fake)))).retryAfter, readAs);
    assert.deepEqual(waits, []);
  });
}

test("the platform sets the wait limit", async (context) => {
  const fake = await startFakeOpen(context);
  const waits = recordWaits(context);
  const answer = refusal(429, "throttled", { "Retry-After": "61" });
  fake.apiAnswers = [answer];
  await limited(read(openClient(fake, { maxWaitSeconds: 0 })));
  assert.deepEqual(waits, []);

  fake.apiAnswers = [answer];
  await read(openClient(fake, { maxWaitSeconds: 120 }));
  assert.deepEqual(waits, [61]);
});

test("never waits longer than a timer can", async (context) => {
  const fake = await startFakeOpen(context);
  const waits = recordWaits(context);
  fake.apiAnswers = [refusal(429, "throttled", { "Retry-After": "3000000" })];

  await limited(read(openClient(fake, { maxWaitSeconds: Number.POSITIVE_INFINITY })));

  assert.deepEqual(waits, []);
});

test("waits for the token endpoint too", async (context) => {
  const fake = await startFakeOpen(context);
  const waits = recordWaits(context);
  fake.tokenAnswers = [refusal(429, "throttled", { "Retry-After": "3" })];

  assert.equal((await read(openClient(fake))).code, CODE);
  assert.deepEqual(waits, [3]);
  assert.equal(fake.tokenRequests().length, 2);
});

test("one call waits once in all", async (context) => {
  const fake = await startFakeOpen(context);
  const waits = recordWaits(context);
  fake.tokenAnswers = [refusal(429, "throttled", { "Retry-After": "3" })];
  fake.apiAnswers = [refusal(429, "throttled", { "Retry-After": "4" })];

  assert.equal((await limited(read(openClient(fake)))).retryAfter, 4);
  assert.deepEqual(waits, [3]);
});

test("handles one 401 and one 429 in either order", async (context) => {
  for (const order of [1, -1]) {
    const fake = await startFakeOpen(context);
    const waits = recordWaits(context);
    const answers = [
      refusal(401, "unauthorized"),
      refusal(429, "throttled", { "Retry-After": "2" }),
    ];
    fake.apiAnswers = order === 1 ? answers : answers.reverse();

    assert.equal((await read(openClient(fake))).code, CODE);
    assert.deepEqual(waits, [2]);
    assert.equal(fake.tokensSent().at(-1), "made-up-token-2");
    assert.equal(fake.tokenRequests().length, 2);
    context.mock.restoreAll();
  }
});

test("really waits, and stops waiting when cancelled", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [refusal(429, "throttled", { "Retry-After": "1" })];
  const before = performance.now();
  await read(openClient(fake));
  assert.ok(performance.now() - before > 950);

  fake.apiAnswers = [refusal(429, "throttled", { "Retry-After": "30" })];
  const error = (await caught(read(openClient(fake), AbortSignal.timeout(100)))) as Error;
  assert.equal(error.name, "TimeoutError");
  assert.ok(performance.now() - before < 5000);
});

// Errors

test("an error has its status, code, message, and errors", async (context) => {
  const fake = await startFakeOpen(context);
  const errors = [
    { field: "external_id", code: "duplicate", message: "Sent.", existing_code: "M-1" },
    { field: "games", code: "odd", message: "Odd." },
  ];
  fake.apiAnswers = [
    { status: 409, body: { code: "a_code_from_next_year", message: "Not today.", errors } },
  ];

  const error = await refused(read(openClient(fake)));

  assert.ok(!(error instanceof OpenRateLimitError));
  assert.equal(error.name, "OpenError");
  assert.deepEqual(
    [error.status, error.code, error.message],
    [409, "a_code_from_next_year", "Not today."],
  );
  assert.deepEqual(error.errors, [
    { field: "external_id", code: "duplicate", message: "Sent.", existingCode: "M-1" },
    { field: "games", code: "odd", message: "Odd.", existingCode: undefined },
  ]);
});

test("an answer with no error body still raises", async (context) => {
  const fake = await startFakeOpen(context);
  const bodies = ["", "<html>Bad gateway</html>", "[]", '"text"', "{}", '{"code": 5}', "null"];
  const client = openClient(fake);
  for (const status of [400, 403, 404, 413, 418, 422, 429, 500, 502, 503]) {
    for (const body of [...bodies, Buffer.from([0xff, 0xfe])]) {
      fake.apiAnswers = [{ status, body }];
      const before = fake.apiRequests().length;

      const error = await refused(read(client));

      assert.deepEqual([error.status, error.code, error.errors], [status, undefined, []]);
      assert.ok(error.message.includes(String(status)));
      assert.ok(!inspect(error).includes("<html>"));
      assert.equal(fake.apiRequests().length, before + 1);
    }
  }
});

test("keeps the code when the field errors are odd", async (context) => {
  const fake = await startFakeOpen(context);
  const odd = [null, "x", [1], [null], [{ field: "a" }], [{ field: 1, code: 2, message: 3 }]];
  for (const errors of odd) {
    fake.apiAnswers = [{ status: 422, body: { code: "c", message: "m", errors } }];

    const error = await refused(read(openClient(fake)));

    assert.deepEqual([error.code, error.message, error.errors], ["c", "m", []]);
  }
});

test("does not follow a redirect", async (context) => {
  const fake = await startFakeOpen(context);
  const headers = { Location: `${fake.baseUrl}/elsewhere` };
  for (const status of [301, 302, 307, 308, 304]) {
    fake.apiAnswers = [{ status, headers }];
    const before = fake.apiRequests().length;

    assert.equal((await refused(read(openClient(fake)))).status, status);
    assert.equal(fake.apiRequests().length, before + 1);
  }

  fake.apiAnswers = [{ status: 307, headers }];
  const asksToFollow = openClient(fake).GET("/api/v1/partner/clubs", { redirect: "follow" });
  assert.equal((await refused(asksToFollow)).status, 307);

  fake.tokenAnswers = [{ status: 307, headers }];
  assert.equal((await refused(read(openClient(fake)))).status, 307);
  assert.ok(fake.received.every((request) => request.path !== "/elsewhere"));
});

test("an OAuth error uses the same type", async (context) => {
  for (const status of [400, 401]) {
    const fake = await startFakeOpen(context);
    fake.tokenAnswers = [
      { status, body: { error: "invalid_client", error_description: "Wrong." } },
    ];

    const error = await refused(read(openClient(fake)));

    assert.deepEqual(
      [error.status, error.code, error.message],
      [status, "invalid_client", "Wrong."],
    );
    assert.equal(fake.received.length, 1);
  }
});

test("the token endpoint can answer an API error", async (context) => {
  const fake = await startFakeOpen(context);
  fake.tokenAnswers = [refusal(413, "too_large")];

  const error = await refused(read(openClient(fake)));

  assert.deepEqual([error.status, error.code], [413, "too_large"]);
});

test("a token answer with no usable token raises", async (context) => {
  const fake = await startFakeOpen(context);
  const tokens = [{ access_token: "" }, { access_token: 5 }, { access_token: "a\nb" }];
  for (const body of ["", "<html>", {}, [], ...tokens]) {
    fake.tokenAnswers = [{ body }];

    const error = await refused(read(openClient(fake)));

    assert.deepEqual([error.status, error.code], [200, undefined]);
  }
  assert.equal(fake.apiRequests().length, 0);
});

test("a success that is not JSON raises", async (context) => {
  const fake = await startFakeOpen(context);
  for (const body of ["", "<html>Sign in to the wifi</html>"]) {
    fake.apiAnswers = [{ body }];

    const error = await refused(read(openClient(fake)));

    assert.deepEqual([error.status, error.code], [200, undefined]);
  }
});

test("sends nothing again after a server error", async (context) => {
  for (const status of [500, 502, 503, 504]) {
    const fake = await startFakeOpen(context);
    fake.apiAnswers = [{ status, headers: { "Retry-After": "0" } }];

    await refused(read(openClient(fake)));

    assert.equal(fake.apiRequests().length, 1);
  }
});

test("sends nothing again after a timeout", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [{ body: RATINGS, before: () => pause(600) }];

  const error = await caught(read(openClient(fake, { timeoutSeconds: 0.2 })));

  assert.equal((error as Error).name, "TimeoutError");
  assert.equal(fake.apiRequests().length, 1);
});

test("a refused connection is fetch's own error", async () => {
  const client = createOpenClient({ accessToken: "t", baseUrl: "http://127.0.0.1:1" });

  const error = await caught(read(client));

  assert.ok(error instanceof TypeError);
  assert.ok(!(error instanceof OpenError));
});

// The calls

test("a call with no answer body has no data", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [{ status: 204 }];

  const { data, response } = await openClient(fake).DELETE("/api/v1/partner/matches/{code}", {
    params: { path: { code: "M-1" } },
  });

  assert.equal(data, undefined);
  assert.equal(response.status, 204);
  assert.equal(fake.apiRequests()[0]?.body, "");
  assert.equal(fake.apiRequests()[0]?.headers["content-type"], undefined);
});

test("keeps values and fields it does not know", async (context) => {
  const fake = await startFakeOpen(context);
  const triples = { reliability_level: "a_level_from_next_year", new_field: 5 };
  fake.apiAnswers = [{ body: { ...RATINGS, demonstration: false, ratings: { triples } } }];

  const ratings = await read(openClient(fake));

  assert.equal(ratings.demonstration, false);
  assert.deepEqual(ratings.ratings.triples, triples);
});

test("a code cannot leave its place in the path", async (context) => {
  const fake = await startFakeOpen(context);

  await openClient(fake).GET("/api/v1/partner/players/{code}/ratings", {
    params: { path: { code: "//evil.example/x?y#z" } },
  });

  assert.equal(
    fake.apiRequests()[0]?.path,
    "/api/v1/partner/players/%2F%2Fevil.example%2Fx%3Fy%23z/ratings",
  );
});

test("the token goes to no other origin", async (context) => {
  const fake = await startFakeOpen(context);
  const other = await startFakeOpen(context);
  const path = "/api/v1/partner/clubs";

  const error = await caught(openClient(fake).GET(path, { baseUrl: other.baseUrl }));

  assert.ok(error instanceof TypeError);
  assert.deepEqual(other.received, []);
  // A fetch given to one call would leave this layer out.
  const own = context.mock.fn(async () => Response.json({}));
  await openClient(fake).GET(path, { fetch: own });
  assert.equal(own.mock.callCount(), 0);
});

test("replaces an Authorization header given to a call", async (context) => {
  const fake = await startFakeOpen(context);

  await openClient(fake).GET("/api/v1/partner/clubs", {
    headers: { Authorization: "Bearer other", "X-Platform": "made-up" },
  });

  assert.deepEqual(fake.tokensSent(), ["made-up-token-1"]);
  assert.equal(fake.apiRequests()[0]?.headers["x-platform"], "made-up");
});

// Secrets

function everythingShown(error: unknown): string {
  const all = { depth: 20, showHidden: true, maxStringLength: null };
  return [inspect(error, all), String(error), JSON.stringify(error)].join("\n");
}

const failures: Record<string, (fake: FakeOpen) => void> = {
  "a refused secret": (fake) => {
    fake.tokenAnswers = [{ status: 401, body: { error: "invalid_client" } }];
  },
  "an unusable token": (fake) => {
    fake.tokenAnswers = [fake.token("made-up-token-\n")];
  },
  "a refused token": (fake) => {
    fake.apiAnswers = [refusal(401, "unauthorized"), refusal(401, "unauthorized")];
  },
  "a limit": (fake) => {
    fake.apiAnswers = [refusal(429, "throttled")];
  },
  "a page": (fake) => {
    fake.apiAnswers = [{ body: "<html>" }];
  },
  "a slow token": (fake) => {
    fake.tokenAnswers = [{ body: {}, before: () => pause(400) }];
  },
  "a slow answer": (fake) => {
    fake.apiAnswers = [{ body: RATINGS, before: () => pause(400) }];
  },
};

for (const [name, breakIt] of Object.entries(failures)) {
  test(`no error or log shows a secret: ${name}`, async (context) => {
    const fake = await startFakeOpen(context);
    const lines: unknown[] = [];
    for (const method of ["debug", "log", "info", "warn", "error"] as const) {
      context.mock.method(console, method, (...line: unknown[]) => lines.push(line));
    }
    breakIt(fake);
    const client = openClient(fake, { timeoutSeconds: 0.2 });

    const error = await caught(read(client));

    const basic = fake.tokenRequests()[0]?.headers.authorization?.replace("Basic ", "") ?? "";
    assert.ok(basic);
    const shown = [everythingShown(error), everythingShown(client), inspect(lines)].join("\n");
    for (const secret of [SECRET, "made-up+client+secret", basic, "made-up-token-"]) {
      assert.ok(!shown.includes(secret), name);
    }
    assert.deepEqual(lines, []);
  });
}

test("refuses a token no header can carry, without showing it", () => {
  for (const accessToken of ["player-token\n", "player token", "player-tokén"]) {
    assert.throws(
      () => createOpenClient({ accessToken }),
      (error: unknown) =>
        error instanceof TypeError &&
        error.message.includes("accessToken") &&
        !error.message.includes("player"),
    );
  }
});

test("a secret with any character is sent whole", async (context) => {
  const fake = await startFakeOpen(context);

  await read(openClient(fake, {}, "é:\n%"));

  const value = fake.tokenRequests()[0]?.headers.authorization?.replace("Basic ", "") ?? "";
  assert.equal(atob(value), "made-up-id:%C3%A9%3A%0A%25");
});
