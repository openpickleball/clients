// SPDX-License-Identifier: Apache-2.0
// An answer that is not valid HTTP can hold a token, and fetch's error quotes it.
// Callers that share a token request each get an error of their own.

import assert from "node:assert/strict";
import { test } from "node:test";
import { inspect } from "node:util";
import { createOpenClient, OpenError, OpenRateLimitError } from "../src/index.ts";
import { type Answer, type FakeOpen, refusal, SECRET, startFakeOpen } from "./fake-server.ts";

const PATH = "/api/v1/partner/players/{code}/ratings";
const params = { path: { code: "P-7K3M-QX9H" } };
const own = { clientId: "made-up-id", clientSecret: SECRET, scopes: ["ratings:read"] };
const BODY = '{"access_token":"made-up-private","secret":"made-up-private"}';
const HEAD = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n";
const ANSWERS = {
  "that is not in chunks": `${HEAD}Transfer-Encoding: chunked\r\n\r\n${BODY}\r\n`,
  "with a line that is no header": `${HEAD}made-up-private\r\n\r\n`,
};

async function failureOf(call: Promise<unknown>): Promise<Error> {
  try {
    await call;
  } catch (error) {
    assert.ok(error instanceof Error);
    return error;
  }
  return assert.fail("The call went through.");
}

for (const [name, raw] of Object.entries(ANSWERS)) {
  for (const asked of ["token", "call"]) {
    test(`does not quote an answer ${name}, for a ${asked}`, async (context) => {
      const fake = await startFakeOpen(context);
      (asked === "token" ? fake.tokenAnswers : fake.apiAnswers).push({ raw });
      const options = asked === "token" ? own : { accessToken: "player-token" };
      const client = createOpenClient({ ...options, baseUrl: fake.baseUrl });

      const error = await failureOf(client.GET(PATH, { params }));

      assert.ok(error instanceof TypeError);
      assert.equal(error.message, "OPEN's answer broke off or was not valid HTTP.");
      assert.equal(error.cause, undefined);
      const shown = inspect(error, { depth: Number.POSITIVE_INFINITY, showHidden: true });
      assert.ok(!shown.includes("made-up-private"), shown);
    });
  }
}

async function failForTwo(fake: FakeOpen, answer?: Answer): Promise<[Error, Error]> {
  if (answer) {
    fake.tokenAnswers = [answer];
  }
  const client = createOpenClient({ ...own, baseUrl: fake.baseUrl, timeoutSeconds: 0.2 });
  const call = () => failureOf(client.GET(PATH, { params }));
  const errors = await Promise.all([call(), call()]);
  assert.ok(fake.tokenRequests().length <= 1);
  assert.notEqual(errors[0], errors[1]);
  return errors;
}

test("callers that share a refusal each get their own error", async (context) => {
  const fake = await startFakeOpen(context);
  const [first, second] = await failForTwo(fake, refusal(403, "forbidden"));

  assert.ok(first instanceof OpenError && second instanceof OpenError);
  assert.deepEqual(first, second);
  assert.equal(first.code, "forbidden");
});

test("callers that share a 429 each get their own error", async (context) => {
  const fake = await startFakeOpen(context);
  const answer = refusal(429, "rate_limited", { "Retry-After": "90" });
  const [first, second] = await failForTwo(fake, answer);

  assert.ok(first instanceof OpenRateLimitError && second instanceof OpenRateLimitError);
  assert.equal(first.retryAfter, 90);
  assert.deepEqual(first, second);
});

test("callers that share a broken answer each get their own error", async (context) => {
  const fake = await startFakeOpen(context);
  const errors = await failForTwo(fake, { raw: ANSWERS["that is not in chunks"] });

  for (const error of errors) {
    assert.ok(error instanceof TypeError);
    assert.equal(error.cause, undefined);
  }
});

test("callers that share a timeout each get their own error", async (context) => {
  const fake = await startFakeOpen(context);
  const before = () => new Promise((resolve) => setTimeout(resolve, 600));
  const [first, second] = await failForTwo(fake, { before });

  for (const error of [first, second]) {
    assert.ok(error instanceof DOMException);
    assert.equal(error.name, "TimeoutError");
    assert.ok(error.cause instanceof DOMException);
    assert.equal(error.message, error.cause.message);
  }
  assert.equal(first.cause, second.cause);
});

test("callers that share a refused connection each get their own error", async (context) => {
  const fake = await startFakeOpen(context);
  fake.baseUrl = "http://127.0.0.1:1";
  const [first, second] = await failForTwo(fake);

  for (const error of [first, second]) {
    assert.ok(error instanceof TypeError);
    assert.ok(error.cause instanceof TypeError);
    assert.ok(error.cause.cause instanceof Error);
  }
  assert.equal(first.cause, second.cause);
});

for (const lifetime of [`1${"0".repeat(400)}`, "1e400", '"soon"', "true"]) {
  test(`does not read a token that lasts ${lifetime.slice(0, 8)}`, async (context) => {
    const fake = await startFakeOpen(context);
    fake.tokenAnswers = [{ body: `{"access_token":"made-up-private","expires_in":${lifetime}}` }];
    const client = createOpenClient({ ...own, baseUrl: fake.baseUrl });

    const error = await failureOf(client.GET(PATH, { params }));

    assert.ok(error instanceof OpenError);
    assert.deepEqual([error.status, error.code], [200, undefined]);
  });
}

test("passes the caller's own reason for a cancel through", async (context) => {
  const fake = await startFakeOpen(context);
  const pause = () => new Promise((resolve) => setTimeout(resolve, 600));
  fake.apiAnswers = [{ before: pause }, { before: pause }];
  const client = createOpenClient({ accessToken: "player-token", baseUrl: fake.baseUrl });
  const parser = Object.assign(new Error("made-up"), { name: "HTTPParserError" });
  const withData = Object.assign(new Error("made-up"), { data: "made-up" });

  for (const cause of [parser, withData]) {
    const reason = new Error("The player left.", { cause });
    const controller = new AbortController();
    setTimeout(() => controller.abort(reason), 100);

    assert.equal(await failureOf(client.GET(PATH, { params, signal: controller.signal })), reason);
  }
});
