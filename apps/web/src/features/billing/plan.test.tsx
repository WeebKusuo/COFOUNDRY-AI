import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { PlanView } from '@cofoundry/shared';
import { renderRoute, renderWithProviders } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import { InterviewAllowance, SubscriptionRequiredAlert } from './InterviewAllowance';
import { ApiError } from '../../lib/api/client';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });

function plan(overrides: Partial<PlanView> = {}): PlanView {
  return {
    plan: 'free',
    freeQuota: 3,
    freeUsed: 1,
    freeRemaining: 2,
    subscription: {
      status: 'none',
      currentPeriodStart: null,
      currentPeriodEnd: null,
      renewsManually: true,
      daysLeft: 0,
    },
    periodQuota: null,
    periodUsed: 0,
    remainingRequests: 2,
    canRequestInterview: true,
    priceInr: 499,
    periodDays: 30,
    // What the server derives from its configuration (only what the paid plan adds).
    benefits: [
      'Unlimited interview requests after your 3 free requests',
      '30 days of access per payment, renewed manually (no automatic charges)',
    ],
    ...overrides,
  };
}

describe('plan page', () => {
  it('shows the free allowance, benefits and a subscribe button using the checkout', async () => {
    const calls: Array<{ path: string; key?: string }> = [];
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p, _b, headers) => {
        calls.push({ path: p, key: headers['Idempotency-Key'] });
        if (p === '/billing/plan') return ok(plan());
        if (p === '/billing/subscription/checkout' && m === 'POST') {
          return ok(
            {
              orderId: 'c'.repeat(24),
              provider: 'razorpay',
              keyId: 'rzp_test_mock',
              providerOrderId: 'order_mock_2',
              amountPaise: 49_900,
              currency: 'INR',
              name: 'CoFoundry AI',
              description: 'Founder plan',
              prefillEmail: 'founder@demo.cofoundry.test',
              prefillName: 'Rohan',
              mock: true,
            },
            201,
          );
        }
        return undefined;
      },
    });
    renderRoute('/founder/plan');
    expect(await screen.findByText('2 of 3 free interview requests left')).toBeInTheDocument();
    expect(screen.getByText('Not subscribed')).toBeInTheDocument();
    expect(
      screen.getByText('30 days of access per payment, renewed manually (no automatic charges)'),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Subscribe for ₹499' }));
    expect(
      await screen.findByRole('heading', { name: 'Test payment (no money moves)' }),
    ).toBeInTheDocument();
    expect(calls.find((c) => c.path === '/billing/subscription/checkout')?.key).toMatch(
      /[0-9a-f-]{36}/,
    );
  });

  it('shows an active subscription with its renewal date', async () => {
    const end = '2026-12-28T10:00:00.000Z';
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === '/billing/plan'
          ? ok(
              plan({
                plan: 'subscribed',
                freeUsed: 3,
                freeRemaining: 0,
                remainingRequests: null,
                subscription: {
                  status: 'active',
                  currentPeriodStart: '2026-11-28T10:00:00.000Z',
                  currentPeriodEnd: end,
                  renewsManually: true,
                  daysLeft: 30,
                },
              }),
            )
          : undefined,
    });
    renderRoute('/founder/plan');
    const sub = await screen.findByRole('region', { name: /Founder plan/ });
    expect(within(sub).getByText('Active')).toBeInTheDocument();
    expect(within(sub).getByText(/Active until/)).toHaveTextContent('30 days left');
    expect(within(sub).getByText(/Active until/)).toHaveTextContent('2026');
    expect(within(sub).getByRole('button', { name: 'Renew for ₹499' })).toBeInTheDocument();
    expect(
      screen.getByText('Unlimited interview requests', { selector: 'span' }),
    ).toBeInTheDocument();
  });
});

describe('a subscriber who used this period’s requests', () => {
  const capped = (overrides: Partial<PlanView> = {}) =>
    plan({
      plan: 'subscribed',
      freeUsed: 3,
      freeRemaining: 0,
      periodQuota: 10,
      periodUsed: 10,
      remainingRequests: 0,
      canRequestInterview: false,
      blockedReason: 'period_quota_used',
      periodResetsAt: '2026-12-12T10:00:00.000Z',
      subscription: {
        status: 'active',
        currentPeriodStart: '2026-11-12T10:00:00.000Z',
        currentPeriodEnd: '2027-01-11T10:00:00.000Z',
        renewsManually: true,
        daysLeft: 43,
      },
      ...overrides,
    });

  it('the plan page says when the next period starts instead of asking to subscribe', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === '/billing/plan' ? ok(capped()) : undefined),
    });
    renderRoute('/founder/plan');
    const allowance = await screen.findByRole('region', { name: 'Interview requests' });
    expect(within(allowance).getByText('0 of 10 left')).toBeInTheDocument();
    expect(allowance).toHaveTextContent(/10 used · next period starts .*2026/);
    expect(within(allowance).getByText('Not this period')).toBeInTheDocument();
    expect(allowance).toHaveTextContent(/More requests from .*2026/);
    expect(allowance).not.toHaveTextContent('Not until you subscribe');
    expect(
      await within(allowance).findByText('No interview requests left this period'),
    ).toBeInTheDocument();
    const sub = screen.getByRole('region', { name: /Founder plan/ });
    expect(sub).toHaveTextContent('it doesn’t add interview requests to this period');
  });

  it('when the plan ends before another period, it says to renew', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === '/billing/plan' ? ok(capped({ periodResetsAt: null })) : undefined),
    });
    renderRoute('/founder/plan');
    const allowance = await screen.findByRole('region', { name: 'Interview requests' });
    expect(allowance).toHaveTextContent(
      /Your plan runs until .*2027.*; renew it for more requests in the next period\./,
    );
    expect(allowance).not.toHaveTextContent('next period starts');
  });

  it('with payments off, the plan page still says when more requests come (no contradiction)', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === '/billing/plan' ? ok(capped({ paymentsEnabled: false })) : undefined,
    });
    renderRoute('/founder/plan');
    const sub = await screen.findByRole('region', { name: /Founder plan/ });
    const alert = await within(sub).findByRole('alert');
    expect(alert).toHaveTextContent('Payments are not available right now');
    expect(alert).toHaveTextContent('Renewing isn’t possible at the moment');
    expect(alert).toHaveTextContent(/More interview requests become available on .*2026/);
    expect(sub).not.toHaveTextContent('Subscribing isn’t possible');
    expect(sub).not.toHaveTextContent('once payments are back');
    expect(screen.getByRole('region', { name: 'Interview requests' })).toHaveTextContent(
      /More requests from .*2026/,
    );
  });

  it('with payments off and no further period, renewing waits for payments', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === '/billing/plan'
          ? ok(capped({ paymentsEnabled: false, periodResetsAt: null }))
          : undefined,
    });
    renderRoute('/founder/plan');
    const sub = await screen.findByRole('region', { name: /Founder plan/ });
    await within(sub).findByText('Payments are not available right now');
    expect(sub).toHaveTextContent('Renewing isn’t possible at the moment');
    expect(sub).toHaveTextContent('renewing for more opens again once payments are back');
    expect(sub).not.toHaveTextContent('become available on');
  });

  it('InterviewAllowance links to the plan, not to subscribing (older server: no blockedReason)', async () => {
    const older = capped();
    delete older.blockedReason;
    delete older.periodResetsAt;
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === '/billing/plan' ? ok(older) : undefined),
    });
    renderWithProviders(<InterviewAllowance withLink />);
    expect(await screen.findByText('No interview requests left this period')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Your plan' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
    expect(screen.queryByRole('link', { name: /Subscribe for/ })).not.toBeInTheDocument();
  });

  it('the 402 alert shows the server’s period message, not "subscribe"', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === '/billing/plan' ? ok(capped()) : undefined),
    });
    const message =
      'You have used the 10 interview requests included in this period of your plan. More become available on 12 Dec 2026.';
    const error = new ApiError({ status: 402, code: 'SUBSCRIPTION_REQUIRED', message });
    renderWithProviders(<SubscriptionRequiredAlert error={error} />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('This period’s interview requests are used');
    expect(alert).toHaveTextContent(message);
    expect(within(alert).getByRole('link', { name: 'See your plan' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
    expect(alert).not.toHaveTextContent('Subscribe');
  });
});

describe('reusable plan pieces', () => {
  it('InterviewAllowance links to the plan when nothing is left', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === '/billing/plan'
          ? ok(
              plan({
                freeUsed: 3,
                freeRemaining: 0,
                remainingRequests: 0,
                canRequestInterview: false,
              }),
            )
          : undefined,
    });
    renderWithProviders(<InterviewAllowance withLink />);
    expect(await screen.findByText('No interview requests left')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Subscribe for ₹499' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
  });

  it('SubscriptionRequiredAlert turns the 402 into a friendly message', async () => {
    installFakeApi();
    const error = new ApiError({ status: 402, code: 'SUBSCRIPTION_REQUIRED', message: 'raw' });
    renderWithProviders(<SubscriptionRequiredAlert error={error} />);
    expect(await screen.findByText('Subscribe to request more interviews')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'See the founder plan' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
  });
});

describe('when payments are switched off', () => {
  const walletOff = {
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
    paymentsEnabled: false,
    topupMin: 100,
    topupMax: 100_000,
  };

  it('the plan page says so instead of offering a checkout that can only fail', async () => {
    const calls: string[] = [];
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => {
        calls.push(p);
        if (p === '/billing/plan') return ok(plan());
        if (p === '/wallet') return ok(walletOff);
        return undefined;
      },
    });
    renderRoute('/founder/plan');
    const sub = await screen.findByRole('region', { name: /Founder plan/ });
    expect(
      await within(sub).findByText('Payments are not available right now'),
    ).toBeInTheDocument();
    expect(within(sub).queryByRole('button', { name: /Subscribe for/ })).not.toBeInTheDocument();
    expect(calls).not.toContain('/billing/subscription/checkout');
  });

  it('the plan flag alone is enough, and a 503 from checkout reads as "not available"', async () => {
    let enabled = true;
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p) => {
        if (p === '/billing/plan') return ok(plan({ paymentsEnabled: enabled }));
        if (p === '/billing/subscription/checkout' && m === 'POST') {
          enabled = false;
          return {
            status: 503,
            body: {
              error: {
                code: 'SERVICE_UNAVAILABLE',
                message: 'Payments are not available right now.',
              },
              requestId: 'r',
            },
          };
        }
        return undefined;
      },
    });
    renderRoute('/founder/plan');
    const sub = await screen.findByRole('region', { name: /Founder plan/ });
    await userEvent.click(await within(sub).findByRole('button', { name: 'Subscribe for ₹499' }));
    expect(
      await within(sub).findByText('Payments are not available right now'),
    ).toBeInTheDocument();
    expect(sub).not.toHaveTextContent('The payment didn’t go through');
    expect(sub).not.toHaveTextContent('If money left your account');
  });

  it('the 402 alert does not send founders to a plan they cannot buy', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) => (p === '/wallet' ? ok(walletOff) : undefined),
    });
    const error = new ApiError({ status: 402, code: 'SUBSCRIPTION_REQUIRED', message: 'raw' });
    renderWithProviders(<SubscriptionRequiredAlert error={error} />);
    expect(await screen.findByText(/subscribing isn’t possible right now/)).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'See the founder plan' })).not.toBeInTheDocument();
  });
});
