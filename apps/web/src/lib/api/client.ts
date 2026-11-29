import {
  API_PREFIX,
  isApiErrorBody,
  type ApiList,
  type ApiSuccess,
  type ErrorCode,
  type FieldErrors,
} from '@cofoundry/shared';

/**
 * Typed API client (Section 17/22). Always same-origin relative URLs; the session cookie travels
 * automatically, tokens never touch localStorage. Every failure becomes an ApiError with a stable
 * code so screens can render validation, forbidden/not-found and retry states consistently.
 */

export type ClientErrorCode = ErrorCode | 'NETWORK_ERROR' | 'INVALID_RESPONSE';

export class ApiError extends Error {
  readonly status: number;
  readonly code: ClientErrorCode;
  readonly fieldErrors: FieldErrors | undefined;
  readonly requestId: string | undefined;
  readonly retryAfterSeconds: number | undefined;
  /** The request was a background poll (X-CoFoundry-Activity: background), not a user action. */
  readonly background: boolean;

  constructor(init: {
    status: number;
    code: ClientErrorCode;
    message: string;
    fieldErrors?: FieldErrors | undefined;
    requestId?: string | undefined;
    retryAfterSeconds?: number | undefined;
    background?: boolean | undefined;
  }) {
    super(init.message);
    this.name = 'ApiError';
    this.status = init.status;
    this.code = init.code;
    this.fieldErrors = init.fieldErrors;
    this.requestId = init.requestId;
    this.retryAfterSeconds = init.retryAfterSeconds;
    this.background = init.background ?? false;
  }

  /** 4xx errors other than rate limiting will not succeed on a blind retry. */
  get isRetryable(): boolean {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined>;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** A non-JSON body (only the resume upload uses this); sent as-is with its content type. */
  raw?: { body: Blob; contentType: string };
}

/**
 * CSRF synchronizer token (Section 22). Held in memory only. It is fetched lazily from
 * GET /auth/csrf before the first mutation, cleared after sign-in/sign-out (the server rotates
 * it), and refetched once if the server rejects it as stale — for example after another tab
 * fetched a newer token for the same session.
 */
let csrfToken: string | null = null;

type UnauthenticatedListener = (path: string) => void;
const unauthenticatedListeners = new Set<UnauthenticatedListener>();

/**
 * Notified whenever an API call answers 401 UNAUTHENTICATED (expired, idle or revoked session).
 * Sign-in failures (password step and second-factor step) are excluded — they are ordinary form
 * errors.
 */
const SIGN_IN_PATHS: ReadonlySet<string> = new Set(['/auth/login', '/auth/login/mfa']);

export function onUnauthenticated(listener: UnauthenticatedListener): () => void {
  unauthenticatedListeners.add(listener);
  return () => unauthenticatedListeners.delete(listener);
}
let csrfInFlight: Promise<string> | null = null;

export function resetCsrfToken(): void {
  csrfToken = null;
  csrfInFlight = null;
}

async function fetchCsrfToken(): Promise<string> {
  csrfInFlight ??= (async () => {
    const payload = await rawRequest('/auth/csrf', { method: 'GET' });
    const token = (payload as { data?: { csrfToken?: unknown } } | undefined)?.data?.csrfToken;
    if (typeof token !== 'string') {
      throw new ApiError({
        status: 200,
        code: 'INVALID_RESPONSE',
        message: 'The server sent an unexpected response. Try again.',
      });
    }
    csrfToken = token;
    return token;
  })().finally(() => {
    csrfInFlight = null;
  });
  return csrfInFlight;
}

/** Exposed for tests: the token currently held in memory. */
export function currentCsrfToken(): string | null {
  return csrfToken;
}

/**
 * requestId of the last API response (success or error). Shown as the reference on the error
 * page and sent with browser error reports so operators can find the matching server log line.
 */
let lastSeenRequestId: string | undefined;

export function lastRequestId(): string | undefined {
  return lastSeenRequestId;
}

function rememberRequestId(value: unknown): void {
  if (typeof value === 'string' && value.length > 0 && value.length <= 128) {
    lastSeenRequestId = value;
  }
}

/**
 * Back-off for background polls (Section 22 rate limits): the general budget is 300 requests per
 * minute per account across all of a user's tabs. When a background request is answered 429,
 * every background request (except the unthrottled /health) is held back locally until
 * Retry-After has passed, instead of spending the budget the user's own actions need.
 */
const BACKGROUND_PAUSE_DEFAULT_SECONDS = 30;
const BACKGROUND_PAUSE_MAX_SECONDS = 300;
const UNTHROTTLED_PATHS: ReadonlySet<string> = new Set(['/health']);
let backgroundPausedUntil = 0;

function isBackgroundRequest(headers: Record<string, string>): boolean {
  return headers['X-CoFoundry-Activity'] === 'background';
}

/** Seconds background polls are still held back after a 429 (0 when they may run). */
export function backgroundPauseRemainingSeconds(now: number = Date.now()): number {
  return backgroundPausedUntil > now ? Math.ceil((backgroundPausedUntil - now) / 1000) : 0;
}

/** Exposed for tests: forget the last requestId and any background back-off. */
export function resetClientState(): void {
  lastSeenRequestId = undefined;
  backgroundPausedUntil = 0;
}

export function buildUrl(path: string, query?: RequestOptions['query']): string {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new Error('API paths must be relative to /api/v1 and start with a single "/".');
  }
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined) params.set(key, String(value));
  }
  const qs = params.toString();
  return `${API_PREFIX}${path}${qs ? `?${qs}` : ''}`;
}

async function request(path: string, options: RequestOptions = {}): Promise<unknown> {
  const method = options.method ?? 'GET';
  if (method === 'GET') return rawRequest(path, options);
  const token = csrfToken ?? (await fetchCsrfToken());
  try {
    return await rawRequest(path, options, token);
  } catch (err) {
    if (!(err instanceof ApiError) || err.code !== 'CSRF_INVALID') throw err;
    // The token may be stale (rotated by sign-in or another tab): fetch a fresh one, retry once.
    csrfToken = null;
    return rawRequest(path, options, await fetchCsrfToken());
  }
}

async function rawRequest(path: string, options: RequestOptions, csrf?: string): Promise<unknown> {
  const method = options.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json', ...options.headers };
  let body: string | Blob | undefined;
  if (method !== 'GET') {
    if (options.raw) {
      headers['Content-Type'] = options.raw.contentType;
      body = options.raw.body;
    } else {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(options.body ?? {});
    }
    if (csrf) headers['X-CSRF-Token'] = csrf;
  }

  const background = isBackgroundRequest(headers);
  const pausedFor = backgroundPauseRemainingSeconds();
  if (background && pausedFor > 0 && !UNTHROTTLED_PATHS.has(path)) {
    throw new ApiError({
      status: 429,
      code: 'RATE_LIMITED',
      message: 'Too many requests right now. Automatic refresh resumes shortly.',
      retryAfterSeconds: pausedFor,
      background: true,
    });
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method,
      headers,
      body,
      credentials: 'same-origin',
      cache: 'no-store',
      ...(options.signal ? { signal: options.signal } : {}),
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err;
    throw new ApiError({
      status: 0,
      code: 'NETWORK_ERROR',
      message: 'Could not reach the server. Check your connection and try again.',
      background,
    });
  }

  rememberRequestId(response.headers.get('X-Request-Id'));
  const retryAfter = Number(response.headers.get('Retry-After'));
  if (response.status === 429 && background) {
    const seconds =
      Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : BACKGROUND_PAUSE_DEFAULT_SECONDS;
    backgroundPausedUntil = Date.now() + Math.min(seconds, BACKGROUND_PAUSE_MAX_SECONDS) * 1000;
  }

  if (response.status === 204) return undefined;

  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new ApiError({
      status: response.status,
      code: 'INVALID_RESPONSE',
      message: 'The server sent an unexpected response. Try again.',
      background,
    });
  }
  if (typeof payload === 'object' && payload !== null) {
    rememberRequestId((payload as { requestId?: unknown }).requestId);
  }

  if (!response.ok) {
    if (isApiErrorBody(payload)) {
      if (payload.error.code === 'UNAUTHENTICATED' && !SIGN_IN_PATHS.has(path)) {
        for (const listener of unauthenticatedListeners) listener(path);
      }
      throw new ApiError({
        status: response.status,
        code: payload.error.code,
        message: payload.error.message,
        fieldErrors: payload.error.fieldErrors,
        requestId: payload.requestId,
        retryAfterSeconds: Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : undefined,
        background,
      });
    }
    throw new ApiError({
      status: response.status,
      code: 'INVALID_RESPONSE',
      message: 'The server sent an unexpected response. Try again.',
      background,
    });
  }
  return payload;
}

function assertEnvelope(payload: unknown): void {
  if (typeof payload !== 'object' || payload === null || !('data' in payload)) {
    throw new ApiError({
      status: 200,
      code: 'INVALID_RESPONSE',
      message: 'The server sent an unexpected response. Try again.',
    });
  }
}

export const api = {
  /** Returns `data` from a {data, requestId} envelope. */
  async get<T>(path: string, options: Omit<RequestOptions, 'method' | 'body'> = {}): Promise<T> {
    const payload = await request(path, { ...options, method: 'GET' });
    assertEnvelope(payload);
    return (payload as ApiSuccess<T>).data;
  },
  /** Returns the full list envelope including nextCursor. */
  async list<T>(path: string, options: Omit<RequestOptions, 'method' | 'body'> = {}) {
    const payload = await request(path, { ...options, method: 'GET' });
    assertEnvelope(payload);
    return payload as ApiList<T>;
  },
  async send<T>(
    method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
    path: string,
    body: unknown = {},
    options: Omit<RequestOptions, 'method' | 'body'> = {},
  ): Promise<T | undefined> {
    const payload = await request(path, { ...options, method, body });
    if (payload === undefined) return undefined;
    assertEnvelope(payload);
    return (payload as ApiSuccess<T>).data;
  },
  /**
   * Raw body upload (resume PDF via PUT, interview answer audio via POST). CSRF and the
   * stale-token retry apply as usual.
   */
  async upload<T>(
    path: string,
    file: Blob,
    contentType: string,
    headers: Record<string, string> = {},
    method: 'PUT' | 'POST' = 'PUT',
  ): Promise<T> {
    const payload = await request(path, {
      method,
      headers,
      raw: { body: file, contentType },
    });
    assertEnvelope(payload);
    return (payload as ApiSuccess<T>).data;
  },
};

/**
 * Marks a request as background polling, not user activity: the server then validates the session
 * without extending its 30-minute idle window. Only for timers and refocus checks — never for a
 * request the user triggered. Background requests also back off after a 429 (see
 * backgroundPauseRemainingSeconds; the query client retries them once Retry-After has passed).
 */
export const BACKGROUND_ACTIVITY_HEADERS: Readonly<Record<string, string>> = Object.freeze({
  'X-CoFoundry-Activity': 'background',
});

/**
 * Headers for a query function: background once the query already holds data (an interval poll,
 * a refocus check or a refetch after a mutation, which itself counted as activity). The first
 * load of a screen is ordinary activity.
 */
export function pollHeaders(ctx: {
  client: { getQueryData: (key: readonly unknown[]) => unknown };
  queryKey: readonly unknown[];
}): Record<string, string> {
  return ctx.client.getQueryData(ctx.queryKey) === undefined ? {} : BACKGROUND_ACTIVITY_HEADERS;
}

/** A fresh Idempotency-Key for one user action (Section 17); reused by the CSRF retry. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}
