// SPDX-License-Identifier: Apache-2.0
// What a log or an error tracker sees of a client and its errors.

import assert from "node:assert/strict";
import { test } from "node:test";
import { inspect } from "node:util";
import { createOpenClient } from "../src/index.ts";
import { type FakeOpen, refusal, SECRET, startFakeOpen } from "./fake-server.ts";

const PLAYER_TOKEN = "made-up-player-token";
const BASIC = btoa("made-up-id:made-up+client+secret%3A+100%25%2B1");
const PRIVATE = [SECRET, "made-up+client+secret", BASIC, "made-up-token-", PLAYER_TOKEN];

function assertPrivate(value: unknown): void {
  const shown = inspect(value, { depth: Number.POSITIVE_INFINITY, showHidden: true });
  for (const secret of PRIVATE) {
    assert.ok(!shown.includes(secret), shown);
  }
}

const FAILURES: Record<string, (fake: FakeOpen) => void> = {
  "a 404": (fake) => {
    fake.apiAnswers = [refusal(404, "not_found")];
  },
  "two 401s": (fake) => {
    fake.apiAnswers = [refusal(401, "unauthorized"), refusal(401, "unauthorized")];
  },
  "a body that is not JSON": (fake) => {
    fake.apiAnswers = [{ body: "<html>" }];
  },
  "a slow answer": (fake) => {
    fake.apiAnswers = [{ before: () => new Promise((resolve) => setTimeout(resolve, 600)) }];
  },
  "a token error": (fake) => {
    fake.tokenAnswers = [{ status: 401, body: { error: "invalid_client" } }];
  },
  "an unsendable token": (fake) => {
    fake.tokenAnswers = [fake.token("made-up-token-\n")];
  },
  "a refused connection": (fake) => {
    fake.baseUrl = "http://127.0.0.1:1";
  },
};

for (const [name, breakIt] of Object.entries(FAILURES)) {
  test(`shows no secret after ${name}`, async (context) => {
    const fake = await startFakeOpen(context);
    breakIt(fake);
    const limits = { baseUrl: fake.baseUrl, timeoutSeconds: 0.2 };
    const own = { clientId: "made-up-id", clientSecret: SECRET, scopes: ["ratings:read"] };
    const params = { path: { code: "P-7K3M-QX9H" } };

    for (const options of [own, { accessToken: PLAYER_TOKEN }]) {
      const client = createOpenClient({ ...options, ...limits });
      const call = client.GET("/api/v1/partner/players/{code}/ratings", { params });
      // The player's token needs no token request, so some of these succeed.
      assertPrivate(await call.catch((error: unknown) => error));
      assertPrivate(client);
    }
  });
}

test("a refused option shows no secret", () => {
  for (const baseUrl of ["http://api.example", `https://someone:${SECRET}@api.example`, "::"]) {
    const options = { clientId: "a", clientSecret: SECRET, scopes: ["ratings:read"], baseUrl };
    assert.throws(
      () => createOpenClient(options),
      (error: unknown) => {
        assertPrivate(error);
        return error instanceof TypeError;
      },
    );
  }
});
