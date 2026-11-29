import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  ADMIN_LIMITS as L,
  PAYMENT_ORDER_STATUS_LABELS,
  PAYMENT_PURPOSE_LABELS,
  USER_ROLES,
  formatBerry,
  formatRupees,
  type DuplicatePaymentStatus,
  type AdminUserView,
  type PaymentOrderStatus,
  type PaymentPurpose,
  type ReconciliationData,
  type UserRole,
} from '@cofoundry/shared';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  CheckboxField,
  SelectField,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { ApiError, newIdempotencyKey } from '../../lib/api/client';
import { formatDate } from '../briefs/status';
import { Row, fieldError } from '../collaboration/parts';
import { PrivilegedQueryState } from '../account/SecurityPage';
import { ACCOUNT_PATH, AdminError, OBJECT_ID, PageHeader } from './common';
import {
  DUPLICATE_STATUS_LABELS,
  DuplicatePaymentsOnOrder,
  DuplicatePaymentsSection,
} from './DuplicatePayments';
import { FounderPlan } from './FounderPlan';
import { MfaResetControl } from './MfaReset';
import { PayoutAccounts, WithdrawalsQueue } from './Payouts';
import {
  useAdjustment,
  useAdminOrder,
  useAdminRefund,
  useAdminUserWallet,
  useAdminUserLookup,
  useAuditLog,
  useReconcileNow,
  useReconciliation,
  useSetRoles,
  useSuspension,
} from './api';

const ROLE_LABELS: Record<UserRole, string> = {
  founder: 'Founder',
  candidate: 'Contributor (candidate)',
  moderator: 'Moderator',
  admin: 'Admin',
};

const ADMIN_REFUND_SPENT =
  'The Berry from this top-up has already been used — held for an agreement or paid for work — so the user’s wallet no longer holds it and it can’t be refunded.';
const ADJUSTMENT_TOO_LARGE =
  'This removal is larger than the Berry the user has available (Berry held for agreements or already paid out can’t be removed), so the balance would go negative. Check the user’s wallet and remove at most their available funds.';

// --- users ------------------------------------------------------------------------------------

export function AdminUsersPage() {
  const [input, setInput] = useState('');
  const [q, setQ] = useState('');
  const [error, setError] = useState<string | undefined>();
  const lookup = useAdminUserLookup(q);

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = input.trim();
    if (value.length < 3) return setError('Enter a full email address or a 24-character user id.');
    setError(undefined);
    setQ(value);
  };

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Users">
        Exact lookup only — there is no browsing or partial search. Every lookup is audited.
      </PageHeader>
      <Card as="section" aria-label="Find a user">
        <form noValidate onSubmit={onSubmit} className="flex flex-wrap items-end gap-3">
          <div className="w-full max-w-md">
            <TextField
              label="Email or user id"
              spellCheck={false}
              autoComplete="off"
              required
              maxLength={254}
              value={input}
              error={error}
              onChange={(e) => setInput(e.target.value)}
            />
          </div>
          <Button type="submit" loading={lookup.isFetching}>
            Look up
          </Button>
        </form>
      </Card>
      {q ? (
        <PrivilegedQueryState
          query={lookup}
          accountPath={ACCOUNT_PATH}
          loadingLabel="Looking up"
          isEmpty={(d) => d.length === 0}
          empty={<Alert tone="info" title="No account with that exact email or id" />}
        >
          {(users) => (
            <>
              {users.map((u) => (
                <UserCard key={u.id} user={u} q={q} />
              ))}
            </>
          )}
        </PrivilegedQueryState>
      ) : null}
    </div>
  );
}

function UserCard({ user: u, q }: { user: AdminUserView; q: string }) {
  return (
    <Card as="section" aria-labelledby={`user-${u.id}`} className="flex flex-col gap-6">
      <div>
        <h2
          id={`user-${u.id}`}
          className="flex flex-wrap items-center gap-2 text-lg font-semibold text-ink"
        >
          {u.displayName}
          <Badge tone={u.status === 'active' ? 'brand' : 'danger'}>{u.status}</Badge>
          {u.accountMode === 'demo' ? <Badge tone="caution">Demo account</Badge> : null}
        </h2>
        <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-2">
          <Row label="Email">{u.email}</Row>
          <Row label="User id">
            <span className="font-mono">{u.id}</span>
          </Row>
          <Row label="Email verified">
            {u.emailVerifiedAt ? formatDate(u.emailVerifiedAt) : 'No'}
          </Row>
          <Row label="Two-step verification">{u.mfaEnabled ? 'On' : 'Off'}</Row>
          <Row label="Created">{formatDate(u.createdAt)}</Row>
          <Row label="Last sign-in">{formatDate(u.lastLoginAt)}</Row>
        </dl>
      </div>
      <UserWallet userId={u.id} />
      {u.roles.includes('founder') ? <FounderPlan userId={u.id} /> : null}
      <RolesEditor user={u} q={q} />
      <MfaResetControl user={u} q={q} />
      <SuspensionControl user={u} q={q} />
    </Card>
  );
}

function UserWallet({ userId }: { userId: string }) {
  const wallet = useAdminUserWallet(userId);
  return (
    <div className="flex flex-col gap-3 border-t border-line pt-4">
      <h3 className="font-semibold text-ink">Wallet</h3>
      <PrivilegedQueryState
        query={wallet}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading the wallet"
      >
        {(w) => (
          <>
            <dl className="grid gap-3 text-sm sm:grid-cols-4">
              <Row label="Funds">{formatBerry(w.funds)}</Row>
              <Row label="Earnings">{formatBerry(w.earnings)}</Row>
              <Row label="Held in agreements">{formatBerry(w.held)}</Row>
              <Row label="Incoming">{formatBerry(w.incoming)}</Row>
            </dl>
            {w.orders.length === 0 ? (
              <p className="text-sm text-ink-muted">No payment orders.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <caption className="mb-1 text-left text-ink-muted">Recent payment orders</caption>
                  <thead className="label-mono text-ink-muted">
                    <tr>
                      <th scope="col" className="py-1 pr-3">
                        Order id
                      </th>
                      <th scope="col" className="py-1 pr-3">
                        Item
                      </th>
                      <th scope="col" className="py-1 pr-3">
                        Status
                      </th>
                      <th scope="col" className="py-1 pr-3">
                        Amount
                      </th>
                      <th scope="col" className="py-1">
                        Date
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {w.orders.map((o) => (
                      <tr key={o.id} className="border-t border-line">
                        <td className="py-1 pr-3 font-mono text-xs">{o.id}</td>
                        <td className="py-1 pr-3">{PAYMENT_PURPOSE_LABELS[o.purpose]}</td>
                        <td className="py-1 pr-3">{PAYMENT_ORDER_STATUS_LABELS[o.status]}</td>
                        <td className="tabular py-1 pr-3">{formatRupees(o.amountInr)}</td>
                        <td className="py-1 text-ink-muted">
                          {formatDate(o.paidAt ?? o.createdAt)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </PrivilegedQueryState>
    </div>
  );
}

function RolesEditor({ user: u, q }: { user: AdminUserView; q: string }) {
  const save = useSetRoles(u.id, q);
  const [roles, setRoles] = useState<UserRole[]>(u.roles);
  const changed = roles.length !== u.roles.length || roles.some((r) => !u.roles.includes(r));
  return (
    <fieldset className="flex flex-col gap-3 border-t border-line pt-4">
      <legend className="font-semibold text-ink">Roles</legend>
      <p className="text-sm text-ink-muted">
        Changing roles signs this person out everywhere. You can’t change your own roles.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {USER_ROLES.map((role) => (
          <CheckboxField
            key={role}
            label={ROLE_LABELS[role]}
            checked={roles.includes(role)}
            onChange={(e) =>
              setRoles((rs) => (e.target.checked ? [...rs, role] : rs.filter((r) => r !== role)))
            }
          />
        ))}
      </div>
      <div>
        <Button
          variant="secondary"
          disabled={!changed || roles.length === 0}
          loading={save.isPending}
          onClick={() => save.mutate(roles)}
        >
          Save roles
        </Button>
      </div>
      {roles.length === 0 ? <p className="text-sm text-danger">Keep at least one role.</p> : null}
      {save.isSuccess && !changed ? (
        <p role="status" className="text-sm text-ink">
          Roles saved.
        </p>
      ) : null}
      <AdminError error={save.error} title="Could not change the roles" />
    </fieldset>
  );
}

function SuspensionControl({ user: u, q }: { user: AdminUserView; q: string }) {
  const change = useSuspension(u.id, q);
  const [reason, setReason] = useState('');
  const suspended = u.status === 'suspended';
  const action = suspended ? 'reactivate' : 'suspend';
  const tooShort = reason.trim().length < L.reasonMin;
  if (u.status !== 'active' && !suspended) return null;
  return (
    <div className="flex flex-col gap-3 border-t border-line pt-4">
      <h3 className="font-semibold text-ink">{suspended ? 'Reactivate' : 'Suspend'}</h3>
      <p className="text-sm text-ink-muted">
        {suspended
          ? 'The person can sign in again. Ended requests, matches and sprints stay ended.'
          : 'Signs the person out, ends their open requests, matches, sprints and interviews, and blocks sign-in.'}
      </p>
      <TextAreaField
        label="Reason"
        required
        value={reason}
        maxLength={L.reasonMax}
        hint={`At least ${L.reasonMin} characters.`}
        onChange={(e) => setReason(e.target.value)}
      />
      <div>
        <Button
          variant={suspended ? 'secondary' : 'danger'}
          disabled={tooShort}
          loading={change.isPending}
          onClick={() =>
            change.mutate({ action, reason: reason.trim() }, { onSuccess: () => setReason('') })
          }
        >
          {suspended ? 'Reactivate account' : 'Suspend account'}
        </Button>
      </div>
      <AdminError error={change.error} />
    </div>
  );
}

// --- audit ------------------------------------------------------------------------------------

export function AuditLogPage() {
  const [input, setInput] = useState('');
  const [action, setAction] = useState('');
  const [limit, setLimit] = useState(50);
  const [error, setError] = useState<string | undefined>();
  const log = useAuditLog(action, limit);

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = input.trim().toLowerCase();
    if (value && !/^[a-z_.]{1,60}$/.test(value)) {
      return setError('Use lower-case letters, dots and underscores, e.g. admin. or auth.login');
    }
    setError(undefined);
    setAction(value);
  };

  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Audit log">
        Recent audited actions, newest first. Filter by an action prefix such as{' '}
        <code className="font-mono">admin.</code>, <code className="font-mono">payment.</code> or{' '}
        <code className="font-mono">auth.login</code>.
      </PageHeader>
      <Card as="section" aria-label="Filter the audit log">
        <form noValidate onSubmit={onSubmit} className="flex flex-wrap items-end gap-3">
          <div className="w-full max-w-xs">
            <TextField
              label="Action prefix"
              spellCheck={false}
              autoComplete="off"
              value={input}
              error={error}
              onChange={(e) => setInput(e.target.value)}
            />
          </div>
          <div className="w-32">
            <SelectField
              label="Show"
              value={String(limit)}
              onChange={(e) => setLimit(Number(e.target.value))}
            >
              <option value="50">50</option>
              <option value="100">100</option>
              <option value="200">200</option>
            </SelectField>
          </div>
          <Button type="submit" variant="secondary" loading={log.isFetching}>
            Apply
          </Button>
        </form>
      </Card>
      <PrivilegedQueryState
        query={log}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading the audit log"
        isEmpty={(d) => d.length === 0}
        empty={<Alert tone="info" title="No matching events" />}
      >
        {(events) => (
          <div className="overflow-x-auto rounded-sm border border-line bg-surface">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">
                Audit events{action ? ` starting with ${action}` : ''}
              </caption>
              <thead className="label-mono border-b border-line text-ink-muted">
                <tr>
                  <th scope="col" className="px-3 py-2">
                    Time
                  </th>
                  <th scope="col" className="px-3 py-2">
                    Action
                  </th>
                  <th scope="col" className="px-3 py-2">
                    Actor
                  </th>
                  <th scope="col" className="px-3 py-2">
                    Target
                  </th>
                  <th scope="col" className="px-3 py-2">
                    Details
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {events.map((e) => (
                  <tr key={e.id} className="align-top">
                    <td className="px-3 py-2 whitespace-nowrap text-ink-muted">
                      {formatDate(e.time)}
                    </td>
                    <td className="px-3 py-2 font-mono text-ink">{e.action}</td>
                    <td className="px-3 py-2 font-mono text-xs text-ink-muted">
                      {e.actorId ?? 'system'}
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-ink-muted">
                      {e.targetType}:{e.targetId}
                    </td>
                    <td className="max-w-md px-3 py-2 font-mono text-xs wrap-anywhere text-ink-muted">
                      {Object.entries(e.metadata)
                        .map(
                          ([k, v]) =>
                            `${k}=${typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)}`,
                        )
                        .join(' ') || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </PrivilegedQueryState>
    </div>
  );
}

// --- payments ---------------------------------------------------------------------------------

export function AdminPaymentsPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Payments">
        Ledger integrity, payment order totals, refunds, duplicate payments, Berry adjustments and
        withdrawals. Every action is audited at warning level.
      </PageHeader>
      <Reconciliation />
      <AdminRefund />
      <DuplicatePaymentsSection />
      <Adjustment />
      <WithdrawalsQueue />
      <PayoutAccounts />
    </div>
  );
}

function Reconciliation() {
  const query = useReconciliation();
  const run = useReconcileNow();
  return (
    <Card as="section" aria-labelledby="recon-heading">
      <CardHeader
        title={<span id="recon-heading">Reconciliation</span>}
        description="Every balance recomputed from the journal, and payment orders by status."
        action={
          <Button
            variant="secondary"
            size="sm"
            loading={run.isPending}
            onClick={() => run.mutate()}
          >
            Run reconciliation now
          </Button>
        }
      />
      {run.isSuccess ? (
        <p role="status" className="mb-4 text-sm text-ink">
          Checked {run.data.checked} unpaid orders with the payment gateway: {run.data.paid} paid,{' '}
          {run.data.expired} expired, {run.data.refundsSettled} refunds settled
          {run.data.duplicatePayments
            ? `, ${run.data.duplicatePayments} duplicate payments handled`
            : ''}
          {run.data.errors ? `, ${run.data.errors} could not be checked` : ''}.
        </p>
      ) : null}
      <AdminError error={run.error} title="Reconciliation failed" />
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Checking the ledger"
      >
        {(r) => {
          const rows = Object.entries(r.payments.orders).sort(([a], [b]) => a.localeCompare(b));
          return (
            <div className="flex flex-col gap-5">
              <div className="flex flex-wrap items-center gap-3">
                <Badge tone={r.ledger.ok ? 'brand' : 'danger'}>
                  {r.ledger.ok ? 'Ledger OK' : 'Ledger mismatch'}
                </Badge>
                <span className="text-sm text-ink-muted">
                  Checked {formatDate(r.ledger.checkedAt)} · sum of balances{' '}
                  {r.ledger.sumOfBalances} (must be 0) · negative user accounts{' '}
                  {r.ledger.negativeUserAccounts} · orders with extra payments{' '}
                  {r.payments.ordersWithExtraPayments} · largest adjustment{' '}
                  {formatBerry(r.adjustmentMaxBerry)}
                </span>
              </div>
              <DuplicateCounts counts={r.payments.duplicatePayments} />
              <AdjustmentCounts adjustments={r.adjustments} />
              {r.ledger.mismatches.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <caption className="mb-2 text-left font-semibold text-danger">
                      Accounts whose stored balance differs from the journal
                    </caption>
                    <thead className="label-mono text-ink-muted">
                      <tr>
                        <th scope="col" className="py-1 pr-3">
                          Account
                        </th>
                        <th scope="col" className="py-1 pr-3">
                          Stored
                        </th>
                        <th scope="col" className="py-1">
                          Journal
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {r.ledger.mismatches.map((m) => (
                        <tr key={m.account}>
                          <td className="py-1 pr-3 font-mono">{m.account}</td>
                          <td className="py-1 pr-3">{m.stored ?? 'missing'}</td>
                          <td className="py-1">{m.journal}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <caption className="mb-2 text-left font-semibold text-ink">
                    Payment orders
                  </caption>
                  <thead className="label-mono text-ink-muted">
                    <tr>
                      <th scope="col" className="py-1 pr-3">
                        Purpose
                      </th>
                      <th scope="col" className="py-1 pr-3">
                        Status
                      </th>
                      <th scope="col" className="py-1 pr-3">
                        Orders
                      </th>
                      <th scope="col" className="py-1">
                        Amount
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="py-2 text-ink-muted">
                          No payment orders yet.
                        </td>
                      </tr>
                    ) : (
                      rows.map(([key, v]) => {
                        const [purpose, status] = key.split(':') as [string, string];
                        return (
                          <tr key={key}>
                            <td className="py-1 pr-3">
                              {PAYMENT_PURPOSE_LABELS[purpose as PaymentPurpose] ?? purpose}
                            </td>
                            <td className="py-1 pr-3">
                              {PAYMENT_ORDER_STATUS_LABELS[status as PaymentOrderStatus] ?? status}
                            </td>
                            <td className="tabular py-1 pr-3">{v.count}</td>
                            <td className="tabular py-1">{formatRupees(v.amountInr)}</td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          );
        }}
      </PrivilegedQueryState>
    </Card>
  );
}

/** Duplicate payments by how they were handled (reconciliation `payments.duplicatePayments`). */
function DuplicateCounts({
  counts,
}: {
  counts: ReconciliationData['payments']['duplicatePayments'];
}) {
  const entries = Object.entries(counts ?? {}).filter(([, n]) => (n ?? 0) > 0) as Array<
    [DuplicatePaymentStatus, number]
  >;
  if (entries.length === 0) {
    return <p className="text-sm text-ink-muted">No duplicate payments.</p>;
  }
  return (
    <div>
      <h3 className="mb-1 text-sm font-semibold text-ink">Duplicate payments</h3>
      <dl className="grid gap-2 text-sm sm:grid-cols-3">
        {entries.map(([status, n]) => (
          <Row key={status} label={DUPLICATE_STATUS_LABELS[status] ?? status}>
            <span className="tabular">{n}</span>
          </Row>
        ))}
      </dl>
    </div>
  );
}

/**
 * Recent administrative adjustments (reconciliation `adjustments`): the one way Berry enters or
 * leaves without a payment, so any in the last day is flagged for review.
 */
function AdjustmentCounts({ adjustments }: { adjustments: ReconciliationData['adjustments'] }) {
  const { lastDay, lastWeek, dailyMaxBerry } = adjustments;
  return (
    <div>
      <h3 className="mb-1 flex flex-wrap items-center gap-2 text-sm font-semibold text-ink">
        Ledger adjustments
        {lastDay.count > 0 ? <Badge tone="caution">Review recent adjustments</Badge> : null}
      </h3>
      <dl className="grid gap-2 text-sm sm:grid-cols-3">
        <Row label="Last 24 hours">
          <span className="tabular">
            {lastDay.count} · {formatBerry(lastDay.berry)}
          </span>
        </Row>
        <Row label="Last 7 days">
          <span className="tabular">
            {lastWeek.count} · {formatBerry(lastWeek.berry)}
          </span>
        </Row>
        <Row label="Limit per administrator per 24 hours">
          <span className="tabular">{formatBerry(dailyMaxBerry)}</span>
        </Row>
      </dl>
    </div>
  );
}

function AdminRefund() {
  const refund = useAdminRefund();
  const [input, setInput] = useState('');
  const [orderId, setOrderId] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | undefined>();
  const order = useAdminOrder(orderId);

  const lookUp = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!OBJECT_ID.test(input.trim())) return setError('Enter the 24-character order id.');
    setError(undefined);
    refund.reset();
    setOrderId(input.trim());
  };

  return (
    <Card as="section" aria-labelledby="refund-heading">
      <CardHeader
        title={<span id="refund-heading">Refund a payment</span>}
        description="Look the order up first. An unspent Berry top-up or a founder plan payment goes back to the original payment method, also outside the self-service window. Spent Berry can’t be refunded."
      />
      <form noValidate onSubmit={lookUp} className="flex max-w-xl flex-wrap items-end gap-3">
        <div className="w-full max-w-sm">
          <TextField
            label="Payment order id"
            spellCheck={false}
            required
            value={input}
            error={error}
            onChange={(e) => setInput(e.target.value)}
          />
        </div>
        <Button type="submit" variant="secondary" loading={order.isFetching}>
          Look up order
        </Button>
      </form>
      {orderId ? (
        <div className="mt-5">
          <PrivilegedQueryState
            query={order}
            accountPath={ACCOUNT_PATH}
            loadingLabel="Looking up the order"
          >
            {(o) => {
              // Founders refund their own top-ups; administrators also refund plan payments.
              const refundable = o.status === 'paid';
              const plan = o.purpose === 'subscription';
              return (
                <div className="flex max-w-xl flex-col gap-4">
                  <dl className="grid gap-3 rounded-sm border border-line p-3 text-sm sm:grid-cols-2">
                    <Row label="Order">
                      {PAYMENT_PURPOSE_LABELS[o.purpose]} · {o.receiptNumber}
                    </Row>
                    <Row label="Status">{PAYMENT_ORDER_STATUS_LABELS[o.status]}</Row>
                    <Row label="Amount">
                      {formatRupees(o.amountInr)}
                      {o.berry ? ` · ${formatBerry(o.berry)}` : ''}
                    </Row>
                    <Row label="Paid">{formatDate(o.paidAt)}</Row>
                    <Row label="User id">
                      <span className="font-mono">{o.userId}</span>
                    </Row>
                    <Row label="Payment id">
                      <span className="font-mono">{o.providerPaymentId ?? '—'}</span>
                    </Row>
                    {o.extraPaymentIds.length ? (
                      <Row label="Extra payments on this order" wide>
                        <span className="font-mono text-danger">
                          {o.extraPaymentIds.join(', ')}
                        </span>
                      </Row>
                    ) : null}
                  </dl>
                  <DuplicatePaymentsOnOrder order={o} />
                  {refundable ? (
                    <>
                      <p className="text-sm text-ink">
                        {plan
                          ? 'Refunding a plan payment ends the period this order bought: its days are removed from the end of the founder’s plan, and access ends now if nothing else is left. If Razorpay refuses the refund, the period is given back. The founder can’t refund a plan payment themselves.'
                          : 'Refunding a top-up takes its Berry back from the user’s funds. If that Berry was already used, the refund is refused.'}
                      </p>
                      <TextField
                        label="Reason (kept with the refund)"
                        required
                        value={reason}
                        maxLength={L.reasonMax}
                        hint={`At least ${L.reasonMin} characters.`}
                        onChange={(e) => setReason(e.target.value)}
                      />
                      <div>
                        <Button
                          variant="danger"
                          disabled={reason.trim().length < L.reasonMin}
                          loading={refund.isPending}
                          onClick={() =>
                            refund.mutate(
                              { orderId: o.id, reason: reason.trim() },
                              { onSuccess: () => setReason('') },
                            )
                          }
                        >
                          Refund {formatRupees(o.amountInr)}
                        </Button>
                      </div>
                    </>
                  ) : refund.isSuccess ? null : (
                    <p className="text-sm text-ink-muted">
                      Only a paid order can be refunded (this one is{' '}
                      {PAYMENT_ORDER_STATUS_LABELS[o.status].toLowerCase()}).
                    </p>
                  )}
                </div>
              );
            }}
          </PrivilegedQueryState>
        </div>
      ) : null}
      {refund.isSuccess ? (
        <Alert
          tone="success"
          className="mt-4"
          title={
            refund.data.status === 'refunded'
              ? 'Refunded'
              : refund.data.status === 'refund_pending'
                ? 'Refund started — Razorpay is processing it'
                : PAYMENT_ORDER_STATUS_LABELS[refund.data.status]
          }
          live
        >
          {refund.data.receiptNumber} · {formatRupees(refund.data.amountInr)}
        </Alert>
      ) : null}
      <AdminError
        error={refund.error}
        title="Could not refund"
        insufficientBalance={ADMIN_REFUND_SPENT}
      />
    </Card>
  );
}

function Adjustment() {
  const adjust = useAdjustment();
  // The deployment's cap per adjustment (ADMIN_ADJUSTMENT_MAX_BERRY); ADMIN_LIMITS.adjustmentMax
  // is only the schema bound and is used until the reconciliation summary has loaded.
  const cap = useReconciliation().data?.adjustmentMaxBerry ?? L.adjustmentMax;
  const [userId, setUserId] = useState('');
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<{ userId?: string; amount?: string; reason?: string }>({});
  // One key per adjustment; a retry of the same values reuses it, an edit makes a new one.
  const keyRef = useRef<{ key: string; sig: string } | null>(null);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = Number(amount);
    const errs = {
      userId: OBJECT_ID.test(userId.trim()) ? undefined : 'Enter the 24-character user id.',
      amount:
        !/^-?\d+$/.test(amount) || value === 0 || Math.abs(value) > cap
          ? `Enter a whole number other than 0 (− removes Berry), at most ${cap.toLocaleString('en-IN')} in either direction.`
          : undefined,
      reason:
        reason.trim().length < L.adjustmentReasonMin
          ? `At least ${L.adjustmentReasonMin} characters (spaces do not count).`
          : undefined,
    };
    setErrors(errs);
    if (errs.userId || errs.amount || errs.reason) return;
    const body = { userId: userId.trim(), amountBerry: value, reason: reason.trim() };
    const sig = JSON.stringify(body);
    if (keyRef.current?.sig !== sig) keyRef.current = { key: newIdempotencyKey(), sig };
    try {
      await adjust.mutateAsync({ body, idempotencyKey: keyRef.current.key });
      keyRef.current = null;
      setAmount('');
      setReason('');
    } catch (err) {
      setErrors({
        userId: fieldError(err, 'userId'),
        amount: fieldError(err, 'amountBerry'),
        reason: fieldError(err, 'reason'),
      });
      if (err instanceof ApiError && !err.isRetryable) keyRef.current = null;
    }
  };

  return (
    <Card as="section" aria-labelledby="adjust-heading">
      <CardHeader
        title={<span id="adjust-heading">Adjust Berry</span>}
        description="An audited correction of a user’s funds, posted against the adjustments account. Use a negative amount to remove Berry. You can’t adjust your own wallet."
      />
      <p className="mb-4 max-w-xl text-sm text-ink">
        The user is emailed about every adjustment. Your reason stays internal: it is not in the
        email or in their wallet history, which lists the entry as “Adjustment by CoFoundry”.
      </p>
      <form noValidate onSubmit={onSubmit} className="flex max-w-xl flex-col gap-4">
        <TextField
          label="User id"
          spellCheck={false}
          required
          value={userId}
          error={errors.userId}
          onChange={(e) => setUserId(e.target.value)}
        />
        <TextField
          label="Amount (Berry, signed)"
          inputMode="numeric"
          required
          value={amount}
          error={errors.amount}
          hint={
            /^-?\d+$/.test(amount) && Number(amount) !== 0
              ? Number(amount) > 0
                ? `Adds ${formatBerry(Number(amount))}`
                : `Removes ${formatBerry(Math.abs(Number(amount)))}`
              : `For example 250 or -250. At most ${formatBerry(cap)} per adjustment.`
          }
          onChange={(e) => setAmount(e.target.value.trim())}
        />
        <TextField
          label="Reason (internal note)"
          required
          value={reason}
          maxLength={L.adjustmentReasonMax}
          error={errors.reason}
          onChange={(e) => setReason(e.target.value)}
        />
        <div>
          <Button type="submit" loading={adjust.isPending}>
            Post adjustment
          </Button>
        </div>
        {adjust.isSuccess ? (
          <Alert tone="success" title="Adjustment posted" live>
            {adjust.data.amountBerry > 0 ? 'Added' : 'Removed'}{' '}
            {formatBerry(Math.abs(adjust.data.amountBerry))}
            {adjust.data.entryId ? ` · journal entry ${adjust.data.entryId}` : ''}
          </Alert>
        ) : null}
        {!errors.userId && !errors.amount && !errors.reason ? (
          <AdminError
            error={adjust.error}
            title="Could not post the adjustment"
            insufficientBalance={ADJUSTMENT_TOO_LARGE}
          />
        ) : null}
      </form>
    </Card>
  );
}
