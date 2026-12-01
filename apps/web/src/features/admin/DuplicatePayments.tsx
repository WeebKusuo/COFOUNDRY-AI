import { useState } from 'react';
import {
  PAYMENT_ORDER_STATUS_LABELS,
  PAYMENT_PURPOSE_LABELS,
  formatRupees,
  type DuplicatePaymentStatus,
  type DuplicatePaymentView,
  type AdminPaymentOrderView,
} from '@cofoundry/shared';
import { Alert, Badge, Button, SelectField, type BadgeTone } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';
import { PrivilegedQueryState } from '../account/SecurityPage';
import { ACCOUNT_PATH, AdminSection, DataTable, ReasonConfirm, cell } from './common';
import { useAdminOrder, useDuplicatePayments, useRefundDuplicate } from './api';

/**
 * Second payments on an already-paid order. They are never credited: an uncaptured one is
 * released automatically, a captured one is refunded automatically, and the ones whose refund
 * failed (or that were flagged before duplicate payments were tracked) wait for an administrator.
 */

export const DUPLICATE_STATUS_LABELS: Readonly<Record<DuplicatePaymentStatus, string>> = {
  flagged: 'Flagged before tracking — needs review',
  not_captured: 'Not captured (released automatically)',
  refund_due: 'Refund due',
  refund_pending: 'Refund in progress',
  refunded: 'Refunded',
  refund_failed: 'Refund failed — needs an administrator',
};

/** The states an administrator can still refund (the server re-checks every one of them). */
const REFUNDABLE: ReadonlySet<DuplicatePaymentStatus> = new Set([
  'refund_failed',
  'flagged',
  'refund_due',
  'not_captured',
]);

/**
 * Badge tone per status: a failed refund is an error, a payment flagged before tracking waits for
 * an administrator, refunds under way are informational and a refunded one is done.
 */
const DUPLICATE_STATUS_TONES: Readonly<Record<DuplicatePaymentStatus, BadgeTone>> = {
  refund_failed: 'danger',
  flagged: 'caution',
  refund_due: 'info',
  refund_pending: 'info',
  not_captured: 'neutral',
  refunded: 'success',
};

/** Filter options: the two that need an administrator first. */
const FILTERS: Array<{ value: DuplicatePaymentStatus | ''; label: string }> = [
  { value: 'refund_failed', label: 'Refund failed' },
  { value: 'flagged', label: 'Flagged before tracking' },
  { value: '', label: 'All duplicate payments' },
  { value: 'refund_due', label: 'Refund due' },
  { value: 'refund_pending', label: 'Refund in progress' },
  { value: 'not_captured', label: 'Not captured' },
  { value: 'refunded', label: 'Refunded' },
];

/**
 * A refund the server answered 502 UPSTREAM_FAILED: nothing was refunded and nobody was emailed.
 * Either Razorpay refused it (the payment is now `refund_failed`) or the payment could not be
 * looked up first (a flagged or not-captured payment keeps its status).
 */
interface RefundFailure {
  orderId: string;
  paymentId: string;
  message: string;
  /** Kept so a retry from another filter does not need it typed again. */
  reason: string;
  at: number;
}

export function DuplicatePaymentsSection() {
  const [status, setStatus] = useState<DuplicatePaymentStatus | ''>('refund_failed');
  const query = useDuplicatePayments(status);
  const refund = useRefundDuplicate();
  const [selected, setSelected] = useState<{ orderId: string; paymentId: string } | null>(null);
  const [done, setDone] = useState<{ paymentId: string; status: string } | null>(null);
  const [failure, setFailure] = useState<RefundFailure | null>(null);
  // The payment's status after the failed attempt comes from its order, re-read after the
  // attempt: a refused refund can move it out of the filtered list.
  const failedOrder = useAdminOrder(failure?.orderId ?? '');
  const failedStatus =
    failure && failedOrder.data && failedOrder.dataUpdatedAt >= failure.at
      ? failedOrder.data.duplicatePayments.find((d) => d.paymentId === failure.paymentId)?.status
      : undefined;

  const upstream =
    refund.error instanceof ApiError && refund.error.code === 'UPSTREAM_FAILED'
      ? refund.error
      : null;

  return (
    <AdminSection
      id="duplicates-heading"
      title="Duplicate payments"
      description="Second payments on an order that was already paid. They are never credited as Berry or plan time. Most are refunded automatically; a failed refund, or one flagged before duplicate payments were tracked, waits for you."
    >
      <div className="w-full max-w-xs">
        <SelectField
          label="Show"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as DuplicatePaymentStatus | '');
            setSelected(null);
            setFailure(null);
            refund.reset();
          }}
        >
          {FILTERS.map((f) => (
            <option key={f.value || 'all'} value={f.value}>
              {f.label}
            </option>
          ))}
        </SelectField>
      </div>
      {done ? (
        <p role="status" className="text-sm text-ink">
          {done.status === 'refunded'
            ? `Duplicate payment ${done.paymentId} refunded.`
            : `Refund of duplicate payment ${done.paymentId} started — Razorpay is processing it.`}
        </p>
      ) : null}
      {failure ? (
        <Alert
          tone="danger"
          title="The refund did not go through"
          live
          className="max-w-2xl"
          action={
            failedStatus === 'refund_failed' && status !== 'refund_failed' && status !== '' ? (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  refund.reset();
                  setStatus('refund_failed');
                  setSelected({ orderId: failure.orderId, paymentId: failure.paymentId });
                }}
              >
                Show Refund failed
              </Button>
            ) : undefined
          }
        >
          {failure.message} Nothing was refunded and nobody was emailed.
          {failedStatus === 'refund_failed'
            ? ` Payment ${failure.paymentId} is in “Refund failed”, where you can try again.`
            : failedStatus && REFUNDABLE.has(failedStatus)
              ? ` Payment ${failure.paymentId} is “${DUPLICATE_STATUS_LABELS[failedStatus]}”; you can try again.`
              : failedStatus
                ? ` Payment ${failure.paymentId} is now “${DUPLICATE_STATUS_LABELS[failedStatus]}”.`
                : ''}
        </Alert>
      ) : null}
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading duplicate payments"
        isEmpty={(d) => d.length === 0}
        empty={
          <p className="border-y border-line py-4 text-sm text-ink-muted">
            No duplicate payments in this state.
          </p>
        }
      >
        {(orders) => (
          <ul
            aria-label="Orders with duplicate payments"
            className="divide-y divide-line border-y border-line"
          >
            {orders.map((o) => (
              <li key={o.id} className="flex flex-col gap-4 py-5">
                <div className="min-w-0">
                  <h3 className="text-base font-semibold wrap-anywhere text-ink">
                    {PAYMENT_PURPOSE_LABELS[o.purpose] ?? o.purpose} ·{' '}
                    <span className="font-mono text-sm">{o.receiptNumber}</span>
                  </h3>
                  <p className="mt-1 text-[0.8125rem] wrap-anywhere text-ink-muted">
                    Order {PAYMENT_ORDER_STATUS_LABELS[o.status]?.toLowerCase() ?? o.status} ·{' '}
                    <span className="tabular font-mono text-ink">{formatRupees(o.amountInr)}</span>{' '}
                    · user <span className="font-mono">{o.userId}</span> · order{' '}
                    <span className="font-mono">{o.id}</span>
                  </p>
                </div>
                <DuplicateTable
                  order={o}
                  onRefund={(paymentId) => {
                    refund.reset();
                    setDone(null);
                    setFailure(null);
                    setSelected({ orderId: o.id, paymentId });
                  }}
                />
                {selected?.orderId === o.id ? (
                  <ReasonConfirm
                    key={selected.paymentId}
                    level={4}
                    title={`Refund duplicate payment ${selected.paymentId}`}
                    confirmLabel={`Refund ${formatRupees(
                      o.duplicatePayments.find((d) => d.paymentId === selected.paymentId)
                        ?.amountInr ?? o.amountInr,
                    )}`}
                    danger
                    pending={refund.isPending}
                    error={refund.error}
                    errorTitle="Could not refund the duplicate payment"
                    initialReason={
                      failure?.paymentId === selected.paymentId ? failure.reason : undefined
                    }
                    errorContent={
                      upstream ? (
                        <p className="text-sm font-medium text-danger">
                          Not refunded: the note above the list says why.
                        </p>
                      ) : undefined
                    }
                    onCancel={() => {
                      refund.reset();
                      setSelected(null);
                    }}
                    onConfirm={(reason) =>
                      refund.mutate(
                        { orderId: o.id, paymentId: selected.paymentId, reason },
                        {
                          onError: (error) => {
                            if (error instanceof ApiError && error.code === 'UPSTREAM_FAILED') {
                              setFailure({
                                orderId: o.id,
                                paymentId: selected.paymentId,
                                message: error.message,
                                reason,
                                at: Date.now(),
                              });
                            }
                          },
                          onSuccess: (order) => {
                            setFailure(null);
                            const entry = order.duplicatePayments.find(
                              (d) => d.paymentId === selected.paymentId,
                            );
                            setDone({
                              paymentId: selected.paymentId,
                              status: entry?.status ?? 'refund_pending',
                            });
                            setSelected(null);
                          },
                        },
                      )
                    }
                  >
                    <p className="text-sm text-ink">
                      The full duplicate payment goes back to the original payment method through
                      Razorpay. No Berry or plan time moves (it was never credited). The owner is
                      emailed once the refund is under way.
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

function DuplicateTable({
  order: o,
  onRefund,
}: {
  order: AdminPaymentOrderView;
  onRefund?: (paymentId: string) => void;
}) {
  return (
    <DataTable hideCaption caption={<>Duplicate payments on order {o.receiptNumber}</>}>
      <thead className={cell.head}>
        <tr>
          <th scope="col" className={cell.th}>
            Payment id
          </th>
          <th scope="col" className={cn(cell.th, 'text-right')}>
            Amount
          </th>
          <th scope="col" className={cell.th}>
            Status
          </th>
          <th scope="col" className={cell.th}>
            Detected
          </th>
          <th scope="col" className={cell.th}>
            {onRefund ? <span className="sr-only">Action</span> : 'Refunded'}
          </th>
        </tr>
      </thead>
      <tbody>
        {o.duplicatePayments.map((d) => (
          <DuplicateRow key={d.paymentId} d={d} onRefund={onRefund} />
        ))}
      </tbody>
    </DataTable>
  );
}

function DuplicateRow({
  d,
  onRefund,
}: {
  d: DuplicatePaymentView;
  onRefund: ((paymentId: string) => void) | undefined;
}) {
  return (
    <tr className={cell.row}>
      <td className={cn(cell.td, cell.id)}>{d.paymentId}</td>
      <td className={cn(cell.td, cell.num)}>{formatRupees(d.amountInr)}</td>
      <td className={cell.td}>
        <Badge tone={DUPLICATE_STATUS_TONES[d.status] ?? 'neutral'}>
          {DUPLICATE_STATUS_LABELS[d.status] ?? d.status}
        </Badge>
      </td>
      <td className={cn(cell.td, cell.time)}>{formatDate(d.detectedAt)}</td>
      <td className={cn(cell.td, onRefund ? 'text-right' : cell.time)}>
        {onRefund ? (
          REFUNDABLE.has(d.status) ? (
            <Button size="sm" variant="secondary" onClick={() => onRefund(d.paymentId)}>
              Refund duplicate <span className="sr-only">payment {d.paymentId}</span>
            </Button>
          ) : null
        ) : (
          formatDate(d.refundedAt)
        )}
      </td>
    </tr>
  );
}

/** Read-only list on the order lookup; refunds happen in the Duplicate payments section. */
export function DuplicatePaymentsOnOrder({ order }: { order: AdminPaymentOrderView }) {
  if (order.duplicatePayments.length === 0) return null;
  return (
    <div className="flex flex-col gap-3">
      <div>
        <h3 className="text-base font-semibold text-ink">Duplicate payments on this order</h3>
        <p className="mt-1 text-sm text-ink-muted">
          Never credited. Refund the ones that need you in Duplicate payments below.
        </p>
      </div>
      <DuplicateTable order={order} />
    </div>
  );
}
