import { describe, expect, it, vi } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type {
  CheckoutData,
  DuplicatePaymentView,
  PaymentOrderView,
  PayoutAccountView,
  WalletTransactionView,
  WalletView,
} from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const list = (data: unknown[]) => ({
  status: 200,
  body: { data, nextCursor: null, requestId: 'r' },
});
const fail = (status: number, code: string, message: string) => ({
  status,
  body: { error: { code, message }, requestId: 'r' },
});
const ORDER = 'a'.repeat(24);

function wallet(overrides: Partial<WalletView> = {}): WalletView {
  return {
    currency: 'BERRY',
    symbol: '🍓',
    inrPerBerry: 1,
    funds: 0,
    earnings: 0,
    available: 0,
    held: 0,
    incoming: 0,
    withdrawable: 0,
    withdrawalsEnabled: false,
    paymentsEnabled: true,
    topupMin: 100,
    topupMax: 100_000,
    ...overrides,
  };
}

function order(status: PaymentOrderView['status']): PaymentOrderView {
  return {
    id: ORDER,
    purpose: 'berry_topup',
    status,
    amountInr: 1000,
    amountPaise: 100_000,
    berry: 1000,
    description: '1000 Berry for CoFoundry AI',
    receiptNumber: 'CF-202611-AAAAAAAA',
    providerOrderId: 'order_mock_1',
    providerPaymentId: status === 'paid' ? 'pay_mock_1' : null,
    failureReason: null,
    createdAt: new Date().toISOString(),
    paidAt: status === 'paid' ? new Date().toISOString() : null,
    refundedAt: null,
    refundable: status === 'paid',
  };
}

const checkout: CheckoutData = {
  orderId: ORDER,
  provider: 'razorpay',
  keyId: 'rzp_test_mock',
  providerOrderId: 'order_mock_1',
  amountPaise: 100_000,
  currency: 'INR',
  name: 'CoFoundry AI',
  description: '1000 Berry for CoFoundry AI',
  prefillEmail: 'founder@demo.cofoundry.test',
  prefillName: 'Rohan',
  mock: true,
};

const signed = {
  razorpayOrderId: 'order_mock_1',
  razorpayPaymentId: 'pay_mock_1',
  razorpaySignature: 'sig'.repeat(10),
};

describe('founder wallet', () => {
  // A long multi-step flow: give it headroom on a loaded machine.
  it(
    'adds Berry with the test payment: top-up → mock-pay → confirm → paid',
    { timeout: 15_000 },
    async () => {
      let funds = 0;
      let topupAttempts = 0;
      const calls: Array<{ method: string; path: string; body: unknown; key?: string }> = [];
      installFakeApi({
        user: demoUser(['founder']),
        routes: (m, p, body, headers) => {
          calls.push({ method: m, path: p, body, key: headers['Idempotency-Key'] });
          if (p === '/wallet') return ok(wallet({ funds, available: funds }));
          if (p === '/wallet/transactions' || p === '/payments/orders') return list([]);
          if (p === '/wallet/topups' && m === 'POST') {
            topupAttempts += 1;
            // The first attempt fails like a dropped gateway; the retry must reuse the key.
            return topupAttempts === 1
              ? fail(502, 'UPSTREAM_FAILED', 'The payment provider is unavailable. Try again.')
              : ok(checkout, 201);
          }
          if (p === `/payments/orders/${ORDER}/mock-pay`) return ok(signed);
          if (p === `/payments/orders/${ORDER}/confirm`) {
            funds = 1000;
            return ok(order('paid'));
          }
          return undefined;
        },
      });
      renderRoute('/founder/wallet');
      const add = await screen.findByRole('region', { name: 'Add Berry' });
      expect(screen.getByText('Funds')).toBeInTheDocument();

      await userEvent.type(within(add).getByLabelText(/Berry to add/), '50');
      await userEvent.click(within(add).getByRole('button', { name: 'Add Berry' }));
      expect(within(add).getByText(/Enter a whole number from 100/)).toBeInTheDocument();

      await userEvent.clear(within(add).getByLabelText(/Berry to add/));
      await userEvent.type(within(add).getByLabelText(/Berry to add/), '1000');
      expect(within(add).getByText(/you pay ₹1,000/)).toBeInTheDocument();
      await userEvent.click(within(add).getByRole('button', { name: 'Add Berry' }));
      expect(await within(add).findByText('The payment didn’t go through')).toBeInTheDocument();
      await userEvent.click(within(add).getByRole('button', { name: 'Try again' }));

      expect(
        await within(add).findByRole('heading', { name: 'Test payment (no money moves)' }),
      ).toBeInTheDocument();
      await userEvent.click(within(add).getByRole('button', { name: 'Complete test payment' }));
      expect(await within(add).findByText('1,000 Berry added to your wallet')).toBeInTheDocument();
      expect(
        within(add).getByRole('link', { name: /View receipt CF-202611-AAAAAAAA/ }),
      ).toHaveAttribute('href', `/founder/wallet/receipts/${ORDER}`);

      const topups = calls.filter((c) => c.path === '/wallet/topups');
      expect(topups).toHaveLength(2);
      expect(topups[0]?.key).toMatch(/[0-9a-f-]{36}/);
      expect(topups[1]?.key).toBe(topups[0]?.key);
      expect(topups[1]?.body).toEqual({ amountBerry: 1000 });
      expect(calls.find((c) => c.path.endsWith('/confirm'))?.body).toEqual(signed);
      // The balance is refetched from the server after the payment. (The figure is a BerryAmount:
      // the number and the word are separate elements, so read the Funds entry's text.)
      await waitFor(() =>
        expect(screen.getByText('Funds').closest('li')).toHaveTextContent('1,000 Berry'),
      );
    },
  );

  it('shows a printable receipt', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === `/payments/orders/${ORDER}` ? ok(order('paid')) : undefined),
    });
    renderRoute(`/founder/wallet/receipts/${ORDER}`);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Receipt CF-202611-AAAAAAAA' }),
    ).toBeInTheDocument();
    expect(screen.getByText('pay_mock_1')).toBeInTheDocument();
    expect(screen.getByText('₹1,000')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Print receipt' })).toBeInTheDocument();
  });
});

describe('contributor wallet', () => {
  it('saves payout details, then shows only the masked value', async () => {
    let account: PayoutAccountView | null = null;
    const puts: unknown[] = [];
    installFakeApi({
      user: demoUser(['candidate']),
      routes: (m, p, body) => {
        if (p === '/wallet') return ok(wallet({ earnings: 750, available: 750 }));
        if (p === '/wallet/transactions') return list([]);
        if (p === '/wallet/withdrawals') return ok([]);
        if (p === '/payouts/account' && m === 'GET') return ok(account);
        if (p === '/payouts/account' && m === 'PUT') {
          puts.push(body);
          account = {
            type: 'vpa',
            status: 'pending_verification',
            display: 'as•••@okaxis',
            ifsc: null,
            holderName: 'Asha Rao',
            registeredName: null,
            createdAt: new Date().toISOString(),
            verifiedAt: null,
          };
          return ok(account);
        }
        return undefined;
      },
    });
    renderRoute('/candidate/wallet');
    const withdrawals = await screen.findByRole('region', { name: 'Withdrawals' });
    expect(within(withdrawals).getByText('Withdrawals are not available yet')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Add Berry' })).not.toBeInTheDocument();

    const payout = screen.getByRole('region', { name: 'Payout details' });
    await userEvent.type(await within(payout).findByLabelText(/Account holder name/), 'Asha Rao');
    await userEvent.type(within(payout).getByLabelText(/UPI id/), 'asha@okaxis');
    await userEvent.type(
      within(payout).getByLabelText(/Your CoFoundry password/),
      'secret-password',
    );
    await userEvent.click(within(payout).getByRole('button', { name: 'Save payout details' }));

    expect(await within(payout).findByText(/UPI · as•••@okaxis/)).toBeInTheDocument();
    expect(within(payout).getByText('Being verified')).toBeInTheDocument();
    expect(puts[0]).toEqual({
      type: 'vpa',
      holderName: 'Asha Rao',
      vpa: 'asha@okaxis',
      password: 'secret-password',
    });
    // The raw UPI id and password are no longer anywhere on the page.
    expect(document.body.innerHTML).not.toContain('asha@okaxis');
    expect(within(payout).queryByLabelText(/Your CoFoundry password/)).not.toBeInTheDocument();
  });
});

describe('payment receipts and refunds', () => {
  it('never shows a receipt or "Amount paid" for a failed payment', async () => {
    const failed = { ...order('failed'), failureReason: 'The bank declined the payment.' };
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => {
        if (p === '/wallet') return ok(wallet());
        if (p === '/wallet/transactions') return list([]);
        if (p === '/payments/orders')
          return list([failed, { ...order('paid'), id: 'b'.repeat(24) }]);
        if (p === `/payments/orders/${ORDER}`) return ok(failed);
        return undefined;
      },
    });
    renderRoute('/founder/wallet');
    const orders = await screen.findByRole('region', { name: 'Payments and receipts' });
    // Only the paid order links to a receipt.
    const receipts = await within(orders).findAllByRole('link', { name: /Receipt/ });
    expect(receipts).toHaveLength(1);
    expect(receipts[0]).toHaveAttribute('href', `/founder/wallet/receipts/${'b'.repeat(24)}`);
  });

  it('shows the payment status instead of a receipt when opened directly', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === `/payments/orders/${ORDER}` ? ok(order('failed')) : undefined),
    });
    renderRoute(`/founder/wallet/receipts/${ORDER}`);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Payment failed' }),
    ).toBeInTheDocument();
    expect(screen.getByText('No receipt for this payment')).toBeInTheDocument();
    expect(screen.getByText('Amount (not charged)')).toBeInTheDocument();
    expect(screen.queryByText('Amount paid')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Print receipt' })).not.toBeInTheDocument();
  });

  it('explains a refused refund when the top-up Berry was already used', async () => {
    let orderReads = 0;
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p) => {
        if (p === '/wallet') return ok(wallet({ funds: 200, available: 200 }));
        if (p === '/wallet/transactions') return list([]);
        if (p === '/payments/orders') {
          orderReads += 1;
          return list([order('paid')]);
        }
        if (p === `/payments/orders/${ORDER}/refund` && m === 'POST') {
          return fail(
            409,
            'INSUFFICIENT_BALANCE',
            'Not enough Berry for this. Add Berry to your wallet and try again.',
          );
        }
        return undefined;
      },
    });
    renderRoute('/founder/wallet');
    const orders = await screen.findByRole('region', { name: 'Payments and receipts' });
    await userEvent.click(await within(orders).findByRole('button', { name: /Request refund/ }));
    const readsBefore = orderReads;
    await userEvent.click(within(orders).getByRole('button', { name: 'Confirm refund' }));
    expect(await within(orders).findByText('This top-up can’t be refunded')).toBeInTheDocument();
    expect(within(orders).getByText(/has already been used/)).toBeInTheDocument();
    expect(orders).not.toHaveTextContent('Add Berry to your wallet');
    // The orders are re-read so the refund button reflects the server's answer.
    await waitFor(() => expect(orderReads).toBeGreaterThan(readsBefore));
  });
});

describe('payout details validation', () => {
  it('matches the server rules (9 to 18 digits) and states what is stored', async () => {
    const puts: unknown[] = [];
    installFakeApi({
      user: demoUser(['candidate']),
      routes: (m, p, body) => {
        if (p === '/wallet') return ok(wallet({ earnings: 750, available: 750 }));
        if (p === '/wallet/transactions') return list([]);
        if (p === '/wallet/withdrawals') return ok([]);
        if (p === '/payouts/account' && m === 'GET') return ok(null);
        if (p === '/payouts/account' && m === 'PUT') {
          puts.push(body);
          return fail(503, 'SERVICE_UNAVAILABLE', 'Payouts are not available right now.');
        }
        return undefined;
      },
    });
    renderRoute('/candidate/wallet');
    const payout = await screen.findByRole('region', { name: 'Payout details' });
    expect(payout).toHaveTextContent(/sent to Razorpay to verify/);
    expect(payout).not.toHaveTextContent(/stored encrypted/);
    await userEvent.click(await within(payout).findByRole('radio', { name: 'Bank account' }));
    await userEvent.type(await within(payout).findByLabelText(/Account holder name/), 'Asha Rao');
    await userEvent.type(within(payout).getByLabelText(/Account number/), '12345678');
    await userEvent.type(within(payout).getByLabelText(/IFSC/), 'HDFC0001234');
    await userEvent.type(within(payout).getByLabelText(/Your CoFoundry password/), 'pw');
    await userEvent.click(within(payout).getByRole('button', { name: 'Save payout details' }));
    expect(
      within(payout).getByText('Enter the account number: 9 to 18 digits.'),
    ).toBeInTheDocument();
    expect(puts).toHaveLength(0);
    // A UPI handle must start with a letter and be at least 3 characters, as on the server.
    await userEvent.click(within(payout).getByRole('radio', { name: 'UPI' }));
    await userEvent.type(within(payout).getByLabelText(/UPI id/), 'asha@ok');
    await userEvent.type(within(payout).getByLabelText(/Your CoFoundry password/), 'pw');
    await userEvent.click(within(payout).getByRole('button', { name: 'Save payout details' }));
    expect(within(payout).getByText('Enter a UPI id like name@bank.')).toBeInTheDocument();
    expect(puts).toHaveLength(0);
  });
});

describe('wallet history references', () => {
  const tx = (overrides: Partial<WalletTransactionView>): WalletTransactionView => ({
    id: 't0',
    kind: 'topup',
    label: 'Berry added',
    amount: 1000,
    direction: 'in',
    referenceType: 'payment_order',
    referenceId: ORDER,
    createdAt: new Date().toISOString(),
    ...overrides,
  });
  const OFFER = 'b'.repeat(24);

  it('names what each row belongs to and links it when the server gives a page', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => {
        if (p === '/wallet') return ok(wallet({ funds: 500, available: 500 }));
        if (p === '/payments/orders') return list([]);
        if (p === `/payments/orders/${ORDER}`) return ok(order('paid'));
        if (p === '/wallet/transactions')
          return list([
            tx({
              id: 't1',
              referenceLabel: 'Receipt CF-202611-AAAAAAAA',
              referencePath: `/founder/wallet/receipts/${ORDER}`,
            }),
            tx({
              id: 't2',
              kind: 'escrow_hold',
              label: 'Held for agreed work',
              amount: -500,
              direction: 'out',
              referenceType: 'agreement',
              referenceId: OFFER,
              referenceLabel: 'Payout webhook retries',
              referencePath: `/founder/offers/${OFFER}`,
            }),
            tx({
              id: 't3',
              kind: 'escrow_return',
              label: 'Held Berry returned',
              referenceType: 'sprint',
              referenceLabel: 'Trial sprint: API audit',
              referencePath: null,
            }),
            // Never a link to another site, whatever the row says.
            tx({ id: 't4', referenceLabel: 'Odd reference', referencePath: '//elsewhere.test/x' }),
            // React Router and browsers read '/\host' and '/<tab>/host' as another site too.
            tx({
              id: 't6',
              referenceLabel: 'Backslash reference',
              referencePath: '/\\elsewhere.test/x',
            }),
            tx({
              id: 't7',
              referenceLabel: 'Tab reference',
              referencePath: '/\t/elsewhere.test/x',
            }),
            // Older servers send no reference at all.
            tx({ id: 't5', kind: 'adjustment', label: 'Adjustment by CoFoundry' }),
          ]);
        return undefined;
      },
    });
    renderRoute('/founder/wallet');
    const history = await screen.findByRole('region', { name: 'Transaction history' });
    const receipt = await within(history).findByRole('link', {
      name: 'Receipt CF-202611-AAAAAAAA',
    });
    expect(receipt).toHaveAttribute('href', `/founder/wallet/receipts/${ORDER}`);
    expect(within(history).getByRole('link', { name: 'Payout webhook retries' })).toHaveAttribute(
      'href',
      `/founder/offers/${OFFER}`,
    );
    expect(within(history).getByText('Trial sprint: API audit')).toBeInTheDocument();
    expect(within(history).getByText('Odd reference')).toBeInTheDocument();
    expect(within(history).getByText('Backslash reference')).toBeInTheDocument();
    expect(within(history).getByText('Tab reference')).toBeInTheDocument();
    expect(within(history).getAllByRole('link')).toHaveLength(2);
    expect(within(history).getByText('Adjustment by CoFoundry')).toBeInTheDocument();

    await userEvent.click(receipt);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Receipt CF-202611-AAAAAAAA' }),
    ).toBeInTheDocument();
  });
});

describe('duplicate payments', () => {
  const at = '2026-11-20T10:00:00.000Z';
  const dup = (
    status: DuplicatePaymentView['status'],
    paymentId = 'pay_DUP1',
  ): DuplicatePaymentView => ({
    paymentId,
    amountInr: 1000,
    status,
    detectedAt: at,
    refundedAt: status === 'refunded' ? at : null,
  });

  it('the receipt lists a second payment as refunded and never credited', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === `/payments/orders/${ORDER}`
          ? ok({ ...order('paid'), duplicatePayments: [dup('refunded')] })
          : undefined,
    });
    renderRoute(`/founder/wallet/receipts/${ORDER}`);
    const extra = await screen.findByRole('region', { name: 'Extra payments on this order' });
    expect(extra).toHaveTextContent(/A second payment of ₹1,000 was refunded on /);
    expect(within(extra).getByText('(pay_DUP1)')).toBeInTheDocument();
    expect(extra).toHaveTextContent('Extra payments are never credited');
    // The order itself is still the one paid receipt, with its own payment id.
    expect(
      screen.getByRole('heading', { level: 1, name: 'Receipt CF-202611-AAAAAAAA' }),
    ).toBeInTheDocument();
    expect(screen.getByText('pay_mock_1')).toBeInTheDocument();
  });

  it('a receipt without extra payments shows no such section', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === `/payments/orders/${ORDER}`
          ? ok({ ...order('paid'), duplicatePayments: [] })
          : undefined,
    });
    renderRoute(`/founder/wallet/receipts/${ORDER}`);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Receipt CF-202611-AAAAAAAA' }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Extra payments on this order' }),
    ).not.toBeInTheDocument();
  });

  it('the payment list says when a refund is in progress or Razorpay returns the payment', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => {
        if (p === '/wallet') return ok(wallet());
        if (p === '/wallet/transactions') return list([]);
        if (p === '/payments/orders')
          return list([
            {
              ...order('paid'),
              duplicatePayments: [dup('refund_pending'), dup('not_captured', 'pay_DUP2')],
            },
          ]);
        return undefined;
      },
    });
    renderRoute('/founder/wallet');
    const orders = await screen.findByRole('region', { name: 'Payments and receipts' });
    expect(
      await within(orders).findByText(/An extra payment of ₹1,000: refund in progress/),
    ).toBeInTheDocument();
    expect(
      within(orders).getByText(
        'An extra payment of ₹1,000: not charged, returned by Razorpay automatically.',
      ),
    ).toBeInTheDocument();
  });

  it('a payment confirmed on an already-paid order is shown as not credited', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p) => {
        if (p === '/wallet') return ok(wallet());
        if (p === '/wallet/transactions' || p === '/payments/orders') return list([]);
        if (p === '/wallet/topups' && m === 'POST') return ok(checkout, 201);
        if (p === `/payments/orders/${ORDER}/mock-pay`) return ok(signed);
        if (p === `/payments/orders/${ORDER}/confirm`)
          return ok({ ...order('paid'), duplicatePayments: [dup('refund_due')] });
        return undefined;
      },
    });
    renderRoute('/founder/wallet');
    const add = await screen.findByRole('region', { name: 'Add Berry' });
    await userEvent.click(within(add).getByRole('button', { name: '1,000' }));
    await userEvent.click(within(add).getByRole('button', { name: 'Add Berry' }));
    await userEvent.click(
      await within(add).findByRole('button', { name: 'Complete test payment' }),
    );
    const paid = await within(add).findByRole('alert');
    expect(paid).toHaveTextContent('1,000 Berry added to your wallet');
    expect(paid).toHaveTextContent('A second payment of ₹1,000: refund in progress');
    expect(paid).toHaveTextContent('the extra one isn’t credited');
  });
});

describe('Razorpay Checkout in the top-up flow (stubbed window.Razorpay)', () => {
  interface Opened {
    options: {
      order_id: string;
      handler: (r: {
        razorpay_payment_id: string;
        razorpay_order_id: string;
        razorpay_signature: string;
      }) => void;
      modal: { ondismiss: () => void };
    };
    failed?: (r: { error?: { description?: string } }) => void;
  }

  function stubCheckoutJs(): Opened[] {
    const opened: Opened[] = [];
    vi.stubGlobal(
      'Razorpay',
      class {
        constructor(options: Opened['options']) {
          opened.push({ options });
        }
        on(_event: string, cb: Opened['failed']) {
          const last = opened[opened.length - 1];
          if (last) last.failed = cb;
        }
        open() {}
      },
    );
    return opened;
  }

  function founderWithCheckout(calls: Array<{ path: string; body: unknown; key?: string }>) {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p, body, headers) => {
        calls.push({ path: p, body, key: headers['Idempotency-Key'] });
        if (p === '/wallet') return ok(wallet());
        if (p === '/wallet/transactions' || p === '/payments/orders') return list([]);
        if (p === '/wallet/topups' && m === 'POST') return ok({ ...checkout, mock: false }, 201);
        if (p === `/payments/orders/${ORDER}/confirm`) return ok(order('paid'));
        return undefined;
      },
    });
  }

  async function startTopup() {
    renderRoute('/founder/wallet');
    const add = await screen.findByRole('region', { name: 'Add Berry' });
    await userEvent.click(within(add).getByRole('button', { name: '1,000' }));
    await userEvent.click(within(add).getByRole('button', { name: 'Add Berry' }));
    expect(
      await within(add).findByText('Complete the payment in the Razorpay window.'),
    ).toBeInTheDocument();
    return add;
  }

  it('confirms with exactly the ids and signature from the Checkout handler', async () => {
    const opened = stubCheckoutJs();
    const calls: Array<{ path: string; body: unknown; key?: string }> = [];
    founderWithCheckout(calls);
    const add = await startTopup();
    expect(opened).toHaveLength(1);
    expect(opened[0]?.options.order_id).toBe('order_mock_1');
    act(() =>
      opened[0]?.options.handler({
        razorpay_payment_id: 'pay_REAL1',
        razorpay_order_id: 'order_mock_1',
        razorpay_signature: 'f00d',
      }),
    );
    expect(await within(add).findByText('1,000 Berry added to your wallet')).toBeInTheDocument();
    expect(calls.find((c) => c.path.endsWith('/confirm'))?.body).toEqual({
      razorpayOrderId: 'order_mock_1',
      razorpayPaymentId: 'pay_REAL1',
      razorpaySignature: 'f00d',
    });
    // Checkout mode never calls the test-double route.
    expect(calls.some((c) => c.path.endsWith('/mock-pay'))).toBe(false);
  });

  it('a failed attempt then closing the window charges nothing and can resume with the same key', async () => {
    const opened = stubCheckoutJs();
    const calls: Array<{ path: string; body: unknown; key?: string }> = [];
    founderWithCheckout(calls);
    const add = await startTopup();
    act(() => {
      opened[0]?.failed?.({ error: { description: 'Your bank declined this payment.' } });
      opened[0]?.options.modal.ondismiss();
    });
    const notice = await within(add).findByRole('alert');
    expect(notice).toHaveTextContent('Payment not completed');
    expect(notice).toHaveTextContent(
      'Your bank declined this payment. Nothing was charged for 1,000 Berry.',
    );
    expect(calls.some((c) => c.path.endsWith('/confirm'))).toBe(false);

    await userEvent.click(within(add).getByRole('button', { name: 'Resume payment' }));
    await waitFor(() => expect(opened).toHaveLength(2));
    const topups = calls.filter((c) => c.path === '/wallet/topups');
    expect(topups).toHaveLength(2);
    expect(topups[1]?.key).toBe(topups[0]?.key);
  });
});

describe('payout verification', () => {
  const pending = (overrides: Partial<PayoutAccountView> = {}): PayoutAccountView => ({
    type: 'bank_account',
    status: 'pending_verification',
    display: 'Bank account ••••6789',
    ifsc: 'HDFC0001234',
    holderName: 'Asha Rao',
    registeredName: null,
    createdAt: '2026-11-28T09:00:00.000Z',
    verifiedAt: null,
    verificationCheckedAt: '2026-11-28T09:00:05.000Z',
    canRecheck: true,
    ...overrides,
  });

  type Answer = { status: number; body?: unknown } | undefined;

  function contributor(routes: (m: string, p: string, body: unknown) => Answer) {
    installFakeApi({
      user: demoUser(['candidate']),
      routes: (m, p, body) => {
        const answer = routes(m, p, body);
        if (answer) return answer;
        if (p === '/wallet') return ok(wallet({ earnings: 750, available: 750 }));
        if (p === '/wallet/transactions') return list([]);
        if (p === '/wallet/withdrawals') return ok([]);
        return undefined;
      },
    });
  }

  it('shows when RazorpayX last checked, explains test mode and re-checks on request', async () => {
    let account = pending();
    const posts: unknown[] = [];
    contributor((m, p, body) => {
      if (p === '/payouts/account' && m === 'GET') return ok(account);
      if (p === '/payouts/account/recheck' && m === 'POST') {
        posts.push(body);
        account = {
          ...account,
          status: 'verified',
          verifiedAt: '2026-11-28T10:00:00.000Z',
          registeredName: 'ASHA RAO',
          verificationCheckedAt: '2026-11-28T10:00:00.000Z',
          canRecheck: false,
        };
        return ok(account);
      }
      return undefined;
    });
    renderRoute('/candidate/wallet');
    const payout = await screen.findByRole('region', { name: 'Payout details' });
    expect(await within(payout).findByText('Being verified')).toBeInTheDocument();
    expect(payout).toHaveTextContent(/Last checked with RazorpayX: .*2026/);
    expect(payout).toHaveTextContent(/RazorpayX test mode\) payout details can’t be verified/);

    await userEvent.click(within(payout).getByRole('button', { name: 'Re-check' }));
    expect(await within(payout).findByText('Verified')).toBeInTheDocument();
    expect(posts).toEqual([{}]);
    expect(payout).toHaveTextContent('bank name: ASHA RAO');
    expect(within(payout).queryByRole('button', { name: 'Re-check' })).not.toBeInTheDocument();
  });

  it('says so when the details are still pending after a re-check', async () => {
    let account = pending({ verificationCheckedAt: null });
    contributor((m, p) => {
      if (p === '/payouts/account' && m === 'GET') return ok(account);
      if (p === '/payouts/account/recheck' && m === 'POST') {
        account = { ...account, verificationCheckedAt: '2026-11-28T10:15:00.000Z' };
        return ok(account);
      }
      return undefined;
    });
    renderRoute('/candidate/wallet');
    const payout = await screen.findByRole('region', { name: 'Payout details' });
    expect(await within(payout).findByText(/Not checked with RazorpayX yet/)).toBeInTheDocument();
    await userEvent.click(within(payout).getByRole('button', { name: 'Re-check' }));
    expect(await within(payout).findByRole('status')).toHaveTextContent(
      /Still being verified\. We asked RazorpayX again/,
    );
    expect(within(payout).getByText('Being verified')).toBeInTheDocument();
  });

  it('offers no re-check when the server says it cannot help', async () => {
    contributor((m, p) => {
      if (p === '/payouts/account' && m === 'GET') return ok(pending({ canRecheck: false }));
      return undefined;
    });
    renderRoute('/candidate/wallet');
    const payout = await screen.findByRole('region', { name: 'Payout details' });
    expect(await within(payout).findByText('Being verified')).toBeInTheDocument();
    expect(within(payout).queryByRole('button', { name: 'Re-check' })).not.toBeInTheDocument();
  });

  it('shows the reason when the re-check is refused (payouts off)', async () => {
    contributor((m, p) => {
      if (p === '/payouts/account' && m === 'GET') return ok(pending());
      if (p === '/payouts/account/recheck' && m === 'POST')
        return fail(503, 'SERVICE_UNAVAILABLE', 'Payouts are not available right now.');
      return undefined;
    });
    renderRoute('/candidate/wallet');
    const payout = await screen.findByRole('region', { name: 'Payout details' });
    await userEvent.click(await within(payout).findByRole('button', { name: 'Re-check' }));
    const alert = await within(payout).findByRole('alert');
    expect(alert).toHaveTextContent('Could not re-check the payout details');
    expect(alert).toHaveTextContent('Payouts are not available right now.');
  });
});

describe('withdrawal states', () => {
  const verified: PayoutAccountView = {
    type: 'vpa',
    status: 'verified',
    display: 'UPI as•••@okaxis',
    ifsc: null,
    holderName: 'Asha Rao',
    registeredName: 'ASHA RAO',
    createdAt: '2026-11-01T09:00:00.000Z',
    verifiedAt: '2026-11-01T09:05:00.000Z',
    verificationCheckedAt: '2026-11-01T09:05:00.000Z',
    canRecheck: false,
  };

  it('a 503 reads as "not available right now" and keeps the Berry in the wallet', async () => {
    let walletReads = 0;
    const posts: Array<{ body: unknown; key?: string }> = [];
    installFakeApi({
      user: demoUser(['candidate']),
      routes: (m, p, body, headers) => {
        if (p === '/wallet') {
          walletReads += 1;
          // Only this test's fake server has withdrawals switched on; the real default is off.
          return ok(
            wallet({ earnings: 750, available: 750, withdrawable: 750, withdrawalsEnabled: true }),
          );
        }
        if (p === '/wallet/transactions') return list([]);
        if (p === '/wallet/withdrawals' && m === 'GET') return ok([]);
        if (p === '/payouts/account') return ok(verified);
        if (p === '/wallet/withdrawals' && m === 'POST') {
          posts.push({ body, key: headers['Idempotency-Key'] });
          return fail(
            503,
            'SERVICE_UNAVAILABLE',
            'Withdrawals are not available right now. Your Berry stays in your wallet.',
          );
        }
        return undefined;
      },
    });
    renderRoute('/candidate/wallet');
    const section = await screen.findByRole('region', { name: 'Withdrawals' });
    await userEvent.type(await within(section).findByLabelText(/Berry to withdraw/), '500');
    await userEvent.type(within(section).getByLabelText(/Your CoFoundry password/), 'pw-secret');
    const readsBefore = walletReads;
    await userEvent.click(within(section).getByRole('button', { name: 'Withdraw' }));

    const alert = await within(section).findByRole('alert');
    expect(alert).toHaveTextContent('Withdrawals are not available right now');
    expect(alert).toHaveTextContent('Nothing was taken from your earnings');
    expect(section).not.toHaveTextContent('Could not start the withdrawal');
    expect(posts).toHaveLength(1);
    expect(posts[0]?.body).toEqual({ amountBerry: 500, password: 'pw-secret' });
    expect(posts[0]?.key).toMatch(/[0-9a-f-]{36}/);
    // The balances are re-read from the server.
    await waitFor(() => expect(walletReads).toBeGreaterThan(readsBefore));
  });

  it('a payout the bank sent back shows as returned, with the Berry back', async () => {
    const now = new Date().toISOString();
    installFakeApi({
      user: demoUser(['candidate']),
      routes: (_m, p) => {
        if (p === '/wallet') return ok(wallet({ earnings: 750, available: 750 }));
        if (p === '/wallet/transactions') return list([]);
        if (p === '/payouts/account') return ok(verified);
        if (p === '/wallet/withdrawals')
          return ok([
            {
              id: 'w1',
              amountBerry: 300,
              status: 'reversed',
              createdAt: now,
              updatedAt: now,
              failureReason: 'The bank returned the payout. Your Berry is back.',
            },
            {
              id: 'w2',
              amountBerry: 200,
              status: 'processed',
              createdAt: now,
              updatedAt: now,
              failureReason: null,
            },
          ]);
        return undefined;
      },
    });
    renderRoute('/candidate/wallet');
    const section = await screen.findByRole('region', { name: 'Withdrawals' });
    expect(within(section).getByText('Withdrawals are not available yet')).toBeInTheDocument();
    expect(
      await within(section).findByText('Returned by the bank — Berry back'),
    ).toBeInTheDocument();
    expect(
      within(section).getByText('The bank returned the payout. Your Berry is back.'),
    ).toBeInTheDocument();
    expect(within(section).getByText('Paid out')).toBeInTheDocument();
    expect(section).toHaveTextContent(/A bank can still return a payout marked “Paid out”/);
  });
});
