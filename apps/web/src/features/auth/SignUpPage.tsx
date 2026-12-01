import { useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate } from 'react-router';
import type { SelfServiceRole } from '@cofoundry/shared';
import { ApiError } from '../../lib/api/client';
import { homePathFor, useAuth } from '../../lib/auth';
import { cn } from '../../lib/cn';
import { Alert, Button, CheckboxField, LoadingState, TextField } from '../../components/ui';
import { fieldError } from '../collaboration/parts';
import { AuthLayout, AuthLink, PasswordField, newPasswordProblem } from './AuthLayout';
import { CookieNotice } from './CookieNotice';
import { useRegister, useResendVerification } from './api';

const ROLE_OPTIONS: ReadonlyArray<{ value: SelfServiceRole; label: string; description: string }> =
  [
    {
      value: 'founder',
      label: 'Founder',
      description: 'Publish a brief, interview contributors and pay for agreed work in Berry.',
    },
    {
      value: 'candidate',
      label: 'Contributor',
      description: 'Get discovered by startups, take interviews and get paid for agreed work.',
    },
  ];

interface Errors {
  email?: string | undefined;
  password?: string | undefined;
  displayName?: string | undefined;
  role?: string | undefined;
  acceptTerms?: string | undefined;
}

function submitError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 'RATE_LIMITED') return 'Too many attempts. Try again in a few minutes.';
    if (err.code === 'VALIDATION_FAILED') return 'Check the highlighted fields.';
    return err.message;
  }
  return 'Sign-up failed. Try again in a moment.';
}

/**
 * Self-service sign-up for founders and contributors. The answer is the same whether or not the
 * address already has an account, so the screen always moves on to "check your email".
 */
export function SignUpPage() {
  const { status, user } = useAuth();
  const register = useRegister();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [role, setRole] = useState<SelfServiceRole | null>(null);
  const [acceptTerms, setAcceptTerms] = useState(false);
  const [errors, setErrors] = useState<Errors>({});
  const [sentTo, setSentTo] = useState<string | null>(null);

  if (status === 'loading') {
    return (
      <div className="grid min-h-dvh place-items-center bg-canvas">
        <LoadingState label="Checking your session" />
      </div>
    );
  }
  if (status === 'signed-in' && user) return <Navigate to={homePathFor(user)} replace />;

  if (sentTo) return <CheckEmail email={sentTo} />;

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedEmail = email.trim();
    const name = displayName.trim();
    const errs: Errors = {
      email: /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(trimmedEmail)
        ? undefined
        : 'Enter an email address like name@example.com.',
      password: newPasswordProblem(password) ?? undefined,
      displayName: !name
        ? 'Enter the name people will see.'
        : Array.from(name).length > 80
          ? 'Use at most 80 characters.'
          : undefined,
      role: role ? undefined : 'Choose how you will use CoFoundry.',
      acceptTerms: acceptTerms ? undefined : 'Accept the terms to create an account.',
    };
    setErrors(errs);
    if (Object.values(errs).some(Boolean) || !role) return;
    try {
      await register.mutateAsync({
        email: trimmedEmail,
        password,
        displayName: name,
        role,
        acceptTerms: true,
      });
      setPassword('');
      setSentTo(trimmedEmail);
    } catch (err) {
      setErrors({
        email: fieldError(err, 'email'),
        password: fieldError(err, 'password'),
        displayName: fieldError(err, 'displayName'),
      });
    }
  };

  return (
    <AuthLayout
      title="Create your account"
      intro="Founders find backend contributors; contributors find paid work with early teams."
      footer={
        <>
          <p>
            Already have an account? <AuthLink to="/sign-in">Sign in</AuthLink>
          </p>
          <CookieNotice />
        </>
      }
    >
      {register.isError ? (
        <div className="mt-8">
          <Alert tone="danger" title={submitError(register.error)} live />
        </div>
      ) : null}
      <form noValidate onSubmit={onSubmit} className="mt-8 flex flex-col gap-5">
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
          error={errors.email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <TextField
          label="Display name"
          name="displayName"
          autoComplete="name"
          required
          maxLength={80}
          value={displayName}
          error={errors.displayName}
          hint="Shown to the people you work with."
          onChange={(e) => setDisplayName(e.target.value)}
        />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="new-password"
          value={password}
          error={errors.password}
          hint="12 to 128 characters. A long passphrase is easiest to remember."
          onChange={setPassword}
        />
        <fieldset
          className="flex flex-col gap-2"
          aria-describedby={errors.role ? 'role-error' : undefined}
        >
          <legend className="mb-2 text-base font-semibold text-ink">
            I am joining as{' '}
            <span className="ml-1 text-sm font-normal text-ink-faint">(required)</span>
          </legend>
          {ROLE_OPTIONS.map((option) => (
            <label
              key={option.value}
              className={cn(
                'grid cursor-pointer grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 rounded-sm border p-3.5 transition-colors',
                'has-[:focus-visible]:outline has-[:focus-visible]:outline-3 has-[:focus-visible]:outline-offset-1 has-[:focus-visible]:outline-focus',
                role === option.value
                  ? 'border-brand/60 bg-brand-soft'
                  : 'border-line-strong bg-surface-sunk hover:border-ink-faint',
              )}
            >
              <input
                type="radio"
                name="role"
                value={option.value}
                checked={role === option.value}
                onChange={() => setRole(option.value)}
                className="row-span-2 mt-1 size-4 shrink-0 accent-brand"
              />
              <span className="font-semibold text-ink">{option.label}</span>
              <span className="col-start-2 text-sm text-ink-muted">{option.description}</span>
            </label>
          ))}
          {errors.role ? (
            <p id="role-error" className="text-sm font-medium text-danger">
              {errors.role}
            </p>
          ) : null}
        </fieldset>
        <CheckboxField
          label="I accept the CoFoundry AI terms of use and privacy notice."
          checked={acceptTerms}
          error={errors.acceptTerms}
          onChange={(e) => setAcceptTerms(e.target.checked)}
        />
        <Button type="submit" size="lg" loading={register.isPending} className="mt-1">
          Create account
        </Button>
      </form>
    </AuthLayout>
  );
}

function CheckEmail({ email }: { email: string }) {
  const resend = useResendVerification();
  return (
    <AuthLayout
      title="Check your email"
      focusOnMount
      footer={
        <p>
          Verified already? <AuthLink to="/sign-in">Sign in</AuthLink>
        </p>
      }
    >
      <div className="mt-8 flex flex-col gap-5">
        <Alert tone="success" title={`If ${email} can receive email, a link is on its way.`}>
          Open the link to verify your address and finish setting up your account. It works once and
          expires in 24 hours. If this address already has an account, we sent sign-in help instead.
        </Alert>
        <div className="flex flex-wrap items-center gap-3">
          {resend.isSuccess ? (
            <p role="status" className="text-sm text-ink">
              Sent again. Check your spam folder too.
            </p>
          ) : (
            <Button
              variant="secondary"
              size="sm"
              loading={resend.isPending}
              onClick={() => resend.mutate({ email })}
            >
              Send the link again
            </Button>
          )}
        </div>
        {resend.isError ? (
          <Alert tone="danger" title="Sending failed. Try again in a moment." live />
        ) : null}
      </div>
    </AuthLayout>
  );
}
