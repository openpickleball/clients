// SPDX-License-Identifier: Apache-2.0
// The built npm package against a real sandbox. sandbox/run.py starts it.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { test } from "node:test";
import {
  type components,
  createOpenClient,
  OpenError,
  OpenRateLimitError,
} from "@openpickleball/client";

function setting(name: string): string {
  return process.env[name] ?? assert.fail(`${name} is not set.`);
}

const baseUrl = setting("OPEN_BASE_URL");
const clientId = setting("CLIENT_ID");
const clientSecret = setting("CLIENT_SECRET");
const player = setting("PLAYER");
const opponent = setting("OPPONENT");
const lowLimits = process.env.LOW_LIMITS !== undefined;

const normal = { skip: lowLimits && "needs the normal limits" };
const throttled = { skip: !lowLimits && "needs the low limits" };

const all = ["ratings:read", "matches:read", "matches:write"];

function openClient(
  scopes = all,
  changes: { clientSecret?: string; maxWaitSeconds?: number } = {},
) {
  return createOpenClient({ clientId, clientSecret, scopes, baseUrl, ...changes });
}

async function read(client: ReturnType<typeof createOpenClient>, code = player) {
  const { data } = await client.GET("/api/v1/partner/players/{code}/ratings", {
    params: { path: { code } },
  });
  return data;
}

async function refused(promise: Promise<unknown>): Promise<OpenError> {
  try {
    await promise;
  } catch (error) {
    assert.ok(error instanceof OpenError, String(error));
    return error;
  }
  return assert.fail("OPEN must refuse this.");
}

function match(
  externalId: string,
  changes: Partial<components["schemas"]["MatchSubmissionIn"]> = {},
): components["schemas"]["MatchSubmissionIn"] {
  return {
    external_id: externalId,
    played_on: new Date(Date.now() - 2 * 86_400_000).toISOString().slice(0, 10),
    format: "singles",
    match_type: "league",
    team_a: [{ code: player }],
    team_b: [{ code: opponent }],
    // Not the README's score: with the same date it would be the same match.
    games: [{ team_a: 11, team_b: 5 }],
    ...changes,
  };
}

/** The tokens sent, read from the requests, since the client never shows one. */
const tokens: string[] = [];
const realFetch = globalThis.fetch;
globalThis.fetch = (input, init) => {
  const sent = input instanceof Request ? input.headers.get("Authorization") : null;
  if (sent?.startsWith("Bearer ")) {
    tokens.push(sent.slice("Bearer ".length));
  }
  return realFetch(input, init);
};

async function revoke(token: string): Promise<void> {
  const answer = await realFetch(`${baseUrl}/oauth/revoke_token/`, {
    method: "POST",
    headers: { Authorization: `Basic ${btoa(`${clientId}:${clientSecret}`)}` },
    body: new URLSearchParams({ token }),
  });
  assert.equal(answer.status, 200);
}

function readmeExamples(): string[] {
  const readme = readFileSync(setting("README"), "utf8");
  return [...readme.matchAll(/```ts\n(.*?)```/gs)].map((found) => found[1] ?? "");
}

function runExample(code: string): string {
  writeFileSync("readme.mts", code);
  // The compiler reads it too, as a reader's own project would.
  const options = "--noEmit --strict --target es2023 --module nodenext --types node";
  execFileSync("npx", ["tsc", ...options.split(" "), "readme.mts"], { stdio: "inherit" });
  return execFileSync(process.execPath, ["readme.mts"], { encoding: "utf8" });
}

test("the README reads a rating in under ten lines", normal, () => {
  const code = readmeExamples()[0] ?? "";
  const lines = code.split("\n").filter((line) => line.trim() !== "");
  assert.ok(lines.length > 0 && lines.length < 10);

  assert.match(runExample(code), /singles \d\.\d+ reliability \d/);
});

test("the README works from top to bottom", normal, () => {
  // Each example goes on from the ones before, as a reader would.
  const examples = readmeExamples();
  assert.equal(examples.length, 3);
  const name = "my-league-match-1";
  assert.ok(examples[1]?.includes(name));
  const code = examples.join("\n").replace(name, `typescript-readme-${randomUUID()}`);

  const shown = runExample(code);

  assert.match(shown, /^M-\S+ \w+$/m);
  // The last example sends the same match once more, to show an error.
  assert.match(shown, /^409 duplicate_match /m);
  assert.match(shown, /duplicate_external_id/);
});

test("reads a rating", normal, async () => {
  const ratings = await read(openClient());

  assert.equal(ratings.code, player);
  // False from the day OPEN ratings are official.
  assert.equal(typeof ratings.demonstration, "boolean");
  assert.ok((ratings.ratings.singles?.reliability ?? -1) >= 0);
});

test("submits a match once", normal, async () => {
  const client = openClient();
  const body = match(`typescript-${randomUUID()}`);

  const { data, response } = await client.POST("/api/v1/partner/matches", { body });

  assert.equal(response.status, 201);
  assert.equal(data.external_id, body.external_id);
  const error = await refused(client.POST("/api/v1/partner/matches", { body }));
  assert.deepEqual([error.status, error.code], [409, "duplicate_match"]);
  assert.deepEqual(
    error.errors.map(({ field }) => field),
    ["external_id"],
  );
});

test("400 for a scope that does not exist", normal, async () => {
  const error = await refused(read(openClient(["made:up"])));

  assert.deepEqual([error.status, error.code], [400, "invalid_scope"]);
});

test("401 for a wrong secret", normal, async () => {
  const error = await refused(read(openClient(all, { clientSecret: "made-up-wrong-secret" })));

  assert.deepEqual([error.status, error.code], [401, "invalid_client"]);
});

test("a revoked token is replaced, but never one the platform gave", normal, async () => {
  const client = openClient();
  await read(client);
  const old = tokens.at(-1) ?? "";
  await revoke(old);

  const own = createOpenClient({ accessToken: old, baseUrl });
  const error = await refused(read(own));
  assert.deepEqual([error.status, error.code], [401, "unauthorized"]);

  assert.equal((await read(client)).code, player);
  assert.notEqual(tokens.at(-1), old);
});

test("403 for a missing scope", normal, async () => {
  const error = await refused(read(openClient(["matches:read"])));

  assert.deepEqual([error.status, error.code], [403, "insufficient_scope"]);
});

test("404 for an unknown code", normal, async () => {
  const error = await refused(read(openClient(), "P-0000-0000"));

  assert.deepEqual([error.status, error.code], [404, "not_found"]);
});

/**
 * OPEN answers 413 and hangs up before it has read the body. Node's fetch can
 * then report the body it could not finish sending in place of the answer.
 */
async function answered(call: () => Promise<unknown>, tries = 10): Promise<unknown> {
  try {
    return await call();
  } catch (error) {
    const cause = error instanceof TypeError ? error.cause : undefined;
    const hungUp = cause instanceof Error && "code" in cause && cause.code === "EPIPE";
    if (!hungUp || tries === 1) {
      throw error;
    }
    return answered(call, tries - 1);
  }
}

test("413 for a body that is too large", normal, async () => {
  const body = match("typescript-too-large", { location: "x".repeat(3_000_000) });
  const error = await refused(
    answered(() => openClient().POST("/api/v1/partner/matches", { body })),
  );

  assert.deepEqual([error.status, error.code], [413, "too_large"]);
});

test("422 names the invalid field", normal, async () => {
  const body = match("typescript-too-old", { played_on: "2020-01-01" });
  const error = await refused(openClient().POST("/api/v1/partner/matches", { body }));

  assert.equal(error.status, 422);
  assert.deepEqual(
    error.errors.map(({ field, code }) => [field, code]),
    [["body.played_on", "too_old"]],
  );
});

test("429 throws past the limit, and else waits once", throttled, async () => {
  const hasty = openClient(["ratings:read"], { maxWaitSeconds: 0 });
  const error = await refused(
    (async () => {
      // Two fit in a minute. A new minute may begin once on the way, so two
      // more may fit, and the fifth never does.
      for (let sent = 0; sent < 5; sent += 1) {
        await read(hasty);
      }
    })(),
  );
  const refusedAt = performance.now();
  assert.ok(error instanceof OpenRateLimitError);
  assert.equal(error.code, "throttled");
  const { retryAfter = 0 } = error;
  assert.ok(retryAfter >= 1 && retryAfter <= 60);

  // From the refusal on: the minute may end before this call begins.
  assert.equal((await read(openClient(["ratings:read"]))).code, player);
  assert.ok((performance.now() - refusedAt) / 1000 >= retryAfter - 1);
});
