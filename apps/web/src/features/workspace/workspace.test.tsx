import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import type { OfferSummary } from '@cofoundry/shared';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import { WORKSPACES } from './nav';

const ok = (data: unknown) => ({ status: 200, body: { data, requestId: 'r' } });

function summary(over: Partial<OfferSummary> = {}): OfferSummary {
  return {
    yourTurn: 1,
    expiringSoon: 1,
    awaitingFunding: 1,
    awaitingReview: 0,
    inProgress: 2,
    cancellationPending: 1,
    actionRequired: 3,
    ...over,
  };
}

function backend(data: OfferSummary) {
  const calls: Array<{ path: string; headers: Record<string, string> }> = [];
  const routes = (method: string, path: string, _b: unknown, headers: Record<string, string>) => {
    calls.push({ path, headers });
    if (method === 'GET' && path === '/offers/summary') return ok(data);
    return undefined;
  };
  return { calls, routes };
}

describe('offers on the workspace overview', () => {
  it('the founder sees what waits for them, polled as background activity', async () => {
    const api = backend(summary());
    installFakeApi({ user: demoUser(['founder']), routes: api.routes });
    renderRoute('/founder');
    const card = await screen.findByRole('region', { name: 'Offers' });
    expect(await within(card).findByText('3 need you')).toBeInTheDocument();
    const row = (label: string) => within(card).getByText(label).nextElementSibling;
    expect(row('Your turn to respond')).toHaveTextContent('1');
    expect(row('Agreed, waiting for your Berry')).toHaveTextContent('1');
    expect(row('Work to review')).toHaveTextContent('0');
    expect(within(card).getByText('1 offer expires within 24 hours.')).toBeInTheDocument();
    expect(within(card).getByRole('link', { name: 'Open offers' })).toHaveAttribute(
      'href',
      '/founder/offers',
    );
    // The sidebar badge carries the same count as the overview.
    const nav = screen
      .getAllByRole('navigation')
      .find((n) => within(n).queryByRole('link', { name: /Offers/ }))!;
    expect(within(nav).getByText(/offers need you/).parentElement).toHaveTextContent(
      '3 offers need you',
    );

    const polls = api.calls.filter((c) => c.path === '/offers/summary');
    expect(polls.length).toBeGreaterThan(0);
    for (const c of polls) expect(c.headers['X-CoFoundry-Activity']).toBe('background');
  });

  it('the contributor sees cancellations to answer and work in progress', async () => {
    const api = backend(
      summary({ yourTurn: 0, expiringSoon: 0, awaitingFunding: 0, actionRequired: 1 }),
    );
    installFakeApi({ user: demoUser(['candidate']), routes: api.routes });
    renderRoute('/candidate');
    const card = await screen.findByRole('region', { name: 'Offers' });
    expect(await within(card).findByText('1 needs you')).toBeInTheDocument();
    const row = (label: string) => within(card).getByText(label).nextElementSibling;
    expect(row('Cancelled by the founder: your decision')).toHaveTextContent('1');
    expect(row('Work in progress')).toHaveTextContent('2');
    expect(within(card).queryByText(/expire/)).not.toBeInTheDocument();
    // The overview card and the sidebar navigation badge carry the same count.
    const main = screen.getByRole('main');
    expect(within(main).getByText(/offer needs you/).parentElement).toHaveTextContent(
      '1 offer needs you',
    );
    const nav = screen
      .getAllByRole('navigation')
      .find((n) => within(n).queryByRole('link', { name: /Offers/ }))!;
    expect(within(nav).getByText(/offer needs you/).parentElement).toHaveTextContent(
      '1 offer needs you',
    );
  });

  it('the founder overview does not repeat the sidebar and offers one primary next step', async () => {
    installFakeApi({ user: demoUser(['founder']), routes: backend(summary()).routes });
    renderRoute('/founder');
    await screen.findByRole('region', { name: 'Offers' });
    const main = screen.getByRole('main');
    expect(within(main).queryByText('Areas in this workspace')).not.toBeInTheDocument();
    expect(within(main).queryByRole('link', { name: 'Wallet' })).not.toBeInTheDocument();
    // With no open brief, the next step is to create one.
    expect(await within(main).findAllByRole('link', { name: 'Create a brief' })).not.toHaveLength(
      0,
    );
  });

  it.each(['moderator', 'admin'] as const)(
    'the %s overview lists each area with its link and purpose',
    async (role) => {
      installFakeApi({ user: demoUser([role]) });
      const def = WORKSPACES[role];
      renderRoute(def.basePath);
      const main = await screen.findByRole('main');
      expect(
        await within(main).findByRole('heading', { level: 2, name: 'Areas in this workspace' }),
      ).toBeInTheDocument();
      for (const item of def.nav.filter((n) => n.path !== '')) {
        expect(within(main).getByRole('link', { name: item.label })).toHaveAttribute(
          'href',
          `${def.basePath}/${item.path}`,
        );
        expect(within(main).getByText(item.purpose)).toBeInTheDocument();
      }
    },
  );

  it('a founder who is not set up yet sees the get-started checklist with the next step', async () => {
    const api = backend(summary());
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p, b, h) =>
        m === 'GET' && p === '/startups'
          ? { status: 200, body: { data: [], nextCursor: null, requestId: 'r' } }
          : api.routes(m, p, b, h),
    });
    renderRoute('/founder');
    const checklist = await screen.findByRole('region', { name: 'Get started' });
    expect(within(checklist).getByText('0')).toBeInTheDocument();
    const steps = within(checklist).getAllByRole('listitem');
    expect(steps).toHaveLength(3);
    // No profile yet: the first step is next and is the only one with a link.
    expect(within(steps[0]!).getByRole('link', { name: 'Create profile' })).toHaveAttribute(
      'href',
      '/founder/profile',
    );
    expect(within(steps[1]!).queryByRole('link')).not.toBeInTheDocument();
    expect(within(steps[2]!).queryByRole('link')).not.toBeInTheDocument();
  });

  it('marks the founder and contributor Offers navigation items for the badge', () => {
    for (const role of ['founder', 'candidate'] as const) {
      expect(WORKSPACES[role].nav.find((n) => n.path === 'offers')?.badge).toBe('offers');
    }
  });

  it('says so when the summary cannot be loaded', async () => {
    installFakeApi({ user: demoUser(['founder']) });
    renderRoute('/founder');
    const card = await screen.findByRole('region', { name: 'Offers' });
    expect(await within(card).findByText('Could not load your offers.')).toBeInTheDocument();
    expect(screen.queryByText(/need you/)).not.toBeInTheDocument();
  });
});
