/**
 * API envelope contract (Section 17). Every response carries a requestId.
 */

export const ERROR_CODES = [
  'BAD_REQUEST',
  'UNAUTHENTICATED',
  'FORBIDDEN',
  'CSRF_INVALID',
  'NOT_FOUND',
  'INVALID_STATE',
  'VERSION_CONFLICT',
  'STALE_RECOMMENDATION',
  'DUPLICATE_PAIR',
  'GATE_CHANGED',
  'EXPIRED',
  'QUESTION_CLOSED',
  'IDEMPOTENCY_CONFLICT',
  'BODY_TOO_LARGE',
  'VALIDATION_FAILED',
  'NO_SKILL_GAP',
  'RATE_LIMITED',
  'INTERNAL_ERROR',
  'UPSTREAM_FAILED',
  'SERVICE_UNAVAILABLE',
  'CAPACITY_LIMIT',
  'RESUME_REQUIRED',
  'PREPARATION_REQUIRED',
  'ACTIVE_ELSEWHERE',
  // Added with the FastAPI backend (accounts, payments, plans).
  'MFA_REQUIRED',
  'EMAIL_NOT_VERIFIED',
  'INSUFFICIENT_BALANCE',
  'SUBSCRIPTION_REQUIRED',
] as const;

export type ErrorCode = (typeof ERROR_CODES)[number];

/** Canonical HTTP status for each stable error code. */
export const ERROR_STATUS: Readonly<Record<ErrorCode, number>> = Object.freeze({
  BAD_REQUEST: 400,
  UNAUTHENTICATED: 401,
  FORBIDDEN: 403,
  CSRF_INVALID: 403,
  NOT_FOUND: 404,
  INVALID_STATE: 409,
  VERSION_CONFLICT: 409,
  STALE_RECOMMENDATION: 409,
  DUPLICATE_PAIR: 409,
  GATE_CHANGED: 409,
  EXPIRED: 409,
  QUESTION_CLOSED: 409,
  IDEMPOTENCY_CONFLICT: 409,
  BODY_TOO_LARGE: 413,
  VALIDATION_FAILED: 422,
  NO_SKILL_GAP: 422,
  RATE_LIMITED: 429,
  INTERNAL_ERROR: 500,
  UPSTREAM_FAILED: 502,
  SERVICE_UNAVAILABLE: 503,
  CAPACITY_LIMIT: 503,
  RESUME_REQUIRED: 409,
  PREPARATION_REQUIRED: 409,
  ACTIVE_ELSEWHERE: 409,
  MFA_REQUIRED: 403,
  EMAIL_NOT_VERIFIED: 403,
  INSUFFICIENT_BALANCE: 409,
  SUBSCRIPTION_REQUIRED: 402,
});

/** Field path (dot notation) -> human-readable messages. */
export type FieldErrors = Record<string, string[]>;

export interface ApiErrorBody {
  error: {
    code: ErrorCode;
    message: string;
    fieldErrors?: FieldErrors;
  };
  requestId: string;
}

export interface ApiSuccess<T> {
  data: T;
  requestId: string;
}

export interface ApiList<T> {
  data: T[];
  nextCursor: string | null;
  requestId: string;
}

/** GET /api/v1/health — liveness only, no internals (Section 18). */
export interface HealthData {
  status: 'ok';
}

/**
 * POST /api/v1/client-errors (contract C5): browser crash reports. Public and CSRF-exempt, JSON
 * only (`application/json`), at most `bodyMaxBytes`; unknown fields and over-long values are
 * refused with 422. Answers 204; rate limited per client IP (10/min) and process-wide.
 */
export const CLIENT_ERRORS_PATH = '/client-errors' as const;

export const CLIENT_ERROR_KINDS = ['error', 'unhandledrejection', 'react', 'resource'] as const;

export type ClientErrorKind = (typeof CLIENT_ERROR_KINDS)[number];

/** Field limits of a ClientErrorReport (characters), and the request body cap (bytes). */
export const CLIENT_ERROR_LIMITS = Object.freeze({
  messageMax: 500,
  routeMax: 200,
  stackMax: 4000,
  buildIdMax: 64,
  bodyMaxBytes: 8192,
});

/**
 * One browser-side failure. `route` is the route TEMPLATE (`/founder/briefs/:briefId`), never a
 * URL with a query string; no user data anywhere. `buildId` is 1-64 characters of
 * [A-Za-z0-9._:+-]; `lastRequestId` is the requestId (UUID) of the last API response seen.
 */
export interface ClientErrorReport {
  kind: ClientErrorKind;
  message: string;
  route: string;
  stack?: string;
  buildId?: string;
  lastRequestId?: string;
}

export function isErrorCode(value: unknown): value is ErrorCode {
  return typeof value === 'string' && (ERROR_CODES as readonly string[]).includes(value);
}

export function isApiErrorBody(value: unknown): value is ApiErrorBody {
  if (typeof value !== 'object' || value === null) return false;
  const err = (value as { error?: unknown }).error;
  if (typeof err !== 'object' || err === null) return false;
  const { code, message } = err as { code?: unknown; message?: unknown };
  return isErrorCode(code) && typeof message === 'string';
}
