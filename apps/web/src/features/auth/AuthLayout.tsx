import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { PASSWORD_LIMITS } from '@cofoundry/shared';
import { Logo } from '../../components/brand/Logo';
import { ThemeToggle } from '../../components/layout/ThemeToggle';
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
      <aside
        aria-label="About CoFoundry accounts"
        className="relative hidden flex-col justify-between overflow-hidden border-r border-line bg-[#1c1b18] p-12 text-[#f3f1ec] lg:flex"
      >
        <span
          aria-hidden="true"
          className="absolute top-24 -right-10 h-40 w-24 rounded-sm bg-signal"
        />
        <span
          aria-hidden="true"
          className="absolute top-24 -right-36 h-40 w-24 rounded-sm border border-white/20"
        />
        <span aria-hidden="true" />
        <div className="relative max-w-md">
          <h2 className="text-3xl leading-tight font-semibold tracking-[-0.03em]">
            The missing piece is a person. Meet them on clear terms.
          </h2>
          <ul className="mt-8 space-y-4 border-t border-white/15 pt-6 text-white/80">
            <li>Every match score shows the factors behind it.</li>
            <li>Interview reports show the original answers to both people.</li>
            <li>Paid work starts only once the agreed Berry is held — never unpaid trial work.</li>
          </ul>
        </div>
        <p className="relative font-mono text-xs text-white/60">
          Your session ends after 30 minutes without activity, and after 8 hours at most.
        </p>
      </aside>

      <div className="flex flex-col">
        <header className="flex h-14 items-center justify-between border-b border-line px-4 sm:px-8">
          <Logo />
          <ThemeToggle />
        </header>
        <main
          id="main"
          tabIndex={-1}
          className="flex flex-1 items-center justify-center px-4 py-10 sm:px-8"
        >
          <div className="w-full max-w-md">
            <h1
              ref={headingRef}
              tabIndex={-1}
              className="text-3xl font-bold text-ink focus:outline-none"
            >
              {title}
            </h1>
            {intro ? <p className="mt-2 text-ink-muted">{intro}</p> : null}
            {children}
            {footer ? (
              <div className="mt-8 space-y-2 border-t border-line pt-6 text-sm text-ink-muted">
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
      className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
    >
      {children}
    </Link>
  );
}

export const linkButtonClass =
  'self-start rounded-sm text-sm font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink';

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
