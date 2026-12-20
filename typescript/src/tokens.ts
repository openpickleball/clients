// SPDX-License-Identifier: Apache-2.0
// Gets, keeps, and replaces the access token.

import { clock } from "./clock.ts";
import { copyForOneCaller, errorFrom, objectOf, parsed, unexpectedAnswer } from "./errors.ts";

export interface Credentials {
  clientId: string;
  clientSecret: string;
  scopes: readonly string[];
}

export interface TokenStore {
  /** A token that is not the rejected one, asked for if needed. */
  get: (rejected?: string) => Promise<string>;
}

interface Token {
  value: string;
  replaceAt: number;
}

// How long before its end a token is replaced: a minute, or a tenth of a
// short token's life.
const MARGIN_SECONDS = 60;
const MARGIN_SHARE = 0.1;

/** Sends the token request, and reads the answer within the time limit. */
type SendTokenRequest = <Answer>(
  headers: Record<string, string>,
  body: URLSearchParams,
  read: (response: Response) => Promise<Answer>,
) => Promise<Answer>;

/** What an Authorization header can carry. Checked here, since the runtime's own error shows it. */
export function isSendable(token: unknown): token is string {
  return typeof token === "string" && /^[\x21-\x7e]+$/.test(token);
}

/**
 * Calls at the same time share one token request, and its failure. Each gets an
 * error of its own for it. The failure is not kept: the next call asks again.
 */
export function createTokenStore(credentials: Credentials, send: SendTokenRequest): TokenStore {
  let current: Token | undefined;
  let asking: Promise<Token> | undefined;

  async function ask(): Promise<Token> {
    const askedAt = clock.now();
    const { clientId, clientSecret, scopes } = credentials;
    const basic = btoa(`${formEncoded(clientId)}:${formEncoded(clientSecret)}`);
    const body = new URLSearchParams({
      grant_type: "client_credentials",
      scope: scopes.join(" "),
    });
    const answer = await send({ Authorization: `Basic ${basic}` }, body, async (response) => {
      if (!response.ok) {
        throw await errorFrom(response);
      }
      return { status: response.status, body: objectOf(parsed(await response.text())) };
    });
    const { access_token: value, expires_in: lifetime } = answer.body;
    // JSON can hold numbers that JavaScript reads as Infinity.
    const named = lifetime !== undefined && lifetime !== null;
    if (!isSendable(value) || (named && !isFiniteNumber(lifetime))) {
      throw unexpectedAnswer(answer.status);
    }
    // With no lifetime, the token is used until OPEN refuses it.
    const replaceAt = isFiniteNumber(lifetime)
      ? askedAt + lifetime - Math.min(MARGIN_SECONDS, lifetime * MARGIN_SHARE)
      : Number.POSITIVE_INFINITY;
    current = { value, replaceAt };
    return current;
  }

  return {
    get: async (rejected) => {
      if (current && (current.value === rejected || clock.now() >= current.replaceAt)) {
        current = undefined;
      }
      if (current) {
        return current.value;
      }
      asking ??= ask().finally(() => {
        asking = undefined;
      });
      try {
        return (await asking).value;
      } catch (error) {
        throw copyForOneCaller(error);
      }
    },
  };
}

function isFiniteNumber(value: unknown): value is number {
  return Number.isFinite(value);
}

/** RFC 6749, section 2.3.1: form-encode both before HTTP Basic. */
function formEncoded(value: string): string {
  return new URLSearchParams({ "": value }).toString().slice(1);
}
