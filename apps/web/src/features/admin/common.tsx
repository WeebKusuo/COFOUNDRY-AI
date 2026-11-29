import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Alert, Button, TextAreaField } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { useFocusOnChange } from '../../lib/focus';
import { MutationError, fieldError } from '../collaboration/parts';
import { MfaRequiredNotice, isMfaRequired } from '../account/SecurityPage';

/** Building blocks shared by the admin screens (users, payments, disputes). */

export const ACCOUNT_PATH = '/admin/account';
export const OBJECT_ID = /^[a-f0-9]{24}$/i;

/**
 * Limits of the admin routes that are not in packages/shared ADMIN_LIMITS (the server's request
 * models in apps/api/cofoundry_api/admin are the source):
 * - plan, duplicate-payment, withdrawal and payout-detail actions take a reason of 5-300
 *   characters (admin/billing.py ReasonBody);
 * - a plan extension adds 1-366 days;
 * - a two-step verification reset names the support ticket: letters, digits, "-" and "_", at
 *   most 40 (admin/module.py SUPPORT_REFERENCE_PATTERN).
 */
export const BILLING_REASON = { min: 5, max: 300 } as const;
export const EXTEND_DAYS = { min: 1, max: 366 } as const;
export const SUPPORT_REFERENCE = { max: 40, pattern: /^[A-Za-z0-9_-]{1,40}$/ } as const;

/** Mutation error line that explains MFA_REQUIRED instead of showing a bare 403. */
export function AdminError({
  error,
  title,
  insufficientBalance,
}: {
  error: unknown;
  title?: string;
  /**
   * What INSUFFICIENT_BALANCE means for this action. The server's generic text ("Add Berry to
   * your wallet") is written for founders and is the wrong advice for an administrator.
   */
  insufficientBalance?: string;
}) {
  if (isMfaRequired(error)) return <MfaRequiredNotice accountPath={ACCOUNT_PATH} />;
  if (insufficientBalance && error instanceof ApiError && error.code === 'INSUFFICIENT_BALANCE') {
    return (
      <Alert tone="danger" title={title ?? 'That did not work'} live>
        {insufficientBalance}
      </Alert>
    );
  }
  return <MutationError error={error} {...(title ? { title } : {})} />;
}

export function PageHeader({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="max-w-3xl">
      <h1 className="text-2xl font-bold text-ink sm:text-3xl">{title}</h1>
      <p className="mt-2 text-ink-muted">{children}</p>
    </div>
  );
}

/**
 * A second step for an audited action: explains what will happen, asks for a reason (trimmed,
 * `min`-`max` characters) and confirms. Focus moves to its heading when it opens.
 */
export function ReasonConfirm({
  title,
  confirmLabel,
  children,
  min = BILLING_REASON.min,
  max = BILLING_REASON.max,
  danger,
  pending,
  error,
  errorTitle,
  errorContent,
  onConfirm,
  onCancel,
  level = 3,
  initialReason = '',
}: {
  title: string;
  confirmLabel: string;
  /** What the action does (and any warning). */
  children?: ReactNode;
  min?: number;
  max?: number;
  danger?: boolean;
  pending: boolean;
  error: unknown;
  errorTitle?: string;
  /** Replaces the default error line (for an error that needs more explanation). */
  errorContent?: ReactNode;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
  /** Heading level of the step (3 inside a card section, 4 inside a list item's section). */
  level?: 3 | 4;
  /** The reason to start from (kept from an earlier attempt that failed). */
  initialReason?: string;
}) {
  const Heading = level === 3 ? 'h3' : 'h4';
  const [reason, setReason] = useState(initialReason);
  const [tooShort, setTooShort] = useState(false);
  const headingRef = useFocusOnChange<HTMLHeadingElement>(title, true);
  const serverReasonError = fieldError(error, 'reason');
  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = reason.trim();
    setTooShort(value.length < min);
    if (value.length >= min) onConfirm(value);
  };
  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-label={title}
      className="flex flex-col gap-3 rounded-sm border border-line-strong bg-surface-sunk p-4"
    >
      <Heading ref={headingRef} tabIndex={-1} className="font-semibold text-ink">
        {title}
      </Heading>
      {children}
      <TextAreaField
        label="Reason"
        required
        value={reason}
        maxLength={max}
        counter={`${reason.length}/${max}`}
        hint={`At least ${min} characters (spaces do not count).`}
        error={
          tooShort ? `Write at least ${min} characters (spaces do not count).` : serverReasonError
        }
        onChange={(e) => setReason(e.target.value)}
      />
      <div className="flex flex-wrap gap-3">
        <Button type="submit" variant={danger ? 'danger' : 'primary'} loading={pending}>
          {confirmLabel}
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
      {serverReasonError
        ? null
        : (errorContent ?? (
            <AdminError error={error} {...(errorTitle ? { title: errorTitle } : {})} />
          ))}
    </form>
  );
}
