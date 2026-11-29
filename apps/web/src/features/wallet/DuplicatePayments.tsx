import { formatRupees, type DuplicatePaymentView } from '@cofoundry/shared';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';

/**
 * Extra payments on an order that was already paid (two Checkout tabs, a UPI attempt authorised
 * late). The server never credits them: Razorpay returns an uncaptured one by itself, and a
 * captured one is refunded automatically (an administrator handles the rest).
 */

/** "A second payment of ₹1,000 was refunded on …" — one sentence per extra payment. */
export function duplicatePaymentText(d: DuplicatePaymentView, lead = 'A second payment'): string {
  const head = `${lead} of ${formatRupees(d.amountInr)}`;
  switch (d.status) {
    case 'refunded':
      return `${head} was refunded${d.refundedAt ? ` on ${formatDate(d.refundedAt)}` : ''}.`;
    case 'refund_due':
    case 'refund_pending':
      return `${head}: refund in progress, back to the original payment method.`;
    case 'not_captured':
      return `${head}: not charged, returned by Razorpay automatically.`;
    case 'refund_failed':
      return `${head}: the refund is delayed; an administrator will retry it.`;
    case 'flagged':
      return `${head}: under review; an administrator checks it with Razorpay and refunds it.`;
  }
}

/**
 * The order's extra payments, or nothing when there are none. `compact` is the one-line-each
 * version for lists; the full one (receipts) also shows the Razorpay payment ids.
 */
export function DuplicatePayments({
  payments,
  compact = false,
  className,
}: {
  payments: DuplicatePaymentView[] | undefined;
  compact?: boolean;
  className?: string;
}) {
  if (!payments || payments.length === 0) return null;
  const lead = payments.length === 1 ? 'A second payment' : 'An extra payment';
  const items = (
    <ul className={cn('flex flex-col gap-1', compact ? 'text-xs text-ink' : 'text-sm text-ink')}>
      {payments.map((d) => (
        <li key={d.paymentId}>
          {duplicatePaymentText(d, lead)}
          {compact ? null : (
            <span className="ml-1 font-mono text-xs text-ink-muted">({d.paymentId})</span>
          )}
        </li>
      ))}
    </ul>
  );
  if (compact) return <div className={className}>{items}</div>;
  return (
    <section
      aria-labelledby="duplicate-payments-heading"
      className={cn('flex flex-col gap-2 border-t border-line pt-4', className)}
    >
      <h2 id="duplicate-payments-heading" className="font-semibold text-ink">
        Extra payments on this order
      </h2>
      {items}
      <p className="text-xs text-ink-muted">
        Only one payment counts for an order. Extra payments are never credited; they go back to the
        original payment method.
      </p>
    </section>
  );
}
