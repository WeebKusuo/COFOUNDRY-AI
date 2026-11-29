import { Link, useParams } from 'react-router';
import { ArrowLeft, Printer } from 'lucide-react';
import {
  PAYMENT_PURPOSE_LABELS,
  formatBerry,
  formatRupees,
  type PaymentOrderView,
} from '@cofoundry/shared';
import { Alert, Button, Card, QueryState } from '../../components/ui';
import { useAuth } from '../../lib/auth';
import { formatDate } from '../briefs/status';
import { Row } from '../collaboration/parts';
import { usePaymentOrder } from './api';
import { DuplicatePayments } from './DuplicatePayments';
import { OrderStatusBadge, hasReceipt } from './WalletPage';

/**
 * A payment that never completed (created, failed, expired): its status, never a receipt — nothing
 * here may read as "paid".
 */
function PaymentStatusView({ o }: { o: PaymentOrderView }) {
  return (
    <Card as="article" aria-labelledby="receipt-heading" className="max-w-2xl">
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="label-mono text-ink-muted">CoFoundry AI</p>
          <h1 id="receipt-heading" className="text-2xl font-bold text-ink">
            {o.status === 'failed'
              ? 'Payment failed'
              : o.status === 'expired'
                ? 'Payment expired'
                : 'Payment not completed'}
          </h1>
        </div>
        <OrderStatusBadge status={o.status} />
      </div>
      <Alert
        tone={o.status === 'failed' ? 'danger' : 'caution'}
        title="No receipt for this payment"
      >
        {o.status === 'created'
          ? 'This payment hasn’t been completed, so nothing was charged yet.'
          : 'This payment didn’t complete, so there is no receipt. If money left your account, Razorpay returns it automatically.'}
      </Alert>
      <dl className="mt-6 grid gap-4 text-sm sm:grid-cols-2">
        <Row label="Reference">{o.receiptNumber}</Row>
        <Row label="Started">{formatDate(o.createdAt)}</Row>
        <Row label="Item">
          {PAYMENT_PURPOSE_LABELS[o.purpose]} — {o.description}
        </Row>
        <Row label="Amount (not charged)">
          <span className="tabular">{formatRupees(o.amountInr)}</span> (INR)
        </Row>
        {o.failureReason ? <Row label="Reason">{o.failureReason}</Row> : null}
      </dl>
      <DuplicatePayments payments={o.duplicatePayments} className="mt-6" />
    </Card>
  );
}

/** Printable receipt for one payment order (owner only; others get 404). */
export function ReceiptPage() {
  const { orderId = '' } = useParams();
  const query = usePaymentOrder(orderId);
  const { user } = useAuth();
  return (
    <div className="flex flex-col gap-6">
      <Link
        to="/founder/wallet"
        className="flex items-center gap-1 text-sm text-ink-muted hover:underline print:hidden"
      >
        <ArrowLeft className="size-4" aria-hidden="true" /> Wallet
      </Link>
      <QueryState query={query} loadingLabel="Loading the receipt">
        {(o) =>
          !hasReceipt(o.status) ? (
            <PaymentStatusView o={o} />
          ) : (
            <Card
              as="article"
              aria-labelledby="receipt-heading"
              className="max-w-2xl print:border-0"
            >
              <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
                <div>
                  <p className="label-mono text-ink-muted">CoFoundry AI</p>
                  <h1 id="receipt-heading" className="text-2xl font-bold text-ink">
                    Receipt {o.receiptNumber}
                  </h1>
                </div>
                <OrderStatusBadge status={o.status} />
              </div>
              <dl className="grid gap-4 text-sm sm:grid-cols-2">
                <Row label="Receipt number">{o.receiptNumber}</Row>
                <Row label="Date">{formatDate(o.paidAt ?? o.createdAt)}</Row>
                <Row label="Item">
                  {PAYMENT_PURPOSE_LABELS[o.purpose]} — {o.description}
                </Row>
                <Row label="Amount paid">
                  <span className="tabular text-lg font-semibold">{formatRupees(o.amountInr)}</span>{' '}
                  (INR)
                </Row>
                {o.berry ? <Row label="Berry credited">{formatBerry(o.berry)}</Row> : null}
                <Row label="Payment id">
                  <span className="font-mono">{o.providerPaymentId ?? '—'}</span>
                </Row>
                <Row label="Razorpay order">
                  <span className="font-mono">{o.providerOrderId ?? '—'}</span>
                </Row>
                <Row label="Billed to">{user ? `${user.displayName} · ${user.email}` : '—'}</Row>
                {o.status === 'refund_pending' ? (
                  <Row label="Refund">Requested — on its way to the original payment method</Row>
                ) : null}
                {o.refundedAt ? <Row label="Refunded on">{formatDate(o.refundedAt)}</Row> : null}
              </dl>
              <DuplicatePayments payments={o.duplicatePayments} className="mt-6" />
              <p className="mt-6 text-xs text-ink-muted">
                Paid through Razorpay. 1 Berry = ₹1. Keep this receipt for your records.
              </p>
              <div className="mt-6 print:hidden">
                <Button
                  variant="secondary"
                  icon={<Printer className="size-4" aria-hidden="true" />}
                  onClick={() => window.print()}
                >
                  Print receipt
                </Button>
              </div>
            </Card>
          )
        }
      </QueryState>
    </div>
  );
}
