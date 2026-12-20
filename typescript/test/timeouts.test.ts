// SPDX-License-Identifier: Apache-2.0
// The time limit and the caller's own signal, while the runtime cleans up memory.
// Node may drop a signal nobody holds, and its timer with it: then a call that
// should end never does.

import assert from "node:assert/strict";
import { test } from "node:test";
import { setFlagsFromString } from "node:v8";
import { runInNewContext } from "node:vm";
import { createOpenClient } from "../src/index.ts";
import { type Answer, RATINGS, startFakeOpen } from "./fake-server.ts";

setFlagsFromString("--expose-gc");
const collect = runInNewContext("gc") as () => void;

const PATH = "/api/v1/partner/players/{code}/ratings";
const params = { path: { code: "P-7K3M-QX9H" } };

function wait(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

/** Answers after 600 ms, and cleans up memory all the while. */
async function collecting(): Promise<void> {
  for (let passed = 0; passed < 600; passed += 20) {
    collect();
    await wait(20);
  }
}

const slow: Answer = { body: RATINGS, before: collecting };

test("a slow answer still reaches the time limit", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [slow];
  const client = createOpenClient({
    accessToken: "t",
    baseUrl: fake.baseUrl,
    timeoutSeconds: 0.2,
  });

  await assert.rejects(client.GET(PATH, { params }), { name: "TimeoutError" });
});

test("a slow token still reaches the time limit", async (context) => {
  const fake = await startFakeOpen(context);
  fake.tokenAnswers = [fake.token("made-up-token", collecting)];
  const client = createOpenClient({
    clientId: "a",
    clientSecret: "b",
    scopes: ["ratings:read"],
    baseUrl: fake.baseUrl,
    timeoutSeconds: 0.2,
  });

  await assert.rejects(client.GET(PATH, { params }), { name: "TimeoutError" });
});

test("the caller's signal still ends a slow call", async (context) => {
  const fake = await startFakeOpen(context);
  fake.apiAnswers = [slow];
  const client = createOpenClient({ accessToken: "t", baseUrl: fake.baseUrl });
  const controller = new AbortController();
  setTimeout(() => controller.abort(new Error("Enough.")), 200);

  await assert.rejects(client.GET(PATH, { params, signal: controller.signal }), {
    message: "Enough.",
  });
});
