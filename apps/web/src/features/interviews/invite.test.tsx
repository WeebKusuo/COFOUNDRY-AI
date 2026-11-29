import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { InterviewAvailability, InterviewSessionView, PlanView } from '@cofoundry/shared';
import { renderWithProviders } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import { usePlan } from '../billing/api';
import { InviteAction } from './InviteAction';
import { useInterview, useInterviewActions } from './api';

vi.mock('./monaco-setup', () => {
  throw new Error('no monaco in tests');
});

const founder = demoUser(['founder']);
const BRIEF = 'b'.repeat(24);
const ID = 'a'.repeat(24);
const UNAVAILABLE =
  'The AI interviewer is not configured on this server, so interviews cannot be requested right now. No interview request was used.';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const fail = (status: number, code: string, message: string) => ({
  status,
  body: { error: { code, message }, requestId: 'r' },
});

function plan(over: Partial<PlanView> = {}): PlanView {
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
    paymentsEnabled: true,
    priceInr: 499,
    periodDays: 30,
    benefits: ['5 interview requests every 30 days', '30 days of access per payment'],
    periodResetsAt: null,
    blockedReason: null,
    ...over,
  };
}

function availability(over: Partial<InterviewAvailability> = {}): InterviewAvailability {
  return {
    interviewsAvailable: true,
    message: null,
    providers: ['mock:mock-deterministic-v1'],
    codeExecution: { available: true, message: null },
    refundsUnstartedInvitations: true,
    ...over,
  };
}

function backend(options: {
  plan?: () => PlanView;
  availability?: () => { status: number; body: unknown };
  invite?: () => { status: number; body: unknown };
}) {
  const calls: Array<{ method: string; path: string }> = [];
  const routes = (method: string, path: string) => {
    calls.push({ method, path });
    if (path === '/billing/plan') return ok((options.plan ?? (() => plan()))());
    if (path === '/interviews/availability') {
      return (options.availability ?? (() => ok(availability())))();
    }
    if (path === '/interviews' && method === 'POST') {
      return (options.invite ?? (() => fail(500, 'INTERNAL_ERROR', 'unexpected')))();
    }
    return undefined;
  };
  return { routes, calls };
}

function renderInvite() {
  return renderWithProviders(
    <InviteAction
      briefId={BRIEF}
      batchId={'c'.repeat(24)}
      candidateUserId={'d'.repeat(24)}
      displayName="Dev"
      usable
      existing={undefined}
      describedById="dev-invite"
    />,
  );
}

describe('invite action: interview availability', () => {
  it('disables the invitation with the server’s reason when interviews are unavailable', async () => {
    const api = backend({
      availability: () => ok(availability({ interviewsAvailable: false, message: UNAVAILABLE })),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    const invite = screen.getByRole('button', { name: 'Invite to interview' });
    await waitFor(() => expect(invite).toBeDisabled());
    expect(invite).toHaveAccessibleDescription(UNAVAILABLE);
    expect(api.calls.some((c) => c.method === 'POST')).toBe(false);
  });

  it('keeps the invitation usable when the availability check cannot be read', async () => {
    const api = backend({ availability: () => fail(404, 'NOT_FOUND', 'Not found.') });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await waitFor(() =>
      expect(api.calls.some((c) => c.path === '/interviews/availability')).toBe(true),
    );
    expect(screen.getByRole('button', { name: 'Invite to interview' })).toBeEnabled();
  });

  it('shows a 503 from the server and then blocks further attempts', async () => {
    let available = true;
    const api = backend({
      availability: () =>
        ok(
          available
            ? availability()
            : availability({ interviewsAvailable: false, message: UNAVAILABLE }),
        ),
      invite: () => {
        available = false;
        return fail(503, 'SERVICE_UNAVAILABLE', UNAVAILABLE);
      },
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Send invitation' }));
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText('Interviews can’t be requested right now')).toBeInTheDocument();
    expect(alert).toHaveTextContent('No interview request was used.');
    // The availability check is re-read, so the invitation can't be sent again.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send invitation' })).toBeDisabled(),
    );
    expect(api.calls.filter((c) => c.method === 'POST')).toHaveLength(1);
  });

  it('tells the founder that an invitation ending before the interview gives the request back', async () => {
    installFakeApi({ user: founder, routes: backend({}).routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    expect(
      await screen.findByText(/before the interview starts, the request is given back/),
    ).toBeInTheDocument();
  });

  it('does not promise a refund when the server does not give requests back', async () => {
    const api = backend({
      availability: () => ok(availability({ refundsUnstartedInvitations: false })),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await waitFor(() =>
      expect(api.calls.some((c) => c.path === '/interviews/availability')).toBe(true),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    await screen.findByRole('button', { name: 'Send invitation' });
    expect(screen.queryByText(/the request is given back/)).toBeNull();
  });
});

describe('invite action: plan blocked reason', () => {
  it('says when this period’s requests come back instead of asking a subscriber to subscribe', async () => {
    const resets = '2026-12-15T00:00:00.000Z';
    const api = backend({
      plan: () =>
        plan({
          plan: 'subscribed',
          subscription: {
            status: 'active',
            currentPeriodStart: '2026-11-15T00:00:00.000Z',
            currentPeriodEnd: '2027-01-14T00:00:00.000Z',
            renewsManually: true,
            daysLeft: 46,
          },
          periodQuota: 5,
          periodUsed: 5,
          freeRemaining: 0,
          remainingRequests: 0,
          canRequestInterview: false,
          periodResetsAt: resets,
          blockedReason: 'period_quota_used',
        }),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    const send = await screen.findByRole('button', { name: 'Send invitation' });
    await waitFor(() => expect(send).toBeDisabled());
    expect(send).toHaveAccessibleDescription(
      /You’ve used the 5 interview requests included in this period of your plan.*More become available on/,
    );
    expect(screen.getByText(/More become available on/)).toHaveTextContent(
      new Date(resets).getFullYear().toString(),
    );
    expect(screen.queryByRole('link', { name: /Subscribe for/ })).toBeNull();
    expect(screen.getByRole('link', { name: 'See your plan' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
  });

  it('asks to renew when the plan ends before another period starts', async () => {
    const api = backend({
      plan: () =>
        plan({
          plan: 'subscribed',
          subscription: {
            status: 'active',
            currentPeriodStart: '2026-11-15T00:00:00.000Z',
            currentPeriodEnd: '2026-12-15T00:00:00.000Z',
            renewsManually: true,
            daysLeft: 16,
          },
          periodQuota: 5,
          periodUsed: 5,
          freeRemaining: 0,
          remainingRequests: 0,
          canRequestInterview: false,
          periodResetsAt: null,
          blockedReason: 'period_quota_used',
        }),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    expect(
      await screen.findByText(/renew it for more requests in the next period/),
    ).toBeInTheDocument();
  });

  it('keeps the subscribe link for a free plan that is used up', async () => {
    const api = backend({
      plan: () =>
        plan({
          freeUsed: 3,
          freeRemaining: 0,
          remainingRequests: 0,
          canRequestInterview: false,
          blockedReason: 'subscription_required',
        }),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    expect(await screen.findByRole('link', { name: 'Subscribe for ₹499' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
  });

  it('does not offer to subscribe when payments are switched off', async () => {
    const api = backend({
      plan: () =>
        plan({
          freeUsed: 3,
          freeRemaining: 0,
          remainingRequests: 0,
          canRequestInterview: false,
          paymentsEnabled: false,
          blockedReason: 'subscription_required',
        }),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    const send = await screen.findByRole('button', { name: 'Send invitation' });
    await waitFor(() => expect(send).toBeDisabled());
    expect(send).toHaveAccessibleDescription(
      /Subscribing isn’t possible right now because payments are switched off on CoFoundry/,
    );
    expect(screen.queryByRole('link', { name: /Subscribe for/ })).toBeNull();
    expect(screen.getByRole('link', { name: 'See your plan' })).toHaveAttribute(
      'href',
      '/founder/plan',
    );
  });

  it('does not ask a subscriber to renew when payments are switched off', async () => {
    const api = backend({
      plan: () =>
        plan({
          plan: 'subscribed',
          subscription: {
            status: 'active',
            currentPeriodStart: '2026-11-15T00:00:00.000Z',
            currentPeriodEnd: '2026-12-15T00:00:00.000Z',
            renewsManually: true,
            daysLeft: 16,
          },
          periodQuota: 5,
          periodUsed: 5,
          freeRemaining: 0,
          remainingRequests: 0,
          canRequestInterview: false,
          paymentsEnabled: false,
          periodResetsAt: null,
          blockedReason: 'period_quota_used',
        }),
    });
    installFakeApi({ user: founder, routes: api.routes });
    renderInvite();
    await userEvent.click(screen.getByRole('button', { name: 'Invite to interview' }));
    expect(
      await screen.findByText(
        /Renewing it isn’t possible right now because payments are switched off on CoFoundry/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/renew it for more requests/)).toBeNull();
    expect(screen.queryByRole('link', { name: /Subscribe for/ })).toBeNull();
  });
});

describe('plan refresh when an unstarted invitation ends', () => {
  function Harness() {
    const p = usePlan();
    const view = useInterview(ID);
    const actions = useInterviewActions(ID);
    return (
      <div>
        <p>{p.data ? `${p.data.freeRemaining} left` : 'loading'}</p>
        <p>{view.data ? `status ${view.data.status}` : 'no view'}</p>
        <button type="button" onClick={() => actions.cancel.mutate('Filled the role')}>
          cancel
        </button>
        <button type="button" onClick={() => void view.refetch()}>
          reload
        </button>
      </div>
    );
  }

  function interviewApi(status: () => string, onCancel?: () => void) {
    let remaining = 1;
    const calls: string[] = [];
    const view = () =>
      ({
        id: ID,
        viewerRole: 'founder',
        status: status(),
        generation: { status: 'idle', message: null },
      }) as unknown as InterviewSessionView;
    const routes = (method: string, path: string) => {
      calls.push(`${method} ${path}`);
      if (path === '/billing/plan') return ok(plan({ freeRemaining: remaining }));
      if (path === `/interviews/${ID}` && method === 'GET') return ok(view());
      if (path === `/interviews/${ID}/cancel` && method === 'POST') {
        onCancel?.();
        remaining = 2;
        return ok(view());
      }
      return undefined;
    };
    return { routes, calls, refund: () => (remaining = 2) };
  }

  it('re-reads the plan after the founder cancels', async () => {
    let status = 'invited';
    const api = interviewApi(
      () => status,
      () => (status = 'cancelled'),
    );
    installFakeApi({ user: founder, routes: api.routes });
    renderWithProviders(<Harness />);
    expect(await screen.findByText('1 left')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'cancel' }));
    expect(await screen.findByText('2 left')).toBeInTheDocument();
    expect(api.calls.filter((c) => c === 'GET /billing/plan')).toHaveLength(2);
  });

  it('re-reads the plan when the session shows the invitation expired', async () => {
    let status = 'invited';
    const api = interviewApi(() => status);
    installFakeApi({ user: founder, routes: api.routes });
    renderWithProviders(<Harness />);
    expect(await screen.findByText('status invited')).toBeInTheDocument();
    expect(await screen.findByText('1 left')).toBeInTheDocument();
    status = 'expired';
    api.refund();
    await userEvent.click(screen.getByRole('button', { name: 'reload' }));
    expect(await screen.findByText('status expired')).toBeInTheDocument();
    expect(await screen.findByText('2 left')).toBeInTheDocument();
    // A later reload with the same status does not re-read the plan again.
    await userEvent.click(screen.getByRole('button', { name: 'reload' }));
    await waitFor(() =>
      expect(api.calls.filter((c) => c === `GET /interviews/${ID}`)).toHaveLength(3),
    );
    expect(api.calls.filter((c) => c === 'GET /billing/plan')).toHaveLength(2);
  });
});
