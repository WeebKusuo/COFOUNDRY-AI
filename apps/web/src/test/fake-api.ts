import { vi } from 'vitest';
import type { SessionUser, UserRole } from '@cofoundry/shared';

/**
 * A small stateful stand-in for the auth API used by component tests. It mirrors the server's
 * observable contract (envelopes, CSRF requirement, generic 401). The real server behaviour is
 * covered by the server test suite and the Playwright E2E tests.
 */
export interface FakeApiOptions {
  user?: SessionUser | null;
  password?: string;
  /** Force sign-in to fail with this error code. */
  loginError?: { status: number; code: string; message: string; retryAfter?: number };
  healthy?: boolean;
  /**
   * The account uses two-step verification: sign-in answers `mfaRequired` and POST
   * /auth/login/mfa accepts this authenticator code or recovery code.
   * [auth] `codes`: authenticator codes are refused outright with the server's 422 on body.code
   * ('paused' after too many wrong codes, 'unavailable' when the seed can't be read); recovery
   * codes keep working.
   */
  mfa?: { code: string; recoveryCode?: string; codes?: 'paused' | 'unavailable' };
  /** Extra routes answered even when nobody is signed in (sign-up, verification, reset). */
  publicRoutes?: (
    method: string,
    path: string,
    body: unknown,
  ) => { status: number; body?: unknown } | undefined;
  /** Extra signed-in routes: return a response, or undefined to fall through to 404. */
  routes?: (
    method: string,
    path: string,
    body: unknown,
    headers: Record<string, string>,
  ) => { status: number; body?: unknown } | undefined;
}

// --- [auth] server behaviours mirrored by the fake -------------------------------------------
/** Credential changes the server refuses (403 FORBIDDEN) for shared demo accounts. */
const DEMO_LOCKED_PATHS: ReadonlySet<string> = new Set([
  '/auth/password/change',
  '/auth/mfa/totp/setup',
  '/auth/mfa/totp/enable',
  '/auth/mfa/totp/disable',
  '/auth/mfa/recovery-codes',
]);
/** The server's 422 body.code messages when authenticator codes can't be used at sign-in. */
export const FAKE_MFA_CODES_MESSAGES = {
  paused:
    'Sign-in with authenticator codes is paused after too many wrong codes. Use one of your recovery codes, or reset your password to turn codes back on.',
  unavailable:
    "Authenticator codes can't be checked for your account right now. Sign in with one of your recovery codes instead, or contact support if that does not work.",
} as const;
// --- end [auth] -------------------------------------------------------------------------------

export function demoUser(roles: UserRole[], overrides: Partial<SessionUser> = {}): SessionUser {
  return {
    id: '65f0c0ffee0000000000000a',
    email: 'founder@demo.cofoundry.test',
    displayName: 'Rohan (PayPilot)',
    roles,
    accountMode: 'demo',
    emailVerifiedAt: null,
    mfaEnabled: false,
    ...overrides,
  };
}

export function installFakeApi(options: FakeApiOptions = {}) {
  const state = {
    user: options.user ?? null,
    pendingUser: options.user ?? demoUser(['founder']),
    csrf: 0,
    /** Password step passed; waiting for the second factor. */
    mfaPending: false,
    /** [auth] Emails the fake server "sent" (forgot-password only; demo accounts get none). */
    emails: [] as Array<{ kind: 'reset_password'; to: string }>,
    calls: [] as Array<{ method: string; path: string; csrf?: string; body?: unknown }>,
    /** Flip to simulate the server-side session ending (expiry, revocation). */
    expire() {
      state.user = null;
    },
  };

  const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
    new Response(JSON.stringify(body), {
      status,
      headers: { 'content-type': 'application/json', ...headers },
    });
  const err = (status: number, code: string, message: string, headers?: Record<string, string>) =>
    json(status, { error: { code, message }, requestId: 'req' }, headers);

  const fetchFn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const path = url.replace(/^\/api\/v1/, '').split('?')[0] ?? '';
    const method = init?.method ?? 'GET';
    const headers = (init?.headers ?? {}) as Record<string, string>;
    const csrfHeader = headers['X-CSRF-Token'];
    const rawBody = init?.body;
    const parsedBody =
      rawBody instanceof Blob ? rawBody : rawBody ? JSON.parse(String(rawBody)) : undefined;
    state.calls.push({
      method,
      path,
      ...(csrfHeader ? { csrf: csrfHeader } : {}),
      ...(parsedBody !== undefined ? { body: parsedBody } : {}),
    });

    if (path === '/health') {
      return options.healthy === false
        ? err(503, 'SERVICE_UNAVAILABLE', 'down')
        : json(200, { data: { status: 'ok' }, requestId: 'req' });
    }
    if (path === '/auth/csrf') {
      state.csrf += 1;
      return json(200, { data: { csrfToken: `csrf-${state.csrf}` }, requestId: 'req' });
    }
    if (method !== 'GET' && csrfHeader !== `csrf-${state.csrf}`) {
      return err(403, 'CSRF_INVALID', 'Your security token is missing or expired.');
    }
    if (path === '/auth/login') {
      if (options.loginError) {
        const { status, code, message, retryAfter } = options.loginError;
        return err(status, code, message, retryAfter ? { 'Retry-After': String(retryAfter) } : {});
      }
      const body = JSON.parse(String(init?.body ?? '{}')) as { email?: string; password?: string };
      if (
        body.email !== state.pendingUser.email ||
        body.password !== (options.password ?? 'right-password')
      ) {
        return err(401, 'UNAUTHENTICATED', 'Email or password is incorrect.');
      }
      if (options.mfa) {
        state.mfaPending = true;
        return json(200, { data: { user: null, mfaRequired: true }, requestId: 'req' });
      }
      state.user = state.pendingUser;
      return json(200, { data: { user: state.user, mfaRequired: false }, requestId: 'req' });
    }
    if (path === '/auth/login/mfa') {
      if (!state.mfaPending || !options.mfa) {
        return err(401, 'UNAUTHENTICATED', 'Your sign-in expired. Sign in again.');
      }
      const body = (parsedBody ?? {}) as { code?: string; recoveryCode?: string };
      // [auth] Authenticator codes refused outright (even a correct one); not a wrong code.
      if (body.code !== undefined && options.mfa.codes) {
        const message = FAKE_MFA_CODES_MESSAGES[options.mfa.codes];
        return json(422, {
          error: {
            code: 'VALIDATION_FAILED',
            message,
            fieldErrors: { 'body.code': [message] },
          },
          requestId: 'req',
        });
      }
      const okCode = body.code !== undefined && body.code === options.mfa.code;
      const okRecovery =
        body.recoveryCode !== undefined && body.recoveryCode === options.mfa.recoveryCode;
      if (!okCode && !okRecovery) {
        return json(422, {
          error: {
            code: 'VALIDATION_FAILED',
            message: 'The code is incorrect.',
            fieldErrors: {
              [body.code !== undefined ? 'body.code' : 'body.recoveryCode']: [
                'The code is incorrect or was already used.',
              ],
            },
          },
          requestId: 'req',
        });
      }
      state.mfaPending = false;
      state.user = { ...state.pendingUser, mfaEnabled: true };
      return json(200, { data: { user: state.user, mfaRequired: false }, requestId: 'req' });
    }
    const open = options.publicRoutes?.(method, path, parsedBody);
    if (open) {
      return open.body === undefined
        ? new Response(null, { status: open.status })
        : json(open.status, open.body);
    }
    // [auth] Forgot password: always the uniform 202; shared demo accounts get no email.
    if (path === '/auth/password/forgot' && method === 'POST') {
      const email = String((parsedBody as { email?: string } | undefined)?.email ?? '')
        .trim()
        .toLowerCase();
      if (email === state.pendingUser.email && state.pendingUser.accountMode !== 'demo') {
        state.emails.push({ kind: 'reset_password', to: email });
      }
      return json(202, {
        data: {
          status: 'accepted',
          message: 'If the address can receive email, a message is on its way.',
        },
        requestId: 'req',
      });
    }
    if (!state.user) return err(401, 'UNAUTHENTICATED', 'Sign in to continue.');
    if (path === '/auth/logout') {
      state.user = null;
      return new Response(null, { status: 204 });
    }
    if (path === '/me') {
      return json(200, { data: { user: state.user, profileSummaries: [] }, requestId: 'req' });
    }
    // [auth] Shared demo accounts: credential changes are refused before any test route.
    if (method === 'POST' && DEMO_LOCKED_PATHS.has(path) && state.user.accountMode === 'demo') {
      return err(403, 'FORBIDDEN', 'Demo accounts are shared and cannot be changed.');
    }
    const extra = options.routes?.(method, path, parsedBody, headers);
    if (extra) {
      return extra.body === undefined
        ? new Response(null, { status: extra.status })
        : json(extra.status, extra.body);
    }
    return err(404, 'NOT_FOUND', 'The requested resource was not found.');
  });

  vi.stubGlobal('fetch', fetchFn);
  return { state, fetchFn };
}
