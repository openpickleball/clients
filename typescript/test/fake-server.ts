// SPDX-License-Identifier: Apache-2.0
// A fake OPEN on a real local port, so the tests cover what is sent.

import { createServer, type IncomingHttpHeaders } from "node:http";
import type { AddressInfo } from "node:net";
import type { TestContext } from "node:test";

export const SECRET = "made-up client secret: 100%+1";
export const RATINGS = {
  code: "P-7K3M-QX9H",
  profile_url: "https://app.example/players/P-7K3M-QX9H",
  demonstration: true,
  ratings: {},
};

export interface Answer {
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
  /** Runs before the answer is sent, for tests about several calls at once. */
  before?: () => Promise<unknown>;
  /** Sent as it is in place of the rest, for answers that are not valid HTTP. */
  raw?: string;
}

export interface Received {
  method: string;
  path: string;
  headers: IncomingHttpHeaders;
  body: string;
}

export interface FakeOpen {
  baseUrl: string;
  /** Scripted answers, given in order before the normal ones. */
  tokenAnswers: Answer[];
  apiAnswers: Answer[];
  expiresIn: unknown;
  received: Received[];
  tokenRequests: () => Received[];
  apiRequests: () => Received[];
  tokensSent: () => (string | undefined)[];
  token: (value: string, before?: () => Promise<unknown>) => Answer;
}

export function refusal(status: number, code: string, headers: Record<string, string> = {}) {
  return { status, body: { code, message: `Refused: ${code}.`, errors: [] }, headers };
}

function isTokenRequest(request: Received): boolean {
  return request.path.endsWith("/oauth/token/");
}

export async function startFakeOpen(context: TestContext): Promise<FakeOpen> {
  let issued = 0;
  const received: Received[] = [];
  const fake: FakeOpen = {
    baseUrl: "",
    tokenAnswers: [],
    apiAnswers: [],
    expiresIn: 3600,
    received,
    tokenRequests: () => received.filter(isTokenRequest),
    apiRequests: () => received.filter((request) => !isTokenRequest(request)),
    tokensSent: () =>
      fake.apiRequests().map((request) => request.headers.authorization?.replace("Bearer ", "")),
    token: (value, before) => ({
      body: { access_token: value, token_type: "Bearer", expires_in: fake.expiresIn },
      ...(before && { before }),
    }),
  };

  function answerTo(request: Received): Answer {
    if (!isTokenRequest(request)) {
      return fake.apiAnswers.shift() ?? { body: RATINGS };
    }
    const scripted = fake.tokenAnswers.shift();
    if (scripted) {
      return scripted;
    }
    issued += 1;
    return fake.token(`made-up-token-${issued}`);
  }

  const server = createServer((incoming, outgoing) => {
    const chunks: Buffer[] = [];
    incoming.on("data", (chunk: Buffer) => chunks.push(chunk));
    incoming.on("end", async () => {
      const request = {
        method: incoming.method ?? "",
        path: incoming.url ?? "",
        headers: incoming.headers,
        body: Buffer.concat(chunks).toString(),
      };
      received.push(request);
      const { status = 200, body, headers = {}, before, raw } = answerTo(request);
      await before?.();
      if (raw !== undefined) {
        outgoing.socket?.end(raw);
        return;
      }
      outgoing.writeHead(status, headers);
      if (body instanceof Uint8Array || typeof body === "string") {
        outgoing.end(body);
      } else {
        outgoing.end(body === undefined ? undefined : JSON.stringify(body));
      }
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  context.after(() => {
    server.closeAllConnections();
    server.close();
  });
  fake.baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  return fake;
}
