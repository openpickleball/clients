// SPDX-License-Identifier: Apache-2.0

import createClient, { type MaybeOptionalInit, type ParseAsResponse } from "openapi-fetch";
import { clock, LONGEST_TIMER_SECONDS } from "./clock.ts";
import {
  errorFrom,
  OpenError,
  OpenRateLimitError,
  objectOf,
  parsed,
  unexpectedAnswer,
  withoutAnswer,
} from "./errors.ts";
import type { paths } from "./schema.ts";
import { type Credentials, createTokenStore, isSendable } from "./tokens.ts";
import { VERSION } from "./version.ts";

const DEFAULT_BASE_URL = "https://api.openpb.org";
const USER_AGENT = `openpickleball-client-typescript/${VERSION}`;

/** Your application's credentials, or a player's token from Log in with OPEN. */
export type OpenClientOptions = OpenClientLimits &
  (
    | { clientId: string; clientSecret: string; scopes: readonly string[]; accessToken?: never }
    | { accessToken: string; clientId?: never; clientSecret?: never; scopes?: never }
  );

interface OpenClientLimits {
  /** Where OPEN is. https only, except on this machine. Default: production. */
  baseUrl?: string;
  /** The longest wait after a 429 the client does for you, once for each call. Default: 60. */
  maxWaitSeconds?: number;
  /** The longest time one request may take. Default: 30. */
  timeoutSeconds?: number;
}

/** What the layer itself reads of a call's options. */
interface CallInit {
  params?: { path?: unknown };
  signal?: AbortSignal | null;
}

type Method = "get" | "post" | "put" | "patch" | "delete";
type PathsWith<M extends Method> = {
  [Path in keyof paths]: paths[Path] extends { [Key in M]: object } ? Path : never;
}[keyof paths];
type RequiredKeys<T> = { [Key in keyof T]-?: object extends Pick<T, Key> ? never : Key }[keyof T];
type CallOptions<Init> =
  RequiredKeys<Init> extends never
    ? [options?: Init & { [key: string]: unknown }]
    : [options: Init & { [key: string]: unknown }];

/** The document names success answers only, so every answer it has is one. */
type SuccessBody<Operation> = Operation extends { responses: infer Answers }
  ? {
      [Status in keyof Answers]: Answers[Status] extends {
        content: { "application/json": infer Body };
      }
        ? Body
        : undefined;
    }[keyof Answers]
  : never;

/**
 * What a call returns. openapi-fetch's own type also has a case with `error`
 * and no `data`, which cannot happen here: this client throws instead.
 */
export interface OpenAnswer<Operation, Init> {
  data: ParseAsResponse<SuccessBody<Operation>, Init>;
  response: Response;
}

type OpenCall<M extends Method> = <
  Path extends PathsWith<M>,
  Init extends MaybeOptionalInit<paths[Path], M>,
>(
  path: Path,
  ...options: CallOptions<Init>
) => Promise<OpenAnswer<paths[Path][M], Init>>;

/** Call an operation by its method and path, as the partner docs write them. */
export interface OpenClient {
  GET: OpenCall<"get">;
  POST: OpenCall<"post">;
  PUT: OpenCall<"put">;
  PATCH: OpenCall<"patch">;
  DELETE: OpenCall<"delete">;
}

/**
 * Make a client for the OPEN partner API.
 *
 * With `clientId`, `clientSecret`, and `scopes` it gets and replaces its own
 * token. With `accessToken`, a player's token, it never replaces it, so
 * refresh that one yourself.
 *
 * Use it on a server only: never put the client secret in a browser or an app.
 */
export function createOpenClient(options: OpenClientOptions): OpenClient {
  const { maxWaitSeconds = 60, timeoutSeconds = 30 } = options;
  const baseUrl = checkedBaseUrl(options.baseUrl ?? DEFAULT_BASE_URL);
  const { origin } = new URL(baseUrl);
  if (!(maxWaitSeconds >= 0)) {
    throw new TypeError("maxWaitSeconds must be 0 or more.");
  }
  if (!(timeoutSeconds > 0 && timeoutSeconds <= LONGEST_TIMER_SECONDS)) {
    throw new TypeError(`timeoutSeconds must be more than 0, up to ${LONGEST_TIMER_SECONDS}.`);
  }
  const longestWait = Math.min(maxWaitSeconds, LONGEST_TIMER_SECONDS);

  const credentials = checkedCredentials(options);
  const tokens =
    credentials &&
    createTokenStore(credentials, (headers, body, read) =>
      send(`${baseUrl}/oauth/token/`, { method: "POST", headers, body }, undefined, read),
    );

  /**
   * Send one request and read its whole answer, within the time limit.
   *
   * Node 22 and 24 can drop a signal that only another signal or a request
   * refers to, and then it never fires. So this holds its own controller, and
   * ends the wait itself instead of leaving that to fetch.
   */
  async function send<Answer>(
    url: string,
    init: RequestInit,
    caller: AbortSignal | undefined,
    read: (response: Response) => Promise<Answer>,
  ): Promise<Answer> {
    caller?.throwIfAborted();
    const headers = new Headers(init.headers);
    headers.set("User-Agent", USER_AGENT);
    headers.set("Accept", "application/json");
    const controller = new AbortController();
    const { signal } = controller;
    const stop = () => controller.abort(caller?.reason);
    caller?.addEventListener("abort", stop, { once: true });
    const timer = setTimeout(() => {
      const message = `OPEN did not answer within ${timeoutSeconds} seconds.`;
      controller.abort(new DOMException(message, "TimeoutError"));
    }, timeoutSeconds * 1000);
    try {
      // A redirect could take the secret or the token somewhere else.
      const request = new Request(url, { ...init, headers, signal, redirect: "manual" });
      return await unlessAborted(fetch(request).then(read), signal);
    } catch (error) {
      // The caller's reason for a cancel, and the time limit's, go out as they are.
      throw error === signal.reason ? error : withoutAnswer(error);
    } finally {
      clearTimeout(timer);
      caller?.removeEventListener("abort", stop);
    }
  }

  async function sendCall(request: Request, caller: AbortSignal | undefined): Promise<Response> {
    if (new URL(request.url).origin !== origin) {
      throw new TypeError("A request must stay on the base URL's origin.");
    }
    const { method } = request;
    const signal = caller ?? new AbortController().signal;
    // Read once, so that a second try sends the same body.
    const body = request.body === null ? null : await request.arrayBuffer();
    let waited = false;
    let rejected: string | undefined;

    while (true) {
      let sentWith: string | undefined;
      let failure: OpenError;
      try {
        sentWith = tokens ? await unlessAborted(tokens.get(rejected), signal) : options.accessToken;
        const headers = new Headers(request.headers);
        headers.set("Authorization", `Bearer ${sentWith}`);
        return await send(request.url, { method, headers, body }, caller, checked);
      } catch (error) {
        // The caller's reason for a cancel can be an OpenError too, and is no answer.
        if (!(error instanceof OpenError) || (signal.aborted && error === signal.reason)) {
          throw error;
        }
        failure = error;
      }
      if (failure instanceof OpenRateLimitError) {
        const { retryAfter } = failure;
        if (waited || retryAfter === undefined || retryAfter > longestWait) {
          throw failure;
        }
        waited = true;
        await clock.sleep(retryAfter, signal);
      } else if (failure.status === 401 && tokens && sentWith && !rejected) {
        // No token was sent when the token endpoint itself answered 401.
        rejected = sentWith;
      } else {
        throw failure;
      }
    }
  }

  const client = createClient<paths>({ baseUrl });
  // Set on each call, after its options: one with its own fetch would go
  // around the token, the waiting, and the errors.
  const bound = (method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE") => {
    const call = client[method] as (path: string, init: object) => Promise<unknown>;
    return async (path: string, init?: CallInit) => {
      checkPathValues(init?.params?.path);
      // The caller's own signal, since the request's copy of it can get lost.
      const send = (request: Request) => sendCall(request, init?.signal ?? undefined);
      return call(path, { ...init, fetch: send, Request: globalThis.Request });
    };
  };
  return {
    GET: bound("GET"),
    POST: bound("POST"),
    PUT: bound("PUT"),
    PATCH: bound("PATCH"),
    DELETE: bound("DELETE"),
    // The generated types say what each path returns, which no code here can prove.
  } as unknown as OpenClient;
}

/** These do not stand for themselves in a URL: the request would go to another operation. */
function checkPathValues(values: unknown): void {
  for (const value of Object.values(objectOf(values))) {
    if (["", ".", ".."].includes(String(value))) {
      throw new TypeError("A value in the path must not be empty, '.', or '..'.");
    }
  }
}

/** Throw for a refusal, and for a success a proxy replaced with its own page. */
async function checked(response: Response): Promise<Response> {
  if (!response.ok) {
    throw await errorFrom(response);
  }
  if (response.status !== 204 && parsed(await response.clone().text()) === undefined) {
    throw unexpectedAnswer(response.status);
  }
  return response;
}

/** Stop waiting when the caller cancels, and leave the shared request to the others. */
function unlessAborted<T>(shared: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const stop = () => reject(signal.reason);
    if (signal.aborted) {
      stop();
    }
    signal.addEventListener("abort", stop, { once: true });
    shared.then(resolve, reject).finally(() => signal.removeEventListener("abort", stop));
  });
}

function checkedCredentials(options: OpenClientOptions): Credentials | undefined {
  const { clientId, clientSecret, scopes, accessToken } = options;
  if (accessToken !== undefined) {
    if (clientId !== undefined || clientSecret !== undefined || scopes !== undefined) {
      throw new TypeError("Give accessToken, or a client ID, secret, and scopes, not both.");
    }
    if (!isSendable(accessToken)) {
      throw new TypeError("accessToken is empty or holds a space, a line break, or other text.");
    }
    return undefined;
  }
  if (!clientId || !clientSecret) {
    throw new TypeError("Give clientId, clientSecret, and scopes, or accessToken.");
  }
  if (!Array.isArray(scopes) || scopes.length === 0) {
    throw new TypeError('scopes must be a list with at least one scope, such as ["ratings:read"].');
  }
  return { clientId, clientSecret, scopes: [...scopes] };
}

function checkedBaseUrl(baseUrl: string): string {
  // No message repeats the URL, which could hold a password.
  const url = URL.parse(baseUrl);
  if (!url) {
    throw new TypeError("baseUrl is not a URL.");
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new TypeError("baseUrl must have no user name, password, query, or fragment.");
  }
  const onThisMachine =
    url.hostname === "localhost" ||
    url.hostname === "[::1]" ||
    /^127\.[0-9]+\.[0-9]+\.[0-9]+$/.test(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && onThisMachine)) {
    throw new TypeError("baseUrl must start with https://, except on this machine.");
  }
  return url.href.replace(/\/+$/, "");
}
