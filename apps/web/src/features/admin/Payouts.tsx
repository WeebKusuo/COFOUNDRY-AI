import { useState } from 'react';
import {
  formatBerry,
  type AdminPayoutAccountView,
  type AdminWithdrawalView,
} from '@cofoundry/shared';
import { Badge, Button, CheckboxField, SelectField } from '../../components/ui';
import { BerryAmount } from '../../components/brand/Berry';
import { ApiError } from '../../lib/api/client';
import { formatDate } from '../briefs/status';
import { PrivilegedQueryState } from '../account/SecurityPage';
import { ACCOUNT_PATH, AdminSection, ReasonConfirm } from './common';
import {
  useAdminPayoutAccounts,
  useAdminWithdrawals,
  useRecheckPayoutAccount,
  useWithdrawalAction,
} from './api';
import type { AdminPayoutAccountStatus, AdminWithdrawalStatus } from './types';

/**
 * Berry withdrawals to a bank account or UPI id through RazorpayX. They are not available to
 * users yet (off by default), so on most deployments both lists stay empty.
 */
const NOT_AVAILABLE =
  'Berry withdrawals are not available to users yet (they are off by default), so this list is normally empty.';

const WITHDRAWAL_STATUS_LABELS: Record<AdminWithdrawalStatus, string> = {
  processing: 'Processing',
  processed: 'Paid out',
  failed: 'Failed (Berry returned)',
  reversed: 'Reversed by the bank (Berry returned)',
};

/**
 * A 409 INVALID_STATE: the listed row is stale (settled, or no longer waiting for verification).
 * The list is refreshed either way; the server's reason stays in the section's status line,
 * because the refreshed row may leave the filtered list together with its form.
 */
function staleMessage(error: unknown): string | null {
  return error instanceof ApiError && error.code === 'INVALID_STATE' ? error.message : null;
}

const ACCOUNT_STATUS_LABELS: Record<AdminPayoutAccountStatus, string> = {
  pending_verification: 'Being verified',
  verified: 'Verified',
  failed: 'Verification failed',
};

export function WithdrawalsQueue() {
  const [status, setStatus] = useState<AdminWithdrawalStatus | ''>('processing');
  const [needsReview, setNeedsReview] = useState(false);
  const query = useAdminWithdrawals(status, needsReview);
  const act = useWithdrawalAction();
  const [selected, setSelected] = useState<{ id: string; action: 'recheck' | 'fail' } | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const open = (id: string, action: 'recheck' | 'fail') => {
    act.reset();
    setDone(null);
    setSelected({ id, action });
  };

  return (
    <AdminSection
      id="withdrawals-heading"
      title="Withdrawals"
      description={`${NOT_AVAILABLE} Processing withdrawals are listed oldest first.`}
    >
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <div className="w-full max-w-xs">
          <SelectField
            label="Status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as AdminWithdrawalStatus | '');
              setSelected(null);
            }}
          >
            <option value="processing">Processing</option>
            <option value="processed">Paid out</option>
            <option value="failed">Failed</option>
            <option value="reversed">Reversed</option>
            <option value="">All</option>
          </SelectField>
        </div>
        <div className="sm:pb-2.5">
          <CheckboxField
            label="Only those that need review"
            checked={needsReview}
            onChange={(e) => {
              setNeedsReview(e.target.checked);
              setSelected(null);
            }}
          />
        </div>
      </div>
      {done ? (
        <p role="status" className="text-sm text-ink">
          {done}
        </p>
      ) : null}
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading withdrawals"
        isEmpty={(d) => d.length === 0}
        empty={
          <p className="border-y border-line py-4 text-sm text-ink-muted">
            No withdrawals in this state.
          </p>
        }
      >
        {(rows) => (
          <ul aria-label="Withdrawals" className="divide-y divide-line border-y border-line">
            {rows.map((w) => (
              <li key={w.id} className="flex flex-col gap-3 py-5">
                <WithdrawalSummary w={w} />
                <div className="flex flex-wrap gap-2 empty:hidden">
                  {w.status === 'processing' ? (
                    <Button size="sm" variant="secondary" onClick={() => open(w.id, 'recheck')}>
                      Re-check <span className="sr-only">withdrawal {w.referenceId}</span>
                    </Button>
                  ) : null}
                  {w.status === 'processing' && w.needsReview && !w.payoutId ? (
                    <Button size="sm" variant="danger" onClick={() => open(w.id, 'fail')}>
                      Mark failed <span className="sr-only">withdrawal {w.referenceId}</span>
                    </Button>
                  ) : null}
                </div>
                {selected?.id === w.id ? (
                  <ReasonConfirm
                    key={selected.action}
                    level={4}
                    title={
                      selected.action === 'fail'
                        ? `Mark withdrawal ${w.referenceId} failed`
                        : `Re-check withdrawal ${w.referenceId}`
                    }
                    confirmLabel={selected.action === 'fail' ? 'Mark failed' : 'Re-check'}
                    danger={selected.action === 'fail'}
                    pending={act.isPending}
                    error={act.error}
                    errorTitle={
                      selected.action === 'fail'
                        ? 'Could not mark it failed'
                        : 'Could not re-check the withdrawal'
                    }
                    onCancel={() => {
                      act.reset();
                      setSelected(null);
                    }}
                    onConfirm={(reason) =>
                      act.mutate(
                        { withdrawalId: w.id, action: selected.action, reason },
                        {
                          onError: (error) => {
                            const stale = staleMessage(error);
                            if (stale) {
                              setDone(
                                `Withdrawal ${w.referenceId}: ${stale} The list now shows its current state.`,
                              );
                              setSelected(null);
                            }
                          },
                          onSuccess: (res) => {
                            setDone(
                              `Withdrawal ${res.referenceId}: ${WITHDRAWAL_STATUS_LABELS[res.status] ?? res.status}.`,
                            );
                            setSelected(null);
                          },
                        },
                      )
                    }
                  >
                    {selected.action === 'fail' ? (
                      <p className="text-sm font-medium text-danger">
                        First search the RazorpayX dashboard for reference{' '}
                        <span className="font-mono wrap-anywhere">{w.referenceId}</span> and make
                        sure no payout exists. Marking it failed returns{' '}
                        {formatBerry(w.amountBerry)} to the user; if a payout did go out, the Berry
                        would be paid twice.
                      </p>
                    ) : (
                      <p className="text-sm text-ink">
                        Asks RazorpayX about this payout again, or re-sends one that never reached
                        it (with the same idempotency key, so an earlier call that did land is not
                        paid twice).
                      </p>
                    )}
                  </ReasonConfirm>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </PrivilegedQueryState>
    </AdminSection>
  );
}

/** Compact label/value metadata under a list row (ids, dates, counts). */
const META = 'grid gap-x-6 gap-y-1.5 text-[0.8125rem] text-ink-muted sm:grid-cols-2 lg:grid-cols-3';

function WithdrawalSummary({ w }: { w: AdminWithdrawalView }) {
  return (
    <>
      <h3 className="flex flex-wrap items-center gap-x-2 gap-y-1 text-base font-semibold text-ink">
        <BerryAmount amount={w.amountBerry} /> · {WITHDRAWAL_STATUS_LABELS[w.status] ?? w.status}
        {w.needsReview ? <Badge tone="caution">Needs review</Badge> : null}
      </h3>
      <dl className={META}>
        <div className="min-w-0">
          <dt className="inline">RazorpayX reference: </dt>
          <dd className="inline font-mono wrap-anywhere text-ink">{w.referenceId}</dd>
        </div>
        <div className="min-w-0">
          <dt className="inline">Payout id: </dt>
          <dd className="inline font-mono wrap-anywhere text-ink">{w.payoutId ?? 'none yet'}</dd>
        </div>
        <div className="min-w-0">
          <dt className="inline">User: </dt>
          <dd className="inline font-mono wrap-anywhere text-ink">{w.userId}</dd>
        </div>
        <div>
          <dt className="inline">Requested: </dt>
          <dd className="inline">{formatDate(w.createdAt)}</dd>
        </div>
        <div>
          <dt className="inline">Last checked: </dt>
          <dd className="inline">{formatDate(w.checkedAt)}</dd>
        </div>
        <div>
          <dt className="inline">Payout calls: </dt>
          <dd className="inline">
            {w.payoutAttempts}
            {w.accountType ? ` · to ${w.accountType === 'vpa' ? 'UPI id' : 'bank account'}` : ''}
          </dd>
        </div>
        {w.failureReason ? (
          <div className="col-span-full">
            <dt className="inline">Failure: </dt>
            <dd className="inline text-ink">{w.failureReason}</dd>
          </div>
        ) : null}
      </dl>
    </>
  );
}

export function PayoutAccounts() {
  const [status, setStatus] = useState<AdminPayoutAccountStatus | ''>('pending_verification');
  const query = useAdminPayoutAccounts(status);
  const recheck = useRecheckPayoutAccount();
  const [selected, setSelected] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  return (
    <AdminSection
      id="payout-accounts-heading"
      title="Payout details"
      description="Bank accounts and UPI ids users saved for withdrawals, by verification status (masked; full numbers are never shown). Withdrawals themselves are not available to users yet."
    >
      <div className="w-full max-w-xs">
        <SelectField
          label="Verification"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as AdminPayoutAccountStatus | '');
            setSelected(null);
          }}
        >
          <option value="pending_verification">Being verified</option>
          <option value="failed">Verification failed</option>
          <option value="verified">Verified</option>
          <option value="">All</option>
        </SelectField>
      </div>
      {done ? (
        <p role="status" className="text-sm text-ink">
          {done}
        </p>
      ) : null}
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading payout details"
        isEmpty={(d) => d.length === 0}
        empty={
          <p className="border-y border-line py-4 text-sm text-ink-muted">
            No payout details in this state.
          </p>
        }
      >
        {(rows) => (
          <ul aria-label="Payout details" className="divide-y divide-line border-y border-line">
            {rows.map((a) => (
              <li key={a.id} className="flex flex-col gap-3 py-5">
                <AccountSummary a={a} />
                {a.status === 'pending_verification' ? (
                  <div>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        recheck.reset();
                        setDone(null);
                        setSelected(a.userId);
                      }}
                    >
                      Re-check <span className="sr-only">the payout details of {a.holderName}</span>
                    </Button>
                  </div>
                ) : null}
                {selected === a.userId ? (
                  <ReasonConfirm
                    level={4}
                    title={`Re-check the payout details of ${a.holderName}`}
                    confirmLabel="Re-check"
                    pending={recheck.isPending}
                    error={recheck.error}
                    errorTitle="Could not re-check"
                    onCancel={() => {
                      recheck.reset();
                      setSelected(null);
                    }}
                    onConfirm={(reason) =>
                      recheck.mutate(
                        { userId: a.userId, reason },
                        {
                          onError: (error) => {
                            const stale = staleMessage(error);
                            if (stale) {
                              setDone(
                                `${a.holderName}: ${stale} The list now shows their current state.`,
                              );
                              setSelected(null);
                            }
                          },
                          onSuccess: (res) => {
                            setDone(
                              `${res.holderName}: ${ACCOUNT_STATUS_LABELS[res.status] ?? res.status}.`,
                            );
                            setSelected(null);
                          },
                        },
                      )
                    }
                  >
                    <p className="text-sm text-ink">
                      Asks RazorpayX again about these details (or starts the validation).
                    </p>
                  </ReasonConfirm>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </PrivilegedQueryState>
    </AdminSection>
  );
}

function AccountSummary({ a }: { a: AdminPayoutAccountView }) {
  return (
    <>
      <h3 className="flex flex-wrap items-center gap-x-2 gap-y-1 text-base font-semibold text-ink">
        {a.holderName} · {a.type === 'vpa' ? 'UPI id' : 'Bank account'}{' '}
        <span className="font-mono text-sm font-medium">{a.display}</span>
        <Badge
          tone={a.status === 'verified' ? 'success' : a.status === 'failed' ? 'danger' : 'info'}
        >
          {ACCOUNT_STATUS_LABELS[a.status] ?? a.status}
        </Badge>
      </h3>
      <dl className={META}>
        <div className="min-w-0">
          <dt className="inline">User: </dt>
          <dd className="inline font-mono wrap-anywhere text-ink">{a.userId}</dd>
        </div>
        <div>
          <dt className="inline">Saved: </dt>
          <dd className="inline">{formatDate(a.createdAt)}</dd>
        </div>
        <div>
          <dt className="inline">Last checked: </dt>
          <dd className="inline">
            {formatDate(a.verificationCheckedAt ?? null)} · {a.validationChecks} check
            {a.validationChecks === 1 ? '' : 's'}
          </dd>
        </div>
        {a.registeredName ? (
          <div>
            <dt className="inline">Name at the bank: </dt>
            <dd className="inline text-ink">{a.registeredName}</dd>
          </div>
        ) : null}
        {a.validationError ? (
          <div className="col-span-full">
            <dt className="inline">Verification error: </dt>
            <dd className="inline text-ink">{a.validationError}</dd>
          </div>
        ) : null}
      </dl>
    </>
  );
}
