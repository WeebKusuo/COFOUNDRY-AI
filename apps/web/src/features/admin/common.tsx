import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Alert, Button, TextAreaField } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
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

/**
 * Layout of the admin screens (dark editorial system, see FounderOverview): unboxed sections
 * separated by hairlines, label/value rows on hairlines, bordered tables with a sunk header, and a
 * surface panel only for a step that commits a consequential change (a refund, an adjustment, a
 * split of held Berry, a suspension, a confirmation).
 */

/** Surface panel for a form or confirmation step that commits a change. */
export const PANEL = 'rounded-lg border border-line bg-surface p-5';

/**
 * A page section with an h2 and an optional description and action. Sections are separated by
 * spacing (the page column uses gap-12); their lists and label/value rows carry the hairlines.
 */
export function AdminSection({
  id,
  title,
  description,
  action,
  children,
}: {
  /** Id of the h2, which names the section (role region). */
  id: string;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-5">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 max-w-3xl">
          <h2 id={id} className="text-lg font-semibold text-ink">
            {title}
          </h2>
          {description ? <p className="mt-1 text-sm text-ink-muted">{description}</p> : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

const DETAIL_COLUMNS = {
  1: '',
  2: 'sm:grid-cols-2',
  3: 'sm:grid-cols-2 lg:grid-cols-3',
  4: 'sm:grid-cols-2 xl:grid-cols-4',
} as const;

/** Label/value pairs as hairline rows, in up to four columns. */
export function DetailList({
  columns = 2,
  children,
}: {
  columns?: keyof typeof DETAIL_COLUMNS;
  children: ReactNode;
}) {
  return (
    <dl className={cn('grid gap-x-8 border-t border-line', DETAIL_COLUMNS[columns])}>{children}</dl>
  );
}

/** One label/value pair of a DetailList; `wide` spans every column. */
export function Detail({
  label,
  children,
  wide,
}: {
  label: string;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-0.5 border-b border-line py-3',
        wide && 'col-span-full',
      )}
    >
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="text-[0.9375rem] wrap-anywhere text-ink">{children}</dd>
    </div>
  );
}

/**
 * An operational table: bordered frame that scrolls sideways on small screens, a caption (the
 * table's accessible name; visible as its title unless `hideCaption`) and a sunk header row. Cell
 * classes come from `cell`.
 */
export function DataTable({
  caption,
  hideCaption = false,
  children,
}: {
  caption: ReactNode;
  hideCaption?: boolean;
  children: ReactNode;
}) {
  return (
    // `relative` keeps sr-only text (absolutely positioned) inside the scrolling frame; without it
    // that text sits at its static position past the viewport and widens the page on phones.
    <div className="relative overflow-x-auto rounded-lg border border-line">
      <table className="w-full text-left text-sm">
        <caption
          className={hideCaption ? 'sr-only' : 'px-4 py-3 text-left text-sm font-semibold text-ink'}
        >
          {caption}
        </caption>
        {children}
      </table>
    </div>
  );
}

/** Cell classes for DataTable: header cells, body rows and cells, numeric (right-aligned) cells. */
export const cell = {
  head: 'bg-surface-sunk',
  th: 'px-4 py-2.5 whitespace-nowrap',
  row: 'border-t border-line',
  td: 'px-4 py-2.5',
  num: 'text-right font-mono tabular',
  id: 'font-mono text-xs',
  /** A timestamp in ink (the value the row is about). */
  stamp: 'font-mono text-xs whitespace-nowrap tabular',
  /** A secondary timestamp (when a row was created or detected). */
  time: 'font-mono text-xs whitespace-nowrap tabular text-ink-muted',
} as const;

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
      className={cn(PANEL, 'flex max-w-2xl flex-col gap-4')}
    >
      <Heading ref={headingRef} tabIndex={-1} className="font-semibold wrap-anywhere text-ink">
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
