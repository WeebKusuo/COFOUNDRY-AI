import { useCallback, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link } from 'react-router';
import { Wallet } from 'lucide-react';
import {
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
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  QueryState,
  TextField,
  type BadgeTone,
} from '../../components/ui';
import { BerryAmount, BerryMark } from '../../components/brand/Berry';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';
import { MutationError } from '../collaboration/parts';
import { paymentApi, usePaymentOrders, useRequestRefund, useTransactions, useWallet } from './api';
import { CheckoutPanel, useCheckout } from './checkout';
import { DuplicatePayments } from './DuplicatePayments';
import { Panel, SectionHeading } from './layout';
import { PayoutDetails, Withdrawals } from './PayoutSections';

export type WalletViewer = 'founder' | 'candidate';

/** Berry wallet for founders (add Berry, receipts) and contributors (earnings, payouts). */
export function WalletPage({ viewer }: { viewer: WalletViewer }) {
  const wallet = useWallet();
  return (
    <>
      <PageHeader
        title="Wallet"
        description={
          <>
            <BerryMark /> Berry pays for agreed work on CoFoundry. 1 Berry = ₹1.{' '}
            {viewer === 'founder'
              ? 'Add Berry, then fund an agreed offer — the Berry is held until you accept the work.'
              : 'Berry for agreed work is held before you start, and released to you when the founder accepts it.'}
          </>
        }
      />
      <div className="flex flex-col gap-10">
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
    </>
  );
}

/**
 * One balance in the row of figures. The 1px gaps of the list show through as hairlines between
 * the figures, whether they sit in one, two or four columns.
 */
function Balance({ label, value, hint }: { label: string; value: number; hint: string }) {
  return (
    <li className="flex min-w-0 flex-col gap-1.5 bg-canvas py-5 pr-5 sm:even:pl-5 xl:[&:not(:first-child)]:pl-5">
      <span className="text-sm text-ink-muted">{label}</span>
      <BerryAmount
        amount={value}
        size="display"
        className="text-xl sm:text-2xl xl:text-xl 2xl:text-2xl"
      />
      <span className="text-[0.8125rem] text-ink-faint">
        <span className="tabular font-mono">{formatRupees(value)}</span> · {hint}
      </span>
    </li>
  );
}

function Balances({ w }: { w: WalletView }) {
  return (
    <section aria-labelledby="balances-heading">
      <h2 id="balances-heading" className="sr-only">
        Balances
      </h2>
      {/* No top rule: the page header's rule (or the notice above) opens the band. */}
      <ul className="grid gap-px border-b border-line bg-line sm:grid-cols-2 xl:grid-cols-4">
        <Balance label="Funds" value={w.funds} hint="Berry you added, ready to fund work" />
        <Balance label="Earnings" value={w.earnings} hint="Berry paid to you for work" />
        <Balance
          label="Held in agreements"
          value={w.held}
          hint="Your Berry held until work is accepted"
        />
        <Balance label="Incoming" value={w.incoming} hint="Held for you in funded work" />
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
    <Panel
      labelledBy="add-berry-heading"
      heading={
        <SectionHeading
          id="add-berry-heading"
          title="Add Berry"
          description={
            <>
              Pay with UPI, card or netbanking through Razorpay. <BerryMark size="inline" /> 1 Berry
              = ₹1; Berry is added once the payment is confirmed. Unspent top-ups can be refunded
              for a limited time.
            </>
          }
        />
      }
    >
      <form noValidate onSubmit={onSubmit} className="flex flex-col gap-5">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Quick amounts">
          {QUICK_AMOUNTS.filter((a) => a >= w.topupMin && a <= w.topupMax).map((a) => (
            <Button
              key={a}
              variant="secondary"
              size="sm"
              // The chosen amount is a selected state (coral tint), not a second primary action.
              className="tabular aria-pressed:border-brand aria-pressed:bg-brand-soft"
              disabled={disabled}
              aria-pressed={amount === String(a)}
              onClick={() => choose(String(a))}
            >
              {a.toLocaleString('en-IN')}
            </Button>
          ))}
        </div>
        <div className="flex flex-wrap items-start gap-3">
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
          {/* sm:mt-6 lines the button up with the input under its label. Secondary during the
              test payment, whose "Complete test payment" is then the one primary action. */}
          <Button
            type="submit"
            variant={checkout.phase === 'mock' ? 'secondary' : 'primary'}
            className="sm:mt-6"
            disabled={disabled}
            loading={checkout.phase === 'creating'}
          >
            Add Berry
          </Button>
        </div>
      </form>
      <div className="empty:hidden">
        <CheckoutPanel
          controller={checkout}
          what={`${value.toLocaleString('en-IN')} Berry`}
          paidMessage={`${formatBerry(checkout.order?.berry ?? value)} added to your wallet`}
          receiptPath={(id) => `/founder/wallet/receipts/${id}`}
        />
      </div>
    </Panel>
  );
}

const ORDER_TONE: Record<PaymentOrderStatus, BadgeTone> = {
  created: 'caution',
  paid: 'success',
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
    <section aria-labelledby="orders-heading">
      <SectionHeading
        id="orders-heading"
        title="Payments and receipts"
        description="Every top-up and plan payment, with its receipt."
        className="mb-4"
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
        <p className="border-y border-line py-4 text-[0.9375rem] text-ink-muted">
          No payments yet.
        </p>
      ) : (
        <ul className="divide-y divide-line border-y border-line">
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
    </section>
  );
}

const LINK =
  'rounded-sm font-medium text-ink underline decoration-line-strong underline-offset-4 transition-colors hover:decoration-ink';

function OrderRow({ order }: { order: PaymentOrderView }) {
  const refund = useRequestRefund();
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState('');
  return (
    <li className="flex flex-col gap-4 py-4">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 font-medium text-ink">
            {PAYMENT_PURPOSE_LABELS[order.purpose]}
            {order.berry ? (
              <>
                {' · '}
                <BerryAmount amount={order.berry} />
              </>
            ) : (
              ''
            )}
            <OrderStatusBadge status={order.status} />
          </p>
          <p className="mt-1 text-xs text-ink-muted">
            <span className="tabular font-mono">
              {formatRupees(order.amountInr)} · {order.receiptNumber} ·{' '}
              {formatDate(order.paidAt ?? order.createdAt)}
            </span>
            {order.failureReason ? ` · ${order.failureReason}` : ''}
          </p>
          <DuplicatePayments payments={order.duplicatePayments} compact className="mt-2" />
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {hasReceipt(order.status) ? (
            <Link to={`/founder/wallet/receipts/${order.id}`} className={cn(LINK, 'text-sm')}>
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
        <div className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4 sm:p-5">
          <p className="text-sm text-ink">
            {formatRupees(order.amountInr)} goes back to the original payment method and{' '}
            {formatBerry(order.berry ?? 0)} leaves your wallet. Berry already held for work can’t be
            refunded.
          </p>
          <div className="flex flex-wrap items-end gap-3">
            <div className="w-full max-w-xs">
              <TextField
                label="Reason (optional)"
                value={reason}
                maxLength={200}
                onChange={(e) => setReason(e.target.value)}
              />
            </div>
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
      // A ledger: what (and what it belongs to), when, and the signed amount in aligned columns
      // from lg up; on narrow screens the date drops under the label.
      <ul className="divide-y divide-line border-y border-line">
        {all.map((t) => (
          <li
            key={t.id}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-1 py-3.5 lg:grid-cols-[minmax(0,1fr)_14rem_9rem]"
          >
            <span className="min-w-0">
              <span className="block text-[0.9375rem] text-ink">{t.label}</span>
              <TransactionReference t={t} />
            </span>
            <span className="tabular col-start-1 row-start-2 font-mono text-xs text-ink-faint lg:col-start-2 lg:row-start-1">
              {formatDate(t.createdAt)}
            </span>
            <span
              className={cn(
                'tabular col-start-2 row-start-1 text-right font-mono text-sm font-medium whitespace-nowrap lg:col-start-3',
                t.direction === 'in' ? 'text-success' : 'text-ink',
              )}
            >
              {t.amount > 0 ? '+' : t.amount < 0 ? '−' : ''}
              {formatBerry(Math.abs(t.amount))}
            </span>
          </li>
        ))}
      </ul>
    );
  return (
    <section aria-labelledby="tx-heading">
      <SectionHeading
        id="tx-heading"
        title="Transaction history"
        description="Every change to your Berry, newest first."
        className="mb-4"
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
    </section>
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
    <span className="mt-0.5 block text-sm text-ink-muted">
      {isAppPath(t.referencePath) ? (
        <Link to={t.referencePath} className={LINK}>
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
        <Link to="/founder/wallet" className={LINK}>
          Add Berry
        </Link>
      }
    >
      {error.message}
    </Alert>
  );
}
