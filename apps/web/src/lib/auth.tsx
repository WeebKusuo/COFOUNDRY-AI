import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  USER_ROLES,
  type LoginData,
  type MeData,
  type MfaLoginRequest,
  type SessionUser,
  type UserRole,
} from '@cofoundry/shared';
import {
  ApiError,
  BACKGROUND_ACTIVITY_HEADERS,
  api,
  onUnauthenticated,
  resetCsrfToken,
} from './api/client';
import { queryRetryDelay, shouldRetryQuery } from './api/query-client';

/**
 * Client-side session state. The server is authoritative: the cookie is HttpOnly, so the client
 * only learns who is signed in from GET /me, and every route guard here is a convenience on top
 * of server-side checks — never a substitute for them.
 */

export const meQueryKey = ['me'] as const;

export type AuthStatus = 'loading' | 'signed-in' | 'signed-out' | 'error';

/**
 * Why this tab is signed out on purpose: the user signed out, or the server ended every session
 * after a security change made here (turning off two-step verification).
 */
export type SignOutReason = 'signed-out' | 'mfa-disabled';

interface AuthContextValue {
  status: AuthStatus;
  user: SessionUser | null;
  /** Saved profiles per role (from GET /me); empty until a profile is saved. */
  profileSummaries: MeData['profileSummaries'];
  /** True when a signed-in session ended without the user signing out (expiry, revocation). */
  sessionExpired: boolean;
  /** True right after the user signed out in this tab. */
  signedOut: boolean;
  /** Set together with signedOut. */
  signOutReason: SignOutReason | null;
  error: unknown;
  retry: () => void;
  /**
   * Password step. Resolves with `mfaRequired: true` (and no user) when the account uses
   * two-step verification; then call completeMfa.
   */
  signIn: (email: string, password: string) => Promise<LoginData>;
  /** Second step: authenticator code or a recovery code. */
  completeMfa: (body: MfaLoginRequest) => Promise<SessionUser>;
  /** The server rotated this session (e.g. password change) and answered the fresh user. */
  acceptRotatedSession: (user: SessionUser) => void;
  /** The server already ended this session; clear local state without calling the API. */
  endLocalSession: (reason: SignOutReason) => void;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * `background`: a periodic or refocus re-check, which must not count as user activity — otherwise
 * a visible but unattended tab would keep the session alive past its idle timeout.
 */
async function fetchMe(signal: AbortSignal, background: boolean): Promise<MeData | null> {
  try {
    return await api.get<MeData>('/me', {
      signal,
      ...(background ? { headers: { ...BACKGROUND_ACTIVITY_HEADERS } } : {}),
    });
  } catch (err) {
    if (err instanceof ApiError && err.code === 'UNAUTHENTICATED') return null;
    throw err;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [sessionExpired, setSessionExpired] = useState(false);
  const [signOutReason, setSignOutReason] = useState<SignOutReason | null>(null);
  const signedOut = signOutReason !== null;

  const me = useQuery({
    queryKey: meQueryKey,
    // Only the first load of the app is activity; every later /me (interval, refocus, the
    // re-read after sign-in) is a background check.
    queryFn: ({ signal, client }) => fetchMe(signal, client.getQueryData(meQueryKey) !== undefined),
    staleTime: 60_000,
    // Re-check periodically and on focus so an expired session is noticed promptly.
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
    // Same policy as every query: a background re-check answered 429 waits out Retry-After.
    retry: shouldRetryQuery,
    retryDelay: queryRetryDelay,
  });

  // Any 401 from the API after sign-in — including a background /me check — means the session
  // is gone.
  useEffect(
    () =>
      onUnauthenticated(() => {
        const current = queryClient.getQueryData<MeData | null>(meQueryKey);
        if (!current?.user) return;
        resetCsrfToken();
        queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== meQueryKey[0] });
        queryClient.setQueryData(meQueryKey, null);
        setSignOutReason(null);
        setSessionExpired(true);
      }),
    [queryClient],
  );

  const startSession = useCallback(
    (user: SessionUser) => {
      // The server rotated the session and its CSRF token; fetch a new one on the next mutation.
      resetCsrfToken();
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== meQueryKey[0] });
      queryClient.setQueryData<MeData>(meQueryKey, { user, profileSummaries: [] });
      setSessionExpired(false);
      setSignOutReason(null);
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
    [queryClient],
  );

  const signIn = useCallback(
    async (email: string, password: string) => {
      const data = (await api.send<LoginData>('POST', '/auth/login', { email, password })) as
        LoginData | undefined;
      if (!data) throw new Error('Empty sign-in response');
      // Either way the session rotated: the second step needs a fresh CSRF token too.
      resetCsrfToken();
      if (data.mfaRequired || !data.user) return { user: null, mfaRequired: true };
      startSession(data.user);
      return data;
    },
    [startSession],
  );

  const completeMfa = useCallback(
    async (body: MfaLoginRequest) => {
      resetCsrfToken();
      const data = (await api.send<LoginData>('POST', '/auth/login/mfa', body)) as
        LoginData | undefined;
      if (!data?.user) throw new Error('Empty sign-in response');
      startSession(data.user);
      return data.user;
    },
    [startSession],
  );

  const acceptRotatedSession = useCallback(
    (user: SessionUser) => {
      resetCsrfToken();
      queryClient.setQueryData<MeData>(meQueryKey, (old) => ({
        user,
        profileSummaries: old?.profileSummaries ?? [],
      }));
    },
    [queryClient],
  );

  const endLocalSession = useCallback(
    (reason: SignOutReason) => {
      resetCsrfToken();
      queryClient.clear();
      queryClient.setQueryData(meQueryKey, null);
      setSessionExpired(false);
      setSignOutReason(reason);
    },
    [queryClient],
  );

  const signOut = useCallback(async () => {
    try {
      await api.send('POST', '/auth/logout');
    } catch (err) {
      // Already signed out on the server is fine; anything else is surfaced.
      if (!(err instanceof ApiError) || err.code !== 'UNAUTHENTICATED') throw err;
    } finally {
      resetCsrfToken();
    }
    queryClient.clear();
    queryClient.setQueryData(meQueryKey, null);
    setSessionExpired(false);
    setSignOutReason('signed-out');
  }, [queryClient]);

  const value = useMemo<AuthContextValue>(() => {
    const user = me.data?.user ?? null;
    let status: AuthStatus;
    if (me.isPending) status = 'loading';
    else if (me.isError && me.data === undefined) status = 'error';
    else status = user ? 'signed-in' : 'signed-out';
    return {
      status,
      user,
      profileSummaries: me.data?.profileSummaries ?? [],
      sessionExpired,
      signedOut,
      signOutReason,
      error: me.error,
      retry: () => void me.refetch(),
      signIn,
      completeMfa,
      acceptRotatedSession,
      endLocalSession,
      signOut,
    };
  }, [
    me,
    sessionExpired,
    signedOut,
    signOutReason,
    signIn,
    completeMfa,
    acceptRotatedSession,
    endLocalSession,
    signOut,
  ]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>.');
  return ctx;
}

const ROLE_HOME: Record<UserRole, string> = {
  founder: '/founder',
  candidate: '/candidate',
  moderator: '/moderator',
  admin: '/admin',
};

/**
 * The workspace a user lands on: the first of their roles in founder, candidate, moderator, admin
 * order.
 */
export function homePathFor(user: SessionUser): string {
  const role = USER_ROLES.find((r) => user.roles.includes(r));
  return role ? ROLE_HOME[role] : '/';
}

export function workspacePathsFor(user: SessionUser): string[] {
  return USER_ROLES.filter((r) => user.roles.includes(r)).map((r) => ROLE_HOME[r]);
}

/**
 * Validates a post-sign-in redirect: only same-app paths inside a workspace the user can open.
 * Anything else (absolute URLs, //host, other roles' areas) falls back to the user's home.
 */
export function safeRedirect(next: string | null, user: SessionUser): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.includes('\\')) {
    return homePathFor(user);
  }
  const allowed = workspacePathsFor(user).some((p) => next === p || next.startsWith(`${p}/`));
  return allowed ? next : homePathFor(user);
}
