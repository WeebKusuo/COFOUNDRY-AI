import {
  API_PREFIX,
  CLIENT_ERRORS_PATH,
  CLIENT_ERROR_LIMITS,
  type ClientErrorKind,
  type ClientErrorReport,
} from '@cofoundry/shared';
import { ApiError, lastRequestId } from './api/client';

/**
 * Browser error reporting (contract C5): uncaught errors, unhandled promise rejections, React
 * render crashes and failed script/stylesheet loads are sent to POST /api/v1/client-errors so
 * website failures reach operators like API failures do.
 *
 * What is sent: the error kind, message and stack (query strings and fragments removed, clipped
 * to the server's limits), the route TEMPLATE (`/founder/briefs/:briefId`, never the URL), the
 * build id and the requestId of the last API response. No user data. Reports are deduplicated,
 * throttled below the server's 10-per-minute-per-IP limit, and a 429 pauses reporting.
 */

// Replaced at build time by vite.config.ts (`define`); guarded for tools that do not apply it.
declare const __COFOUNDRY_BUILD_ID__: string | undefined;

const BUILD_ID_PATTERN = /^[A-Za-z0-9._:+-]{1,64}$/;
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The web build identifier sent with every report (undefined when the build did not set one). */
export const BUILD_ID: string | undefined = (() => {
  const value = typeof __COFOUNDRY_BUILD_ID__ === 'string' ? __COFOUNDRY_BUILD_ID__ : undefined;
  return value && BUILD_ID_PATTERN.test(value) ? value : undefined;
})();

/** Client-side budget: well below the server's per-IP limit, which all tabs on a network share. */
const MAX_REPORTS_PER_MINUTE = 5;
/** Distinct errors reported per page load; a page in an error loop stops reporting. */
const MAX_DISTINCT_REPORTS = 25;
const PAUSE_DEFAULT_SECONDS = 60;
const PAUSE_MAX_SECONDS = 900;

const UNKNOWN_ROUTE = '(unknown)';

let currentRoute = UNKNOWN_ROUTE;
const seen = new Set<string>();
let sentAt: number[] = [];
let pausedUntil = 0;

/** Exposed for tests: forget deduplication, throttling and the tracked route. */
export function resetErrorReporting(): void {
  currentRoute = UNKNOWN_ROUTE;
  seen.clear();
  sentAt = [];
  pausedUntil = 0;
}

// ---------------------------------------------------------------- route templates
interface MatchLike {
  route: { path?: string | undefined };
}

interface RouterLike {
  state: { matches: readonly MatchLike[] };
  subscribe: (fn: (state: { matches: readonly MatchLike[] }) => void) => () => void;
}

/** The route template of a React Router match list: `/founder/briefs/:briefId`, `/*`, `/`. */
export function routeTemplate(matches: readonly MatchLike[]): string {
  const parts = matches
    .map((m) => (m.route.path ?? '').replace(/^\/+|\/+$/g, ''))
    .filter((p) => p.length > 0);
  return clip(`/${parts.join('/')}`, CLIENT_ERROR_LIMITS.routeMax);
}

/**
 * Follows a data router so every report carries the template of the route on screen. Returns
 * the unsubscribe function.
 */
export function trackRouter(router: RouterLike): () => void {
  currentRoute = routeTemplate(router.state.matches);
  return router.subscribe((state) => {
    currentRoute = routeTemplate(state.matches);
  });
}

export function currentRouteTemplate(): string {
  return currentRoute;
}

// ---------------------------------------------------------------- building a report
/** Cuts to `max` UTF-16 units without leaving half of a surrogate pair at the end. */
function clip(value: string, max: number): string {
  if (value.length <= max) return value;
  let out = value.slice(0, max);
  const last = out.charCodeAt(out.length - 1);
  if (last >= 0xd800 && last <= 0xdbff) out = out.slice(0, -1);
  return out;
}

/**
 * Drops query strings and fragments from http(s) URLs (dev module URLs keep their :line:col).
 * The input is clipped first and a match can only start at a literal "http", so this stays
 * linear on long or hostile text.
 */
function stripUrlTails(text: string, max: number): string {
  return clip(text, max * 2).replace(/(\bhttps?:\/\/[^\s?#'"()<>]*)[?#][^\s'"()<>:]*/gi, '$1');
}

/** A URL as it may appear in a report: path only for this site, origin and path otherwise. */
function safeUrl(raw: string): string {
  try {
    const url = new URL(raw, window.location.href);
    return url.origin === window.location.origin ? url.pathname : `${url.origin}${url.pathname}`;
  } catch {
    return '(invalid URL)';
  }
}

const CHUNK_LOAD_FAILURE =
  /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS/i;

/** True when an error means part of the app (a lazily loaded chunk) failed to download. */
export function isChunkLoadError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : typeof error === 'string' ? error : '';
  return CHUNK_LOAD_FAILURE.test(message);
}

/** Noise that browsers raise as errors but that does not break the page. */
const IGNORED_MESSAGES = [
  /^Script error\.?$/i, // cross-origin script without CORS: no details to act on
  /^ResizeObserver loop/i,
];

function byteLength(text: string): number {
  return new TextEncoder().encode(text).length;
}

/** The JSON body, shortening the stack until it fits the server's body cap. */
function encode(report: ClientErrorReport): string {
  let candidate = report;
  for (;;) {
    const body = JSON.stringify(candidate);
    if (byteLength(body) <= CLIENT_ERROR_LIMITS.bodyMaxBytes || !candidate.stack) return body;
    const shorter = clip(candidate.stack, Math.floor(candidate.stack.length / 2));
    const { stack: _dropped, ...rest } = candidate;
    candidate = shorter.length >= 200 ? { ...rest, stack: shorter } : rest;
  }
}

export function buildReport(input: {
  kind: ClientErrorKind;
  message: string;
  stack?: string | undefined;
  route?: string | undefined;
}): ClientErrorReport {
  const { messageMax, stackMax } = CLIENT_ERROR_LIMITS;
  const message = stripUrlTails(input.message, messageMax).trim() || 'Unknown error';
  const stack = input.stack ? clip(stripUrlTails(input.stack, stackMax), stackMax) : '';
  const requestId = lastRequestId();
  return {
    kind: input.kind,
    message: clip(message, messageMax),
    route: clip(input.route ?? currentRoute, CLIENT_ERROR_LIMITS.routeMax),
    ...(stack ? { stack } : {}),
    ...(BUILD_ID ? { buildId: BUILD_ID } : {}),
    ...(requestId && UUID_PATTERN.test(requestId) ? { lastRequestId: requestId } : {}),
  };
}

// ---------------------------------------------------------------- sending
function allow(key: string, now: number): boolean {
  if (now < pausedUntil || seen.has(key) || seen.size >= MAX_DISTINCT_REPORTS) return false;
  sentAt = sentAt.filter((t) => now - t < 60_000);
  if (sentAt.length >= MAX_REPORTS_PER_MINUTE) return false;
  seen.add(key);
  sentAt.push(now);
  return true;
}

function pause(retryAfter: string | null): void {
  const seconds = Number(retryAfter);
  const wait = Number.isFinite(seconds) && seconds > 0 ? seconds : PAUSE_DEFAULT_SECONDS;
  pausedUntil = Date.now() + Math.min(wait, PAUSE_MAX_SECONDS) * 1000;
}

function send(body: string): void {
  const url = `${API_PREFIX}${CLIENT_ERRORS_PATH}`;
  if (typeof fetch === 'function') {
    // keepalive lets the report finish while the page unloads. No CSRF token is needed; 4xx
    // answers are ignored (never retried) and a 429 pauses reporting.
    void fetch(url, {
      method: 'POST',
      keepalive: true,
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body,
    })
      .then((res) => {
        if (res.status === 429) pause(res.headers.get('Retry-After'));
      })
      .catch(() => undefined);
    return;
  }
  // The endpoint accepts application/json only, so a beacon must carry a typed Blob.
  navigator.sendBeacon?.(url, new Blob([body], { type: 'application/json' }));
}

let sending = false;

/**
 * Reports one browser-side failure (deduplicated and throttled). Never throws: reporting must not
 * make a failing page worse.
 */
export function reportClientError(input: {
  kind: ClientErrorKind;
  message: string;
  stack?: string | undefined;
}): void {
  if (sending) return;
  sending = true;
  try {
    if (IGNORED_MESSAGES.some((re) => re.test(input.message.trim()))) return;
    const report = buildReport(input);
    if (!allow(`${report.kind}|${report.message}|${report.route}`, Date.now())) return;
    send(encode(report));
  } catch {
    /* never let reporting throw */
  } finally {
    sending = false;
  }
}

function describeThrown(value: unknown): { message: string; stack?: string | undefined } {
  if (value instanceof Error) {
    const name = value.name && value.name !== 'Error' ? `${value.name}: ` : '';
    return { message: `${name}${value.message}`, stack: value.stack };
  }
  if (typeof value === 'string') return { message: value };
  // Never serialise arbitrary objects: they may hold user data.
  return { message: `Non-error value thrown (${value === null ? 'null' : typeof value})` };
}

/** A React render crash (error boundary / route errorElement), with the component stack. */
export function reportReactError(error: unknown, componentStack?: string | null): void {
  const { message, stack } = describeThrown(error);
  const fullStack = componentStack
    ? `${stack ?? ''}\nComponent stack:${componentStack}`.trim()
    : stack;
  reportClientError({
    kind: isChunkLoadError(error) ? 'resource' : 'react',
    message,
    stack: fullStack,
  });
}

// ---------------------------------------------------------------- window listeners
function onWindowError(event: Event): void {
  const target = event.target;
  if (target instanceof HTMLScriptElement && target.src) {
    reportClientError({
      kind: 'resource',
      message: `Failed to load script ${safeUrl(target.src)}`,
    });
    return;
  }
  if (target instanceof HTMLLinkElement && target.href) {
    if (!/\b(stylesheet|modulepreload|preload)\b/i.test(target.rel)) return;
    reportClientError({
      kind: 'resource',
      message: `Failed to load ${target.rel} ${safeUrl(target.href)}`,
    });
    return;
  }
  if (!(event instanceof ErrorEvent)) return; // other elements (images, media) are not reported
  const thrown = event.error instanceof Error ? describeThrown(event.error) : undefined;
  reportClientError({
    kind: isChunkLoadError(event.error ?? event.message) ? 'resource' : 'error',
    message: event.message || thrown?.message || 'Uncaught error',
    stack: thrown?.stack,
  });
}

function onUnhandledRejection(event: Event): void {
  const reason: unknown = (event as PromiseRejectionEvent).reason;
  if (reason instanceof DOMException && reason.name === 'AbortError') return;
  // API failures are already logged server-side under their own requestId.
  if (reason instanceof ApiError) return;
  const { message, stack } = describeThrown(reason);
  reportClientError({
    kind: isChunkLoadError(reason) ? 'resource' : 'unhandledrejection',
    message: `Unhandled rejection: ${message}`,
    stack,
  });
}

let uninstall: (() => void) | null = null;

/**
 * Hooks window 'error' in the capture phase (resource load failures do not bubble) and
 * 'unhandledrejection'. Idempotent; returns a function that removes the listeners.
 */
export function installErrorReporting(target: Window = window): () => void {
  if (uninstall) return uninstall;
  target.addEventListener('error', onWindowError, true);
  target.addEventListener('unhandledrejection', onUnhandledRejection);
  const remove = () => {
    target.removeEventListener('error', onWindowError, true);
    target.removeEventListener('unhandledrejection', onUnhandledRejection);
    uninstall = null;
  };
  uninstall = remove;
  return remove;
}
