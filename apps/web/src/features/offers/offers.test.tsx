import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type {
  EligibleContributor,
  OfferAction,
  OfferRoundView,
  OfferView,
} from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';

const OID = 'f'.repeat(24);
const FOUNDER = { id: '1'.repeat(24), displayName: 'Rohan' };
const CONTRIBUTOR = { id: '2'.repeat(24), displayName: 'Asha' };
const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const fail = (status: number, code: string, message: string) => ({
  status,
  body: { error: { code, message }, requestId: 'r' },
});

function round(
  n: number,
  by: 'founder' | 'contributor',
  action: OfferRoundView['action'],
  amount: number | null,
  message = '',
): OfferRoundView {
  return { number: n, by, action, amountBerry: amount, message, at: new Date().toISOString() };
}

/** What the server allows (OfferService.actions_for), so fixtures change actions with status. */
function serverActions(o: OfferView): OfferAction[] {
  const founder = o.myRole === 'founder';
  switch (o.status) {
    case 'awaiting_contributor':
    case 'awaiting_founder':
      return [
        ...(o.yourTurn ? (['accept', 'reject', 'counter'] as const) : []),
        ...(founder ? (['withdraw'] as const) : []),
      ];
    case 'agreed':
      return founder ? ['fund', 'cancel'] : ['cancel'];
    case 'funded':
      return founder ? ['cancel'] : ['submit', 'cancel', 'dispute'];
    case 'cancellation_pending':
      return founder ? [] : ['accept_cancellation', 'dispute'];
    case 'submitted':
      return founder ? ['complete', 'dispute'] : ['dispute'];
    default:
      return [];
  }
}

/** An offer view; `allowedActions` follows the status unless `actions` is given. */
function offer(overrides: Partial<OfferView> = {}, actions?: OfferAction[]): OfferView {
  const view = baseOffer(overrides);
  const allowed = actions ?? serverActions(view);
  return { ...view, allowedActions: allowed, canCounter: allowed.includes('counter') };
}

function baseOffer(overrides: Partial<OfferView>): OfferView {
  const rounds = overrides.rounds ?? [round(1, 'founder', 'offer', 5000, 'Two weeks of work')];
  return {
    maxRounds: 12,
    cancelledBy: null,
    cancelReason: null,
    cancelRequestedAt: null,
    claimDeadline: null,
    disputedBy: null,
    disputedAt: null,
    releasedBerry: null,
    id: OID,
    status: 'awaiting_contributor',
    myRole: 'contributor',
    founder: FOUNDER,
    contributor: CONTRIBUTOR,
    briefId: null,
    title: 'Webhook retry worker',
    description: 'Build a retry worker for failed webhooks.',
    deliverables: ['Worker with tests', 'Runbook'],
    dueDate: null,
    currentAmountBerry: 5000,
    round: rounds.length,
    yourTurn: true,
    rounds,
    respondBy: new Date(Date.now() + 86_400_000).toISOString(),
    agreedAmountBerry: null,
    termsHash: null,
    agreedAt: null,
    fundedAt: null,
    submittedAt: null,
    submissionNote: null,
    submissionLink: null,
    autoReleaseAt: null,
    completedAt: null,
    closedReason: null,
    disputeReason: null,
    resolution: null,
    createdAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
    ...overrides,
  };
}

describe('contributor negotiation', () => {
  it('counters with the current round as expectedRound', async () => {
    let current = offer();
    const posts: Array<{ path: string; body: unknown }> = [];
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p, body) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/offers/${OID}/respond`) {
          posts.push({ path: p, body });
          current = offer({
            status: 'awaiting_founder',
            yourTurn: false,
            currentAmountBerry: 6000,
            rounds: [
              ...current.rounds,
              round(2, 'contributor', 'counter', 6000, 'Needs a load test'),
            ],
          });
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute(`/candidate/offers/${OID}`);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Webhook retry worker' }),
    ).toBeInTheDocument();
    expect(screen.getByText('No unpaid work')).toBeInTheDocument();
    expect(screen.getByText(/Work starts only once the agreed Berry is held/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Counter' }));
    await userEvent.type(screen.getByLabelText(/Your amount/), '5000');
    await userEvent.click(screen.getByRole('button', { name: 'Send counter-offer' }));
    expect(screen.getByText('That is the current amount — accept it instead.')).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText(/Your amount/));
    await userEvent.type(screen.getByLabelText(/Your amount/), '6000');
    await userEvent.type(screen.getByLabelText(/Message/), 'Needs a load test');
    await userEvent.click(screen.getByRole('button', { name: 'Send counter-offer' }));

    expect(await screen.findByRole('heading', { name: 'Waiting for Rohan' })).toBeInTheDocument();
    expect(posts[0]?.body).toEqual({
      action: 'counter',
      expectedRound: 1,
      amountBerry: 6000,
      message: 'Needs a load test',
    });
    const history = screen.getByRole('region', { name: 'Negotiation' });
    expect(within(history).getAllByRole('listitem')[1]).toHaveTextContent(
      'You countered 🍓 6,000 Berry',
    );
  });

  it('on VERSION_CONFLICT refetches the offer and says the terms changed', async () => {
    let current = offer();
    const bodies: unknown[] = [];
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p, body) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/offers/${OID}/respond`) {
          bodies.push(body);
          if ((body as { expectedRound: number }).expectedRound !== current.round) {
            return fail(409, 'VERSION_CONFLICT', 'The offer changed. Review the latest terms.');
          }
          current = offer({
            ...current,
            status: 'agreed',
            yourTurn: false,
            agreedAmountBerry: 5500,
          });
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute(`/candidate/offers/${OID}`);
    await screen.findByRole('button', { name: 'Accept 🍓 5,000 Berry' });
    // Meanwhile the founder revised the amount (the server now has round 3).
    current = offer({
      currentAmountBerry: 5500,
      rounds: [
        round(1, 'founder', 'offer', 5000),
        round(2, 'contributor', 'counter', 6000),
        round(3, 'founder', 'counter', 5500, 'Meet in the middle?'),
      ],
    });
    await userEvent.click(screen.getByRole('button', { name: 'Accept 🍓 5,000 Berry' }));

    expect(await screen.findByText('The terms changed')).toBeInTheDocument();
    const accept = await screen.findByRole('button', { name: 'Accept 🍓 5,500 Berry' });
    expect(bodies[0]).toEqual({ action: 'accept', expectedRound: 1, message: '' });

    await userEvent.click(accept);
    expect(
      await screen.findByRole('heading', { name: 'Agreed — waiting for the Berry' }),
    ).toBeInTheDocument();
    expect(bodies[1]).toEqual({ action: 'accept', expectedRound: 3, message: '' });
    expect(screen.queryByText('The terms changed')).not.toBeInTheDocument();
    expect(screen.getByText(/Don’t start yet/)).toBeInTheDocument();
  });

  it('declines with a message', async () => {
    const posts: unknown[] = [];
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p, body) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(offer());
        if (p === `/offers/${OID}/respond`) {
          posts.push(body);
          return ok(offer({ status: 'rejected', yourTurn: false }));
        }
        return undefined;
      },
    });
    renderRoute(`/candidate/offers/${OID}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Decline' }));
    await userEvent.type(screen.getByLabelText(/Message/), 'Not this month');
    await userEvent.click(screen.getByRole('button', { name: 'Decline offer' }));
    expect(
      await screen.findByRole('heading', { name: 'This offer is closed' }),
    ).toBeInTheDocument();
    expect(posts[0]).toEqual({ action: 'reject', expectedRound: 1, message: 'Not this month' });
  });
});

describe('founder after agreement', () => {
  const agreed = () =>
    offer({
      myRole: 'founder',
      status: 'agreed',
      yourTurn: false,
      agreedAmountBerry: 5000,
      agreedAt: new Date().toISOString(),
      termsHash: 'abc123',
    });

  it('explains INSUFFICIENT_BALANCE with a link to add Berry', async () => {
    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(agreed());
        if (p === `/offers/${OID}/fund`) {
          return fail(409, 'INSUFFICIENT_BALANCE', 'Add 2000 more Berry to fund this agreement.');
        }
        return undefined;
      },
    });
    renderRoute(`/founder/offers/${OID}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Fund with Berry' }));
    expect(await screen.findByText('Not enough Berry in your wallet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add Berry' })).toHaveAttribute(
      'href',
      '/founder/wallet',
    );
  });

  it('shows the auto-release date and pays on "Accept work & pay"', async () => {
    const release = new Date(Date.now() + 7 * 86_400_000).toISOString();
    let current = offer({
      ...agreed(),
      status: 'submitted',
      fundedAt: new Date().toISOString(),
      submittedAt: new Date().toISOString(),
      submissionNote: 'Worker merged with tests.',
      submissionLink: 'https://github.com/example/repo/pull/7',
      autoReleaseAt: release,
    });
    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/offers/${OID}/complete`) {
          current = { ...current, status: 'completed', completedAt: new Date().toISOString() };
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute(`/founder/offers/${OID}`);
    expect(
      await screen.findByText(
        /If you don’t respond by .*, the contributor is paid automatically\./,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText('Worker merged with tests.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Accept work & pay 🍓 5,000 Berry' }));
    expect(await screen.findByRole('heading', { name: 'Paid' })).toBeInTheDocument();
  });

  it('creates an offer from a pre-filled contributor with an Idempotency-Key', async () => {
    const posts: Array<{ body: unknown; key: string | undefined }> = [];
    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p, body, headers) => {
        if (p === '/offers' && m === 'POST') {
          posts.push({ body, key: headers['Idempotency-Key'] });
          return ok(offer({ myRole: 'founder', yourTurn: false }), 201);
        }
        if (p === `/offers/${OID}` && m === 'GET')
          return ok(offer({ myRole: 'founder', yourTurn: false }));
        return undefined;
      },
    });
    renderRoute(`/founder/offers/new?contributor=${CONTRIBUTOR.id}&brief=${'b'.repeat(24)}`);
    await userEvent.type(await screen.findByLabelText(/^Title/), 'Webhook retry worker');
    await userEvent.type(
      screen.getByLabelText(/^Description/),
      'Build a retry worker for failed webhooks.',
    );
    await userEvent.type(screen.getByLabelText(/^Deliverables/), 'Worker with tests{enter}Runbook');
    await userEvent.type(screen.getByLabelText(/^Amount/), '5000');
    await userEvent.click(screen.getByRole('button', { name: 'Send offer' }));
    expect(await screen.findByRole('heading', { name: 'Waiting for Asha' })).toBeInTheDocument();
    expect(posts[0]?.key).toMatch(/[0-9a-f-]{36}/);
    expect(posts[0]?.body).toEqual({
      contributorUserId: CONTRIBUTOR.id,
      briefId: 'b'.repeat(24),
      title: 'Webhook retry worker',
      description: 'Build a retry worker for failed webhooks.',
      deliverables: ['Worker with tests', 'Runbook'],
      dueDate: null,
      amountBerry: 5000,
      message: '',
    });
  });
});

const DAY = 86_400_000;
const funded = (over: Partial<OfferView> = {}, actions?: OfferAction[]) =>
  offer(
    {
      status: 'funded',
      yourTurn: false,
      agreedAmountBerry: 5000,
      agreedAt: new Date().toISOString(),
      fundedAt: new Date().toISOString(),
      termsHash: 'abc123',
      respondBy: null,
      ...over,
    },
    actions,
  );
const cancellationPending = (over: Partial<OfferView> = {}, actions?: OfferAction[]) =>
  funded(
    {
      status: 'cancellation_pending',
      closedReason: 'cancelled_by_founder',
      cancelledBy: 'founder',
      cancelReason: 'Priorities changed',
      cancelRequestedAt: new Date().toISOString(),
      claimDeadline: new Date(Date.now() + 6 * DAY + 3_600_000).toISOString(),
      ...over,
    },
    actions,
  );

describe('allowedActions drive the buttons', () => {
  it('hides Counter at the round limit and says to accept or decline', async () => {
    const rounds = Array.from({ length: 12 }, (_, i) =>
      round(i + 1, i % 2 === 0 ? 'founder' : 'contributor', i === 0 ? 'offer' : 'counter', 5000),
    );
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p) =>
        p === `/offers/${OID}` && m === 'GET'
          ? ok(offer({ rounds }, ['accept', 'reject']))
          : undefined,
    });
    renderRoute(`/candidate/offers/${OID}`);
    expect(await screen.findByRole('button', { name: 'Accept 🍓 5,000 Berry' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Counter' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Decline' })).toBeInTheDocument();
    expect(
      screen.getByText(/reached its limit of 12 rounds, so you can’t counter any more/),
    ).toHaveTextContent('accept 🍓 5,000 Berry or decline.');
  });

  it('asks the founder to confirm before withdrawing, and sends an empty body', async () => {
    const posts: Array<{ path: string; body: unknown }> = [];
    let current = offer({ myRole: 'founder', yourTurn: false });
    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p, body) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/offers/${OID}/withdraw`) {
          posts.push({ path: p, body });
          current = offer({
            myRole: 'founder',
            yourTurn: false,
            status: 'withdrawn',
            closedReason: 'withdrawn',
          });
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute(`/founder/offers/${OID}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Withdraw offer' }));
    // The first click only explains what happens, and the explanation takes the focus.
    expect(posts).toHaveLength(0);
    expect(screen.getByText(/Withdrawing ends this negotiation for good/)).toHaveFocus();
    expect(screen.queryByLabelText(/Reason/)).not.toBeInTheDocument();
    // Back returns the focus to the button that opened the confirmation.
    await userEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('button', { name: 'Withdraw offer' })).toHaveFocus();
    expect(document.activeElement).not.toBe(document.body);
    await userEvent.keyboard('{Enter}');
    expect(screen.getByText(/Withdrawing ends this negotiation for good/)).toHaveFocus();
    await userEvent.click(screen.getByRole('button', { name: 'Withdraw offer' }));
    expect(
      await screen.findByRole('heading', { name: 'This offer is closed' }),
    ).toBeInTheDocument();
    expect(posts).toEqual([{ path: `/offers/${OID}/withdraw`, body: {} }]);
    expect(screen.getByText('The founder withdrew the offer.')).toBeInTheDocument();
  });

  it('funded work: the contributor may dispute, and each side reads what cancelling does', async () => {
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p) => (p === `/offers/${OID}` && m === 'GET' ? ok(funded()) : undefined),
    });
    const view = renderRoute(`/candidate/offers/${OID}`);
    expect(await screen.findByRole('button', { name: 'Open a dispute' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel agreement' }));
    expect(
      screen.getByText(
        /Cancelling before you submit the work returns the held Berry to Rohan at once/,
      ),
    ).toBeInTheDocument();
    view.unmount();

    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p) =>
        p === `/offers/${OID}` && m === 'GET' ? ok(funded({ myRole: 'founder' })) : undefined,
    });
    renderRoute(`/founder/offers/${OID}`);
    await screen.findByRole('heading', { name: 'Work in progress' });
    expect(screen.queryByRole('button', { name: 'Open a dispute' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel agreement' }));
    expect(
      screen.getByText(
        /stays held for a few days after you cancel: Asha can accept the cancellation/,
      ),
    ).toBeInTheDocument();
  });
});

describe('founder cancellation of funded work (claim window)', () => {
  it('the founder sees a waiting state with the claim deadline and no actions', async () => {
    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p) =>
        p === `/offers/${OID}` && m === 'GET'
          ? ok(cancellationPending({ myRole: 'founder' }))
          : undefined,
    });
    renderRoute(`/founder/offers/${OID}`);
    const step = await screen.findByRole('region', { name: 'Cancelled — waiting for Asha' });
    expect(within(step).getByText(/You cancelled this work on/)).toHaveTextContent(
      /stays held until .*\(6 days left\): Asha can accept the cancellation/,
    );
    expect(within(step).getByText('Your reason: “Priorities changed”')).toBeInTheDocument();
    expect(within(step).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Cancelled — waiting for the contributor')).toBeInTheDocument();
  });

  it('the contributor claims payment for work done with a reason', async () => {
    const posts: Array<{ path: string; body: unknown }> = [];
    let current = cancellationPending();
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p, body) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/offers/${OID}/dispute`) {
          posts.push({ path: p, body });
          current = funded({
            status: 'disputed',
            disputedBy: 'contributor',
            disputedAt: new Date().toISOString(),
            disputeReason: (body as { reason: string }).reason,
          });
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute(`/candidate/offers/${OID}`);
    const step = await screen.findByRole('region', { name: 'Rohan cancelled this work' });
    expect(
      within(step).getByText(/stays held until .*\(6 days left\) while you decide/),
    ).toBeInTheDocument();
    expect(within(step).getByText('Reason given: “Priorities changed”')).toBeInTheDocument();

    await userEvent.click(
      within(step).getByRole('button', { name: 'Claim payment for work done' }),
    );
    const send = within(step).getByRole('button', { name: 'Send claim' });
    expect(send).toBeDisabled();
    await userEvent.type(within(step).getByLabelText(/^Reason/), 'Retry worker half done, PR open');
    await userEvent.click(send);

    expect(await screen.findByRole('heading', { name: 'In dispute' })).toBeInTheDocument();
    expect(posts).toEqual([
      { path: `/offers/${OID}/dispute`, body: { reason: 'Retry worker half done, PR open' } },
    ]);
    expect(screen.getByText(/You opened a dispute on/)).toBeInTheDocument();
  });

  it('the contributor accepts the cancellation after a confirmation', async () => {
    const posts: Array<{ path: string; body: unknown }> = [];
    let current = cancellationPending();
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p, body) => {
        if (p === `/offers/${OID}` && m === 'GET') return ok(current);
        if (p === `/offers/${OID}/accept-cancellation`) {
          posts.push({ path: p, body });
          current = cancellationPending({ status: 'cancelled' });
          return ok(current);
        }
        return undefined;
      },
    });
    renderRoute(`/candidate/offers/${OID}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Accept cancellation' }));
    expect(posts).toHaveLength(0);
    expect(
      screen.getByText(/you can’t claim payment for this work afterwards/),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Accept cancellation' }));
    expect(
      await screen.findByRole('heading', { name: 'This offer is closed' }),
    ).toBeInTheDocument();
    expect(posts).toEqual([{ path: `/offers/${OID}/accept-cancellation`, body: {} }]);
    expect(
      screen.getByText(/The founder cancelled the work and the contributor didn’t claim payment/),
    ).toBeInTheDocument();
  });

  it('once the claim window has passed the contributor is told the Berry is going back', async () => {
    installFakeApi({
      user: demoUser(['candidate'], { id: CONTRIBUTOR.id }),
      routes: (m, p) =>
        p === `/offers/${OID}` && m === 'GET'
          ? ok(
              cancellationPending({ claimDeadline: new Date(Date.now() - 1000).toISOString() }, []),
            )
          : undefined,
    });
    renderRoute(`/candidate/offers/${OID}`);
    expect(await screen.findByText(/The time to claim payment has passed/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Accept cancellation' })).not.toBeInTheDocument();
  });
});

describe('new offer: eligible-contributor picker', () => {
  const BRIEF = 'b'.repeat(24);
  const DEV = { id: '3'.repeat(24), brief: 'c'.repeat(24) };
  const eligible: EligibleContributor[] = [
    {
      userId: CONTRIBUTOR.id,
      displayName: 'Asha',
      reason: 'matched',
      reasons: ['matched', 'interviewed'],
      briefId: BRIEF,
    },
    {
      userId: DEV.id,
      displayName: 'Dev',
      reason: 'recommended',
      reasons: ['recommended'],
      briefId: DEV.brief,
    },
  ];

  it('lists who the founder may offer work to and pre-fills the brief from the row', async () => {
    const posts: unknown[] = [];
    const { fetchFn } = installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (m, p, body) => {
        if (p === '/offers/eligible-contributors') return ok(eligible);
        if (p === '/offers' && m === 'POST') {
          posts.push(body);
          return ok(offer({ myRole: 'founder', yourTurn: false }), 201);
        }
        if (p === `/offers/${OID}` && m === 'GET')
          return ok(offer({ myRole: 'founder', yourTurn: false }));
        return undefined;
      },
    });
    renderRoute('/founder/offers/new');
    const picker = await screen.findByRole('group', { name: /Contributor/ });
    expect(screen.queryByLabelText(/Contributor id/)).not.toBeInTheDocument();
    const asha = within(picker).getByRole('radio', { name: /Asha/ });
    // Opening the page doesn't move the focus into the list.
    expect(asha).not.toHaveFocus();
    expect(asha.closest('label')).toHaveTextContent('AshaMatchedalso interviewed');
    expect(within(picker).getByRole('radio', { name: /Dev/ }).closest('label')).toHaveTextContent(
      'DevRecommended',
    );

    await userEvent.type(screen.getByLabelText(/^Title/), 'Webhook retry worker');
    await userEvent.type(
      screen.getByLabelText(/^Description/),
      'Build a retry worker for failed webhooks.',
    );
    await userEvent.type(screen.getByLabelText(/^Deliverables/), 'Worker with tests');
    await userEvent.type(screen.getByLabelText(/^Amount/), '5000');
    await userEvent.click(screen.getByRole('button', { name: 'Send offer' }));
    expect(screen.getByText('Choose who to offer the work to.')).toBeInTheDocument();
    expect(posts).toHaveLength(0);

    await userEvent.click(within(picker).getByRole('radio', { name: /Dev/ }));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Make an offer to Dev');
    await userEvent.click(screen.getByRole('button', { name: 'Send offer' }));
    expect(await screen.findByRole('heading', { name: 'Waiting for Asha' })).toBeInTheDocument();
    expect(posts[0]).toMatchObject({ contributorUserId: DEV.id, briefId: DEV.brief });
    // No brief in the address: the list covers all of the founder's briefs.
    const listUrl = fetchFn.mock.calls
      .map(([input]) => String(input))
      .find((u) => u.includes('/offers/eligible-contributors'));
    expect(listUrl).not.toContain('briefId');
  });

  it('filters by the brief in the address and explains an empty list', async () => {
    const { fetchFn } = installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (_m, p) => (p === '/offers/eligible-contributors' ? ok([]) : undefined),
    });
    renderRoute(`/founder/offers/new?brief=${BRIEF}`);
    expect(
      await screen.findByText(/There is nobody you can make an offer to yet/),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Find candidates' })).toHaveAttribute(
      'href',
      '/founder/candidates',
    );
    const listUrl = fetchFn.mock.calls
      .map(([input]) => String(input))
      .find((u) => u.includes('/offers/eligible-contributors'));
    expect(listUrl).toContain(`briefId=${BRIEF}`);
  });

  it('a pre-filled contributor shows their name from the list and can be changed', async () => {
    installFakeApi({
      user: demoUser(['founder'], { id: FOUNDER.id }),
      routes: (_m, p) => (p === '/offers/eligible-contributors' ? ok(eligible) : undefined),
    });
    renderRoute(`/founder/offers/new?contributor=${DEV.id}`);
    expect(await screen.findByText('Dev')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Make an offer to Dev');
    expect(screen.queryByRole('group', { name: /Contributor/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Choose someone else' }));
    expect(screen.getByRole('group', { name: /Contributor/ })).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Dev/ })).not.toBeChecked();
    // The picker replaced the button just pressed: focus moves to its first choice, unchecked.
    expect(screen.getByRole('radio', { name: /Asha/ })).toHaveFocus();
    expect(screen.getByRole('radio', { name: /Asha/ })).not.toBeChecked();
  });
});
