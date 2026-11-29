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
    // The Offers area card carries the same count as the navigation badge.
    const main = screen.getByRole('main');
    const area = within(main).getByRole('link', { name: 'Offers' }).closest('li')!;
    expect(within(area).getByText(/offers need you/).parentElement).toHaveTextContent(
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
