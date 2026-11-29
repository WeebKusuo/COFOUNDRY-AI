import { useCallback, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link } from 'react-router';
import { ArrowDownLeft, ArrowUpRight, Receipt, Wallet } from 'lucide-react';
import {
  BERRY,
  PAYMENT_ORDER_STATUS_LABELS,
  PAYMENT_PURPOSE_LABELS,
  formatBerry,
  formatRupees,
  type PaymentOrderStatus,
  type PaymentOrderView,
  type WalletTransactionView,
  type WalletView,
} from '@cofoundry/shared';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorState,
  LoadingState,
  QueryState,
  TextField,
  type BadgeTone,
} from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { formatDate } from '../briefs/status';
import { MutationError } from '../collaboration/parts';
import { paymentApi, usePaymentOrders, useRequestRefund, useTransactions, useWallet } from './api';
import { CheckoutPanel, useCheckout } from './checkout';
import { DuplicatePayments } from './DuplicatePayments';
import { PayoutDetails, Withdrawals } from './PayoutSections';

export type WalletViewer = 'founder' | 'candidate';

/** Berry wallet for founders (add Berry, receipts) and contributors (earnings, payouts). */
export function WalletPage({ viewer }: { viewer: WalletViewer }) {
  const wallet = useWallet();
  return (
    <div className="flex flex-col gap-6">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-bold text-ink sm:text-3xl">Wallet</h1>
        <p className="mt-2 text-ink-muted">
          {BERRY.symbol} Berry pays for agreed work on CoFoundry. 1 Berry = ₹1.{' '}
          {viewer === 'founder'
            ? 'Add Berry, then fund an agreed offer — the Berry is held until you accept the work.'
            : 'Berry for agreed work is held before you start, and released to you when the founder accepts it.'}
        </p>
      </div>
      <QueryState query={wallet} loadingLabel="Loading your wallet">
        {(w) => (
          <>
            {!w.paymentsEnabled ? (
              <Alert tone="info" title="Payments are not available right now">
                Your balance is safe. Adding Berry and payouts open again once payments are back.
              </Alert>
            ) : null}
            <Balances w={w} />
            {viewer === 'founder' ? <AddBerry w={w} /> : null}
            {viewer === 'candidate' ? (
              <>
                <PayoutDetails />
                <Withdrawals w={w} />
              </>
            ) : null}
          </>
        )}
      </QueryState>
      {viewer === 'founder' ? <PaymentOrders /> : null}
      <Transactions />
    </div>
  );
}

function BalanceCard({ label, value, hint }: { label: string; value: number; hint: string }) {
  return (
    <Card as="li" className="flex flex-col gap-1 shadow-none">
      <span className="label-mono text-ink-muted">{label}</span>
      <span className="tabular text-2xl font-semibold text-ink">{formatBerry(value)}</span>
      <span className="text-xs text-ink-muted">
        {formatRupees(value)} · {hint}
      </span>
    </Card>
  );
}

function Balances({ w }: { w: WalletView }) {
  return (
    <section aria-labelledby="balances-heading">
      <h2 id="balances-heading" className="sr-only">
        Balances
      </h2>
      <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <BalanceCard label="Funds" value={w.funds} hint="Berry you added, ready to fund work" />
        <BalanceCard label="Earnings" value={w.earnings} hint="Berry paid to you for work" />
        <BalanceCard
          label="Held in agreements"
          value={w.held}
          hint="Your Berry held until work is accepted"
        />
        <BalanceCard label="Incoming" value={w.incoming} hint="Held for you in funded work" />
      </ul>
    </section>
  );
}

const QUICK_AMOUNTS = [500, 1000, 2500, 5000];

function AddBerry({ w }: { w: WalletView }) {
  const [amount, setAmount] = useState('');
  const [error, setError] = useState<string | undefined>();
  const value = Number(amount);
  const createOrder = useCallback((key: string) => paymentApi.createTopup(value, key), [value]);
  const checkout = useCheckout({ createOrder });

  const choose = (next: string) => {
    setAmount(next);
    setError(undefined);
    // A different amount is a different purchase: never reuse the previous Idempotency-Key.
    if (!checkout.busy) checkout.reset();
  };

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!/^\d+$/.test(amount) || value < w.topupMin || value > w.topupMax) {
      setError(`Enter a whole number from ${w.topupMin} to ${w.topupMax.toLocaleString('en-IN')}.`);
      return;
    }
    setError(undefined);
    void checkout.start();
  };

  const disabled = !w.paymentsEnabled || checkout.busy;
  return (
    <Card as="section" aria-labelledby="add-berry-heading">
      <CardHeader
        title={<span id="add-berry-heading">Add Berry</span>}
        description={`Pay with UPI, card or netbanking through Razorpay. ${BERRY.symbol} 1 Berry = ₹1; Berry is added once the payment is confirmed. Unspent top-ups can be refunded for a limited time.`}
      />
      <form noValidate onSubmit={onSubmit} className="flex flex-col gap-4">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Quick amounts">
          {QUICK_AMOUNTS.filter((a) => a >= w.topupMin && a <= w.topupMax).map((a) => (
            <Button
              key={a}
              variant={amount === String(a) ? 'primary' : 'secondary'}
              size="sm"
              disabled={disabled}
              aria-pressed={amount === String(a)}
              onClick={() => choose(String(a))}
            >
              {a.toLocaleString('en-IN')}
            </Button>
          ))}
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-full max-w-xs">
            <TextField
              label="Berry to add"
              inputMode="numeric"
              pattern="[0-9]*"
              required
              value={amount}
              disabled={disabled}
              error={error}
              hint={`${w.topupMin.toLocaleString('en-IN')}–${w.topupMax.toLocaleString('en-IN')} Berry${
                /^\d+$/.test(amount) && value > 0 ? ` · you pay ${formatRupees(value)}` : ''
              }`}
              onChange={(e) => choose(e.target.value.trim())}
            />
          </div>
          <Button type="submit" disabled={disabled} loading={checkout.phase === 'creating'}>
            Add Berry
          </Button>
        </div>
      </form>
      <div className="mt-4 empty:hidden">
        <CheckoutPanel
          controller={checkout}
          what={`${value.toLocaleString('en-IN')} Berry`}
          paidMessage={`${formatBerry(checkout.order?.berry ?? value)} added to your wallet`}
          receiptPath={(id) => `/founder/wallet/receipts/${id}`}
        />
      </div>
    </Card>
  );
}

const ORDER_TONE: Record<PaymentOrderStatus, BadgeTone> = {
  created: 'caution',
  paid: 'brand',
  failed: 'danger',
  expired: 'neutral',
  refund_pending: 'info',
  refunded: 'neutral',
};

/** Only money that was actually charged gets a receipt (failed or unpaid orders don't). */
export function hasReceipt(status: PaymentOrderStatus): boolean {
  return status === 'paid' || status === 'refund_pending' || status === 'refunded';
}

function isInsufficientBalance(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'INSUFFICIENT_BALANCE';
}

/**
 * INSUFFICIENT_BALANCE on a refund: the Berry from this top-up is no longer in the wallet. The
 * server's generic text ("Add Berry…") would be the wrong advice here.
 */
export const REFUND_BERRY_USED_MESSAGE =
  'The Berry from this top-up has already been used — held for an agreement or paid for work — so it can’t be refunded. Only Berry still in your funds can go back to your payment method.';

export function OrderStatusBadge({ status }: { status: PaymentOrderStatus }) {
  return <Badge tone={ORDER_TONE[status]}>{PAYMENT_ORDER_STATUS_LABELS[status]}</Badge>;
}

function PaymentOrders() {
  const orders = usePaymentOrders();
  const all = orders.data?.pages.flatMap((p) => p.data) ?? [];
  return (
    <Card as="section" aria-labelledby="orders-heading">
      <CardHeader
        title={<span id="orders-heading">Payments and receipts</span>}
        description="Every top-up and plan payment, with its receipt."
      />
      {orders.isPending ? (
        <LoadingState label="Loading payments" />
      ) : orders.isError ? (
        <ErrorState
          error={orders.error}
          onRetry={() => void orders.refetch()}
          retrying={orders.isFetching}
        />
      ) : all.length === 0 ? (
        <p className="text-sm text-ink-muted">No payments yet.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {all.map((o) => (
            <OrderRow key={o.id} order={o} />
          ))}
        </ul>
      )}
      {orders.hasNextPage ? (
        <div className="mt-4">
          <Button
            variant="secondary"
            loading={orders.isFetchingNextPage}
            onClick={() => void orders.fetchNextPage()}
          >
            Load more
          </Button>
        </div>
      ) : null}
    </Card>
  );
}

function OrderRow({ order }: { order: PaymentOrderView }) {
  const refund = useRequestRefund();
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState('');
  return (
    <li className="flex flex-col gap-3 rounded-sm border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-medium text-ink">
            {PAYMENT_PURPOSE_LABELS[order.purpose]}
            {order.berry ? ` · ${formatBerry(order.berry)}` : ''}
            <OrderStatusBadge status={order.status} />
          </p>
          <p className="text-xs text-ink-muted">
            {formatRupees(order.amountInr)} · {order.receiptNumber} ·{' '}
            {formatDate(order.paidAt ?? order.createdAt)}
            {order.failureReason ? ` · ${order.failureReason}` : ''}
          </p>
          <DuplicatePayments payments={order.duplicatePayments} compact className="mt-1" />
        </div>
        <div className="flex flex-wrap gap-2">
          {hasReceipt(order.status) ? (
            <Link
              to={`/founder/wallet/receipts/${order.id}`}
              className="inline-flex items-center gap-1 text-sm font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
            >
              <Receipt className="size-4" aria-hidden="true" />
              Receipt<span className="sr-only"> {order.receiptNumber}</span>
            </Link>
          ) : null}
          {order.refundable && !asking ? (
            <Button variant="secondary" size="sm" onClick={() => setAsking(true)}>
              Request refund<span className="sr-only"> for {order.receiptNumber}</span>
            </Button>
          ) : null}
        </div>
      </div>
      {asking && order.refundable ? (
        <div className="flex flex-col gap-3 border-t border-line pt-3">
          <p className="text-sm text-ink">
            {formatRupees(order.amountInr)} goes back to the original payment method and{' '}
            {formatBerry(order.berry ?? 0)} leaves your wallet. Berry already held for work can’t be
            refunded.
          </p>
          <div className="flex flex-wrap items-end gap-3">
            <TextField
              label="Reason (optional)"
              value={reason}
              maxLength={200}
              onChange={(e) => setReason(e.target.value)}
            />
            <Button
              variant="danger"
              loading={refund.isPending}
              onClick={() =>
                refund.mutate(
                  { orderId: order.id, reason: reason.trim() },
                  { onSuccess: () => setAsking(false) },
                )
              }
            >
              Confirm refund
            </Button>
            <Button variant="ghost" onClick={() => setAsking(false)}>
              Keep the Berry
            </Button>
          </div>
          {isInsufficientBalance(refund.error) ? (
            <Alert tone="caution" title="This top-up can’t be refunded" live>
              {REFUND_BERRY_USED_MESSAGE}
            </Alert>
          ) : (
            <MutationError error={refund.error} title="Could not request the refund" />
          )}
        </div>
      ) : null}
    </li>
  );
}

function Transactions() {
  const tx = useTransactions();
  const all = tx.data?.pages.flatMap((p) => p.data) ?? [];
  let body: ReactNode;
  if (tx.isPending) body = <LoadingState label="Loading transactions" />;
  else if (tx.isError)
    body = (
      <ErrorState error={tx.error} onRetry={() => void tx.refetch()} retrying={tx.isFetching} />
    );
  else if (all.length === 0)
    body = (
      <EmptyState
        icon={<Wallet className="size-5" aria-hidden="true" />}
        title="No transactions yet"
      >
        Top-ups, held Berry and payments for work appear here.
      </EmptyState>
    );
  else
    body = (
      <ul className="flex flex-col divide-y divide-line">
        {all.map((t) => (
          <li key={t.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <span className="flex items-center gap-3">
              {t.direction === 'in' ? (
                <ArrowDownLeft className="size-4 text-success" aria-hidden="true" />
              ) : (
                <ArrowUpRight className="size-4 text-ink-muted" aria-hidden="true" />
              )}
              <span>
                <span className="block text-ink">{t.label}</span>
                <TransactionReference t={t} />
                <span className="block text-xs text-ink-muted">{formatDate(t.createdAt)}</span>
              </span>
            </span>
            <span
              className={
                t.direction === 'in'
                  ? 'tabular font-semibold text-success'
                  : 'tabular font-semibold text-ink'
              }
            >
              {t.amount > 0 ? '+' : t.amount < 0 ? '−' : ''}
              {formatBerry(Math.abs(t.amount))}
            </span>
          </li>
        ))}
      </ul>
    );
  return (
    <Card as="section" aria-labelledby="tx-heading">
      <CardHeader
        title={<span id="tx-heading">Transaction history</span>}
        description="Every change to your Berry, newest first."
      />
      {body}
      {tx.hasNextPage ? (
        <div className="mt-4">
          <Button
            variant="secondary"
            loading={tx.isFetchingNextPage}
            onClick={() => void tx.fetchNextPage()}
          >
            Load more
          </Button>
        </div>
      ) : null}
    </Card>
  );
}

/**
 * Only plain in-app paths such as `/founder/offers/<id>`: non-empty segments of letters, digits,
 * '_' and '-'. That rules out the ways a Link or the browser reads a '/' path as another site
 * ('//host', '/\host', '/<tab>/host') as well as dots, queries and fragments; the server only
 * builds paths of this shape.
 */
const APP_PATH = /^(?:\/[\w-]+)+$/;

function isAppPath(path: string | null | undefined): path is string {
  return typeof path === 'string' && APP_PATH.test(path);
}

/** What a history row belongs to (receipt, offer, trial sprint, payout), linked when it has a page. */
function TransactionReference({ t }: { t: WalletTransactionView }) {
  if (!t.referenceLabel) return null;
  return (
    <span className="block text-sm text-ink-muted">
      {isAppPath(t.referencePath) ? (
        <Link
          to={t.referencePath}
          className="text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
          {t.referenceLabel}
        </Link>
      ) : (
        t.referenceLabel
      )}
    </span>
  );
}

/** Friendly copy for INSUFFICIENT_BALANCE with a link to add Berry (founders). */
export function InsufficientBalanceAlert({ error }: { error: unknown }) {
  if (!(error instanceof ApiError) || error.code !== 'INSUFFICIENT_BALANCE') return null;
  return (
    <Alert
      tone="caution"
      title="Not enough Berry in your wallet"
      live
      action={
        <Link
          to="/founder/wallet"
          className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
          Add Berry
        </Link>
      }
    >
      {error.message}
    </Alert>
  );
}
