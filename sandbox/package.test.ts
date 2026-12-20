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

function openClient(scopes = all, changes: { clientSecret?: string; maxWaitSeconds?: number } = {}) {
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
    games: [{ team_a: 11, team_b: 7 }],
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

test("the README reads a rating in under ten lines", normal, () => {
  const code = /```ts\n(.*?)```/s.exec(readFileSync(setting("README"), "utf8"))?.[1] ?? "";
  const lines = code.split("\n").filter((line) => line.trim() !== "");
  assert.ok(lines.length > 0 && lines.length < 10);
  writeFileSync("readme.mts", code);

  const shown = execFileSync(process.execPath, ["readme.mts"], { encoding: "utf8" });

  assert.match(shown, /singles \d\.\d+ reliability \d/);
});

test("reads a rating", normal, async () => {
  const ratings = await read(openClient());

  assert.equal(ratings.code, player);
  assert.equal(ratings.demonstration, true);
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

test("413 for a body that is too large", normal, async () => {
  const body = match("typescript-too-large", { location: "x".repeat(3_000_000) });
  const error = await refused(openClient().POST("/api/v1/partner/matches", { body }));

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
      for (let sent = 0; sent < 4; sent += 1) {
        await read(hasty);
      }
    })(),
  );
  assert.ok(error instanceof OpenRateLimitError);
  assert.equal(error.code, "throttled");
  const { retryAfter = 0 } = error;
  assert.ok(retryAfter >= 1 && retryAfter <= 60);

  const started = performance.now();
  assert.equal((await read(openClient(["ratings:read"]))).code, player);
  assert.ok((performance.now() - started) / 1000 >= retryAfter - 1);
});
