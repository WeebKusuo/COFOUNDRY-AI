import { useState } from 'react';
import type { FormEvent } from 'react';
import { ADMIN_LIMITS as L, type AdminUserView } from '@cofoundry/shared';
import { Alert, Button, CheckboxField, TextAreaField, TextField } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { useAuth } from '../../lib/auth';
import { useFocusOnChange } from '../../lib/focus';
import { fieldError } from '../collaboration/parts';
import { AdminError, PANEL, SUPPORT_REFERENCE } from './common';
import { useMfaReset } from './api';

interface Errors {
  identity?: string | undefined;
  ticket?: string | undefined;
  reason?: string | undefined;
}

/**
 * Account recovery for a person who lost both the authenticator and every recovery code
 * (docs/operations/RUNBOOK.md; the operator CLI `reset-mfa` is the fallback). Only for accounts
 * with two-step verification on, never for the administrator's own account (the server answers
 * 403 as well), and only after the identity check of the support procedure.
 */
export function MfaResetControl({ user: u, q }: { user: AdminUserView; q: string }) {
  const { user: me } = useAuth();
  const reset = useMfaReset(u.id, q);
  const [open, setOpen] = useState(false);
  const own = me?.id === u.id;
  const alreadyOff =
    reset.error instanceof ApiError && reset.error.code === 'INVALID_STATE' ? reset.error : null;

  if (reset.isSuccess) {
    return (
      <div className="flex flex-col gap-3">
        <h3 className="text-base font-semibold text-ink">Two-step verification</h3>
        <Alert tone="success" title="Two-step verification was reset" live>
          {u.displayName} was signed out on every device and emailed a security notice. They sign in
          with their password and can turn two-step verification on again.
        </Alert>
      </div>
    );
  }
  if (!u.mfaEnabled) {
    // Re-read after a 409: two-step verification was already off (say so instead of vanishing).
    if (!alreadyOff) return null;
    return (
      <div className="flex flex-col gap-3">
        <h3 className="text-base font-semibold text-ink">Two-step verification</h3>
        <Alert tone="caution" title="Two-step verification is already off" live>
          {alreadyOff.message} Nothing was changed.
        </Alert>
      </div>
    );
  }
  if (own) {
    return (
      <div className="flex flex-col gap-2">
        <h3 className="text-base font-semibold text-ink">Two-step verification</h3>
        <p className="text-sm text-ink-muted">
          You can’t reset two-step verification on your own account. Ask another administrator.
        </p>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h3 className="text-base font-semibold text-ink">Two-step verification</h3>
        <p className="mt-1 text-sm text-ink-muted">
          For someone who lost both their authenticator and every recovery code. Use it only after
          the identity check of the support procedure.
        </p>
      </div>
      {open ? (
        <MfaResetForm
          user={u}
          reset={reset}
          onCancel={() => {
            reset.reset();
            setOpen(false);
          }}
        />
      ) : (
        <div>
          <Button variant="secondary" onClick={() => setOpen(true)}>
            Reset two-step verification…
          </Button>
        </div>
      )}
    </div>
  );
}

function MfaResetForm({
  user: u,
  reset,
  onCancel,
}: {
  user: AdminUserView;
  reset: ReturnType<typeof useMfaReset>;
  onCancel: () => void;
}) {
  const [identityChecked, setIdentityChecked] = useState(false);
  const [ticket, setTicket] = useState('');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<Errors>({});
  const headingRef = useFocusOnChange<HTMLHeadingElement>('mfa-reset', true);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const supportReference = ticket.trim();
    const text = reason.trim();
    const errs: Errors = {
      identity: identityChecked
        ? undefined
        : 'Confirm that the identity check of the support procedure is done.',
      ticket: SUPPORT_REFERENCE.pattern.test(supportReference)
        ? undefined
        : `Enter the support ticket id only: letters, digits, - and _ (at most ${SUPPORT_REFERENCE.max}).`,
      reason:
        text.length < L.reasonMin
          ? `Write at least ${L.reasonMin} characters (spaces do not count).`
          : undefined,
    };
    setErrors(errs);
    if (errs.identity || errs.ticket || errs.reason) return;
    try {
      await reset.mutateAsync({ reason: text, supportReference });
    } catch (err) {
      setErrors({
        ticket: fieldError(err, 'supportReference'),
        reason: fieldError(err, 'reason'),
      });
    }
  };

  const alreadyOff =
    reset.error instanceof ApiError && reset.error.code === 'INVALID_STATE' ? reset.error : null;

  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-labelledby={`mfa-reset-${u.id}`}
      className={cn(PANEL, 'flex max-w-2xl flex-col gap-5')}
    >
      <div>
        <h4
          id={`mfa-reset-${u.id}`}
          ref={headingRef}
          tabIndex={-1}
          className="font-semibold text-ink"
        >
          Reset two-step verification for {u.displayName}?
        </h4>
        <p className="mt-1 text-sm text-ink">
          This turns two-step verification off, removes the authenticator and recovery codes, signs{' '}
          {u.displayName} out on every device and emails them a security notice. Neither the reason
          nor the ticket is in that email.
        </p>
      </div>
      <CheckboxField
        label="I completed the identity check of the support procedure for this request."
        checked={identityChecked}
        error={errors.identity}
        onChange={(e) => setIdentityChecked(e.target.checked)}
      />
      <TextField
        label="Support ticket"
        required
        spellCheck={false}
        autoComplete="off"
        maxLength={SUPPORT_REFERENCE.max}
        value={ticket}
        error={errors.ticket}
        hint="The ticket id only, for example TICKET-123 — no names, emails or other personal data. The audit log keeps it."
        onChange={(e) => setTicket(e.target.value)}
      />
      <TextAreaField
        label="Reason"
        required
        value={reason}
        maxLength={L.reasonMax}
        counter={`${reason.length}/${L.reasonMax}`}
        error={errors.reason}
        hint={`At least ${L.reasonMin} characters. It is not stored: the ticket holds the details.`}
        onChange={(e) => setReason(e.target.value)}
      />
      <div className="flex flex-wrap gap-3">
        <Button type="submit" variant="danger" loading={reset.isPending}>
          Reset two-step verification
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
      {alreadyOff ? (
        <Alert tone="caution" title="Two-step verification is already off" live>
          {alreadyOff.message} The account details above were reloaded.
        </Alert>
      ) : !errors.ticket && !errors.reason ? (
        <AdminError error={reset.error} title="Could not reset two-step verification" />
      ) : null}
    </form>
  );
}
