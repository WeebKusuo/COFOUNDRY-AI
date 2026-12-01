import type { ReactNode } from 'react';
import { describe, expect, it } from 'vitest';
import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import type {
  CaseContextView,
  CaseReporterView,
  CaseSummaryView,
  MatchRequestView,
  MatchView,
  SprintView,
  TermsSnapshot,
} from '@cofoundry/shared';
import { renderRoute, testQueryClient } from '../../test/render';
import { walletKeys } from '../wallet/api';
import { collabKeys, useSprintActions } from './api';
import { demoUser, installFakeApi } from '../../test/fake-api';

const candidate = demoUser(['candidate'], { displayName: 'Asha' });
const founder = demoUser(['founder']);
const moderator = demoUser(['moderator'], { displayName: 'Mod' });
const RID = '1'.repeat(24);
const MID = '2'.repeat(24);
const SID = '3'.repeat(24);
const IID = '4'.repeat(24);

const terms: TermsSnapshot = {
  briefId: '5'.repeat(24),
  briefVersion: 1,
  title: 'PayPilot payment reconciliation API',
  hoursRequiredPerWeek: 8,
  commitmentMonths: 3,
  compensation: {
    type: 'paid',
    amountMinor: 200000,
    currency: 'INR',
    payer: 'founder',
    paymentDueDays: 7,
    methodNote: 'External bank/UPI transfer agreed directly.',
  },
  ipPolicyVersion: 'creator-owned-v3.0',
  trialCapHours: 10,
};
const people = {
  founder: { userId: '6'.repeat(24), displayName: 'Rohan', demoAccount: true },
  candidate: { userId: '7'.repeat(24), displayName: 'Asha', demoAccount: true },
};

function request(over: Partial<MatchRequestView> = {}): MatchRequestView {
  return {
    id: RID,
    status: 'pending',
    viewerRole: 'candidate',
    briefId: terms.briefId,
    briefTitle: terms.title,
    interviewId: IID,
    reportVersion: 1,
    message: 'Your reconciliation answers were great.',
    terms,
    ...people,
    createdAt: new Date().toISOString(),
    expiresAt: new Date(Date.now() + 7 * 86400_000).toISOString(),
    respondedAt: null,
    responseReason: null,
    withdrawReason: null,
    matchId: null,
    report: {
      interviewId: IID,
      reportVersion: 1,
      overallScore: 78.5,
      evidenceLevel: 'strong',
      openCorrections: 1,
      quarantined: false,
    },
    timeline: [{ at: new Date().toISOString(), event: 'Request sent', actor: 'founder' }],
    allowedActions: ['accept', 'decline'],
    unavailable: false,
    serverNow: new Date().toISOString(),
    ...over,
  };
}

const sprintTerms = (over: Partial<SprintView['terms']> = {}): SprintView['terms'] => ({
  title: 'Webhook ingestion endpoint',
  scope: 'Build one REST endpoint that ingests payout webhooks idempotently, with tests.',
  deliverables: ['Endpoint', 'Tests'],
  criteria: [
    { id: 'c_1', text: 'Duplicates stored once' },
    { id: 'c_2', text: 'Retry tests exist' },
  ],
  expectedHours: 6,
  deadline: new Date(Date.now() + 7 * 86400_000).toISOString(),
  compensation: terms.compensation,
  ipPolicyVersion: 'creator-owned-v3.0',
  ...over,
});

function sprint(over: Partial<SprintView> = {}): SprintView {
  const t = sprintTerms();
  return {
    id: SID,
    matchId: MID,
    status: 'awaiting_approval',
    viewerRole: 'candidate',
    proposerRole: 'founder',
    version: 2,
    termsHash: 'b'.repeat(64),
    terms: t,
    minimumCompensation: terms.compensation,
    approvals: [
      {
        role: 'founder',
        version: 2,
        termsHash: 'b'.repeat(64),
        approvedAt: new Date().toISOString(),
      },
    ],
    history: [
      {
        version: 1,
        terms: sprintTerms({ expectedHours: 4 }),
        termsHash: 'a'.repeat(64),
        changedAt: new Date().toISOString(),
        changedBy: 'founder',
      },
      {
        version: 2,
        terms: t,
        termsHash: 'b'.repeat(64),
        changedAt: new Date().toISOString(),
        changedBy: 'founder',
      },
    ],
    createdAt: new Date().toISOString(),
    sentAt: new Date().toISOString(),
    startedAt: null,
    submittedAt: null,
    reviewedAt: null,
    completedAt: null,
    cancelledAt: null,
    submission: null,
    review: null,
    acknowledgements: [],
    terminalReason: null,
    terminalNote: null,
    reviewDueAt: null,
    acknowledgementDueAt: null,
    timeline: [],
    allowedActions: ['approve', 'reject', 'cancel'],
    ...people,
    serverNow: new Date().toISOString(),
    ...over,
  };
}

function match(over: Partial<MatchView> = {}): MatchView {
  return {
    id: MID,
    requestId: RID,
    status: 'active',
    viewerRole: 'candidate',
    briefId: terms.briefId,
    briefTitle: terms.title,
    terms,
    ...people,
    interviewId: IID,
    startedAt: new Date().toISOString(),
    endedAt: null,
    endReason: null,
    endNote: null,
    sprint: {
      id: SID,
      status: 'awaiting_approval',
      version: 2,
      title: 'Webhook',
      deadline: sprintTerms().deadline,
    },
    allowedActions: ['end'],
    unavailable: false,
    serverNow: new Date().toISOString(),
    ...over,
  };
}

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });

/**
 * Matches the innermost element whose whole text is `text`. A Berry amount renders as the mark,
 * the figure and the unit in separate spans, so "2,000 Berry" is never one text node.
 */
const wholeText = (text: string) => (_content: string, el: Element | null) =>
  el?.textContent === text && Array.from(el.children).every((c) => c.textContent !== text);
const list = (data: unknown[]) => ({
  status: 200,
  body: { data, nextCursor: null, requestId: 'r' },
});

function recorder(
  handler: (m: string, p: string, b: unknown) => { status: number; body?: unknown } | undefined,
) {
  const calls: Array<{
    method: string;
    path: string;
    body: unknown;
    headers: Record<string, string>;
  }> = [];
  return {
    calls,
    routes: (method: string, path: string, body: unknown, headers: Record<string, string>) => {
      calls.push({ method, path, body, headers });
      return handler(method, path, body);
    },
  };
}

describe('Phase 11 — requests and matches UI', () => {
  it('candidate inbox has separate tabs; accepting creates the match', async () => {
    let current = request();
    const a = recorder((m, p) => {
      if (p === '/interviews') return list([]);
      if (p === '/match-requests' && m === 'GET') return list([current]);
      if (p === `/match-requests/${RID}` && m === 'GET') return ok(current);
      if (p === `/match-requests/${RID}/accept`) {
        current = request({ status: 'accepted', matchId: MID, allowedActions: ['view_match'] });
        return ok({ request: current, match: match() });
      }
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute('/candidate/inbox?tab=requests');
    const tab = await screen.findByRole('tab', { name: /Collaboration requests/ });
    expect(tab).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: /Interview invitations/ })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('link', { name: terms.title }));
    expect(await screen.findByText('Your reconciliation answers were great.')).toBeInTheDocument();
    expect(screen.getByText(/1 correction request\(s\) are open/)).toBeInTheDocument();
    // The stored evidenceLevel is a band of the AI score, labelled as such.
    expect(screen.getByText('AI score band')).toBeInTheDocument();
    expect(screen.getByText('High AI score band')).toBeInTheDocument();
    expect(screen.queryByText('Evidence')).not.toBeInTheDocument();
    expect(screen.getByText(/You retain ownership/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Accept and match' }));
    expect(await screen.findByRole('link', { name: 'Open the match' })).toHaveAttribute(
      'href',
      `/candidate/matches/${MID}`,
    );
    const call = a.calls.find((c) => c.path.endsWith('/accept'))!;
    expect(call.headers['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('shows the unavailable state without any actions after a block', async () => {
    const r = request({
      status: 'withdrawn',
      withdrawReason: 'unavailable',
      unavailable: true,
      allowedActions: [],
    });
    installFakeApi({
      user: candidate,
      routes: (_m, p) => (p === `/match-requests/${RID}` ? ok(r) : undefined),
    });
    renderRoute(`/candidate/requests/${RID}`);
    expect(
      await screen.findByText('This collaboration is no longer available'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Accept and match' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Block/ })).not.toBeInTheDocument();
  });

  it('a participant ends a match with a reason', async () => {
    const m = match({ sprint: null, allowedActions: ['end', 'propose_sprint'] });
    const a = recorder((meth, p) => {
      if (p === `/matches/${MID}` && meth === 'GET') return ok(m);
      if (p === `/matches/${MID}/end`) return ok({ ...m, status: 'ended', allowedActions: [] });
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute(`/candidate/matches/${MID}`);
    expect(
      await screen.findByRole('button', { name: 'Propose a trial sprint' }),
    ).toBeInTheDocument();
    const end = screen.getByRole('button', { name: 'End match' });
    expect(end).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Reason \(shared/), 'Timing does not work');
    await userEvent.click(end);
    expect(a.calls.find((c) => c.path.endsWith('/end'))!.body).toEqual({
      reason: 'Timing does not work',
    });
  });
});

describe('Phase 12-13 — sprint UI', () => {
  it('approval requires explicit agreement to the exact version and hash; shows what changed', async () => {
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match());
      if (p === `/sprints/${SID}` && m === 'GET') return ok(sprint());
      if (p === `/sprints/${SID}/approve`)
        return ok(sprint({ status: 'active', allowedActions: ['submit', 'cancel'] }));
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute(`/candidate/matches/${MID}`);
    const diff = await screen.findByRole('table', { name: 'Changed terms' });
    expect(within(diff).getByText('Expected hours')).toBeInTheDocument();
    expect(within(diff).getByText('4 hours')).toBeInTheDocument();
    expect(within(diff).getByText('6 hours')).toBeInTheDocument();
    const approve = screen.getByRole('button', { name: 'Approve and start the sprint' });
    expect(approve).toBeDisabled();
    await userEvent.click(screen.getByLabelText(/I approve version 2 of these terms/));
    await userEvent.click(approve);
    expect(a.calls.find((c) => c.path.endsWith('/approve'))!.body).toEqual({
      expectedVersion: 2,
      termsHash: 'b'.repeat(64),
    });
  });

  it('legacy unpaid terms cannot be approved and nothing sends acknowledgeUnpaid', async () => {
    const unpaid = sprint({
      terms: sprintTerms({ compensation: { type: 'unpaid' } }),
      history: [],
    });
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match());
      if (p === `/sprints/${SID}` && m === 'GET') return ok(unpaid);
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute(`/candidate/matches/${MID}`);
    expect(await screen.findByText('These terms need an amount in Berry')).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/I approve version 2/));
    expect(screen.getByRole('button', { name: 'Approve and start the sprint' })).toBeDisabled();
    expect(screen.queryByLabelText(/No monetary payment promised/)).not.toBeInTheDocument();
  });

  it('shows the payment card and words INSUFFICIENT_BALANCE for the contributor', async () => {
    const s = sprint({
      history: [],
      payment: {
        amountBerry: 2000,
        status: 'not_funded',
        heldAt: null,
        settledAt: null,
        releasedBerry: 0,
        returnedBerry: 0,
        fundsAvailable: null,
        resolution: null,
        notice: 'Trial sprints are paid.',
      },
    });
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match());
      if (p === `/sprints/${SID}` && m === 'GET') return ok(s);
      if (p === `/sprints/${SID}/approve`)
        return {
          status: 409,
          body: {
            error: {
              code: 'INSUFFICIENT_BALANCE',
              message: 'The founder has not added enough Berry.',
            },
            requestId: 'r',
          },
        };
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute(`/candidate/matches/${MID}`);
    const card = await screen.findByRole('region', { name: 'Payment' });
    expect(within(card).getByText('Not funded yet')).toBeInTheDocument();
    expect(within(card).getByText(wholeText('2,000 Berry'))).toBeInTheDocument();
    expect(within(card).getByText(/Don’t start yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/I approve version 2/));
    await userEvent.click(screen.getByRole('button', { name: 'Approve and start the sprint' }));
    expect(
      await screen.findByText(/The founder needs to add Berry before the sprint can start/),
    ).toHaveTextContent('your approval was not recorded, try again later');
    expect(a.calls.find((c) => c.path.endsWith('/approve'))!.body).toEqual({
      expectedVersion: 2,
      termsHash: 'b'.repeat(64),
    });
  });

  it('prompts the founder to add Berry before approving and maps INSUFFICIENT_BALANCE', async () => {
    const s = sprint({
      viewerRole: 'founder',
      proposerRole: 'candidate',
      history: [],
      approvals: [
        {
          role: 'candidate',
          version: 2,
          termsHash: 'b'.repeat(64),
          approvedAt: new Date().toISOString(),
        },
      ],
      payment: {
        amountBerry: 2000,
        status: 'not_funded',
        heldAt: null,
        settledAt: null,
        releasedBerry: 0,
        returnedBerry: 0,
        fundsAvailable: false,
        resolution: null,
        notice: 'Trial sprints are paid.',
      },
    });
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match({ viewerRole: 'founder' }));
      if (p === `/sprints/${SID}` && m === 'GET') return ok(s);
      if (p === `/sprints/${SID}/approve`)
        return {
          status: 409,
          body: {
            error: { code: 'INSUFFICIENT_BALANCE', message: 'Add Berry to your wallet first.' },
            requestId: 'r',
          },
        };
      return undefined;
    });
    installFakeApi({ user: founder, routes: a.routes });
    renderRoute(`/founder/matches/${MID}`);
    expect(await screen.findByText('Add Berry before approving')).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/I approve version 2/));
    await userEvent.click(screen.getByRole('button', { name: 'Approve and start the sprint' }));
    expect(await screen.findByText('Add Berry to approve')).toBeInTheDocument();
    for (const link of screen.getAllByRole('link', { name: 'Add Berry' })) {
      expect(link).toHaveAttribute('href', '/founder/wallet');
    }
  });

  it('a held and then released payment is shown to both participants', async () => {
    const s = sprint({
      status: 'completed',
      history: [],
      allowedActions: [],
      completedAt: new Date().toISOString(),
      payment: {
        amountBerry: 2000,
        status: 'released',
        heldAt: new Date().toISOString(),
        settledAt: new Date().toISOString(),
        releasedBerry: 2000,
        returnedBerry: 0,
        fundsAvailable: null,
        resolution: null,
        notice: 'Trial sprints are paid.',
      },
    });
    installFakeApi({
      user: candidate,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(match({ status: 'completed' }))
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/candidate/matches/${MID}`);
    const card = await screen.findByRole('region', { name: 'Payment' });
    // Status badge plus the "paid to the contributor" amount row.
    expect(within(card).getAllByText('Paid to the contributor')).toHaveLength(2);
    expect(within(card).getAllByText(wholeText('2,000 Berry'))).toHaveLength(2);
  });

  it('the proposal form offers paid Berry terms only and sends amountMinor = Berry × 100', async () => {
    const m = match({
      sprint: null,
      allowedActions: ['end', 'propose_sprint'],
      viewerRole: 'founder',
    });
    const a = recorder((meth, p) => {
      if (p === `/matches/${MID}` && meth === 'GET') return ok(m);
      if (p === `/matches/${MID}/sprints` && meth === 'POST')
        return ok(sprint({ viewerRole: 'founder' }), 201);
      if (p === `/sprints/${SID}`) return ok(sprint({ viewerRole: 'founder' }));
      return undefined;
    });
    installFakeApi({ user: founder, routes: a.routes });
    renderRoute(`/founder/matches/${MID}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Propose a trial sprint' }));
    const form = screen.getByRole('region', { name: 'Propose a trial sprint' });
    expect(within(form).getByText(/Trial sprints are always paid/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/^Type/)).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Unpaid' })).not.toBeInTheDocument();
    const amount = screen.getByLabelText(/Amount \(Berry\)/);
    // The brief promised ₹2,000; the sprint can't offer less.
    expect(amount).toHaveValue('2000');
    await userEvent.type(screen.getByLabelText(/^Title/), 'Webhook ingestion endpoint');
    await userEvent.type(
      screen.getByLabelText(/^Scope/),
      'Build one REST endpoint that ingests payout webhooks idempotently, with tests.',
    );
    await userEvent.type(screen.getByLabelText(/^Deliverables/), 'Endpoint');
    await userEvent.type(screen.getByLabelText(/acceptance criteria/), 'Duplicates stored once');
    await userEvent.clear(amount);
    await userEvent.type(amount, '1500');
    await userEvent.click(screen.getByRole('button', { name: 'Save draft proposal' }));
    expect(screen.getByText(/the sprint can’t offer less/)).toBeInTheDocument();
    await userEvent.clear(amount);
    await userEvent.type(amount, '2500');
    await userEvent.click(screen.getByRole('button', { name: 'Save draft proposal' }));
    await waitFor(() =>
      expect(a.calls.some((c) => c.path === `/matches/${MID}/sprints`)).toBe(true),
    );
    const body = a.calls.find((c) => c.path === `/matches/${MID}/sprints`)!.body as {
      compensation: unknown;
    };
    expect(body.compensation).toEqual({
      type: 'paid',
      amountMinor: 250_000,
      currency: 'INR',
      payer: 'founder',
      paymentDueDays: 7,
      methodNote: 'External bank/UPI transfer agreed directly.',
    });
  });

  it('submission validates the link before sending and requires the attestation', async () => {
    const s = sprint({ status: 'active', allowedActions: ['submit', 'cancel'], history: [] });
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match());
      if (p === `/sprints/${SID}` && m === 'GET') return ok(s);
      if (p === `/sprints/${SID}/submit`) return ok({ ...s, status: 'submitted' });
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute(`/candidate/matches/${MID}`);
    const url = await screen.findByLabelText(/Link to your work/);
    await userEvent.type(url, 'http://example.com/x');
    expect(screen.getByText('Only https:// links are accepted.')).toBeInTheDocument();
    const submit = screen.getByRole('button', { name: 'Submit work' });
    expect(submit).toBeDisabled();
    await userEvent.clear(url);
    await userEvent.type(url, 'https://github.com/asha/pr/1');
    expect(submit).toBeDisabled();
    await userEvent.click(screen.getByLabelText(/The founder may view this link/));
    await userEvent.click(submit);
    expect(a.calls.find((c) => c.path.endsWith('/submit'))!.body).toEqual({
      url: 'https://github.com/asha/pr/1',
      sharePermissionAcknowledged: true,
    });
  });

  it('the founder reviews every agreed criterion with evidence', async () => {
    const s = sprint({
      viewerRole: 'founder',
      status: 'submitted',
      allowedActions: ['review', 'cancel'],
      history: [],
      submission: {
        url: 'https://github.com/asha/pr/1',
        note: 'See README',
        sharePermissionAcknowledged: true,
        submittedAt: new Date().toISOString(),
      },
      reviewDueAt: new Date(Date.now() + 7 * 86400_000).toISOString(),
    });
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match({ viewerRole: 'founder' }));
      if (p === `/sprints/${SID}` && m === 'GET') return ok(s);
      if (p === `/sprints/${SID}/review`) return ok(s);
      return undefined;
    });
    installFakeApi({ user: founder, routes: a.routes });
    renderRoute(`/founder/matches/${MID}`);
    expect(await screen.findByText('Review due')).toBeInTheDocument();
    const record = screen.getByRole('button', { name: 'Record review' });
    const groups = screen
      .getAllByRole('group')
      .filter((g) => /Criterion \d/.test(g.textContent ?? ''));
    expect(groups).toHaveLength(2);
    for (const [i, g] of groups.entries()) {
      await userEvent.selectOptions(
        within(g).getByLabelText('Outcome'),
        i === 0 ? 'met' : 'partially_met',
      );
      if (i === 0) expect(record).toBeDisabled();
      await userEvent.type(within(g).getByLabelText('Evidence and feedback'), `Evidence ${i + 1}`);
    }
    await userEvent.click(record);
    expect(a.calls.find((c) => c.path.endsWith('/review'))!.body).toEqual({
      criteriaResults: [
        { criterionId: 'c_1', outcome: 'met', reason: 'Evidence 1' },
        { criterionId: 'c_2', outcome: 'partially_met', reason: 'Evidence 2' },
      ],
    });
  });

  it('a completed sprint shows the summary and no actions', async () => {
    const s = sprint({
      status: 'completed',
      terminalReason: 'completed',
      allowedActions: [],
      history: [],
      completedAt: new Date().toISOString(),
      review: {
        version: 1,
        criteriaResults: [
          { criterionId: 'c_1', outcome: 'met', reason: 'Yes' },
          { criterionId: 'c_2', outcome: 'met', reason: 'Yes' },
        ],
        overallOutcome: 'met',
        summary: '',
        reviewedAt: new Date().toISOString(),
      },
      acknowledgements: [
        { role: 'founder', reviewVersion: 1, disagreementNote: '', at: new Date().toISOString() },
        {
          role: 'candidate',
          reviewVersion: 1,
          disagreementNote: 'Fine',
          at: new Date().toISOString(),
        },
      ],
    });
    installFakeApi({
      user: candidate,
      routes: (_m, p) =>
        p === `/matches/${MID}`
          ? ok(match({ status: 'completed', allowedActions: [] }))
          : p === `/sprints/${SID}`
            ? ok(s)
            : undefined,
    });
    renderRoute(`/candidate/matches/${MID}`);
    expect(await screen.findByText('Completed trial', { selector: 'p' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Cancel sprint|Acknowledge|Record review/ }),
    ).not.toBeInTheDocument();
  });
});

describe('Phase 14 — safety and moderation UI', () => {
  it('safety page lists own blocks and cases, labelling claims as unverified', async () => {
    const cases: CaseReporterView[] = [
      {
        id: '8'.repeat(24),
        kind: 'report',
        category: 'sprint_dispute',
        targetType: 'sprint',
        targetId: SID,
        text: 'Asked for work outside scope.',
        status: 'open',
        verified: false,
        resolutionText: null,
        displayCorrection: null,
        hold: null,
        openedAt: new Date().toISOString(),
        resolvedAt: null,
      },
    ];
    const a = recorder((m, p) => {
      if (p === '/blocks' && m === 'GET')
        return ok([
          {
            targetUserId: people.founder.userId,
            displayName: 'Rohan',
            createdAt: new Date().toISOString(),
          },
        ]);
      if (p === '/cases') return list(cases);
      if (p === `/blocks/${people.founder.userId}`) return { status: 204 };
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute('/candidate/account');
    expect(await screen.findByText('Your claim (not a verified finding)')).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'Unblock Rohan' }));
    expect(
      a.calls.some((c) => c.method === 'DELETE' && c.path === `/blocks/${people.founder.userId}`),
    ).toBe(true);
  });

  it('moderator claims a case, reads evidence and records an audited decision', async () => {
    const CID = '9'.repeat(24);
    let assigned = false;
    const summary = (): CaseSummaryView => ({
      id: CID,
      kind: 'correction',
      category: 'assessment_error',
      targetType: 'report',
      status: assigned ? 'in_review' : 'open',
      assignedToMe: assigned,
      assigned,
      openedAt: new Date().toISOString(),
      resolvedAt: null,
    });
    const ctx = (): CaseContextView => ({
      case: {
        ...summary(),
        text: 'The AI ignored my retry answer.',
        reporterUserId: people.candidate.userId,
        targetUserId: null,
        targetId: IID,
        resolutionText: null,
        displayCorrection: null,
        hold: null,
        notes: [],
        quarantinedReport: false,
        suspendedTarget: false,
      },
      participants: [
        {
          userId: people.candidate.userId,
          displayName: 'Asha',
          role: 'reporter',
          status: 'active',
        },
      ],
      evidence: [{ label: 'Q1 evaluated (75)', value: 'Walk me through…\nAnswer: …' }],
      relatedOpenCases: 0,
    });
    const a = recorder((m, p) => {
      if (p === '/admin/cases') return list([summary()]);
      if (p === `/admin/cases/${CID}` && m === 'GET') return ok(summary());
      if (p === `/admin/cases/${CID}/claim`) {
        assigned = true;
        return ok(summary());
      }
      if (p === `/admin/cases/${CID}/context`)
        return assigned
          ? ok(ctx())
          : {
              status: 403,
              body: { error: { code: 'FORBIDDEN', message: 'Claim first.' }, requestId: 'r' },
            };
      if (p === `/admin/cases/${CID}/resolve`)
        return ok({ ...ctx(), case: { ...ctx().case, status: 'resolved' } });
      return undefined;
    });
    installFakeApi({ user: moderator, routes: a.routes });
    renderRoute(`/moderator/cases/${CID}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Claim case' }));
    expect(await screen.findByText('The AI ignored my retry answer.')).toBeInTheDocument();
    expect(screen.getByText('Q1 evaluated (75)')).toBeInTheDocument();
    expect(
      a.calls.filter((c) => c.path.endsWith('/context') && c.method === 'GET').length,
    ).toBeGreaterThan(0);
    await userEvent.type(screen.getByLabelText(/Resolution \(the reporter sees this\)/), 'Upheld.');
    await userEvent.type(screen.getByLabelText(/Display correction/), 'Q2 mentions retries.');
    await userEvent.click(screen.getByRole('button', { name: 'Record decision' }));
    const resolve = a.calls.find((c) => c.path.endsWith('/resolve'))!;
    expect(resolve.body).toEqual({
      decision: 'resolved',
      resolutionText: 'Upheld.',
      displayCorrection: 'Q2 mentions retries.',
      quarantineReport: false,
      suspendTarget: false,
    });
    expect(resolve.headers['Idempotency-Key']).toBeTruthy();
  });
});

describe('screens that depend on Berry stay fresh', () => {
  function setup(approve: () => { status: number; body?: unknown }) {
    installFakeApi({
      user: founder,
      routes: (m, p) => (m === 'POST' && p === `/sprints/${SID}/approve` ? approve() : undefined),
    });
    const qc = testQueryClient();
    qc.setQueryData(walletKeys.wallet, { funds: 2000 });
    qc.setQueryData(walletKeys.transactions, { pages: [], pageParams: [] });
    qc.setQueryData(collabKeys.match(MID), match());
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useSprintActions(SID), { wrapper });
    return { qc, result };
  }
  const stale = (qc: QueryClient, key: readonly unknown[]) =>
    qc.getQueryState(key)?.isInvalidated ?? false;

  it('approving a sprint (which holds Berry) refreshes the wallet, history and match', async () => {
    const { qc, result } = setup(() => ok(sprint({ status: 'active' })));
    await act(() =>
      result.current.approve.mutateAsync({ expectedVersion: 2, termsHash: 'b'.repeat(64) }),
    );
    expect(stale(qc, walletKeys.wallet)).toBe(true);
    expect(stale(qc, walletKeys.transactions)).toBe(true);
    expect(stale(qc, collabKeys.match(MID))).toBe(true);
  });

  it('a refused sprint action also re-reads the wallet', async () => {
    const { qc, result } = setup(() => ({
      status: 409,
      body: {
        error: { code: 'INSUFFICIENT_BALANCE', message: 'Not enough Berry.' },
        requestId: 'r',
      },
    }));
    await act(async () => {
      await result.current.approve
        .mutateAsync({ expectedVersion: 2, termsHash: 'b'.repeat(64) })
        .catch(() => undefined);
    });
    await waitFor(() => expect(stale(qc, walletKeys.wallet)).toBe(true));
  });
});

describe('paid sprints: claim window and legacy payment labels', () => {
  const DAY = 86_400_000;
  const held = (over: Partial<NonNullable<SprintView['payment']>> = {}) => ({
    amountBerry: 2000,
    status: 'held' as const,
    heldAt: new Date().toISOString(),
    settledAt: null,
    releasedBerry: 0,
    returnedBerry: 0,
    fundsAvailable: null,
    resolution: null,
    claimDeadline: null,
    claimState: null,
    notice: 'Trial sprints are paid.',
    ...over,
  });
  const ended = (payment: SprintView['payment'], over: Partial<SprintView> = {}) =>
    sprint({
      status: 'cancelled',
      terminalReason: 'participant_cancelled',
      startedAt: new Date().toISOString(),
      cancelledAt: new Date().toISOString(),
      history: [],
      allowedActions: [],
      payment,
      ...over,
    });

  it('the contributor claims payment for work done through a sprint report', async () => {
    const window = held({
      claimDeadline: new Date(Date.now() + 6 * DAY + 3_600_000).toISOString(),
      claimState: 'open',
    });
    let current = ended(window, { allowedActions: ['claim_payment'] });
    const a = recorder((m, p) => {
      if (p === `/matches/${MID}`) return ok(match({ status: 'ended', allowedActions: [] }));
      if (p === `/sprints/${SID}` && m === 'GET') return ok(current);
      if (p === '/reports' && m === 'POST') {
        current = ended({ ...window, claimState: 'claimed' });
        return ok({ id: 'c'.repeat(24), status: 'open' }, 201);
      }
      return undefined;
    });
    installFakeApi({ user: candidate, routes: a.routes });
    renderRoute(`/candidate/matches/${MID}`);
    const payment = await screen.findByRole('region', { name: 'Payment' });
    expect(within(payment).getByText('Claim window open')).toBeInTheDocument();
    expect(within(payment).getByText(/stays held until .*\(6 days left\)/)).toBeInTheDocument();

    const claim = screen.getByRole('region', { name: 'Claim payment for work done' });
    await userEvent.click(
      within(claim).getByRole('button', { name: 'Claim payment for work done' }),
    );
    // The form replaces the button just pressed: its field takes the focus, and Back returns it.
    expect(within(claim).getByLabelText(/The work you did/)).toHaveFocus();
    await userEvent.click(within(claim).getByRole('button', { name: 'Back' }));
    expect(
      within(claim).getByRole('button', { name: 'Claim payment for work done' }),
    ).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(within(claim).getByLabelText(/The work you did/)).toHaveFocus();
    const send = within(claim).getByRole('button', { name: 'Send claim' });
    expect(send).toBeDisabled();
    await userEvent.type(
      within(claim).getByLabelText(/The work you did/),
      'Endpoint and duplicate tests were done before the sprint ended.',
    );
    await userEvent.click(send);
    // The sprint is read again: the claim is recorded and the action is gone.
    expect(await within(payment).findByText('Payment claimed')).toBeInTheDocument();
    const post = a.calls.find((c) => c.path === '/reports')!;
    expect(post.body).toEqual({
      targetType: 'sprint',
      targetId: SID,
      category: 'sprint_dispute',
      text: 'Endpoint and duplicate tests were done before the sprint ended.',
    });
    expect(post.headers['Idempotency-Key']).toMatch(/^[0-9a-f-]{36}$/);
    expect(
      screen.queryByRole('region', { name: 'Claim payment for work done' }),
    ).not.toBeInTheDocument();
  });

  it('Berry held after an unsubmitted sprint ended is explained by the open report', async () => {
    // The contributor (or the deadline) ended the sprint before submission while a sprint report
    // was open: the server keeps the Berry for an administrator without a claim window.
    const s = ended(held(), { submittedAt: null, terminalReason: 'participant_cancelled' });
    installFakeApi({
      user: candidate,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(match({ status: 'ended', allowedActions: [] }))
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/candidate/matches/${MID}`);
    const payment = await screen.findByRole('region', { name: 'Payment' });
    expect(
      within(payment).getByText('Held while CoFoundry reviews this sprint'),
    ).toBeInTheDocument();
    expect(payment).toHaveTextContent(
      'The sprint ended while a report about it was open, so an administrator decides how the held Berry is split.',
    );
    expect(payment).not.toHaveTextContent('after work was submitted');
  });

  it('Berry held after a submitted sprint ended says the work was submitted', async () => {
    const s = ended(held(), { submittedAt: new Date().toISOString() });
    installFakeApi({
      user: candidate,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(match({ status: 'ended', allowedActions: [] }))
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/candidate/matches/${MID}`);
    const payment = await screen.findByRole('region', { name: 'Payment' });
    expect(payment).toHaveTextContent(
      'The sprint ended after work was submitted, so an administrator decides how the held Berry is split.',
    );
  });

  it('the founder reads the claim window and the claimed state', async () => {
    const s = ended(
      held({
        claimDeadline: new Date(Date.now() + 3 * DAY + 3_600_000).toISOString(),
        claimState: 'open',
      }),
      { viewerRole: 'founder' },
    );
    installFakeApi({
      user: founder,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(match({ status: 'ended', viewerRole: 'founder', allowedActions: [] }))
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/founder/matches/${MID}`);
    const payment = await screen.findByRole('region', { name: 'Payment' });
    expect(
      within(payment).getByText(/the contributor can claim payment for work already done/),
    ).toHaveTextContent(/\(3 days left\).*Without a claim it comes back to you then\./);
    expect(
      screen.queryByRole('button', { name: 'Claim payment for work done' }),
    ).not.toBeInTheDocument();
  });

  it('labels legacy sprints and explains them with the server notice', async () => {
    const notice =
      'This trial sprint started before CoFoundry held Berry in escrow. No Berry is held for it.';
    const s = sprint({
      status: 'active',
      startedAt: new Date().toISOString(),
      history: [],
      allowedActions: ['submit', 'cancel'],
      payment: held({ status: 'legacy_unfunded', heldAt: null, notice }),
    });
    installFakeApi({
      user: candidate,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(match())
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/candidate/matches/${MID}`);
    const payment = await screen.findByRole('region', { name: 'Payment' });
    expect(within(payment).getByText('Paid outside CoFoundry')).toBeInTheDocument();
    expect(within(payment).getByText('No Berry is held for this sprint')).toBeInTheDocument();
    expect(within(payment).getAllByText(notice)).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Cancel the sprint' })).toHaveTextContent(
      'No Berry is held for this sprint.',
    );
  });

  it('ending the match of a legacy sprint doesn’t promise held Berry to the founder', async () => {
    const s = sprint({
      viewerRole: 'founder',
      status: 'active',
      startedAt: new Date().toISOString(),
      history: [],
      allowedActions: ['submit', 'cancel'],
      payment: held({ status: 'legacy_unpaid', heldAt: null, notice: 'No Berry is held.' }),
    });
    installFakeApi({
      user: founder,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(
              match({
                viewerRole: 'founder',
                sprint: { ...match().sprint!, status: 'active' },
              }),
            )
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/founder/matches/${MID}`);
    // Wait for the sprint (the payment status decides the End-the-match copy).
    expect(await screen.findByRole('region', { name: 'Payment' })).toBeInTheDocument();
    const end = screen.getByRole('region', { name: 'End the match' });
    expect(end).toHaveTextContent('An unfinished sprint is cancelled. This cannot be undone.');
    expect(end).not.toHaveTextContent('held Berry');
  });

  it('tells the founder that cancelling started work keeps the Berry for the claim window', async () => {
    const s = sprint({
      viewerRole: 'founder',
      status: 'active',
      startedAt: new Date().toISOString(),
      history: [],
      allowedActions: ['cancel'],
      payment: held(),
    });
    installFakeApi({
      user: founder,
      routes: (m, p) =>
        p === `/matches/${MID}`
          ? ok(
              match({
                viewerRole: 'founder',
                sprint: { ...match().sprint!, status: 'active' },
              }),
            )
          : p === `/sprints/${SID}` && m === 'GET'
            ? ok(s)
            : undefined,
    });
    renderRoute(`/founder/matches/${MID}`);
    const cancel = await screen.findByRole('region', { name: 'Cancel the sprint' });
    expect(cancel).toHaveTextContent(
      'the held Berry stays held for a few days after you cancel (or end the match): the contributor can claim payment for work already done',
    );
    expect(cancel).not.toHaveTextContent('Any held Berry goes back to the founder.');
    expect(screen.getByRole('region', { name: 'End the match' })).toHaveTextContent(
      'the held Berry stays held for a few days so the contributor can claim payment',
    );
  });
});
