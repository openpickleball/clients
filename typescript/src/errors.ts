// SPDX-License-Identifier: Apache-2.0
// The errors a call throws, and how they are read from an answer. An error
// ends up in logs, so none keeps the request, the raw body, or the response.

/** One invalid input: where it is, what kind of error, and a message. */
export interface OpenFieldError {
  field: string;
  code: string;
  message: string;
  /** The earlier match's OPEN Code, on a duplicate you may know about. */
  existingCode: string | undefined;
}

/**
 * OPEN refused the request, or answered something this client cannot read.
 *
 * `code` is stable, so compare it, not `message`. It is undefined when the
 * answer had no OPEN error in it, such as a proxy's error page. A code newer
 * than this client is kept as it is.
 */
export class OpenError extends Error {
  override readonly name: string = "OpenError";
  readonly status: number;
  readonly code: string | undefined;
  readonly errors: OpenFieldError[];

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    errors: OpenFieldError[] = [],
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.errors = errors;
  }
}

/**
 * Too many requests (429), after the one wait the client does for you.
 *
 * `retryAfter` is the number of seconds to wait, or undefined when OPEN did
 * not say.
 */
export class OpenRateLimitError extends OpenError {
  override readonly name = "OpenRateLimitError";
  readonly retryAfter: number | undefined;

  constructor(
    status: number,
    code: string | undefined,
    message: string,
    errors: OpenFieldError[],
    retryAfter: number | undefined,
  ) {
    super(status, code, message, errors);
    this.retryAfter = retryAfter;
  }
}

/** Read an API error, an OAuth error, or an answer with neither. */
export async function errorFrom(response: Response): Promise<OpenError> {
  const { status } = response;
  const body = objectOf(parsed(await response.text()));
  // The token endpoint's own errors have OAuth's names (RFC 6749, section 5.2).
  const code = textOf(body.code) ?? textOf(body.error);
  const message =
    textOf(body.message) ??
    textOf(body.error_description) ??
    `OPEN answered ${status} with no error message.`;
  const errors = fieldErrors(body.errors);
  return status === 429
    ? new OpenRateLimitError(status, code, message, errors, retryAfter(response))
    : new OpenError(status, code, message, errors);
}

/** The error for a success answer that is not one the API documents. */
export function unexpectedAnswer(status: number): OpenError {
  const message = `OPEN answered ${status} with a body this client cannot read.`;
  return new OpenError(status, undefined, message);
}

const BROKEN_ANSWER = "OPEN's answer broke off or was not valid HTTP.";

/**
 * The error to throw for a failed request. Node's parser puts what it could
 * not read on its error, and a token or a signing secret can be in that.
 */
export function withoutAnswer(error: unknown): unknown {
  const quotes =
    error instanceof Error &&
    error.cause instanceof Error &&
    (error.cause.name === "HTTPParserError" || "data" in error.cause);
  return quotes ? new TypeError(BROKEN_ANSWER) : error;
}

/**
 * The failure of a shared request, as an error that only one caller gets: what
 * a platform or its error tracker writes on it must not show up in another's.
 */
export function copyForOneCaller(error: unknown): unknown {
  if (error instanceof OpenRateLimitError) {
    const { status, code, message, errors, retryAfter } = error;
    return new OpenRateLimitError(status, code, message, [...errors], retryAfter);
  }
  if (error instanceof OpenError) {
    return new OpenError(error.status, error.code, error.message, [...error.errors]);
  }
  if (error instanceof DOMException) {
    return new DOMException(error.message, { name: error.name, cause: error });
  }
  if (error instanceof TypeError) {
    // The client's own has nothing more to tell.
    const cause = error.message === BROKEN_ANSWER ? {} : { cause: error };
    return new TypeError(error.message, cause);
  }
  return error;
}

/** Parse JSON, or return undefined, which no JSON text gives. */
export function parsed(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

export function objectOf(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function textOf(value: unknown): string | undefined {
  return typeof value === "string" && value !== "" ? value : undefined;
}

function fieldErrors(value: unknown): OpenFieldError[] {
  return (Array.isArray(value) ? value : []).flatMap((item: unknown) => {
    const { field, code, message, existing_code } = objectOf(item);
    return typeof field === "string" && typeof code === "string" && typeof message === "string"
      ? [{ field, code, message, existingCode: textOf(existing_code) }]
      : [];
  });
}

function retryAfter(response: Response): number | undefined {
  const value = response.headers.get("Retry-After")?.trim() ?? "";
  return /^[0-9]{1,9}$/.test(value) ? Number(value) : undefined;
}
