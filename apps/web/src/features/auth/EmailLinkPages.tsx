import { useState } from 'react';
import type { FormEvent } from 'react';
import { useNavigate } from 'react-router';
import { ApiError } from '../../lib/api/client';
import { homePathFor, useAuth } from '../../lib/auth';
import { Alert, Button, ButtonLink, LoadingState, TextField } from '../../components/ui';
import { fieldError } from '../collaboration/parts';
import {
  AuthLayout,
  AuthLink,
  PasswordField,
  newPasswordProblem,
  useFragmentToken,
} from './AuthLayout';
import { useForgotPassword, useResendVerification, useResetPassword, useVerifyEmail } from './api';

/** Email verification and password reset: the screens behind the emailed `#token=` links. */

function isExpired(err: unknown) {
  return err instanceof ApiError && err.code === 'EXPIRED';
}

function emailProblem(email: string): string | undefined {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())
    ? undefined
    : 'Enter an email address like name@example.com.';
}

/** "Send me a new link" form; the answer is the same for every address. */
function EmailRequestForm({
  submitLabel,
  sentText,
  send,
}: {
  submitLabel: string;
  sentText: string;
  send: ReturnType<typeof useResendVerification> | ReturnType<typeof useForgotPassword>;
}) {
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | undefined>();
  const [sentTo, setSentTo] = useState<string | null>(null);

  if (sentTo) {
    return (
      <Alert tone="success" title={`If ${sentTo} can receive email, a message is on its way.`}>
        {sentText}
      </Alert>
    );
  }
  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = emailProblem(email);
    setError(problem);
    if (problem) return;
    try {
      await send.mutateAsync({ email: email.trim() });
      setSentTo(email.trim());
    } catch {
      /* shown below */
    }
  };
  return (
    <form noValidate onSubmit={onSubmit} className="flex flex-col gap-5">
      <TextField
        label="Email"
        type="email"
        name="email"
        autoComplete="email"
        inputMode="email"
        spellCheck={false}
        required
        maxLength={254}
        value={email}
        error={error}
        onChange={(e) => setEmail(e.target.value)}
      />
      {send.isError ? (
        <Alert
          tone="danger"
          title={
            send.error instanceof ApiError && send.error.code === 'RATE_LIMITED'
              ? 'Too many requests. Try again in a few minutes.'
              : 'Sending failed. Try again in a moment.'
          }
          live
        />
      ) : null}
      <Button type="submit" size="lg" loading={send.isPending}>
        {submitLabel}
      </Button>
    </form>
  );
}

/**
 * Verification needs an explicit click: mail security scanners open links (and may run scripts),
 * and an automatic submit would let them verify an address its owner never confirmed. The token
 * leaves the address bar as soon as the page loads (useFragmentToken) and stays in memory only.
 */
export function VerifyEmailPage() {
  const token = useFragmentToken();
  const verify = useVerifyEmail();
  const resend = useResendVerification();
  const { user } = useAuth();

  const resendForm = (
    <EmailRequestForm
      submitLabel="Send a new verification link"
      sentText="Open the newest link within 24 hours. Older links stop working."
      send={resend}
    />
  );

  let body;
  let title = 'Verify your email';
  if (!token) {
    body = (
      <>
        <Alert tone="caution" title="This link is incomplete">
          Open the link from the email exactly as sent, or request a new one below.
        </Alert>
        {resendForm}
      </>
    );
  } else if (verify.isIdle) {
    title = 'Confirm your email address';
    body = (
      <>
        <p className="text-ink">
          Confirm that this is your email address to finish setting up your CoFoundry account. If
          you didn’t create an account, close this page.
        </p>
        <Button size="lg" onClick={() => verify.mutate({ token })}>
          Verify my email
        </Button>
      </>
    );
  } else if (verify.isSuccess) {
    title = 'Email verified';
    body = (
      <>
        <Alert tone="success" title="Your email address is verified" live>
          Your account is ready.
        </Alert>
        <ButtonLink to={user ? homePathFor(user) : '/sign-in'} size="lg">
          {user ? 'Open your workspace' : 'Sign in'}
        </ButtonLink>
      </>
    );
  } else if (verify.isError) {
    body = isExpired(verify.error) ? (
      <>
        <Alert tone="caution" title="This link is invalid or has expired" live>
          Links work once and expire after 24 hours. Request a new one below.
        </Alert>
        {resendForm}
      </>
    ) : (
      <>
        <Alert tone="danger" title="Verification failed" live>
          {verify.error instanceof ApiError ? verify.error.message : 'Try again in a moment.'}
        </Alert>
        <Button variant="secondary" className="self-start" onClick={() => verify.mutate({ token })}>
          Try again
        </Button>
      </>
    );
  } else {
    body = <LoadingState label="Verifying your email address" />;
  }

  return (
    <AuthLayout
      title={title}
      footer={
        <p>
          Back to <AuthLink to="/sign-in">sign in</AuthLink>
        </p>
      }
    >
      <div className="mt-8 flex flex-col gap-5">{body}</div>
    </AuthLayout>
  );
}

export function ForgotPasswordPage() {
  const forgot = useForgotPassword();
  return (
    <AuthLayout
      title="Reset your password"
      intro="Enter the email address of your account. We’ll send a link to choose a new password."
      footer={
        <>
          <p>
            Remembered it? <AuthLink to="/sign-in">Sign in</AuthLink>
          </p>
          <p>Shared demo accounts can’t be reset — ask your organiser.</p>
        </>
      }
    >
      <div className="mt-8">
        <EmailRequestForm
          submitLabel="Send reset link"
          sentText="The link works once and expires in 30 minutes. Check your spam folder too."
          send={forgot}
        />
      </div>
    </AuthLayout>
  );
}

export function ResetPasswordPage() {
  const token = useFragmentToken();
  const reset = useResetPassword();
  const { status, endLocalSession } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<{ password?: string; confirm?: string }>({});

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!token) return;
    const problem = newPasswordProblem(password) ?? undefined;
    const errs = {
      password: problem,
      confirm: !problem && confirm !== password ? 'The two passwords don’t match.' : undefined,
    };
    setErrors(errs);
    if (errs.password || errs.confirm) return;
    try {
      await reset.mutateAsync({ token, newPassword: password });
      setPassword('');
      setConfirm('');
      // The server ended every session of the account, including one in this browser.
      if (status === 'signed-in') endLocalSession('signed-out');
      void navigate('/sign-in?reason=password-reset', { replace: true });
    } catch (err) {
      setErrors({ password: fieldError(err, 'newPassword') });
    }
  };

  const linkUnusable = !token || isExpired(reset.error);
  return (
    <AuthLayout
      title={linkUnusable ? 'Request a new reset link' : 'Choose a new password'}
      footer={
        <p>
          Back to <AuthLink to="/sign-in">sign in</AuthLink>
        </p>
      }
    >
      <div className="mt-8 flex flex-col gap-5">
        {linkUnusable ? (
          <>
            <Alert
              tone="caution"
              title={token ? 'This link is invalid or has expired' : 'This link is incomplete'}
              live={!!token}
            >
              Reset links work once and expire after 30 minutes.
            </Alert>
            <ButtonLink to="/forgot-password" variant="secondary" className="self-start">
              Request a new link
            </ButtonLink>
          </>
        ) : (
          <form noValidate onSubmit={onSubmit} className="flex flex-col gap-5">
            {reset.isError && !fieldError(reset.error, 'newPassword') ? (
              <Alert
                tone="danger"
                title={
                  reset.error instanceof ApiError
                    ? reset.error.message
                    : 'Resetting failed. Try again.'
                }
                live
              />
            ) : null}
            <PasswordField
              label="New password"
              name="newPassword"
              autoComplete="new-password"
              value={password}
              error={errors.password}
              hint="12 to 128 characters. Every device is signed out afterwards."
              onChange={setPassword}
            />
            <PasswordField
              label="Repeat the new password"
              name="confirmPassword"
              autoComplete="new-password"
              value={confirm}
              error={errors.confirm}
              onChange={setConfirm}
            />
            <Button type="submit" size="lg" loading={reset.isPending}>
              Save new password
            </Button>
          </form>
        )}
      </div>
    </AuthLayout>
  );
}
