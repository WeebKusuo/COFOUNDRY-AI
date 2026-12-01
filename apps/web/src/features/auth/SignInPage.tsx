import { useEffect, useId, useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate, useSearchParams } from 'react-router';
import { MFA_LIMITS } from '@cofoundry/shared';
import { ApiError } from '../../lib/api/client';
import { safeRedirect, useAuth } from '../../lib/auth';
import { Alert, Button, LoadingState, TextField } from '../../components/ui';
import { fieldError as apiFieldError } from '../collaboration/parts';
import { AuthLayout, AuthLink, PasswordField, linkButtonClass } from './AuthLayout';
import { CookieNotice } from './CookieNotice';
import { useResendVerification } from './api';

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 'RATE_LIMITED') {
      const minutes = err.retryAfterSeconds ? Math.ceil(err.retryAfterSeconds / 60) : 15;
      return `Too many sign-in attempts. Try again in ${minutes} minute${minutes === 1 ? '' : 's'}.`;
    }
    if (err.code === 'UNAUTHENTICATED' || err.code === 'EMAIL_NOT_VERIFIED') {
      return 'Email or password is incorrect.';
    }
    if (err.code === 'NETWORK_ERROR') return err.message;
    if (err.code === 'VALIDATION_FAILED') return 'Check the email and password and try again.';
  }
  return 'Sign-in failed. Try again in a moment.';
}

function mfaErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 'VALIDATION_FAILED') return 'The code is incorrect or was already used.';
    if (err.code === 'RATE_LIMITED') return 'Too many attempts. Wait a few minutes and try again.';
    if (err.code === 'NETWORK_ERROR') return err.message;
  }
  return 'Checking the code failed. Try again in a moment.';
}

/**
 * Server answers on `body.code` meaning authenticator codes can't be used for this sign-in at
 * all: paused after too many wrong codes (even a correct one is refused), or the stored secret
 * can't be read. Recovery codes still work in both cases.
 */
type CodesNotice = { kind: 'paused' | 'unavailable'; message: string };

function codesNotice(err: unknown): CodesNotice | null {
  if (!(err instanceof ApiError) || err.code !== 'VALIDATION_FAILED') return null;
  const message = apiFieldError(err, 'code');
  if (!message) return null;
  if (/^Sign-in with authenticator codes is paused/.test(message)) {
    return { kind: 'paused', message };
  }
  if (/^Authenticator codes can['’]t be checked/.test(message)) {
    return { kind: 'unavailable', message };
  }
  return null;
}

const CONTACT_SUPPORT =
  'Lost your recovery codes too? Contact support. Once they have checked that it’s really you, they can reset two-step verification for your account.';

const NOTICES: Record<string, { tone: 'caution' | 'success'; title: string; body?: string }> = {
  expired: {
    tone: 'caution',
    title: 'Your session ended',
    body: 'For your security you were signed out. Sign in again to continue.',
  },
  'signed-out': { tone: 'success', title: 'You signed out' },
  'mfa-disabled': {
    tone: 'caution',
    title: 'Two-step verification is off',
    body: 'Every device was signed out. Sign in again with your password.',
  },
  'password-reset': {
    tone: 'success',
    title: 'Your password was changed',
    body: 'Every device was signed out. Sign in with your new password.',
  },
};

/**
 * Sign-in: password, then — for accounts with two-step verification — an authenticator code or a
 * recovery code. One generic message for wrong credentials — also for an unverified address, so
 * the answer never reveals which emails have accounts (the server re-sends that address its
 * verification link, at most once every 15 minutes). A hint under the message offers to resend it.
 */
export function SignInPage() {
  const { status, user, signIn, completeMfa, sessionExpired, signedOut, signOutReason } = useAuth();
  const [params] = useSearchParams();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [step, setStep] = useState<'password' | 'mfa'>('password');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unverified, setUnverified] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<{ email?: string; password?: string }>({});

  const reason =
    params.get('reason') ??
    (sessionExpired ? 'expired' : signedOut ? (signOutReason ?? 'signed-out') : null);
  const notice = reason ? NOTICES[reason] : undefined;
  const next = params.get('next');

  if (status === 'loading') {
    return (
      <div className="grid min-h-dvh place-items-center bg-canvas">
        <LoadingState label="Checking your session" />
      </div>
    );
  }
  if (status === 'signed-in' && user) {
    return <Navigate to={safeRedirect(next, user)} replace />;
  }

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const errs: typeof fieldErrors = {};
    if (!email.trim()) errs.email = 'Enter your email address.';
    if (!password) errs.password = 'Enter your password.';
    setFieldErrors(errs);
    setError(null);
    setUnverified(null);
    if (errs.email || errs.password) return;

    setSubmitting(true);
    try {
      // On success the session state updates and the signed-in branch above redirects; navigating
      // here directly would race the auth state and briefly bounce through the route guard.
      const result = await signIn(email.trim(), password);
      if (result.mfaRequired) {
        setPassword('');
        setStep('mfa');
      }
    } catch (err) {
      setError(errorMessage(err));
      // The same answer covers a wrong password and an unverified address; offer the resend.
      if (
        err instanceof ApiError &&
        (err.code === 'UNAUTHENTICATED' || err.code === 'EMAIL_NOT_VERIFIED')
      ) {
        setUnverified(email.trim());
      }
      setPassword('');
    } finally {
      setSubmitting(false);
    }
  };

  if (step === 'mfa') {
    return (
      <AuthLayout
        title="Two-step verification"
        intro="Your password was correct. Now confirm it’s you with your authenticator app."
      >
        <MfaStep
          onSubmit={completeMfa}
          errorText={mfaErrorMessage}
          onRestart={(expired) => {
            setStep('password');
            setError(expired ? 'Your sign-in expired. Sign in again.' : null);
          }}
        />
      </AuthLayout>
    );
  }

  // Arriving here from another flow (password reset, sign-out): start at the heading.
  return (
    <AuthLayout
      title="Sign in"
      focusOnMount={params.get('reason') !== null}
      intro="Use your email and password, or the demo account your organiser gave you."
      footer={
        <>
          <p>
            New to CoFoundry? <AuthLink to="/sign-up">Create an account</AuthLink>
          </p>
          <p>
            <strong className="font-semibold text-ink">Demo accounts are shared.</strong> Anyone
            with the demo password can open them, so never enter real personal information.
          </p>
          <p className="lg:hidden">
            Your session ends after 30 minutes without activity, and after 8 hours at most.
          </p>
          <p>
            We email you when your account is signed in to from a new browser or device (not for
            shared demo accounts). A strictly necessary cookie remembers the browsers you signed in
            on.
          </p>
          <CookieNotice />
        </>
      }
    >
      <div className="mt-8 flex flex-col gap-3 empty:hidden">
        {notice ? (
          <Alert tone={notice.tone} title={notice.title}>
            {notice.body}
          </Alert>
        ) : null}
        {error ? (
          <Alert tone="danger" title={error} live>
            {unverified ? <UnverifiedHint email={unverified} /> : null}
          </Alert>
        ) : null}
      </div>

      <form noValidate onSubmit={onSubmit} className="mt-8 flex flex-col gap-5">
        <TextField
          label="Email"
          type="email"
          name="email"
          autoComplete="username"
          inputMode="email"
          spellCheck={false}
          required
          value={email}
          error={fieldErrors.email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="current-password"
          value={password}
          error={fieldErrors.password}
          onChange={setPassword}
        />
        <AuthLink to="/forgot-password">Forgot your password?</AuthLink>
        <Button type="submit" size="lg" loading={submitting} className="mt-1">
          Sign in
        </Button>
      </form>
    </AuthLayout>
  );
}

/** Shown under the generic sign-in error: unverified accounts get the same answer. */
function UnverifiedHint({ email }: { email: string }) {
  const resend = useResendVerification();
  return (
    <span className="flex flex-col items-start gap-2">
      <span>
        Signed up recently? Confirm your email first. Signing in sends a new verification link at
        most once every 15 minutes, so look in your inbox (and spam folder) for the newest one, or
        send it again here.
      </span>
      {resend.isSuccess ? (
        <span role="status" className="text-ink">
          If {email} can receive email, another link is on its way. It expires in 24 hours.
        </span>
      ) : (
        <button
          type="button"
          className={linkButtonClass}
          disabled={resend.isPending}
          onClick={() => resend.mutate({ email })}
        >
          {resend.isPending ? 'Sending…' : 'Resend the verification email'}
        </button>
      )}
      {resend.isError ? <span>Sending failed — try again in a moment.</span> : null}
    </span>
  );
}

function MfaStep({
  onSubmit,
  errorText,
  onRestart,
}: {
  onSubmit: (body: { code: string } | { recoveryCode: string }) => Promise<unknown>;
  errorText: (err: unknown) => string;
  onRestart: (expired: boolean) => void;
}) {
  const [mode, setMode] = useState<'code' | 'recovery'>('code');
  const [value, setValue] = useState('');
  const [fieldError, setFieldError] = useState<string | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // Authenticator codes are refused for this account (paused or unreadable): recovery codes only.
  const [codesBlocked, setCodesBlocked] = useState<CodesNotice | null>(null);
  const recoveryInputId = useId();
  // That answer swaps the authenticator field (often focused, after Enter) for the recovery one
  // and removes the toggle: keep keyboard focus on the field to use next, not on <body>. The
  // caution alert above is announced as a live region.
  useEffect(() => {
    if (codesBlocked) document.getElementById(recoveryInputId)?.focus();
  }, [codesBlocked, recoveryInputId]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    const trimmed = value.replace(/\s+/g, '');
    if (mode === 'code' && !/^\d{6}$/.test(trimmed)) {
      return setFieldError('Enter the 6-digit code from your authenticator app.');
    }
    if (
      mode === 'recovery' &&
      (trimmed.length < MFA_LIMITS.recoveryMin || trimmed.length > MFA_LIMITS.recoveryMax)
    ) {
      return setFieldError('Enter one of your recovery codes, for example abcde-23456.');
    }
    setFieldError(undefined);
    setSubmitting(true);
    try {
      await onSubmit(mode === 'code' ? { code: trimmed } : { recoveryCode: trimmed });
    } catch (err) {
      if (err instanceof ApiError && err.code === 'UNAUTHENTICATED') {
        onRestart(true);
        return;
      }
      const blocked = codesNotice(err);
      if (blocked) {
        setCodesBlocked(blocked);
        setMode('recovery');
      } else {
        setError(errorText(err));
      }
      setValue('');
      setSubmitting(false);
    }
  };

  return (
    <>
      {codesBlocked ? (
        <div className="mt-8">
          <Alert
            tone="caution"
            title={
              codesBlocked.kind === 'paused'
                ? 'Authenticator codes are paused'
                : 'Authenticator codes can’t be checked right now'
            }
            live
          >
            <span className="flex flex-col items-start gap-2">
              <span>{codesBlocked.message}</span>
              {codesBlocked.kind === 'paused' ? (
                <span>
                  <AuthLink to="/forgot-password">Reset your password</AuthLink> to turn codes back
                  on.
                </span>
              ) : (
                <span>{CONTACT_SUPPORT}</span>
              )}
            </span>
          </Alert>
        </div>
      ) : null}
      {error ? (
        <div className="mt-8">
          <Alert tone="danger" title={error} live />
        </div>
      ) : null}
      <form noValidate onSubmit={submit} className="mt-8 flex flex-col gap-5">
        {mode === 'code' ? (
          <TextField
            key="code"
            label="Authenticator code"
            name="code"
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]*"
            maxLength={MFA_LIMITS.codeLength}
            required
            value={value}
            error={fieldError}
            hint="The 6-digit code shown in your authenticator app for CoFoundry AI."
            onChange={(e) => setValue(e.target.value)}
          />
        ) : (
          <TextField
            key="recovery"
            id={recoveryInputId}
            label="Recovery code"
            name="recoveryCode"
            autoComplete="off"
            spellCheck={false}
            maxLength={MFA_LIMITS.recoveryMax}
            required
            value={value}
            error={fieldError}
            hint="Each recovery code works once."
            onChange={(e) => setValue(e.target.value)}
          />
        )}
        {codesBlocked ? null : (
          <button
            type="button"
            className={linkButtonClass}
            onClick={() => {
              setMode((m) => (m === 'code' ? 'recovery' : 'code'));
              setValue('');
              setFieldError(undefined);
            }}
          >
            {mode === 'code' ? 'Use a recovery code instead' : 'Use your authenticator app instead'}
          </button>
        )}
        {mode === 'recovery' && codesBlocked?.kind !== 'unavailable' ? (
          <p className="text-sm text-ink-muted">{CONTACT_SUPPORT}</p>
        ) : null}
        <Button type="submit" size="lg" loading={submitting}>
          Verify and sign in
        </Button>
      </form>
      <p className="mt-8 border-t border-line pt-5 text-sm text-ink-muted">
        The code expires with this sign-in after 5 minutes.{' '}
        <button type="button" className={linkButtonClass} onClick={() => onRestart(false)}>
          Start again
        </button>
      </p>
    </>
  );
}
