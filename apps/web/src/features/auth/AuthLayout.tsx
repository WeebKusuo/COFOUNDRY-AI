import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { PASSWORD_LIMITS } from '@cofoundry/shared';
import { Logo } from '../../components/brand/Logo';
import { SkipLink } from '../../components/layout/SkipLink';
import { TextField } from '../../components/ui';
import { cn } from '../../lib/cn';
import { useFocusOnChange } from '../../lib/focus';

/**
 * Frame shared by the signed-out account screens (sign in, sign up, verification, password
 * reset): the brand panel on wide screens and a single centred column for the form.
 *
 * When the screen's content is replaced in place (the title changes, or `focusKey` does), focus
 * moves to the heading so keyboard and screen-reader users hear the new step. `focusOnMount` is
 * for a step rendered as a new component in place of a form (e.g. "Check your email").
 */
export function AuthLayout({
  title,
  intro,
  children,
  footer,
  focusKey,
  focusOnMount = false,
}: {
  title: ReactNode;
  intro?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  focusKey?: string;
  focusOnMount?: boolean;
}) {
  const headingRef = useFocusOnChange<HTMLHeadingElement>(
    focusKey ?? (typeof title === 'string' ? title : undefined),
    focusOnMount,
  );
  return (
    <div className="grid min-h-dvh bg-canvas lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <SkipLink />
      {/* Brand panel: a quiet surface, no decoration; coral stays on the form's primary action. */}
      <aside
        aria-label="About CoFoundry accounts"
        className="hidden flex-col justify-between border-r border-line bg-surface p-12 text-ink lg:flex xl:p-16"
      >
        <span aria-hidden="true" />
        <div className="max-w-md">
          <span aria-hidden="true" className="mb-6 block h-0.5 w-10 bg-brand" />
          <h2 className="text-3xl leading-tight font-semibold tracking-tight text-ink">
            The missing piece is a person. Meet them on clear terms.
          </h2>
          <ul className="mt-8 divide-y divide-line border-y border-line text-[0.9375rem] text-ink-muted">
            <li className="py-3.5">Every match score shows the factors behind it.</li>
            <li className="py-3.5">Interview reports show the original answers to both people.</li>
            <li className="py-3.5">
              Paid work starts only once the agreed Berry is held — never unpaid trial work.
            </li>
          </ul>
        </div>
        <p className="max-w-md text-sm text-ink-faint">
          Your session ends after 30 minutes without activity, and after 8 hours at most.
        </p>
      </aside>

      <div className="flex min-w-0 flex-col">
        <header className="flex h-14 items-center justify-between border-b border-line px-4 sm:px-8">
          <Logo />
        </header>
        <main
          id="main"
          tabIndex={-1}
          className="flex flex-1 items-center justify-center px-4 py-10 sm:px-8 sm:py-14"
        >
          <div className="w-full max-w-md">
            <h1
              ref={headingRef}
              tabIndex={-1}
              className="text-title-sm text-ink focus:outline-none sm:text-title"
            >
              {title}
            </h1>
            {intro ? <p className="mt-3 text-ink-muted">{intro}</p> : null}
            {children}
            {footer ? (
              <div className="mt-10 space-y-3 border-t border-line pt-6 text-sm text-ink-muted">
                {footer}
              </div>
            ) : null}
          </div>
        </main>
      </div>
    </div>
  );
}

/** Underlined inline link used between the account screens. */
export function AuthLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link
      to={to}
      className="self-start rounded-sm font-medium text-ink underline decoration-line-strong underline-offset-4 transition-colors hover:decoration-ink"
    >
      {children}
    </Link>
  );
}

export const linkButtonClass =
  'self-start rounded-sm text-sm font-medium text-ink underline decoration-line-strong underline-offset-4 transition-colors hover:decoration-ink disabled:cursor-not-allowed disabled:opacity-60';

/** Password input with a show/hide toggle. */
export function PasswordField({
  label,
  value,
  onChange,
  error,
  hint,
  autoComplete,
  name,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  error?: string | undefined;
  hint?: ReactNode;
  autoComplete: 'current-password' | 'new-password';
  name?: string;
}) {
  const [show, setShow] = useState(false);
  return (
    <div className="flex flex-col gap-1.5">
      <TextField
        label={label}
        type={show ? 'text' : 'password'}
        name={name}
        autoComplete={autoComplete}
        required
        maxLength={autoComplete === 'new-password' ? PASSWORD_LIMITS.max : 256}
        value={value}
        error={error}
        hint={hint}
        onChange={(e) => onChange(e.target.value)}
      />
      <button
        type="button"
        className={cn(linkButtonClass)}
        aria-pressed={show}
        onClick={() => setShow((v) => !v)}
      >
        {show ? 'Hide password' : 'Show password'}
      </button>
    </div>
  );
}

/** Checks a new password against the policy; null when it is acceptable. */
export function newPasswordProblem(password: string): string | null {
  const n = Array.from(password).length;
  if (n === 0) return 'Choose a password.';
  if (n < PASSWORD_LIMITS.min) return `Use at least ${PASSWORD_LIMITS.min} characters.`;
  if (n > PASSWORD_LIMITS.max) return `Use at most ${PASSWORD_LIMITS.max} characters.`;
  return null;
}

/**
 * Single-use token from an emailed link (`…#token=…`). The fragment never reaches the server or
 * its logs; it is read once and removed from the address bar so it is not kept in history.
 */
export function useFragmentToken(): string | null {
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState<string | null>(() => {
    const params = new URLSearchParams(location.hash.replace(/^#/, ''));
    const value = params.get('token');
    return value && /^[A-Za-z0-9_-]{20,128}$/.test(value) ? value : null;
  });
  const { hash, pathname, search } = location;
  useEffect(() => {
    if (hash) void navigate({ pathname, search }, { replace: true });
  }, [hash, pathname, search, navigate]);
  return token;
}
