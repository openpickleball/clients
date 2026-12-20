// SPDX-License-Identifier: Apache-2.0
// A path value that would turn a call into another operation.

import assert from "node:assert/strict";
import { test } from "node:test";
import { createOpenClient } from "../src/index.ts";
import { startFakeOpen } from "./fake-server.ts";

test("refuses a path value that names another path", async (context) => {
  const fake = await startFakeOpen(context);
  const client = createOpenClient({ accessToken: "t", baseUrl: fake.baseUrl });

  for (const code of ["", ".", ".."]) {
    const params = { path: { code } };
    await assert.rejects(
      client.GET("/api/v1/partner/players/{code}/ratings", { params }),
      (error: unknown) => error instanceof TypeError && error.message.includes("path"),
      JSON.stringify(code),
    );
    await assert.rejects(client.DELETE("/api/v1/partner/matches/{code}", { params }), TypeError);
  }

  assert.equal(fake.received.length, 0);
});

test("sends any other path value as one part", async (context) => {
  const fake = await startFakeOpen(context);
  const client = createOpenClient({ accessToken: "t", baseUrl: fake.baseUrl });

  for (const [code, path] of [
    ["...", "..."],
    [".a", ".a"],
    ["%2e%2e", "%252e%252e"],
    ["../x", "..%2Fx"],
  ] as const) {
    await client.GET("/api/v1/partner/players/{code}/ratings", { params: { path: { code } } });
    assert.equal(fake.received.at(-1)?.path, `/api/v1/partner/players/${path}/ratings`);
  }
});
