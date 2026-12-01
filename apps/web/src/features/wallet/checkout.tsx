import { useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import {
  formatRupees,
  type CheckoutConfirmRequest,
  type CheckoutData,
  type PaymentOrderView,
} from '@cofoundry/shared';
import { Alert, Badge, Button, Spinner } from '../../components/ui';
import { ApiError, newIdempotencyKey } from '../../lib/api/client';
import { invalidatePaymentState, paymentApi, usePaymentOrder } from './api';
import { DuplicatePayments } from './DuplicatePayments';
import { openRazorpayCheckout } from './razorpay';

/**
 * One payment through Razorpay Checkout, reused by Berry top-ups and the founder plan:
 *
 *   create order (Idempotency-Key, reused on retry) → Checkout (or the test payment in mock
 *   mode) → POST …/confirm → paid, or "processing" while the server finishes verifying.
 *
 * The client never decides that something is paid; it shows the order status the server reports.
 */

export type CheckoutPhase =
  | 'idle'
  | 'creating'
  | 'mock'
  | 'paying'
  | 'confirming'
  | 'processing'
  | 'paid'
  | 'failed'
  | 'cancelled';

interface CheckoutState {
  phase: CheckoutPhase;
  checkout?: CheckoutData;
  order?: PaymentOrderView;
  error?: unknown;
  message?: string | null;
}

export interface CheckoutController {
  phase: CheckoutPhase;
  checkout: CheckoutData | undefined;
  order: PaymentOrderView | undefined;
  error: unknown;
  message: string | null;
  busy: boolean;
  /** Starts (or resumes, with the same Idempotency-Key) the payment. */
  start: () => Promise<void>;
  /** Mock mode only: plays the customer paying, then confirms like the real handler. */
  completeTestPayment: () => Promise<void>;
  cancel: () => void;
  /** Back to idle with a fresh Idempotency-Key (call when the amount changes). */
  reset: () => void;
}

export function useCheckout({
  createOrder,
  onPaid,
}: {
  createOrder: (idempotencyKey: string) => Promise<CheckoutData>;
  onPaid?: (order: PaymentOrderView) => void;
}): CheckoutController {
  const qc = useQueryClient();
  const keyRef = useRef<string | null>(null);
  const [state, setState] = useState<CheckoutState>({ phase: 'idle' });
  const onPaidRef = useRef(onPaid);
  useEffect(() => {
    onPaidRef.current = onPaid;
  }, [onPaid]);

  const settle = useCallback(
    (checkout: CheckoutData, order: PaymentOrderView) => {
      if (order.status === 'paid') {
        keyRef.current = null;
        setState({ phase: 'paid', checkout, order });
        invalidatePaymentState(qc);
        onPaidRef.current?.(order);
      } else if (order.status === 'failed' || order.status === 'expired') {
        setState({ phase: 'failed', checkout, order, message: order.failureReason });
      } else {
        setState({ phase: 'processing', checkout, order });
      }
    },
    [qc],
  );

  const confirm = useCallback(
    async (checkout: CheckoutData, payload: CheckoutConfirmRequest) => {
      setState({ phase: 'confirming', checkout });
      try {
        settle(checkout, await paymentApi.confirm(checkout.orderId, payload));
      } catch (err) {
        // "Could not confirm yet" or a dropped connection: the server keeps checking with
        // Razorpay (webhook + reconciliation), so wait for the order status instead of failing.
        const pending =
          err instanceof ApiError && (err.code === 'UPSTREAM_FAILED' || err.status === 0);
        setState({ phase: pending ? 'processing' : 'failed', checkout, error: err });
      }
    },
    [settle],
  );

  const start = useCallback(async () => {
    keyRef.current ??= newIdempotencyKey();
    setState({ phase: 'creating' });
    let checkout: CheckoutData;
    try {
      checkout = await createOrder(keyRef.current);
    } catch (err) {
      setState({ phase: 'failed', error: err });
      return;
    }
    if (checkout.mock) {
      setState({ phase: 'mock', checkout });
      return;
    }
    setState({ phase: 'paying', checkout });
    try {
      const outcome = await openRazorpayCheckout(checkout);
      if (outcome.kind === 'paid') await confirm(checkout, outcome.payload);
      else setState({ phase: 'cancelled', checkout, message: outcome.lastFailure });
    } catch {
      setState({
        phase: 'failed',
        checkout,
        message:
          'The payment window could not open. Check your connection, or allow checkout.razorpay.com if a blocker is on.',
      });
    }
  }, [createOrder, confirm]);

  const completeTestPayment = useCallback(async () => {
    const checkout = state.checkout;
    if (!checkout) return;
    setState({ phase: 'confirming', checkout });
    try {
      await confirm(checkout, await paymentApi.mockPay(checkout.orderId));
    } catch (err) {
      setState({ phase: 'failed', checkout, error: err });
    }
  }, [state.checkout, confirm]);

  // While "processing", follow the order until the server settles it.
  const orderId = state.phase === 'processing' ? state.checkout?.orderId : undefined;
  const polled = usePaymentOrder(orderId ?? 'none', { poll: true, enabled: !!orderId });
  useEffect(() => {
    const order = polled.data;
    if (!orderId || !order || order.id !== orderId || order.status === 'created') return;
    if (state.checkout) settle(state.checkout, order);
  }, [polled.data, orderId, state.checkout, settle]);

  return {
    phase: state.phase,
    checkout: state.checkout,
    order: state.order,
    error: state.error,
    message: state.message ?? null,
    busy: ['creating', 'mock', 'paying', 'confirming', 'processing'].includes(state.phase),
    start,
    completeTestPayment,
    cancel: () => setState((s) => ({ ...s, phase: 'cancelled', message: null })),
    reset: () => {
      keyRef.current = null;
      setState({ phase: 'idle' });
    },
  };
}

/** The server can't take payments at all (Razorpay disabled): nothing was or can be charged. */
export function isPaymentsUnavailable(err: unknown): boolean {
  return err instanceof ApiError && err.code === 'SERVICE_UNAVAILABLE';
}

export function PaymentsUnavailableAlert({ children }: { children?: ReactNode }) {
  return (
    <Alert tone="info" title="Payments are not available right now" live>
      {children ?? 'Nothing was charged. Try again later.'}
    </Alert>
  );
}

function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 'SERVICE_UNAVAILABLE') return 'Payments are not available right now.';
    if (err.code === 'RATE_LIMITED') return 'Too many payment attempts. Wait a minute and retry.';
    return err.message;
  }
  return 'Something went wrong with the payment. Try again.';
}

/**
 * Renders a checkout's progress. `what` names the purchase ("120 Berry", "the founder plan").
 * Nothing renders while idle — the caller shows its own form and start button.
 */
export function CheckoutPanel({
  controller: c,
  what,
  receiptPath,
  paidMessage,
}: {
  controller: CheckoutController;
  what: string;
  receiptPath?: (orderId: string) => string;
  paidMessage: string;
}) {
  switch (c.phase) {
    case 'idle':
      return null;
    case 'creating':
    case 'paying':
    case 'confirming':
      return (
        <p role="status" className="flex items-center gap-2 text-sm text-ink">
          <Spinner size="sm" label={null} />
          {c.phase === 'creating'
            ? 'Preparing the payment…'
            : c.phase === 'paying'
              ? 'Complete the payment in the Razorpay window.'
              : 'Confirming your payment…'}
        </p>
      );
    case 'mock':
      return (
        // Set off by a hairline, not boxed: it sits inside the purchase panel, and the badge
        // carries the "test mode" status.
        <section
          aria-labelledby="test-payment-heading"
          className="flex flex-col gap-3 border-t border-line pt-5"
        >
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="caution">Test mode</Badge>
            <h3 id="test-payment-heading" className="text-base font-semibold text-ink">
              Test payment (no money moves)
            </h3>
          </div>
          <p className="text-sm text-ink-muted">
            This server uses Razorpay’s test double. Completing it credits {what} exactly like a
            real payment of{' '}
            <span className="tabular font-mono text-ink">
              {c.checkout ? formatRupees(c.checkout.amountPaise / 100) : ''}
            </span>
            , without charging anyone.
          </p>
          <div className="flex flex-wrap gap-3">
            <Button onClick={() => void c.completeTestPayment()}>Complete test payment</Button>
            <Button variant="ghost" onClick={c.cancel}>
              Cancel
            </Button>
          </div>
        </section>
      );
    case 'processing':
      return (
        <Alert tone="info" title="Payment received — confirming it" live>
          <span className="flex items-center gap-2">
            <Spinner size="sm" label={null} />
            We’re confirming the payment with Razorpay. This can take a minute; you can leave this
            page and nothing is charged twice.
          </span>
        </Alert>
      );
    case 'paid':
      return (
        <Alert
          tone="success"
          title={paidMessage}
          live
          action={
            c.order && receiptPath ? (
              <Link
                to={receiptPath(c.order.id)}
                className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
              >
                View receipt {c.order.receiptNumber}
              </Link>
            ) : null
          }
        >
          {c.order?.duplicatePayments?.length ? (
            <>
              <DuplicatePayments payments={c.order.duplicatePayments} compact />
              <span className="mt-1 block">
                Only one payment counts for this order; the extra one isn’t credited.
              </span>
            </>
          ) : null}
        </Alert>
      );
    case 'failed':
      // Refused before any order existed: no payment window opened, so no refund copy.
      if (!c.checkout && isPaymentsUnavailable(c.error)) {
        return (
          <PaymentsUnavailableAlert>
            Nothing was charged for {what}. Payments on CoFoundry are switched off at the moment;
            try again later.
          </PaymentsUnavailableAlert>
        );
      }
      return (
        <Alert
          tone="danger"
          title="The payment didn’t go through"
          live
          action={
            <Button variant="secondary" size="sm" onClick={() => void c.start()}>
              Try again
            </Button>
          }
        >
          {c.message ?? errorText(c.error)} If money left your account, it is refunded automatically
          or credited once confirmed.
        </Alert>
      );
    case 'cancelled':
      return (
        <Alert
          tone="caution"
          title="Payment not completed"
          live
          action={
            <Button variant="secondary" size="sm" onClick={() => void c.start()}>
              Resume payment
            </Button>
          }
        >
          {c.message ? `${c.message} ` : ''}Nothing was charged for {what}.
        </Alert>
      );
  }
}
