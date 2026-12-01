import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderRoute } from '../test/render';
import { FACTORS, MATCH_SCORE } from '../features/landing/content';
import { WORKSPACES } from '../features/workspace/nav';
import { demoUser, installFakeApi } from '../test/fake-api';

/** Healthy API with nobody signed in. */
function apiOnline() {
  installFakeApi();
}

describe('landing page', () => {
  it('renders the headline and links to sign in and sign up', () => {
    apiOnline();
    renderRoute('/');
    expect(
      screen.getByRole('heading', { level: 1, name: 'Find the people your startup is missing.' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Sign In' })).toHaveAttribute('href', '/sign-in');
    for (const name of [/Create a brief/, /Create an intake brief/, /Create an account/]) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', '/sign-up');
    }
  });

  it('shows the four illustrative factors adding up to the 73.39 match score', () => {
    const factors = FACTORS.reduce((sum, f) => sum + Number(f.points), 0);
    expect(factors).toBeCloseTo(Number(MATCH_SCORE), 2);
    apiOnline();
    renderRoute('/');
    expect(screen.getByText(`Formula: ∑(factor × weight) = ${MATCH_SCORE}`)).toBeInTheDocument();
  });

  it('lists the five-step journey in order', () => {
    apiOnline();
    renderRoute('/');
    const journey = screen.getByRole('region', { name: 'From brief to trial sprint.' });
    const headings = within(journey)
      .getAllByRole('heading', { level: 3 })
      .map((h) => h.textContent);
    expect(headings).toEqual([
      'Publish brief',
      'Discover candidates',
      'Interview',
      'Mutual fit decision',
      'Run a trial sprint',
    ]);
  });

  it('opens only the first FAQ answer by default', () => {
    apiOnline();
    const { container } = renderRoute('/');
    const open = [...container.querySelectorAll('details')].map((d) => d.open);
    expect(open).toEqual([true, false, false, false, false]);
  });
});

describe('public layout service status', () => {
  it('calls the live health endpoint', async () => {
    apiOnline();
    renderRoute('/design-system');
    await waitFor(() => expect(screen.getAllByText('Service online').length).toBeGreaterThan(0));
  });

  it('shows the service as unreachable when the API is down', async () => {
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('Failed to fetch');
    });
    renderRoute('/design-system');
    await waitFor(() =>
      expect(screen.getAllByText('Service unreachable').length).toBeGreaterThan(0),
    );
  });
});

describe('workspace layouts (signed in)', () => {
  it.each(['founder', 'candidate', 'moderator', 'admin'] as const)(
    'renders the %s shell with every nav item, the user and a demo-account banner',
    async (role) => {
      installFakeApi({ user: demoUser([role], { displayName: `Demo ${role}` }) });
      const def = WORKSPACES[role];
      renderRoute(def.basePath);
      const nav = (await screen.findAllByRole('navigation', { name: new RegExp(role, 'i') }))[0]!;
      for (const item of def.nav) {
        expect(within(nav).getByRole('link', { name: item.label })).toBeInTheDocument();
      }
      expect(screen.getByRole('heading', { level: 1, name: def.title })).toBeInTheDocument();
      expect(screen.getByText(`Demo ${role}`)).toBeInTheDocument();
      expect(screen.getByText('Demo account')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
    },
  );

  it('lists only workspaces the user holds a role for', async () => {
    installFakeApi({ user: demoUser(['founder', 'candidate']) });
    renderRoute('/founder');
    const nav = (await screen.findAllByRole('navigation', { name: /founder/i }))[0]!;
    expect(within(nav).getByRole('link', { name: 'Candidate' })).toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: 'Moderator' })).not.toBeInTheDocument();
  });

  it('marks the active nav item; every nav destination is a built screen', async () => {
    installFakeApi({
      user: demoUser(['founder']),
      routes: (m, p) =>
        m === 'GET' && p === '/match-requests'
          ? { status: 200, body: { data: [], nextCursor: null, requestId: 'r' } }
          : undefined,
    });
    renderRoute('/founder/requests');
    const nav = (await screen.findAllByRole('navigation', { name: /founder/i }))[0]!;
    expect(within(nav).getByRole('link', { name: 'Requests' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(nav).getByRole('link', { name: 'Overview' })).not.toHaveAttribute('aria-current');
    expect(await screen.findByText('No collaboration requests yet')).toBeInTheDocument();
    expect(screen.queryByText('Not available yet')).not.toBeInTheDocument();
  });

  it('opens and closes the mobile navigation', async () => {
    installFakeApi({ user: demoUser(['candidate']) });
    renderRoute('/candidate');
    const toggle = await screen.findByRole('button', { name: 'Open navigation' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(toggle);
    expect(screen.getByRole('button', { name: 'Close navigation' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    await userEvent.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Open navigation' })).toBeInTheDocument();
  });
});

describe('theme', () => {
  // The application is dark-only (redesign decision 5): no theme control, no stored preference.
  it('renders dark without a theme control, ignoring a preference saved by an earlier version', async () => {
    apiOnline();
    window.localStorage.setItem('cofoundry-theme', 'light');
    document.documentElement.setAttribute('data-theme', 'light');
    renderRoute('/design-system');
    await waitFor(() => expect(document.documentElement).toHaveAttribute('data-theme', 'dark'));
    expect(screen.queryByRole('radiogroup', { name: 'Colour theme' })).not.toBeInTheDocument();
    // The old value is removed, so nothing stays in local storage (as the cookie notice says).
    expect(window.localStorage.getItem('cofoundry-theme')).toBeNull();
  });

  it('has no theme control in a signed-in workspace either', async () => {
    installFakeApi({ user: demoUser(['founder']) });
    renderRoute('/founder');
    await screen.findByRole('heading', { level: 1, name: WORKSPACES.founder.title });
    expect(screen.queryByRole('radio', { name: 'Dark theme' })).not.toBeInTheDocument();
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
  });
});

describe('routing', () => {
  it('renders a not-found page for unknown paths', () => {
    apiOnline();
    renderRoute('/nope');
    expect(screen.getByText('This page doesn’t exist')).toBeInTheDocument();
  });

  it('renders the design system page', () => {
    apiOnline();
    renderRoute('/design-system');
    expect(screen.getByRole('heading', { level: 1, name: 'Design system' })).toBeInTheDocument();
  });
});
