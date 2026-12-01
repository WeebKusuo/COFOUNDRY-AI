import { createContext, useCallback, useContext, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Copy, Download, KeyRound } from 'lucide-react';
import { MFA_LIMITS, type AuthSessionView, type TotpSetupData } from '@cofoundry/shared';
import { ApiError } from '../../lib/api/client';
import { meQueryKey, useAuth } from '../../lib/auth';
import { useFocusOnChange } from '../../lib/focus';
import { Alert, Badge, Button, CheckboxField, QueryState, TextField } from '../../components/ui';
import { formatDate } from '../briefs/status';
import { MutationError, fieldError } from '../collaboration/parts';
import { PasswordField, newPasswordProblem } from '../auth/AuthLayout';
import { CookieList } from '../auth/CookieNotice';
import {
  accountKeys,
  useChangePassword,
  useDisableTotp,
  useEnableTotp,
  useRegenerateRecoveryCodes,
  useRevokeOtherSessions,
  useRevokeSession,
  useSessions,
  useTotpSetup,
} from './api';

/**
 * Account security sections shown in every workspace's account area: change password, two-step
 * verification (authenticator app + one-time recovery codes) and active sessions.
 */
export function AccountSecurity() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  // Set when the server refuses a credential change because the account is a shared demo one
  // while this tab still thought otherwise: from then on the same notice replaces the forms.
  const [refusedAsDemo, setRefusedAsDemo] = useState(false);
  const onDemoRefusal = useCallback(
    (err: unknown) => {
      if (!isDemoAccountRefusal(err)) return false;
      setRefusedAsDemo(true);
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
      return true;
    },
    [queryClient],
  );
  // Shared demo identities: the server refuses these changes (403), so don't offer them.
  if (user?.accountMode === 'demo' || refusedAsDemo) {
    return (
      <div className="flex flex-col gap-12">
        <DemoAccountNotice focusOnMount={refusedAsDemo} />
        <Sessions demo />
        <SignInAlerts demo />
      </div>
    );
  }
  return (
    <DemoRefusalContext.Provider value={onDemoRefusal}>
      <div className="flex flex-col gap-12">
        <TwoStepVerification />
        <ChangePassword />
        <Sessions />
        <SignInAlerts />
      </div>
    </DemoRefusalContext.Provider>
  );
}

/** The server's exact refusal (403 FORBIDDEN) for credential changes on a shared demo account. */
export const DEMO_ACCOUNT_LOCKED_TEXT = 'Demo accounts are shared and cannot be changed.';

function isDemoAccountRefusal(err: unknown): boolean {
  return (
    err instanceof ApiError &&
    err.status === 403 &&
    err.code === 'FORBIDDEN' &&
    err.message === DEMO_ACCOUNT_LOCKED_TEXT
  );
}

/** Returns true (and switches to the demo notice) when `err` is the demo-account refusal. */
const DemoRefusalContext = createContext<(err: unknown) => boolean>(() => false);

/**
 * One account-security section. The sections read as one settings document: separated by
 * spacing (lists carry the hairlines) rather than boxed, each with a sans section heading.
 * `title` carries the element that `labelledBy` points at, so the region keeps its accessible name.
 */
function SecuritySection({
  labelledBy,
  title,
  description,
  action,
  children,
}: {
  labelledBy: string;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={labelledBy}>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold text-ink">{title}</h2>
          {description ? (
            <p className="mt-1 max-w-[68ch] text-sm text-ink-muted">{description}</p>
          ) : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

function DemoAccountNotice({ focusOnMount }: { focusOnMount: boolean }) {
  // Shown in place of the form the person just used: move focus to the explanation.
  const textRef = useFocusOnChange<HTMLParagraphElement>(null, focusOnMount);
  return (
    <SecuritySection
      labelledBy="demo-security-heading"
      title={
        <span id="demo-security-heading" className="inline-flex flex-wrap items-center gap-2">
          Password and two-step verification
          <Badge tone="caution">Demo account</Badge>
        </span>
      }
    >
      <p ref={textRef} tabIndex={-1} className="text-ink focus:outline-none">
        {DEMO_ACCOUNT_LOCKED_TEXT}
      </p>
      <p className="mt-2 max-w-[68ch] text-sm text-ink-muted">
        Everyone at the demo signs in with the same details, so the password stays fixed. Demo
        accounts never use two-step verification: sign-in asks only for the shared password, and an
        authenticator added to a demo account earlier is removed at the next sign-in. Create your
        own account to manage these settings.
      </p>
    </SecuritySection>
  );
}

/** New-sign-in emails and the cookies that remember this browser. */
function SignInAlerts({ demo = false }: { demo?: boolean }) {
  return (
    <SecuritySection
      labelledBy="sign-in-alerts-heading"
      title={<span id="sign-in-alerts-heading">New sign-ins and cookies</span>}
    >
      <div className="flex flex-col gap-5">
        {demo ? (
          <p className="text-sm text-ink">
            Demo accounts are shared, so they don’t get emails about new sign-ins.
          </p>
        ) : (
          <div className="flex max-w-[68ch] flex-col gap-2 text-sm text-ink">
            <p>
              We email you when your account is signed in to from a new browser or device. If it
              wasn’t you, sign out the devices you don’t recognise and change your password.
            </p>
            <p className="text-ink-muted">
              To keep your inbox usable, repeated sign-ins from the same kind of browser on the same
              network send at most one email a day. Changing or resetting your password, turning off
              two-step verification and signing out other devices make us forget your other
              browsers, so their next sign-in counts as new.
            </p>
          </div>
        )}
        <CookieList />
      </div>
    </SecuritySection>
  );
}

// --- password -------------------------------------------------------------------------------

function ChangePassword() {
  const change = useChangePassword();
  const { acceptRotatedSession } = useAuth();
  const onDemoRefusal = useContext(DemoRefusalContext);
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [errors, setErrors] = useState<{ current?: string; next?: string }>({});
  const [done, setDone] = useState(false);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setDone(false);
    const errs = {
      current: current ? undefined : 'Enter your current password.',
      next: newPasswordProblem(next) ?? undefined,
    };
    if (!errs.next && next === current) errs.next = 'Choose a password you haven’t used here.';
    setErrors(errs);
    if (errs.current || errs.next) return;
    try {
      const data = await change.mutateAsync({ currentPassword: current, newPassword: next });
      // The server rotated this session and signed out every other device.
      if (data.user) acceptRotatedSession(data.user);
      setCurrent('');
      setNext('');
      setDone(true);
    } catch (err) {
      if (onDemoRefusal(err)) return;
      setErrors({
        current: fieldError(err, 'currentPassword'),
        next: fieldError(err, 'newPassword'),
      });
    }
  };

  return (
    <SecuritySection
      labelledBy="password-heading"
      title={<span id="password-heading">Password</span>}
      description="Changing it signs out every other device. This one stays signed in."
    >
      <form noValidate onSubmit={onSubmit} className="flex max-w-md flex-col gap-5">
        <PasswordField
          label="Current password"
          name="currentPassword"
          autoComplete="current-password"
          value={current}
          error={errors.current}
          onChange={setCurrent}
        />
        <PasswordField
          label="New password"
          name="newPassword"
          autoComplete="new-password"
          value={next}
          error={errors.next}
          hint="12 to 128 characters."
          onChange={setNext}
        />
        {done ? (
          <Alert tone="success" title="Password changed" live>
            Other devices were signed out.
          </Alert>
        ) : null}
        {change.isError && !errors.current && !errors.next ? (
          <MutationError error={change.error} title="Could not change the password" />
        ) : null}
        <div>
          {/* Secondary: setting up two-step verification is this page's one primary action. */}
          <Button type="submit" variant="secondary" loading={change.isPending}>
            Change password
          </Button>
        </div>
      </form>
    </SecuritySection>
  );
}

// --- two-step verification ----------------------------------------------------------------------

function CodeField({
  value,
  onChange,
  error,
  label = 'Code from your authenticator app',
}: {
  value: string;
  onChange: (v: string) => void;
  error?: string | undefined;
  label?: string;
}) {
  return (
    <TextField
      label={label}
      inputMode="numeric"
      autoComplete="one-time-code"
      pattern="[0-9]*"
      maxLength={MFA_LIMITS.codeLength}
      required
      value={value}
      error={error}
      onChange={(e) => onChange(e.target.value.replace(/\s+/g, ''))}
    />
  );
}

const codeProblem = (code: string) =>
  /^\d{6}$/.test(code) ? undefined : 'Enter the 6-digit code.';

function TwoStepVerification() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  // Codes live only in this component state, are shown once, and are dropped on "Done".
  const [codes, setCodes] = useState<string[] | null>(null);
  const [mode, setMode] = useState<'idle' | 'regenerate' | 'disable'>('idle');
  const enabled = user?.mfaEnabled ?? false;

  const finish = () => {
    setCodes(null);
    setMode('idle');
    void queryClient.invalidateQueries({ queryKey: meQueryKey });
    // This session is now two-step verified; the sessions list shows that.
    void queryClient.invalidateQueries({ queryKey: accountKeys.sessions });
  };

  return (
    <SecuritySection
      labelledBy="mfa-heading"
      title={
        <span id="mfa-heading" className="inline-flex flex-wrap items-center gap-2">
          Two-step verification
          {codes ? null : enabled ? (
            <Badge tone="success">On</Badge>
          ) : (
            <Badge tone="caution">Off</Badge>
          )}
        </span>
      }
      description="After your password, sign-in asks for a 6-digit code from an authenticator app on your phone. Required for moderator and admin work."
    >
      {codes ? (
        <RecoveryCodesPanel codes={codes} onDone={finish} />
      ) : !enabled ? (
        <TotpSetup onEnabled={setCodes} />
      ) : mode === 'regenerate' ? (
        <RegenerateCodes onCodes={setCodes} onCancel={() => setMode('idle')} />
      ) : mode === 'disable' ? (
        <DisableTotp onCancel={() => setMode('idle')} />
      ) : (
        <div className="flex flex-col gap-5">
          <div className="flex max-w-[68ch] flex-col gap-2 text-sm text-ink">
            <p>
              Lost your phone? Sign in with one of your recovery codes. Turning two-step
              verification off, moving it to a new phone and creating new recovery codes all need a
              code from your old authenticator app. Without it, contact support to reset two-step
              verification, then set it up again.
            </p>
            <p>
              Lost your recovery codes too? Contact support. Once they have checked that it’s really
              you, they reset two-step verification for your account: every device is signed out and
              we email you a security notice. Then sign in with your password and set it up again.
            </p>
            <p className="text-ink-muted">
              After repeated wrong codes at sign-in we email you, because someone may know your
              password. If the wrong codes continue, sign-in with authenticator codes is paused
              until you sign in with a recovery code or reset your password.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <Button
              variant="secondary"
              icon={<KeyRound className="size-4" aria-hidden="true" />}
              onClick={() => setMode('regenerate')}
            >
              New recovery codes
            </Button>
            <Button variant="danger" onClick={() => setMode('disable')}>
              Turn off two-step verification
            </Button>
          </div>
        </div>
      )}
    </SecuritySection>
  );
}

function groupSecret(secret: string): string {
  return secret.replace(/(.{4})/g, '$1 ').trim();
}

function TotpSetup({ onEnabled }: { onEnabled: (codes: string[]) => void }) {
  const setup = useTotpSetup();
  const enable = useEnableTotp();
  const onDemoRefusal = useContext(DemoRefusalContext);
  const [data, setData] = useState<TotpSetupData | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | undefined>();
  const [passwordError, setPasswordError] = useState<string | undefined>();
  const [copied, setCopied] = useState(false);
  // The setup steps replace the start button in place: move focus to them.
  const stepsRef = useFocusOnChange<HTMLParagraphElement>(data !== null);

  if (!data) {
    return (
      <div className="flex flex-col gap-4">
        <p className="max-w-[68ch] text-sm text-ink">
          You need an authenticator app such as Google Authenticator, Microsoft Authenticator or
          1Password.
        </p>
        <div>
          <Button
            loading={setup.isPending}
            onClick={async () => {
              try {
                setData(await setup.mutateAsync());
              } catch (err) {
                // The demo-account refusal replaces the forms; anything else is shown below.
                onDemoRefusal(err);
              }
            }}
          >
            Set up two-step verification
          </Button>
        </div>
        <MutationError error={setup.error} title="Could not start the setup" />
      </div>
    );
  }

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = codeProblem(code);
    const pwProblem = password ? undefined : 'Enter your password to confirm.';
    setError(problem);
    setPasswordError(pwProblem);
    if (problem || pwProblem) return;
    try {
      const recovery = await enable.mutateAsync({ code, password });
      // Don't leave the password or the codes in cached mutation state.
      enable.reset();
      setData(null);
      setCode('');
      setPassword('');
      onEnabled(recovery);
    } catch (err) {
      setCode('');
      setPassword('');
      if (onDemoRefusal(err)) return;
      setError(fieldError(err, 'code'));
      setPasswordError(fieldError(err, 'password'));
    }
  };

  return (
    <div className="flex flex-col gap-5">
      <p ref={stepsRef} tabIndex={-1} className="font-semibold text-ink focus:outline-none">
        Set up your authenticator app in two steps
      </p>
      <ol className="list-decimal space-y-6 pl-6 text-sm text-ink marker:font-mono marker:text-ink-faint">
        <li className="pl-1">
          <div className="flex flex-col gap-3">
            <span>Scan this QR code with your authenticator app.</span>
            {/* Scanners need dark modules on a light ground: the bone ink token (cream is for money). */}
            <img
              src={data.qrSvgDataUri}
              alt="QR code to add CoFoundry AI to your authenticator app"
              width={200}
              height={200}
              className="size-48 rounded-sm border border-line bg-ink p-2"
            />
            <span className="text-ink-muted">Can’t scan it? Enter this key instead:</span>
            <span className="flex flex-wrap items-center gap-2">
              <code
                aria-label="Setup key"
                className="rounded-sm border border-line bg-surface-sunk px-2 py-1 font-mono text-sm tracking-wider wrap-break-word text-ink"
              >
                {groupSecret(data.secret)}
              </code>
              <Button
                variant="ghost"
                size="sm"
                icon={<Copy className="size-4" aria-hidden="true" />}
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(data.secret);
                    setCopied(true);
                  } catch {
                    setCopied(false);
                  }
                }}
              >
                {copied ? 'Copied' : 'Copy key'}
              </Button>
            </span>
          </div>
        </li>
        <li className="pl-1">
          <div className="flex flex-col gap-3">
            <span>Enter the 6-digit code the app shows for CoFoundry AI, and your password.</span>
            <form noValidate onSubmit={onSubmit} className="flex max-w-sm flex-col gap-5">
              <CodeField value={code} onChange={setCode} error={error} />
              <PasswordField
                label="Your password"
                name="totp-password"
                autoComplete="current-password"
                value={password}
                error={passwordError}
                hint="Confirms it’s you before two-step verification is turned on. Your other devices are then signed out."
                onChange={setPassword}
              />
              {enable.isError && !error && !passwordError ? (
                <MutationError error={enable.error} title="Could not turn it on" />
              ) : null}
              <div className="flex flex-wrap gap-3">
                <Button type="submit" loading={enable.isPending}>
                  Turn on
                </Button>
                <Button variant="ghost" onClick={() => setData(null)}>
                  Cancel
                </Button>
              </div>
            </form>
          </div>
        </li>
      </ol>
    </div>
  );
}

function RecoveryCodesPanel({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [saved, setSaved] = useState(false);
  const [copied, setCopied] = useState(false);
  const text = `CoFoundry AI recovery codes\nEach code works once.\n\n${codes.join('\n')}\n`;
  const headingRef = useFocusOnChange<HTMLHeadingElement>(codes, true);

  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = 'cofoundry-recovery-codes.txt';
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex flex-col gap-4">
      <h3
        ref={headingRef}
        tabIndex={-1}
        className="text-base font-semibold text-ink focus:outline-none"
      >
        Your recovery codes
      </h3>
      <Alert tone="caution" title="Save your recovery codes now" live>
        This is the only time they are shown. Each code signs you in once if you lose your phone.
        Keep them somewhere safe, like a password manager.
      </Alert>
      <ul
        aria-label="Recovery codes"
        className="tabular grid max-w-md grid-cols-2 gap-x-6 gap-y-2 rounded-lg border border-line bg-surface-sunk p-4 font-mono text-sm text-ink"
      >
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-3">
        <Button
          variant="secondary"
          size="sm"
          icon={<Copy className="size-4" aria-hidden="true" />}
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(codes.join('\n'));
              setCopied(true);
            } catch {
              setCopied(false);
            }
          }}
        >
          {copied ? 'Copied' : 'Copy codes'}
        </Button>
        <Button
          variant="secondary"
          size="sm"
          icon={<Download className="size-4" aria-hidden="true" />}
          onClick={download}
        >
          Download as text file
        </Button>
      </div>
      <CheckboxField
        label="I saved my recovery codes somewhere safe"
        checked={saved}
        onChange={(e) => setSaved(e.target.checked)}
      />
      <div>
        <Button disabled={!saved} onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  );
}

function RegenerateCodes({
  onCodes,
  onCancel,
}: {
  onCodes: (codes: string[]) => void;
  onCancel: () => void;
}) {
  const regenerate = useRegenerateRecoveryCodes();
  const onDemoRefusal = useContext(DemoRefusalContext);
  const [code, setCode] = useState('');
  const [error, setError] = useState<string | undefined>();
  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = codeProblem(code);
    setError(problem);
    if (problem) return;
    try {
      const fresh = await regenerate.mutateAsync({ code });
      regenerate.reset();
      onCodes(fresh);
    } catch (err) {
      setCode('');
      if (onDemoRefusal(err)) return;
      // Includes the server's "can't be checked … contact support" answer on body.code.
      setError(fieldError(err, 'code'));
    }
  };
  return (
    <form noValidate onSubmit={onSubmit} className="flex max-w-sm flex-col gap-5">
      <p className="text-sm text-ink">
        New codes replace all of your current recovery codes. Confirm with your authenticator app.
      </p>
      <CodeField value={code} onChange={setCode} error={error} />
      {regenerate.isError && !error ? <MutationError error={regenerate.error} /> : null}
      <div className="flex flex-wrap gap-3">
        <Button type="submit" loading={regenerate.isPending}>
          Create new codes
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function DisableTotp({ onCancel }: { onCancel: () => void }) {
  const disable = useDisableTotp();
  const { endLocalSession } = useAuth();
  const onDemoRefusal = useContext(DemoRefusalContext);
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [errors, setErrors] = useState<{ password?: string; code?: string }>({});
  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const errs = {
      password: password ? undefined : 'Enter your password.',
      code: codeProblem(code),
    };
    setErrors(errs);
    if (errs.password || errs.code) return;
    try {
      await disable.mutateAsync({ password, code });
      // The server ended every session, this one included.
      endLocalSession('mfa-disabled');
    } catch (err) {
      setCode('');
      if (onDemoRefusal(err)) return;
      // Includes the server's "can't be checked … contact support" answer on body.code.
      setErrors({ password: fieldError(err, 'password'), code: fieldError(err, 'code') });
    }
  };
  return (
    <form noValidate onSubmit={onSubmit} className="flex max-w-md flex-col gap-5">
      <Alert tone="caution" title="Every device will be signed out">
        Your account is easier to break into without a second step. Moderator and admin areas stop
        working until you turn it on again.
      </Alert>
      <PasswordField
        label="Password"
        name="password"
        autoComplete="current-password"
        value={password}
        error={errors.password}
        onChange={setPassword}
      />
      <CodeField value={code} onChange={setCode} error={errors.code} />
      {disable.isError && !errors.password && !errors.code ? (
        <MutationError error={disable.error} />
      ) : null}
      <div className="flex flex-wrap gap-3">
        <Button type="submit" variant="danger" loading={disable.isPending}>
          Turn off and sign out
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

// --- sessions -------------------------------------------------------------------------------

/** A short, human description of a browser user agent ("Chrome on Windows"). */
export function describeUserAgent(ua: string | null): string {
  if (!ua) return 'Unknown device';
  const browser = /Edg\//.test(ua)
    ? 'Edge'
    : /OPR\//.test(ua)
      ? 'Opera'
      : /Firefox\//.test(ua)
        ? 'Firefox'
        : /Chrome\//.test(ua)
          ? 'Chrome'
          : /Safari\//.test(ua)
            ? 'Safari'
            : null;
  const os = /Windows/.test(ua)
    ? 'Windows'
    : /Android/.test(ua)
      ? 'Android'
      : /iPhone|iPad|iPod/.test(ua)
        ? 'iOS'
        : /Mac OS X|Macintosh/.test(ua)
          ? 'macOS'
          : /Linux/.test(ua)
            ? 'Linux'
            : null;
  if (browser && os) return `${browser} on ${os}`;
  return browser ?? os ?? 'Unknown device';
}

function Sessions({ demo = false }: { demo?: boolean }) {
  const query = useSessions();
  const revoke = useRevokeSession();
  const revokeOthers = useRevokeOtherSessions();
  const others = (query.data ?? []).filter((s) => !s.current).length;
  return (
    <SecuritySection
      labelledBy="sessions-heading"
      title={<span id="sessions-heading">Where you’re signed in</span>}
      description={
        <>
          {demo
            ? 'Sign out any device you don’t recognise.'
            : 'Sign out any device you don’t recognise, then change your password.'}{' '}
          <span id="revoke-others-note">
            Signing out other devices also makes us forget those browsers: their next sign-in is
            treated as a new browser
            {demo ? '.' : ' and may send you a new-sign-in email.'}
          </span>
        </>
      }
      action={
        <Button
          variant="secondary"
          size="sm"
          disabled={others === 0}
          loading={revokeOthers.isPending}
          aria-describedby="revoke-others-note"
          onClick={() => revokeOthers.mutate()}
        >
          Sign out other devices
        </Button>
      }
    >
      <QueryState query={query} loadingLabel="Loading your sessions">
        {(sessions) => (
          <ul className="divide-y divide-line border-y border-line">
            {sessions.map((s) => (
              <SessionRow
                key={s.id}
                s={s}
                busy={revoke.isPending && revoke.variables === s.id}
                onRevoke={() => revoke.mutate(s.id)}
              />
            ))}
          </ul>
        )}
      </QueryState>
      {revokeOthers.isSuccess ? (
        <p role="status" className="mt-3 text-sm text-ink">
          Other devices were signed out.
        </p>
      ) : null}
      <div className="mt-3 empty:hidden">
        <MutationError error={revoke.error ?? revokeOthers.error} title="Could not sign out" />
      </div>
    </SecuritySection>
  );
}

function SessionRow({
  s,
  busy,
  onRevoke,
}: {
  s: AuthSessionView;
  busy: boolean;
  onRevoke: () => void;
}) {
  const name = describeUserAgent(s.userAgent);
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3.5">
      <div className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 font-medium text-ink">
          {name}
          {s.current ? <Badge>This device</Badge> : null}
          {s.mfaVerified ? <Badge tone="success">Two-step verified</Badge> : null}
        </p>
        <p className="mt-1 text-sm text-ink-muted">
          Signed in <span className="tabular font-mono text-xs">{formatDate(s.createdAt)}</span> ·
          last active <span className="tabular font-mono text-xs">{formatDate(s.lastSeenAt)}</span>
        </p>
      </div>
      {s.current ? null : (
        <Button
          variant="secondary"
          size="sm"
          loading={busy}
          onClick={onRevoke}
          aria-label={`Sign out ${name}, signed in ${formatDate(s.createdAt)}`}
        >
          Sign out
        </Button>
      )}
    </li>
  );
}
