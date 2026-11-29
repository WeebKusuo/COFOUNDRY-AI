import type { ReactNode } from 'react';
import { ShieldAlert } from 'lucide-react';
import type { UseQueryResult } from '@tanstack/react-query';
import { Alert, ButtonLink, QueryState } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { useAuth } from '../../lib/auth';
import { AccountSecurity } from './SecuritySections';

/** Standalone account-security screen (moderator and admin workspaces). */
export function SecurityPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold text-ink sm:text-3xl">Account security</h1>
        <p className="mt-1 text-ink-muted">
          Your password, two-step verification and the devices you’re signed in on.
        </p>
      </div>
      <AccountSecurity />
    </div>
  );
}

export function isMfaRequired(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'MFA_REQUIRED';
}

/**
 * Shown when a privileged route answers MFA_REQUIRED: the session has not passed two-step
 * verification. Turning it on (or signing in again with it) unlocks the area. Shared demo
 * accounts can't do either (setup is refused and any factor is removed at sign-in), so they are
 * pointed to a personal account instead.
 */
export function MfaRequiredNotice({ accountPath }: { accountPath: string }) {
  const { user } = useAuth();
  const demo = user?.accountMode === 'demo';
  return (
    <Alert
      tone="caution"
      title="Two-step verification required"
      live
      action={
        <ButtonLink to={accountPath} variant="secondary" size="sm">
          <ShieldAlert className="size-4" aria-hidden="true" /> Go to account security
        </ButtonLink>
      }
    >
      {demo
        ? 'This area needs two-step verification, which shared demo accounts can’t use. Sign in with your own moderator or admin account instead.'
        : 'This area needs a session that passed two-step verification. Turn it on in account security, or sign out and sign in again with your authenticator code.'}
    </Alert>
  );
}

/** QueryState that renders MfaRequiredNotice instead of the generic error for MFA_REQUIRED. */
export function PrivilegedQueryState<T>({
  query,
  accountPath,
  children,
  ...rest
}: {
  query: Pick<
    UseQueryResult<T>,
    'data' | 'error' | 'isPending' | 'isError' | 'refetch' | 'isFetching'
  >;
  accountPath: string;
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  loadingLabel?: string;
  children: (data: T) => ReactNode;
}) {
  if (query.isError && isMfaRequired(query.error)) {
    return <MfaRequiredNotice accountPath={accountPath} />;
  }
  return (
    <QueryState query={query} {...rest}>
      {children}
    </QueryState>
  );
}
