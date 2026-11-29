import { describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type {
  AdminPaymentOrderView,
  AdminPayoutAccountView,
  AdminPlanView,
  AdminUserView,
  AdminWithdrawalView,
  PlanView,
  ReconciliationData,
  UserRole,
} from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const fail = (
  status: number,
  code: string,
  message: string,
  fieldErrors?: Record<string, string[]>,
) => ({
  status,
  body: { error: { code, message, ...(fieldErrors ? { fieldErrors } : {}) }, requestId: 'r' },
});
const ADMIN_ID = '9'.repeat(24);
const USER = '3'.repeat(24);
const ORDER = 'e'.repeat(24);
const IID = '4'.repeat(24);
const now = new Date().toISOString();
const admin = (roles: UserRole[] = ['admin']) => demoUser(roles, { id: ADMIN_ID });

const person = (over: Partial<AdminUserView> = {}): AdminUserView => ({
  id: USER,
  email: 'asha@example.com',
  displayName: 'Asha',
  roles: ['candidate'],
  status: 'active',
  accountMode: 'pilot',
  emailVerifiedAt: null,
  mfaEnabled: true,
  createdAt: null,
  lastLoginAt: null,
  ...over,
});

const recon = (over: Partial<ReconciliationData> = {}): ReconciliationData => ({
  ledger: {
    ok: true,
    mismatches: [],
    sumOfBalances: 0,
    negativeUserAccounts: 0,
    checkedAt: now,
  },
  payments: { orders: {}, ordersWithExtraPayments: 0, duplicatePayments: {} },
  adjustmentMaxBerry: 10_000,
  adjustments: {
    lastDay: { count: 0, berry: 0 },
    lastWeek: { count: 0, berry: 0 },
    dailyMaxBerry: 25_000,
  },
  ...over,
});

const order = (over: Partial<AdminPaymentOrderView> = {}): AdminPaymentOrderView => ({
  id: ORDER,
  purpose: 'berry_topup',
  status: 'paid',
  amountInr: 499,
  amountPaise: 49_900,
  berry: 499,
  description: '499 Berry',
  receiptNumber: 'CF-202611-EEEEEEEE',
  providerOrderId: 'order_1',
  providerPaymentId: 'pay_FIRST1234',
  failureReason: null,
  createdAt: now,
  paidAt: now,
  refundedAt: null,
  refundable: false,
  userId: USER,
  extraPaymentIds: [],
  duplicatePayments: [],
  ...over,
});

async function lookUp() {
  renderRoute('/admin/users');
  await userEvent.type(await screen.findByLabelText(/Email or user id/), 'asha@example.com');
  await userEvent.click(screen.getByRole('button', { name: 'Look up' }));
  return screen.findByRole('region', { name: /Asha/ });
}

async function fillReset(form: HTMLElement, ticket: string, reason: string) {
  await userEvent.click(within(form).getByLabelText(/I completed the identity check/));
  await userEvent.type(within(form).getByLabelText(/Support ticket/), ticket);
  await userEvent.type(within(form).getByLabelText(/^Reason/), reason);
}

describe('admin two-step verification reset', () => {
  it('requires the identity check, a ticket id and a reason, then resets and refreshes the user', async () => {
    let current = person();
    const bodies: unknown[] = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/users') return ok([current]);
        if (p === `/admin/users/${USER}/mfa/reset` && m === 'POST') {
          bodies.push(body);
          current = { ...current, mfaEnabled: false };
          return ok(current);
        }
        return undefined;
      },
    });
    const card = await lookUp();
    await userEvent.click(
      within(card).getByRole('button', { name: 'Reset two-step verification…' }),
    );
    const form = within(card).getByRole('form', { name: /Reset two-step verification for Asha/ });
    expect(within(form).getByRole('heading', { name: /for Asha/ })).toHaveFocus();
    expect(form).toHaveTextContent('signs Asha out on every device');

    await userEvent.click(
      within(form).getByRole('button', { name: 'Reset two-step verification' }),
    );
    expect(within(form).getByText(/Confirm that the identity check/)).toBeInTheDocument();
    expect(within(form).getByText(/Enter the support ticket id only/)).toBeInTheDocument();
    expect(within(form).getByText(/Write at least 3 characters/)).toBeInTheDocument();

    // A ticket field is for the id only: an email address (personal data) is refused.
    await fillReset(form, 'asha@example.com', '  Lost phone and recovery codes  ');
    await userEvent.click(
      within(form).getByRole('button', { name: 'Reset two-step verification' }),
    );
    expect(within(form).getByText(/Enter the support ticket id only/)).toBeInTheDocument();
    expect(bodies).toHaveLength(0);

    await userEvent.clear(within(form).getByLabelText(/Support ticket/));
    await userEvent.type(within(form).getByLabelText(/Support ticket/), 'TICKET-123');
    await userEvent.click(
      within(form).getByRole('button', { name: 'Reset two-step verification' }),
    );
    expect(await within(card).findByText('Two-step verification was reset')).toBeInTheDocument();
    expect(bodies[0]).toEqual({
      reason: 'Lost phone and recovery codes',
      supportReference: 'TICKET-123',
    });
    // The looked-up user is replaced by the server's answer.
    expect(within(card).getByText('Off')).toBeInTheDocument();
  });

  it('is not offered when two-step verification is off or on the admin’s own account', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) => (p === '/admin/users' ? ok([person({ mfaEnabled: false })]) : undefined),
    });
    const off = await lookUp();
    expect(within(off).queryByRole('button', { name: /Reset two-step/ })).not.toBeInTheDocument();
  });

  it('never offers it on the admin’s own account', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) => (p === '/admin/users' ? ok([person({ id: ADMIN_ID })]) : undefined),
    });
    const own = await lookUp();
    expect(
      within(own).getByText(/can’t reset two-step verification on your own account/),
    ).toBeInTheDocument();
    expect(within(own).queryByRole('button', { name: /Reset two-step/ })).not.toBeInTheDocument();
  });

  it('re-reads the user on 409 and shows the server’s 403 and 422 messages', async () => {
    let current = person();
    let lookups = 0;
    let answer: ReturnType<typeof fail> = fail(
      422,
      'VALIDATION_FAILED',
      'Some fields are invalid.',
      { 'body.supportReference': ['String should match pattern.'] },
    );
    installFakeApi({
      user: admin(),
      routes: (m, p) => {
        if (p === '/admin/users') {
          lookups += 1;
          return ok([current]);
        }
        if (p === `/admin/users/${USER}/mfa/reset` && m === 'POST') return answer;
        return undefined;
      },
    });
    const card = await lookUp();
    await userEvent.click(
      within(card).getByRole('button', { name: 'Reset two-step verification…' }),
    );
    const form = within(card).getByRole('form', { name: /Reset two-step verification for Asha/ });
    await fillReset(form, 'ZD_88412', 'Lost phone');
    const submit = within(form).getByRole('button', { name: 'Reset two-step verification' });
    await userEvent.click(submit);
    expect(await within(form).findByText('String should match pattern.')).toBeInTheDocument();

    answer = fail(
      403,
      'FORBIDDEN',
      'Ask another administrator to reset your own two-step verification.',
    );
    await userEvent.click(submit);
    expect(
      await within(form).findByText(/Ask another administrator to reset your own/),
    ).toBeInTheDocument();

    answer = fail(409, 'INVALID_STATE', 'Two-step verification is not on for this account.');
    current = { ...current, mfaEnabled: false };
    await userEvent.click(submit);
    expect(
      await within(card).findByText('Two-step verification is already off'),
    ).toBeInTheDocument();
    await waitFor(() => expect(lookups).toBe(2));
    expect(within(card).getByText(/not on for this account/)).toBeInTheDocument();
  });
});

describe('admin founder plan', () => {
  const plan: PlanView = {
    plan: 'subscribed',
    freeQuota: 3,
    freeUsed: 3,
    freeRemaining: 0,
    subscription: {
      status: 'active',
      currentPeriodStart: now,
      currentPeriodEnd: now,
      renewsManually: true,
      daysLeft: 20,
    },
    periodQuota: 10,
    periodUsed: 3,
    remainingRequests: 7,
    canRequestInterview: true,
    priceInr: 499,
    periodDays: 30,
    benefits: [],
  };
  const view: AdminPlanView = {
    userId: USER,
    displayName: 'Asha',
    email: 'asha@example.com',
    plan,
    appliedOrderIds: [ORDER],
    grants: [
      {
        id: 'g1',
        days: 7,
        byUserId: '7'.repeat(24),
        at: now,
        reason: 'Payment outage',
        periodEnd: now,
      },
    ],
    usage: [{ interviewId: IID, source: 'subscription', at: now, periodStart: now }],
  };

  it('shows allowance, period, grants and usage, extends with an Idempotency-Key and returns a request', async () => {
    const extends_: Array<{ body: unknown; key: string | undefined }> = [];
    const returns: unknown[] = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body, headers) => {
        if (p === '/admin/users') return ok([person({ roles: ['founder'], mfaEnabled: false })]);
        if (p === `/admin/billing/founders/${USER}/plan`) return ok(view);
        if (p === `/admin/billing/founders/${USER}/subscription/extend` && m === 'POST') {
          extends_.push({ body, key: headers['Idempotency-Key'] });
          return ok(view);
        }
        if (
          p === `/admin/billing/founders/${USER}/interview-requests/${IID}/return` &&
          m === 'POST'
        ) {
          returns.push(body);
          return ok({ ...view, plan: { ...plan, remainingRequests: 8 } });
        }
        return undefined;
      },
    });
    const card = await lookUp();
    expect(await within(card).findByText('7 interview requests left')).toBeInTheDocument();
    expect(within(card).getByText('3 of 10')).toBeInTheDocument();
    expect(within(card).getByRole('table', { name: 'Extensions granted' })).toHaveTextContent(
      'Payment outage',
    );
    expect(
      within(card).getByRole('table', { name: 'Recent interview requests charged' }),
    ).toHaveTextContent('Paid period');

    const extend = within(card).getByRole('form', { name: 'Extend the founder plan' });
    await userEvent.type(within(extend).getByLabelText(/Days to add/), '400');
    await userEvent.type(within(extend).getByLabelText(/Reason/), 'Payment outage on 1 Dec');
    await userEvent.click(within(extend).getByRole('button', { name: 'Extend plan' }));
    expect(within(extend).getByText(/from 1 to 366/)).toBeInTheDocument();
    expect(extends_).toHaveLength(0);
    await userEvent.clear(within(extend).getByLabelText(/Days to add/));
    await userEvent.type(within(extend).getByLabelText(/Days to add/), '30');
    await userEvent.click(within(extend).getByRole('button', { name: 'Extend plan' }));
    expect(await within(extend).findByText('Plan extended')).toBeInTheDocument();
    expect(extends_[0]?.body).toEqual({ days: 30, reason: 'Payment outage on 1 Dec' });
    expect(extends_[0]?.key).toMatch(/[0-9a-f-]{36}/);

    const giveBack = within(card).getByRole('form', { name: 'Return an interview request' });
    await userEvent.type(within(giveBack).getByLabelText(/Reason/), 'Invitation could not run');
    await userEvent.click(within(giveBack).getByRole('button', { name: 'Return request' }));
    expect(await within(giveBack).findByText('Interview request returned')).toBeInTheDocument();
    expect(returns[0]).toEqual({ reason: 'Invitation could not run' });
  });
});

describe('admin payments console', () => {
  it('uses the server’s adjustment cap, shows the 422 amount message and says the user is emailed', async () => {
    const posts: unknown[] = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/payments/reconciliation') {
          return ok(
            recon({
              payments: {
                orders: {},
                ordersWithExtraPayments: 1,
                duplicatePayments: { refund_failed: 1, refunded: 2 },
              },
            }),
          );
        }
        if (p === '/admin/payments/reconcile-now' && m === 'POST') {
          return ok({ checked: 4, paid: 1, expired: 0, refundsSettled: 2 });
        }
        if (p === '/admin/wallet/adjustments' && m === 'POST') {
          posts.push(body);
          return fail(422, 'VALIDATION_FAILED', 'Some fields are invalid.', {
            'body.amountBerry': ['Use at most 10000 Berry per adjustment (in either direction).'],
          });
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    const reconCard = await screen.findByRole('region', { name: 'Reconciliation' });
    expect(await within(reconCard).findByText('Ledger OK')).toBeInTheDocument();
    expect(
      within(reconCard).getByText('Refund failed — needs an administrator'),
    ).toBeInTheDocument();
    expect(reconCard).toHaveTextContent('largest adjustment 🍓 10,000 Berry');
    await userEvent.click(
      within(reconCard).getByRole('button', { name: 'Run reconciliation now' }),
    );
    expect(await within(reconCard).findByText(/2 refunds settled/)).toBeInTheDocument();

    const form = screen.getByRole('region', { name: 'Adjust Berry' });
    expect(form).toHaveTextContent('The user is emailed about every adjustment');
    expect(within(form).getByText(/At most 🍓 10,000 Berry per adjustment/)).toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText(/User id/), USER);
    await userEvent.type(within(form).getByLabelText(/Amount/), '20000');
    await userEvent.type(within(form).getByLabelText(/Reason/), 'Goodwill credit');
    await userEvent.click(within(form).getByRole('button', { name: 'Post adjustment' }));
    expect(within(form).getByText(/at most 10,000 in either direction/)).toBeInTheDocument();
    expect(posts).toHaveLength(0);

    await userEvent.clear(within(form).getByLabelText(/Amount/));
    await userEvent.type(within(form).getByLabelText(/Amount/), '5000');
    await userEvent.click(within(form).getByRole('button', { name: 'Post adjustment' }));
    expect(
      await within(form).findByText(
        'Use at most 10000 Berry per adjustment (in either direction).',
      ),
    ).toBeInTheDocument();
  });

  it('highlights recent ledger adjustments in the reconciliation summary', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) =>
        p === '/admin/payments/reconciliation'
          ? ok(
              recon({
                adjustments: {
                  lastDay: { count: 2, berry: 1500 },
                  lastWeek: { count: 5, berry: 4200 },
                  dailyMaxBerry: 25_000,
                },
              }),
            )
          : undefined,
    });
    renderRoute('/admin/payments');
    const reconCard = await screen.findByRole('region', { name: 'Reconciliation' });
    expect(await within(reconCard).findByText('Review recent adjustments')).toBeInTheDocument();
    expect(within(reconCard).getByText('Last 24 hours').parentElement).toHaveTextContent(
      '2 · 🍓 1,500 Berry',
    );
    expect(within(reconCard).getByText('Last 7 days').parentElement).toHaveTextContent(
      '5 · 🍓 4,200 Berry',
    );
    expect(reconCard).toHaveTextContent('🍓 25,000 Berry');
  });

  it('shows no review flag when nothing was adjusted in the last day', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) => (p === '/admin/payments/reconciliation' ? ok(recon()) : undefined),
    });
    renderRoute('/admin/payments');
    const reconCard = await screen.findByRole('region', { name: 'Reconciliation' });
    expect(await within(reconCard).findByText('Ledger OK')).toBeInTheDocument();
    expect(within(reconCard).queryByText('Review recent adjustments')).not.toBeInTheDocument();
  });

  it('explains that refunding a plan payment ends the period it bought', async () => {
    const refunds: unknown[] = [];
    const planOrder = order({ purpose: 'subscription', berry: null, description: 'Founder plan' });
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === `/admin/payments/orders/${ORDER}`) return ok(planOrder);
        if (p === `/admin/payments/orders/${ORDER}/refund` && m === 'POST') {
          refunds.push(body);
          return ok({ ...planOrder, status: 'refund_pending' });
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    const card = await screen.findByRole('region', { name: 'Refund a payment' });
    await userEvent.type(within(card).getByLabelText(/Payment order id/), ORDER);
    await userEvent.click(within(card).getByRole('button', { name: 'Look up order' }));
    expect(await within(card).findByText(/ends the period this order bought/)).toBeInTheDocument();
    await userEvent.type(within(card).getByLabelText(/Reason/), 'Charged in error');
    await userEvent.click(within(card).getByRole('button', { name: 'Refund ₹499' }));
    expect(
      await within(card).findByText('Refund started — Razorpay is processing it'),
    ).toBeInTheDocument();
    expect(refunds[0]).toEqual({ reason: 'Charged in error' });
  });

  it('lists failed duplicate refunds first, keeps the row after a 502 and retries', async () => {
    const dup = (status: 'refund_failed' | 'refund_pending') =>
      order({
        extraPaymentIds: ['pay_DUP123456'],
        duplicatePayments: [
          { paymentId: 'pay_DUP123456', amountInr: 499, status, detectedAt: now, refundedAt: null },
        ],
      });
    let attempts = 0;
    const bodies: unknown[] = [];
    const { fetchFn } = installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/payments/duplicates') return ok([dup('refund_failed')]);
        if (p === `/admin/payments/orders/${ORDER}` && m === 'GET') {
          return ok(dup(attempts < 2 ? 'refund_failed' : 'refund_pending'));
        }
        if (
          p === `/admin/payments/orders/${ORDER}/extra-payments/pay_DUP123456/refund` &&
          m === 'POST'
        ) {
          attempts += 1;
          bodies.push(body);
          return attempts === 1
            ? fail(
                502,
                'UPSTREAM_FAILED',
                'Razorpay refused the refund. Check the payment in the Razorpay dashboard and try again later.',
              )
            : ok(dup('refund_pending'));
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    const card = await screen.findByRole('region', { name: 'Duplicate payments' });
    expect(await within(card).findByText('pay_DUP123456')).toBeInTheDocument();
    expect(
      fetchFn.mock.calls.some(([url]) =>
        String(url).includes('/admin/payments/duplicates?status=refund_failed'),
      ),
    ).toBe(true);

    await userEvent.click(
      within(card).getByRole('button', { name: 'Refund duplicate payment pay_DUP123456' }),
    );
    const form = within(card).getByRole('form', { name: /Refund duplicate payment pay_DUP123456/ });
    await userEvent.type(within(form).getByLabelText(/Reason/), 'Customer charged twice');
    await userEvent.click(within(form).getByRole('button', { name: 'Refund ₹499' }));
    expect(await within(card).findByText('The refund did not go through')).toBeInTheDocument();
    expect(card).toHaveTextContent('Check the payment in the Razorpay dashboard');
    expect(card).toHaveTextContent('Nothing was refunded and nobody was emailed.');
    expect(
      await within(card).findByText(/pay_DUP123456 is in “Refund failed”, where you can try again/),
    ).toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: 'Show Refund failed' })).toBeNull();
    expect(form).toHaveTextContent('Not refunded');
    expect(within(form).getByLabelText(/Reason/)).toHaveValue('Customer charged twice');
    expect(within(card).getByText('Refund failed — needs an administrator')).toBeInTheDocument();

    await userEvent.click(within(form).getByRole('button', { name: 'Refund ₹499' }));
    expect(
      await within(card).findByText(/started — Razorpay is processing it/),
    ).toBeInTheDocument();
    expect(within(card).queryByText('The refund did not go through')).toBeNull();
    expect(bodies).toEqual([
      { reason: 'Customer charged twice' },
      { reason: 'Customer charged twice' },
    ]);
  });

  // --- a 502 on a duplicate refund started from another filter ---------------------------------
  const dupOrder = (status: 'flagged' | 'refund_failed' | 'refund_pending') =>
    order({
      extraPaymentIds: ['pay_DUP123456'],
      duplicatePayments: [
        { paymentId: 'pay_DUP123456', amountInr: 499, status, detectedAt: now, refundedAt: null },
      ],
    });

  /** The server's duplicates list: only orders with a payment in the requested state. */
  function duplicatesServer(answer: (attempt: number) => 'refused' | 'lookup_failed' | 'ok') {
    let current = dupOrder('flagged');
    const bodies: unknown[] = [];
    const fake = installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/payments/duplicates') {
          const url = String(fake.fetchFn.mock.calls.at(-1)?.[0] ?? '');
          const wanted = new URL(url, 'http://test').searchParams.get('status');
          const listed = current.duplicatePayments.some((d) => !wanted || d.status === wanted);
          return ok(listed ? [current] : []);
        }
        if (p === `/admin/payments/orders/${ORDER}` && m === 'GET') return ok(current);
        if (
          p === `/admin/payments/orders/${ORDER}/extra-payments/pay_DUP123456/refund` &&
          m === 'POST'
        ) {
          bodies.push(body);
          const outcome = answer(bodies.length);
          if (outcome === 'lookup_failed') {
            return fail(502, 'UPSTREAM_FAILED', 'The payment provider is unavailable. Try again.');
          }
          if (outcome === 'refused') {
            current = dupOrder('refund_failed');
            return fail(
              502,
              'UPSTREAM_FAILED',
              'Razorpay refused the refund. Check the payment in the Razorpay dashboard and try again later.',
            );
          }
          current = dupOrder('refund_pending');
          return ok(current);
        }
        return undefined;
      },
    });
    return { fake, bodies };
  }

  async function refundFromFlagged() {
    renderRoute('/admin/payments');
    const card = await screen.findByRole('region', { name: 'Duplicate payments' });
    await userEvent.selectOptions(within(card).getByLabelText('Show'), 'flagged');
    await userEvent.click(
      await within(card).findByRole('button', { name: 'Refund duplicate payment pay_DUP123456' }),
    );
    const form = within(card).getByRole('form', { name: /Refund duplicate payment pay_DUP123456/ });
    await userEvent.type(within(form).getByLabelText(/Reason/), 'Customer charged twice');
    await userEvent.click(within(form).getByRole('button', { name: 'Refund ₹499' }));
    return card;
  }

  it('keeps a refused duplicate refund visible after the payment leaves the flagged filter', async () => {
    const { fake, bodies } = duplicatesServer((n) => (n === 1 ? 'refused' : 'ok'));
    const card = await refundFromFlagged();

    expect(await within(card).findByText('The refund did not go through')).toBeInTheDocument();
    // The refetched flagged list no longer holds the payment: the note stays above the list.
    expect(
      await within(card).findByText('No duplicate payments in this state.'),
    ).toBeInTheDocument();
    expect(card).toHaveTextContent('Razorpay refused the refund.');
    expect(card).toHaveTextContent('Nothing was refunded and nobody was emailed.');
    expect(
      await within(card).findByText(/pay_DUP123456 is in “Refund failed”, where you can try again/),
    ).toBeInTheDocument();

    await userEvent.click(within(card).getByRole('button', { name: 'Show Refund failed' }));
    expect(within(card).getByLabelText('Show')).toHaveValue('refund_failed');
    const form = await within(card).findByRole('form', {
      name: /Refund duplicate payment pay_DUP123456/,
    });
    expect(within(form).getByLabelText(/Reason/)).toHaveValue('Customer charged twice');
    expect(
      fake.fetchFn.mock.calls.some(([url]) =>
        String(url).includes('/admin/payments/duplicates?status=refund_failed'),
      ),
    ).toBe(true);
    await userEvent.click(within(form).getByRole('button', { name: 'Refund ₹499' }));
    expect(
      await within(card).findByText(/started — Razorpay is processing it/),
    ).toBeInTheDocument();
    expect(bodies).toEqual([
      { reason: 'Customer charged twice' },
      { reason: 'Customer charged twice' },
    ]);
  });

  it('does not claim “Refund failed” when only the payment lookup failed', async () => {
    const { bodies } = duplicatesServer(() => 'lookup_failed');
    const card = await refundFromFlagged();

    expect(await within(card).findByText('The refund did not go through')).toBeInTheDocument();
    expect(card).toHaveTextContent('The payment provider is unavailable. Try again.');
    expect(
      await within(card).findByText(
        /pay_DUP123456 is “Flagged before tracking — needs review”; you can try again/,
      ),
    ).toBeInTheDocument();
    expect(card).not.toHaveTextContent('is in “Refund failed”');
    expect(within(card).queryByRole('button', { name: 'Show Refund failed' })).toBeNull();
    const form = within(card).getByRole('form', { name: /Refund duplicate payment pay_DUP123456/ });
    expect(within(form).getByLabelText(/Reason/)).toHaveValue('Customer charged twice');
    expect(bodies).toHaveLength(1);
  });

  it('shows the withdrawals queue and payout details with their re-check and mark-failed actions', async () => {
    const w = (over: Partial<AdminWithdrawalView> = {}): AdminWithdrawalView => ({
      id: 'a'.repeat(24),
      amountBerry: 1500,
      status: 'processing',
      createdAt: now,
      updatedAt: now,
      failureReason: null,
      userId: USER,
      accountType: 'vpa',
      payoutId: null,
      referenceId: `cfw_${'a'.repeat(24)}`,
      payoutAttempts: 2,
      needsReview: true,
      checkedAt: null,
      processedAt: null,
      ...over,
    });
    const sent = w({
      id: 'b'.repeat(24),
      referenceId: `cfw_${'b'.repeat(24)}`,
      needsReview: false,
      payoutId: 'pout_1',
    });
    const account: AdminPayoutAccountView = {
      type: 'vpa',
      status: 'pending_verification',
      display: 'as•••@okaxis',
      ifsc: null,
      holderName: 'Asha Rao',
      registeredName: null,
      createdAt: now,
      verifiedAt: null,
      verificationCheckedAt: now,
      canRecheck: true,
      id: 'c'.repeat(24),
      userId: USER,
      active: true,
      fundAccountId: 'fa_1',
      validationId: 'fav_1',
      validationError: null,
      validationChecks: 3,
      replacedAt: null,
      removedAt: null,
    };
    const actions: Array<{ path: string; body: unknown }> = [];
    const { fetchFn } = installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/payouts/withdrawals') return ok([w(), sent]);
        if (p === '/admin/payouts/accounts') return ok([account]);
        if (m === 'POST' && p === `/admin/payouts/withdrawals/${'a'.repeat(24)}/fail`) {
          actions.push({ path: p, body });
          return ok(w({ status: 'failed', needsReview: false }));
        }
        if (m === 'POST' && p === `/admin/payouts/accounts/${USER}/recheck`) {
          actions.push({ path: p, body });
          return ok({ ...account, status: 'verified' });
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    const card = await screen.findByRole('region', { name: 'Withdrawals' });
    expect(card).toHaveTextContent('not available to users yet');
    const list = await within(card).findByRole('list', { name: 'Withdrawals' });
    const [first, second] = within(list).getAllByRole('listitem');
    expect(first).toHaveTextContent(`cfw_${'a'.repeat(24)}`);
    expect(first).toHaveTextContent('Needs review');
    expect(within(second!).queryByRole('button', { name: /Mark failed/ })).not.toBeInTheDocument();
    expect(within(second!).getByRole('button', { name: /Re-check/ })).toBeInTheDocument();

    await userEvent.click(within(first!).getByRole('button', { name: /Mark failed/ }));
    const failForm = within(first!).getByRole('form', { name: /Mark withdrawal .* failed/ });
    expect(failForm).toHaveTextContent('First search the RazorpayX dashboard');
    await userEvent.type(within(failForm).getByLabelText(/Reason/), 'No payout in RazorpayX');
    await userEvent.click(within(failForm).getByRole('button', { name: 'Mark failed' }));
    expect(await within(card).findByText(/Failed \(Berry returned\)\./)).toBeInTheDocument();
    expect(actions[0]?.body).toEqual({ reason: 'No payout in RazorpayX' });

    await userEvent.click(within(card).getByLabelText('Only those that need review'));
    await waitFor(() =>
      expect(fetchFn.mock.calls.some(([url]) => String(url).includes('needsReview=true'))).toBe(
        true,
      ),
    );

    const accounts = screen.getByRole('region', { name: 'Payout details' });
    expect(await within(accounts).findByText('as•••@okaxis')).toBeInTheDocument();
    await userEvent.click(
      within(accounts).getByRole('button', { name: 'Re-check the payout details of Asha Rao' }),
    );
    const recheck = within(accounts).getByRole('form', { name: /Re-check the payout details/ });
    await userEvent.type(within(recheck).getByLabelText(/Reason/), 'User asked again');
    await userEvent.click(within(recheck).getByRole('button', { name: 'Re-check' }));
    expect(await within(accounts).findByText('Asha Rao: Verified.')).toBeInTheDocument();
    expect(actions[1]).toEqual({
      path: `/admin/payouts/accounts/${USER}/recheck`,
      body: { reason: 'User asked again' },
    });
  });

  it('refreshes a stale withdrawal or payout-details row after a 409 and says why', async () => {
    const WID = 'a'.repeat(24);
    let settled = false;
    let verified = false;
    const withdrawal: AdminWithdrawalView = {
      id: WID,
      amountBerry: 1500,
      status: 'processing',
      createdAt: now,
      updatedAt: now,
      failureReason: null,
      userId: USER,
      accountType: 'vpa',
      payoutId: 'pout_1',
      referenceId: `cfw_${WID}`,
      payoutAttempts: 1,
      needsReview: false,
      checkedAt: null,
      processedAt: null,
    };
    const account: AdminPayoutAccountView = {
      type: 'vpa',
      status: 'pending_verification',
      display: 'as•••@okaxis',
      ifsc: null,
      holderName: 'Asha Rao',
      registeredName: null,
      createdAt: now,
      verifiedAt: null,
      verificationCheckedAt: now,
      canRecheck: true,
      id: 'c'.repeat(24),
      userId: USER,
      active: true,
      fundAccountId: 'fa_1',
      validationId: 'fav_1',
      validationError: null,
      validationChecks: 3,
      replacedAt: null,
      removedAt: null,
    };
    const lists = { withdrawals: 0, accounts: 0 };
    installFakeApi({
      user: admin(),
      routes: (m, p) => {
        // Both lists open on their default filters (processing; being verified).
        if (p === '/admin/payouts/withdrawals') {
          lists.withdrawals += 1;
          return ok(settled ? [] : [withdrawal]);
        }
        if (p === '/admin/payouts/accounts') {
          lists.accounts += 1;
          return ok(verified ? [] : [account]);
        }
        if (m === 'POST' && p === `/admin/payouts/withdrawals/${WID}/recheck`) {
          settled = true; // settled meanwhile by the webhook
          return fail(409, 'INVALID_STATE', 'This withdrawal is already settled.');
        }
        if (m === 'POST' && p === `/admin/payouts/accounts/${USER}/recheck`) {
          verified = true;
          return fail(
            409,
            'INVALID_STATE',
            'These payout details are not waiting for verification.',
          );
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    const card = await screen.findByRole('region', { name: 'Withdrawals' });
    await userEvent.click(
      await within(card).findByRole('button', { name: `Re-check withdrawal cfw_${WID}` }),
    );
    const form = within(card).getByRole('form', { name: /Re-check withdrawal/ });
    await userEvent.type(within(form).getByLabelText(/Reason/), 'User asked about it');
    await userEvent.click(within(form).getByRole('button', { name: 'Re-check' }));
    expect(
      await within(card).findByText(
        `Withdrawal cfw_${WID}: This withdrawal is already settled. The list now shows its current state.`,
      ),
    ).toBeInTheDocument();
    expect(await within(card).findByText('No withdrawals in this state.')).toBeInTheDocument();
    expect(lists.withdrawals).toBeGreaterThanOrEqual(2);

    const accounts = screen.getByRole('region', { name: 'Payout details' });
    await userEvent.click(
      await within(accounts).findByRole('button', {
        name: 'Re-check the payout details of Asha Rao',
      }),
    );
    const recheck = within(accounts).getByRole('form', { name: /Re-check the payout details/ });
    await userEvent.type(within(recheck).getByLabelText(/Reason/), 'User asked again');
    await userEvent.click(within(recheck).getByRole('button', { name: 'Re-check' }));
    expect(
      await within(accounts).findByText(
        'Asha Rao: These payout details are not waiting for verification. The list now shows their current state.',
      ),
    ).toBeInTheDocument();
    expect(
      await within(accounts).findByText('No payout details in this state.'),
    ).toBeInTheDocument();
    expect(lists.accounts).toBeGreaterThanOrEqual(2);
  });
});
