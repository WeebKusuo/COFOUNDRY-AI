import { describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AdminUserView } from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const MFA = {
  status: 403,
  body: {
    error: {
      code: 'MFA_REQUIRED',
      message: 'Turn on two-step verification and sign in with it to use this area.',
    },
    requestId: 'r',
  },
};
const admin = () => demoUser(['admin'], { id: '9'.repeat(24), email: 'admin@demo.cofoundry.test' });

const target: AdminUserView = {
  id: '3'.repeat(24),
  email: 'asha@example.com',
  displayName: 'Asha',
  roles: ['candidate'],
  status: 'active',
  accountMode: 'pilot',
  emailVerifiedAt: null,
  mfaEnabled: false,
  createdAt: '2026-11-01T10:00:00.000Z',
  lastLoginAt: null,
};

describe('admin workspace', () => {
  it('explains MFA_REQUIRED with a link to account security', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) => (p.startsWith('/admin/') ? MFA : undefined),
    });
    renderRoute('/admin/payments');
    const recon = await screen.findByRole('region', { name: 'Reconciliation' });
    expect(await within(recon).findByText('Two-step verification required')).toBeInTheDocument();
    expect(within(recon).getByRole('link', { name: /Go to account security/ })).toHaveAttribute(
      'href',
      '/admin/account',
    );
    // Mutations get the same explanation.
    await userEvent.click(within(recon).getByRole('button', { name: 'Run reconciliation now' }));
    expect(await within(recon).findAllByText('Two-step verification required')).toHaveLength(2);
  });

  it('looks up a user by exact email and suspends with a reason', async () => {
    let current = target;
    const calls: Array<{ method: string; path: string; body: unknown; q?: string }> = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        calls.push({ method: m, path: p, body });
        if (p === '/admin/users') return ok([current]);
        if (p === `/admin/users/${target.id}/suspend`) {
          current = { ...current, status: 'suspended' };
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute('/admin/users');
    await userEvent.type(await screen.findByLabelText(/Email or user id/), 'asha@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Look up' }));
    const card = await screen.findByRole('region', { name: /Asha/ });
    expect(within(card).getByText('asha@example.com')).toBeInTheDocument();
    const suspend = within(card).getByRole('button', { name: 'Suspend account' });
    expect(suspend).toBeDisabled();
    await userEvent.type(within(card).getByLabelText(/^Reason/), 'Spam reports');
    await userEvent.click(suspend);
    expect(
      await within(card).findByRole('button', { name: 'Reactivate account' }),
    ).toBeInTheDocument();
    expect(calls.find((c) => c.path.endsWith('/suspend'))?.body).toEqual({
      reason: 'Spam reports',
    });
  });

  it('posts a Berry adjustment with an Idempotency-Key', async () => {
    const keys: Array<string | undefined> = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body, headers) => {
        if (p === '/admin/payments/reconciliation') {
          return ok({
            ledger: {
              ok: true,
              mismatches: [],
              sumOfBalances: 0,
              negativeUserAccounts: 0,
              checkedAt: '2026-11-28T10:00:00.000Z',
            },
            payments: {
              orders: { 'berry_topup:paid': { count: 2, amountInr: 1500 } },
              ordersWithExtraPayments: 0,
              duplicatePayments: {},
            },
            adjustmentMaxBerry: 10_000,
            adjustments: {
              lastDay: { count: 0, berry: 0 },
              lastWeek: { count: 0, berry: 0 },
              dailyMaxBerry: 25_000,
            },
          });
        }
        if (p === '/admin/wallet/adjustments' && m === 'POST') {
          keys.push(headers['Idempotency-Key']);
          return ok(
            { entryId: 'e1', amountBerry: (body as { amountBerry: number }).amountBerry },
            201,
          );
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    expect(await screen.findByText('Ledger OK')).toBeInTheDocument();
    expect(screen.getByText('₹1,500')).toBeInTheDocument();
    const form = screen.getByRole('region', { name: 'Adjust Berry' });
    await userEvent.type(within(form).getByLabelText(/User id/), target.id);
    await userEvent.type(within(form).getByLabelText(/Amount/), '-250');
    await userEvent.type(within(form).getByLabelText(/Reason/), 'Duplicate credit');
    await userEvent.click(within(form).getByRole('button', { name: 'Post adjustment' }));
    expect(await within(form).findByText('Adjustment posted')).toBeInTheDocument();
    expect(within(form).getByText(/Removed 🍓 250 Berry/)).toBeInTheDocument();
    expect(keys[0]).toMatch(/[0-9a-f-]{36}/);
  });
});

describe('admin Berry corrections', () => {
  it('explains a removal larger than the user balance instead of "Add Berry to your wallet"', async () => {
    let reconciliationReads = 0;
    installFakeApi({
      user: admin(),
      routes: (m, p) => {
        if (p === '/admin/payments/reconciliation') {
          reconciliationReads += 1;
          return ok({
            ledger: {
              ok: true,
              mismatches: [],
              sumOfBalances: 0,
              negativeUserAccounts: 0,
              checkedAt: '2026-11-28T10:00:00.000Z',
            },
            payments: { orders: {}, ordersWithExtraPayments: 0, duplicatePayments: {} },
            adjustmentMaxBerry: 10_000,
            adjustments: {
              lastDay: { count: 0, berry: 0 },
              lastWeek: { count: 0, berry: 0 },
              dailyMaxBerry: 25_000,
            },
          });
        }
        if (p === '/admin/wallet/adjustments' && m === 'POST') {
          return {
            status: 409,
            body: {
              error: {
                code: 'INSUFFICIENT_BALANCE',
                message: 'Not enough Berry for this. Add Berry to your wallet and try again.',
              },
              requestId: 'r',
            },
          };
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    expect(await screen.findByText('Ledger OK')).toBeInTheDocument();
    const readsBefore = reconciliationReads;
    const form = screen.getByRole('region', { name: 'Adjust Berry' });
    await userEvent.type(within(form).getByLabelText(/User id/), target.id);
    await userEvent.type(within(form).getByLabelText(/Amount/), '-5000');
    await userEvent.type(within(form).getByLabelText(/Reason/), 'Duplicate credit');
    await userEvent.click(within(form).getByRole('button', { name: 'Post adjustment' }));
    expect(
      await within(form).findByText(/larger than the Berry the user has available/),
    ).toBeInTheDocument();
    expect(form).not.toHaveTextContent('Add Berry to your wallet');
    // The ledger summary is re-read after the attempt.
    await waitFor(() => expect(reconciliationReads).toBeGreaterThan(readsBefore));
  });
});
