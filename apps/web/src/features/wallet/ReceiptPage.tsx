import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { ArrowLeft, Printer } from 'lucide-react';
import { PAYMENT_PURPOSE_LABELS, formatRupees, type PaymentOrderView } from '@cofoundry/shared';
import { Alert, Button, Card, PageHeader, QueryState } from '../../components/ui';
import { BerryAmount } from '../../components/brand/Berry';
import { useAuth } from '../../lib/auth';
import { formatDate } from '../briefs/status';
import { usePaymentOrder } from './api';
import { DuplicatePayments } from './DuplicatePayments';
import { OrderStatusBadge, hasReceipt } from './WalletPage';

/**
 * The document frame shared by a receipt and a payment status: one panel at reading width with
 * the issuer above the title. On paper the frame and the page chrome drop away.
 */
function ReceiptDocument({
  title,
  status,
  actions,
  children,
}: {
  title: ReactNode;
  status: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card
      as="article"
      aria-labelledby="receipt-heading"
      className="max-w-3xl print:max-w-none print:border-0 print:bg-transparent"
    >
      <p className="mb-2 text-sm font-medium text-ink-muted">CoFoundry AI</p>
      <PageHeader
        title={<span id="receipt-heading">{title}</span>}
        status={status}
        actions={actions}
      />
      {children}
    </Card>
  );
}

/** One label/value line of the document; the lines are separated by hairlines. */
function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 py-3 sm:grid-cols-[11rem_minmax(0,1fr)] sm:items-baseline sm:gap-6">
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="min-w-0 break-words text-ink">{children}</dd>
    </div>
  );
}

const LINES = 'divide-y divide-line border-y border-line';

/**
 * A payment that never completed (created, failed, expired): its status, never a receipt — nothing
 * here may read as "paid".
 */
function PaymentStatusView({ o }: { o: PaymentOrderView }) {
  return (
    <ReceiptDocument
      title={
        o.status === 'failed'
          ? 'Payment failed'
          : o.status === 'expired'
            ? 'Payment expired'
            : 'Payment not completed'
      }
      status={<OrderStatusBadge status={o.status} />}
    >
      <Alert
        tone={o.status === 'failed' ? 'danger' : 'caution'}
        title="No receipt for this payment"
      >
        {o.status === 'created'
          ? 'This payment hasn’t been completed, so nothing was charged yet.'
          : 'This payment didn’t complete, so there is no receipt. If money left your account, Razorpay returns it automatically.'}
      </Alert>
      <dl className={`mt-6 ${LINES}`}>
        <Line label="Reference">
          <span className="font-mono text-sm">{o.receiptNumber}</span>
        </Line>
        <Line label="Started">
          <span className="tabular font-mono text-sm">{formatDate(o.createdAt)}</span>
        </Line>
        <Line label="Item">
          {PAYMENT_PURPOSE_LABELS[o.purpose]} — {o.description}
        </Line>
        <Line label="Amount (not charged)">
          <span className="tabular font-mono">{formatRupees(o.amountInr)}</span>{' '}
          <span className="text-sm text-ink-muted">(INR)</span>
        </Line>
        {o.failureReason ? <Line label="Reason">{o.failureReason}</Line> : null}
      </dl>
      <DuplicatePayments payments={o.duplicatePayments} className="mt-8" />
    </ReceiptDocument>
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
        className="inline-flex items-center gap-1.5 self-start rounded-sm text-sm text-ink-muted transition-colors hover:text-ink print:hidden"
      >
        <ArrowLeft className="size-3.5" aria-hidden="true" /> Wallet
      </Link>
      <QueryState query={query} loadingLabel="Loading the receipt">
        {(o) =>
          !hasReceipt(o.status) ? (
            <PaymentStatusView o={o} />
          ) : (
            <ReceiptDocument
              title={<>Receipt {o.receiptNumber}</>}
              status={<OrderStatusBadge status={o.status} />}
              actions={
                <Button
                  variant="secondary"
                  className="print:hidden"
                  icon={<Printer className="size-4" aria-hidden="true" />}
                  onClick={() => window.print()}
                >
                  Print receipt
                </Button>
              }
            >
              {/* The header's rule opens the list, so it only needs the closing one. */}
              <dl className="divide-y divide-line border-b border-line">
                <Line label="Receipt number">
                  <span className="font-mono text-sm">{o.receiptNumber}</span>
                </Line>
                <Line label="Date">
                  <span className="tabular font-mono text-sm">
                    {formatDate(o.paidAt ?? o.createdAt)}
                  </span>
                </Line>
                <Line label="Item">
                  {PAYMENT_PURPOSE_LABELS[o.purpose]} — {o.description}
                </Line>
                <Line label="Amount paid">
                  <span className="tabular font-mono text-lg font-medium">
                    {formatRupees(o.amountInr)}
                  </span>{' '}
                  <span className="text-sm text-ink-muted">(INR)</span>
                </Line>
                {o.berry ? (
                  <Line label="Berry credited">
                    <BerryAmount amount={o.berry} />
                  </Line>
                ) : null}
                <Line label="Payment id">
                  <span className="font-mono text-sm">{o.providerPaymentId ?? '—'}</span>
                </Line>
                <Line label="Razorpay order">
                  <span className="font-mono text-sm">{o.providerOrderId ?? '—'}</span>
                </Line>
                <Line label="Billed to">{user ? `${user.displayName} · ${user.email}` : '—'}</Line>
                {o.status === 'refund_pending' ? (
                  <Line label="Refund">Requested — on its way to the original payment method</Line>
                ) : null}
                {o.refundedAt ? (
                  <Line label="Refunded on">
                    <span className="tabular font-mono text-sm">{formatDate(o.refundedAt)}</span>
                  </Line>
                ) : null}
              </dl>
              <DuplicatePayments payments={o.duplicatePayments} className="mt-8" />
              <p className="mt-8 text-sm text-ink-muted">
                Paid through Razorpay. 1 Berry = ₹1. Keep this receipt for your records.
              </p>
            </ReceiptDocument>
          )
        }
      </QueryState>
    </div>
  );
}
