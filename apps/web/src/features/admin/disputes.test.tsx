import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type {
  AdminOfferView,
  AdminPaymentOrderView,
  AdminUserView,
  AdminUserWalletView,
  PlanView,
} from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import { formatDate } from '../briefs/status';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const OID = 'd'.repeat(24);
const ORDER = 'e'.repeat(24);
const USER = '3'.repeat(24);
const admin = () => demoUser(['admin'], { id: '9'.repeat(24) });
const MFA = {
  status: 403,
  body: { error: { code: 'MFA_REQUIRED', message: 'Two-step needed.' }, requestId: 'r' },
};

function disputed(over: Partial<AdminOfferView> = {}): AdminOfferView {
  const now = new Date().toISOString();
  return {
    id: OID,
    status: 'disputed',
    myRole: 'admin',
    founder: { id: '1'.repeat(24), displayName: 'Rohan' },
    contributor: { id: '2'.repeat(24), displayName: 'Asha' },
    briefId: null,
    title: 'Webhook retry worker',
    description: 'Build a retry worker.',
    deliverables: ['Worker with tests'],
    dueDate: null,
    currentAmountBerry: 5000,
    round: 2,
    yourTurn: false,
    rounds: [
      {
        number: 1,
        by: 'founder',
        action: 'offer',
        amountBerry: 5000,
        message: 'Two weeks',
        at: now,
      },
      { number: 2, by: 'contributor', action: 'accept', amountBerry: 5000, message: '', at: now },
    ],
    respondBy: null,
    agreedAmountBerry: 5000,
    termsHash: 'abc',
    agreedAt: now,
    fundedAt: now,
    submittedAt: now,
    submissionNote: 'Merged, tests pass.',
    submissionLink: 'https://github.com/example/repo/pull/7',
    autoReleaseAt: null,
    completedAt: null,
    closedReason: null,
    disputeReason: 'Tests do not cover retries.',
    disputedBy: 'founder',
    disputedAt: now,
    cancelledBy: null,
    cancelReason: null,
    cancelRequestedAt: null,
    claimDeadline: null,
    releasedBerry: null,
    resolution: null,
    createdAt: now,
    updatedAt: now,
    heldBerry: 5000,
    ...over,
  };
}

describe('admin disputes', () => {
  it('lists disputes, shows both sides and resolves with a bounded, previewed split', async () => {
    let current = disputed();
    const resolves: unknown[] = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/offers') return ok([current]);
        if (p === `/admin/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/admin/offers/${OID}/resolve`) {
          resolves.push(body);
          current = { ...current, status: 'resolved', resolution: 'Split', heldBerry: 0 };
          return ok({ id: OID, status: 'resolved' });
        }
        return undefined;
      },
    });
    renderRoute('/admin/disputes');
    expect(await screen.findByText(/Rohan → Asha · held 5,000 Berry/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('link', { name: 'Webhook retry worker' }));

    expect(await screen.findByText('Merged, tests pass.')).toBeInTheDocument();
    expect(screen.getByText('Tests do not cover retries.')).toBeInTheDocument();
    const form = screen.getByRole('region', { name: 'Resolve the dispute' });
    const release = within(form).getByLabelText(/Berry released to the contributor/);

    await userEvent.type(release, '6000');
    await userEvent.type(within(form).getByLabelText(/Resolution/), 'Half the tests missing.');
    await userEvent.click(within(form).getByRole('button', { name: 'Resolve dispute' }));
    expect(within(form).getByText('Enter a whole number from 0 to 5000.')).toBeInTheDocument();
    expect(resolves).toHaveLength(0);

    await userEvent.click(within(form).getByRole('button', { name: 'Half each' }));
    expect(release).toHaveValue('2500');
    expect(within(form).getByText(/Asha \(contributor\) gets/)).toHaveTextContent('2,500 Berry');
    await userEvent.clear(release);
    await userEvent.type(release, '3000');
    expect(within(form).getByText(/Rohan \(founder\) gets back/)).toHaveTextContent('2,000 Berry');
    await userEvent.click(within(form).getByRole('button', { name: 'Resolve dispute' }));

    expect(await screen.findByText('Dispute resolved')).toBeInTheDocument();
    expect(resolves[0]).toEqual({ releaseBerry: 3000, resolution: 'Half the tests missing.' });
  });

  it('shows CoFoundry holds and the stage a dispute was raised from', async () => {
    const OID2 = 'c'.repeat(24);
    const held = disputed({
      disputedBy: 'system',
      disputeReason: 'CoFoundry is reviewing this payment because the collaboration ended.',
      closedReason: 'account_suspended',
    });
    const claim = disputed({
      id: OID2,
      title: 'Landing page copy',
      submittedAt: null,
      submissionNote: null,
      submissionLink: null,
      disputedBy: 'contributor',
      disputeReason: 'Half the copy was delivered.',
      cancelledBy: 'founder',
      cancelReason: 'Budget cut',
      cancelRequestedAt: new Date().toISOString(),
      claimDeadline: new Date().toISOString(),
      closedReason: 'cancelled_by_founder',
    });
    installFakeApi({
      user: admin(),
      routes: (m, p) => {
        if (p === '/admin/offers') return ok([held, claim]);
        if (p === `/admin/offers/${OID}` && m === 'GET') return ok(held);
        if (p === '/admin/sprints') return ok([]);
        return undefined;
      },
    });
    renderRoute('/admin/disputes');
    expect(await screen.findByText('Held by CoFoundry')).toBeInTheDocument();
    expect(
      screen.getByText(/Nobody disputed: CoFoundry holds the payment for review/),
    ).toHaveTextContent('After the work was submitted');
    expect(screen.getByText(/Disputed by Asha \(contributor\)/)).toHaveTextContent(
      'Claim for work done after the founder cancelled',
    );

    await userEvent.click(screen.getByRole('link', { name: 'Webhook retry worker' }));
    expect(await screen.findByText('CoFoundry is holding this payment')).toBeInTheDocument();
    const work = screen.getByRole('region', { name: 'Submitted work and dispute' });
    expect(work).toHaveTextContent('CoFoundry (payment held for review)');
    expect(work).toHaveTextContent('account_suspended');
    expect(screen.getByRole('region', { name: 'Resolve the dispute' })).toBeInTheDocument();
  });

  it('lists founder-cancelled work whose Berry is held for the claim window', async () => {
    const deadline = new Date(Date.now() + 7 * 86_400_000).toISOString();
    const pending = disputed({
      status: 'cancellation_pending',
      title: 'Landing page copy',
      submittedAt: null,
      submissionNote: null,
      submissionLink: null,
      disputeReason: null,
      disputedBy: null,
      disputedAt: null,
      cancelledBy: 'founder',
      cancelReason: 'Budget cut',
      cancelRequestedAt: new Date().toISOString(),
      claimDeadline: deadline,
      closedReason: 'cancelled_by_founder',
      heldBerry: 300,
    });
    const { fetchFn } = installFakeApi({
      user: admin(),
      routes: (m, p) => {
        if (p === '/admin/offers') return ok([pending]);
        if (p === `/admin/offers/${OID}` && m === 'GET') return ok(pending);
        if (p === '/admin/sprints') return ok([]);
        return undefined;
      },
    });
    renderRoute('/admin/disputes');
    await userEvent.click(
      await screen.findByRole('tab', { name: 'Cancelled — claim window open' }),
    );
    const line = await screen.findByText(/Cancelled by Rohan \(founder\)/);
    expect(line).toHaveTextContent(`Contributor can claim until ${formatDate(deadline)}`);
    expect(screen.getByText('“Budget cut”')).toBeInTheDocument();
    expect(
      fetchFn.mock.calls.some(([url]) =>
        String(url).includes('/admin/offers?status=cancellation_pending'),
      ),
    ).toBe(true);

    await userEvent.click(screen.getByRole('link', { name: 'Landing page copy' }));
    expect(await screen.findByText('Waiting for the contributor')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Resolve the dispute' })).not.toBeInTheDocument();
  });

  it('says when no cancelled work is waiting for a claim', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) => {
        if (p === '/admin/offers') return ok([]);
        if (p === '/admin/sprints') return ok([]);
        return undefined;
      },
    });
    renderRoute('/admin/disputes');
    await userEvent.click(
      await screen.findByRole('tab', { name: 'Cancelled — claim window open' }),
    );
    expect(
      await screen.findByText('No cancelled work is holding Berry for a claim.'),
    ).toBeInTheDocument();
  });

  it('shows the MFA notice on the dispute list', async () => {
    installFakeApi({
      user: admin(),
      routes: (_m, p) => (p.startsWith('/admin/') ? MFA : undefined),
    });
    renderRoute('/admin/disputes');
    expect(await screen.findByText('Two-step verification required')).toBeInTheDocument();
  });
});

describe('admin payments and users', () => {
  it('looks an order up before refunding it', async () => {
    const order: AdminPaymentOrderView = {
      id: ORDER,
      purpose: 'berry_topup',
      status: 'paid',
      amountInr: 1000,
      amountPaise: 100_000,
      berry: 1000,
      description: '1000 Berry',
      receiptNumber: 'CF-202611-EEEEEEEE',
      providerOrderId: 'order_1',
      providerPaymentId: 'pay_1',
      failureReason: null,
      createdAt: new Date().toISOString(),
      paidAt: new Date().toISOString(),
      refundedAt: null,
      refundable: false,
      userId: USER,
      extraPaymentIds: [],
      duplicatePayments: [],
    };
    const refunds: unknown[] = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/payments/reconciliation') return MFA;
        if (p === `/admin/payments/orders/${ORDER}`) return ok(order);
        if (p === `/admin/payments/orders/${ORDER}/refund` && m === 'POST') {
          refunds.push(body);
          return ok({ ...order, status: 'refund_pending' });
        }
        return undefined;
      },
    });
    renderRoute('/admin/payments');
    const card = await screen.findByRole('region', { name: 'Refund a payment' });
    expect(within(card).queryByRole('button', { name: /Refund ₹/ })).not.toBeInTheDocument();
    await userEvent.type(within(card).getByLabelText(/Payment order id/), ORDER);
    await userEvent.click(within(card).getByRole('button', { name: 'Look up order' }));
    expect(await within(card).findByText(USER)).toBeInTheDocument();
    expect(within(card).getByText('pay_1')).toBeInTheDocument();
    await userEvent.type(within(card).getByLabelText(/Reason/), 'Customer asked');
    await userEvent.click(within(card).getByRole('button', { name: 'Refund ₹1,000' }));
    expect(
      await within(card).findByText('Refund started — Razorpay is processing it'),
    ).toBeInTheDocument();
    expect(refunds[0]).toEqual({ reason: 'Customer asked' });
  });

  it('shows the user’s wallet and recent orders on the user detail', async () => {
    const user: AdminUserView = {
      id: USER,
      email: 'asha@example.com',
      displayName: 'Asha',
      roles: ['founder'],
      status: 'active',
      accountMode: 'pilot',
      emailVerifiedAt: null,
      mfaEnabled: false,
      createdAt: null,
      lastLoginAt: null,
    };
    const wallet: AdminUserWalletView = {
      userId: USER,
      funds: 1200,
      earnings: 0,
      held: 500,
      incoming: 0,
      orders: [
        {
          id: ORDER,
          purpose: 'berry_topup',
          status: 'paid',
          amountInr: 1700,
          amountPaise: 170_000,
          berry: 1700,
          description: '',
          receiptNumber: 'CF-1',
          providerOrderId: null,
          providerPaymentId: null,
          failureReason: null,
          createdAt: new Date().toISOString(),
          paidAt: null,
          refundedAt: null,
          refundable: true,
        },
      ],
    };
    installFakeApi({
      user: admin(),
      routes: (_m, p) =>
        p === '/admin/users'
          ? ok([user])
          : p === `/admin/users/${USER}/wallet`
            ? ok(wallet)
            : undefined,
    });
    renderRoute('/admin/users');
    await userEvent.type(await screen.findByLabelText(/Email or user id/), 'asha@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Look up' }));
    const card = await screen.findByRole('region', { name: /Asha/ });
    // Balances render as a Berry amount (mark, figure and unit in separate spans), so each is
    // read from its labelled row.
    expect((await within(card).findByText('Funds')).parentElement).toHaveTextContent('1,200 Berry');
    expect(within(card).getByText('Held in agreements').parentElement).toHaveTextContent(
      '500 Berry',
    );
    expect(within(card).getByRole('table', { name: 'Recent payment orders' })).toHaveTextContent(
      ORDER,
    );
  });
});

describe('moderator workspace', () => {
  it('maps MFA_REQUIRED on the case queue to the two-step notice', async () => {
    installFakeApi({
      user: demoUser(['moderator']),
      routes: (_m, p) => (p === '/admin/cases' ? MFA : undefined),
    });
    renderRoute('/moderator/cases');
    expect(await screen.findByText('Two-step verification required')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Go to account security/ })).toHaveAttribute(
      'href',
      '/moderator/account',
    );
  });
});

describe('candidates page', () => {
  it('shows the interview allowance next to the invite actions', async () => {
    const plan: PlanView = {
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
      benefits: [],
    };
    installFakeApi({
      user: demoUser(['founder']),
      routes: (_m, p) =>
        p === '/billing/plan'
          ? ok(plan)
          : p === '/startups'
            ? { status: 200, body: { data: [], nextCursor: null, requestId: 'r' } }
            : undefined,
    });
    renderRoute('/founder/candidates');
    expect(await screen.findByText('2 of 3 free interview requests left')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Your plan' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
  });
});

describe('admin sprint payments', () => {
  const SPR = '5'.repeat(24);
  const RUN = '8'.repeat(24);
  const heldSprint = (id: string, ended: boolean) => ({
    id,
    status: ended ? 'cancelled' : 'active',
    matchId: '6'.repeat(24),
    founder: { id: '1'.repeat(24), displayName: 'Rohan' },
    contributor: { id: '2'.repeat(24), displayName: ended ? 'Asha' : 'Dev' },
    title: 'Webhook endpoint',
    scope: 'Build the webhook endpoint.',
    deadline: new Date().toISOString(),
    version: 2,
    termsHash: 'f'.repeat(64),
    terms: {
      title: 'Webhook endpoint',
      scope: 'Build the webhook endpoint.',
      deliverables: ['Endpoint with tests'],
      criteria: [{ id: 'c1', text: 'Retries failed deliveries' }],
      expectedHours: 6,
      deadline: new Date().toISOString(),
      compensation: { type: 'paid', amountMinor: 200_000, currency: 'INR' },
      ipPolicyVersion: '2026-01',
    },
    startedAt: new Date().toISOString(),
    submittedAt: ended ? new Date().toISOString() : null,
    reviewedAt: null,
    completedAt: null,
    cancelledAt: ended ? new Date().toISOString() : null,
    submission: null,
    review: null,
    acknowledgements: [],
    terminalReason: ended ? 'participant_cancelled' : null,
    terminalNote: null,
    endedBy: ended ? 'candidate' : null,
    openCaseIds: [],
    timeline: [],
    ended,
    payment: {
      amountBerry: 2000,
      status: 'held',
      heldAt: new Date().toISOString(),
      settledAt: null,
      releasedBerry: 0,
      returnedBerry: 0,
      fundsAvailable: null,
      resolution: null,
      claimDeadline: null,
      claimState: null,
      notice: 'Held for review.',
    },
  });

  it('lists held sprints and settles an ended one within the held amount', async () => {
    let party = false;
    const bodies: unknown[] = [];
    installFakeApi({
      user: admin(),
      routes: (m, p, body) => {
        if (p === '/admin/offers') return ok([]);
        if (p === '/admin/sprints') return ok([heldSprint(SPR, true), heldSprint(RUN, false)]);
        if (p === `/admin/sprints/${SPR}` && m === 'GET') return ok(heldSprint(SPR, true));
        if (p === `/admin/sprints/${SPR}/resolve` && m === 'POST') {
          bodies.push(body);
          if (party) {
            return {
              status: 403,
              body: {
                error: { code: 'FORBIDDEN', message: 'You are a party to this sprint.' },
                requestId: 'r',
              },
            };
          }
          party = true;
          return ok({
            id: SPR,
            status: 'cancelled',
            resolution: 'Half the work was delivered.',
            payment: {
              ...heldSprint(SPR, true).payment,
              status: 'split',
              releasedBerry: 1200,
              returnedBerry: 800,
            },
          });
        }
        return undefined;
      },
    });
    renderRoute('/admin/disputes');
    const card = await screen.findByRole('region', { name: 'Trial sprint payments' });
    const list = await within(card).findByRole('list', { name: 'Sprints with Berry held' });
    const [ended, running] = within(list).getAllByRole('listitem');
    expect(ended).toHaveTextContent('Ended — needs a decision');
    expect(running).toHaveTextContent('Running');
    expect(within(running!).queryByRole('button', { name: /Settle/ })).not.toBeInTheDocument();

    await userEvent.click(within(ended!).getByRole('button', { name: /Settle/ }));
    const form = await within(card).findByRole('form', { name: /Settle the sprint of Asha/ });
    const release = within(form).getByLabelText(/Berry released/);
    await userEvent.type(release, '2500');
    await userEvent.type(within(form).getByLabelText(/Resolution/), 'Half the work was delivered.');
    await userEvent.click(within(form).getByRole('button', { name: 'Settle sprint payment' }));
    expect(within(form).getByText('Enter a whole number from 0 to 2000.')).toBeInTheDocument();
    expect(bodies).toHaveLength(0);

    await userEvent.clear(release);
    await userEvent.type(release, '1200');
    expect(within(form).getByText(/Rohan \(founder\) gets back/)).toHaveTextContent('800 Berry');
    await userEvent.click(within(form).getByRole('button', { name: 'Settle sprint payment' }));
    expect(await within(form).findByText('Sprint payment settled')).toBeInTheDocument();
    expect(bodies[0]).toEqual({ releaseBerry: 1200, resolution: 'Half the work was delivered.' });
  });

  it('shows terms, submission, review, acknowledgements and the ending above the split', async () => {
    const at = new Date().toISOString();
    const CASE = '7'.repeat(24);
    const full = {
      ...heldSprint(SPR, true),
      submission: {
        url: 'https://github.com/example/repo/pull/9',
        note: 'PR with tests',
        submittedAt: at,
      },
      review: {
        version: 1,
        criteriaResults: [
          {
            criterionId: 'c1',
            criterionText: 'Retries failed deliveries',
            outcome: 'partially_met',
            reason: 'Only one retry',
          },
        ],
        overallOutcome: 'partially_met',
        summary: 'Half done',
        reviewedAt: at,
      },
      acknowledgements: [
        { role: 'candidate', reviewVersion: 1, disagreementNote: 'Retries were out of scope', at },
      ],
      terminalReason: 'blocked',
      terminalNote: 'Stopped replying',
      endedBy: 'founder',
      openCaseIds: [CASE],
      timeline: [{ at, event: 'Work submitted', actor: 'candidate' }],
      payment: { ...heldSprint(SPR, true).payment, claimState: 'admin_review', claimDeadline: at },
    };
    const routes = (m: string, p: string) => {
      if (p === '/admin/offers') return ok([]);
      if (p === '/admin/sprints') return ok([full]);
      if (p === `/admin/sprints/${SPR}` && m === 'GET') return ok(full);
      return undefined;
    };
    installFakeApi({ user: demoUser(['admin', 'moderator'], { id: '9'.repeat(24) }), routes });
    const view = renderRoute('/admin/disputes');
    await userEvent.click(await screen.findByRole('button', { name: /Settle/ }));
    const card = screen.getByRole('region', { name: 'Trial sprint payments' });
    const ending = await within(card).findByRole('region', { name: 'How it ended' });
    expect(ending).toHaveTextContent('A participant blocked the other');
    expect(ending).toHaveTextContent('Rohan (founder)');
    expect(ending).toHaveTextContent('Stopped replying');
    expect(ending).toHaveTextContent('Waiting for an administrator');
    expect(within(card).getByRole('region', { name: 'Agreed terms' })).toHaveTextContent(
      'Retries failed deliveries',
    );
    const submission = within(card).getByRole('region', { name: 'Submission' });
    expect(submission).toHaveTextContent('PR with tests');
    expect(
      within(submission).getByRole('button', { name: /Contributor’s link: github.com/ }),
    ).toBeInTheDocument();
    const review = within(card).getByRole('region', { name: 'Founder’s review' });
    expect(review).toHaveTextContent('Retries failed deliveries: Partially met');
    expect(review).toHaveTextContent('Only one retry');
    expect(review).toHaveTextContent('Half done');
    expect(within(card).getByRole('region', { name: 'Acknowledgements' })).toHaveTextContent(
      'Disagreement: Retries were out of scope',
    );
    expect(within(card).getByRole('link', { name: `Case ${CASE}` })).toHaveAttribute(
      'href',
      `/moderator/cases/${CASE}`,
    );
    expect(within(card).getByRole('region', { name: 'Timeline' })).toHaveTextContent(
      'Work submitted',
    );
    expect(
      within(card).getByRole('form', { name: /Settle the sprint of Asha/ }),
    ).toBeInTheDocument();
    view.unmount();

    // Without the moderator role the case is named, not linked.
    installFakeApi({ user: admin(), routes });
    renderRoute('/admin/disputes');
    await userEvent.click(await screen.findByRole('button', { name: /Settle/ }));
    const cases = await screen.findByRole('region', { name: 'Open safety cases' });
    expect(cases).toHaveTextContent(`Case ${CASE}`);
    expect(within(cases).queryByRole('link')).not.toBeInTheDocument();
  });

  it('shows the server message when the admin is a party to the sprint (403)', async () => {
    installFakeApi({
      user: admin(),
      routes: (m, p) => {
        if (p === '/admin/offers') return ok([]);
        if (p === '/admin/sprints') return ok([heldSprint(SPR, true)]);
        if (p === `/admin/sprints/${SPR}` && m === 'GET') return ok(heldSprint(SPR, true));
        if (p === `/admin/sprints/${SPR}/resolve`) {
          return {
            status: 403,
            body: {
              error: { code: 'FORBIDDEN', message: 'You are a party to this sprint.' },
              requestId: 'r',
            },
          };
        }
        return undefined;
      },
    });
    renderRoute('/admin/disputes');
    await userEvent.click(await screen.findByRole('button', { name: /Settle/ }));
    const form = await screen.findByRole('form', { name: /Settle the sprint of Asha/ });
    await userEvent.click(within(form).getByRole('button', { name: 'All to contributor' }));
    await userEvent.type(within(form).getByLabelText(/Resolution/), 'Delivered in full.');
    await userEvent.click(within(form).getByRole('button', { name: 'Settle sprint payment' }));
    expect(await within(form).findByText('You are a party to this sprint.')).toBeInTheDocument();
  });
});
