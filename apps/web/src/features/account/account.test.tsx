import { describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AuthSessionView, SessionUser } from '@cofoundry/shared';
import { ApiError, api as apiClient } from '../../lib/api/client';
import { renderRoute } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import { describeUserAgent } from './SecuritySections';

const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });
const CODES = Array.from({ length: 10 }, (_, i) => `abcd${i}-2345${i}`);
const QR = 'data:image/svg+xml;base64,PHN2Zy8+';

function sessions(): AuthSessionView[] {
  const now = new Date().toISOString();
  return [
    {
      id: 's'.repeat(24),
      createdAt: now,
      lastSeenAt: now,
      expiresAt: now,
      current: true,
      userAgent: 'Mozilla/5.0 (Windows NT 10.0) Chrome/130.0 Safari/537.36',
      mfaVerified: false,
    },
    {
      id: 't'.repeat(24),
      createdAt: now,
      lastSeenAt: now,
      expiresAt: now,
      current: false,
      userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1',
      mfaVerified: false,
    },
  ];
}

function securityApi(user: SessionUser) {
  const calls: Array<{ method: string; path: string; body: unknown }> = [];
  let enabled = false;
  const routes = (method: string, path: string, body: unknown) => {
    calls.push({ method, path, body });
    if (path === '/me') return undefined;
    if (path === '/auth/sessions' && method === 'GET') return ok(sessions());
    if (path === '/auth/sessions/revoke-others') return { status: 204 };
    if (path === '/auth/mfa/totp/setup')
      return ok({
        secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
        otpauthUri: 'otpauth://x',
        qrSvgDataUri: QR,
      });
    if (path === '/auth/mfa/totp/enable') {
      const b = body as { code: string; password?: string };
      if (b.password !== 'my-password') {
        return {
          status: 422,
          body: {
            error: {
              code: 'VALIDATION_FAILED',
              message: 'Some fields are invalid.',
              fieldErrors: { 'body.password': ['The password is incorrect.'] },
            },
            requestId: 'r',
          },
        };
      }
      if (b.code !== '246810') {
        return {
          status: 422,
          body: {
            error: {
              code: 'VALIDATION_FAILED',
              message: 'Some fields are invalid.',
              fieldErrors: { 'body.code': ['The code is incorrect.'] },
            },
            requestId: 'r',
          },
        };
      }
      enabled = true;
      return ok({ recoveryCodes: CODES });
    }
    if (path === '/blocks') return ok([]);
    if (path === '/cases')
      return { status: 200, body: { data: [], nextCursor: null, requestId: 'r' } };
    return undefined;
  };
  return { calls, routes, isEnabled: () => enabled, user };
}

describe('two-step verification setup', () => {
  it('shows the QR code and key, verifies a code, then shows the recovery codes once', async () => {
    const user = demoUser(['founder'], { accountMode: 'pilot' });
    const api = securityApi(user);
    installFakeApi({ user, routes: api.routes });
    renderRoute('/founder/account');

    const section = await screen.findByRole('region', { name: /Two-step verification/ });
    expect(within(section).getByText('Off')).toBeInTheDocument();
    await userEvent.click(
      within(section).getByRole('button', { name: 'Set up two-step verification' }),
    );

    const qr = await within(section).findByRole('img', { name: /QR code/ });
    // The steps replaced the button in place: focus moved to them for screen readers.
    expect(document.activeElement).toHaveTextContent('Set up your authenticator app in two steps');
    expect(qr).toHaveAttribute('src', QR);
    expect(within(section).getByLabelText('Setup key')).toHaveTextContent(
      'JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP',
    );

    const codeField = () => within(section).getByLabelText(/Code from your authenticator app/);
    const passwordField = () => within(section).getByLabelText(/^Your password/);
    const turnOn = () => within(section).getByRole('button', { name: 'Turn on' });
    // Turning it on ends every other session (they never proved a second factor): said upfront.
    expect(within(section).getByText(/Your other devices are then signed out/)).toBeInTheDocument();

    // The password is required (checked before anything is sent).
    await userEvent.type(codeField(), '246810');
    await userEvent.click(turnOn());
    expect(within(section).getByText('Enter your password to confirm.')).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === '/auth/mfa/totp/enable')).toBe(false);

    // A wrong code keeps the setup open with the server's field message.
    await userEvent.clear(codeField());
    await userEvent.type(codeField(), '111111');
    await userEvent.type(passwordField(), 'my-password');
    await userEvent.click(turnOn());
    expect(await within(section).findByText('The code is incorrect.')).toBeInTheDocument();
    // Both secrets are cleared after a failed attempt.
    expect(passwordField()).toHaveValue('');

    await userEvent.type(codeField(), '246810');
    await userEvent.type(passwordField(), 'my-password');
    await userEvent.click(turnOn());

    const list = await within(section).findByRole('list', { name: 'Recovery codes' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(10);
    expect(document.activeElement).toBe(
      within(section).getByRole('heading', { name: 'Your recovery codes' }),
    );
    expect(within(section).getByText('Save your recovery codes now')).toBeInTheDocument();
    expect(within(section).getByRole('button', { name: 'Copy codes' })).toBeInTheDocument();
    expect(
      within(section).getByRole('button', { name: 'Download as text file' }),
    ).toBeInTheDocument();

    const done = within(section).getByRole('button', { name: 'Done' });
    expect(done).toBeDisabled();
    await userEvent.click(
      within(section).getByRole('checkbox', { name: 'I saved my recovery codes somewhere safe' }),
    );
    const sessionReads = () =>
      api.calls.filter((c) => c.path === '/auth/sessions' && c.method === 'GET').length;
    const readsBefore = sessionReads();
    await userEvent.click(done);
    // This session is now two-step verified: the sessions list is read again.
    await waitFor(() => expect(sessionReads()).toBeGreaterThan(readsBefore));
    // Codes are gone from the page for good.
    expect(screen.queryByText(CODES[0]!)).not.toBeInTheDocument();
    const enables = api.calls.filter((c) => c.path === '/auth/mfa/totp/enable');
    expect(enables.at(-1)?.body).toEqual({ code: '246810', password: 'my-password' });
    expect(api.isEnabled()).toBe(true);
  });
});

describe('shared demo accounts', () => {
  it('does not offer password, two-step or recovery-code changes and says why', async () => {
    const user = demoUser(['founder']);
    const api = securityApi(user);
    installFakeApi({ user, routes: api.routes });
    renderRoute('/founder/account');
    const notice = await screen.findByRole('region', {
      name: /Password and two-step verification/,
    });
    expect(notice).toHaveTextContent('Demo accounts are shared and cannot be changed.');
    expect(notice).toHaveTextContent('Demo accounts never use two-step verification');
    // Demo accounts have no second factor, so no recovery codes either.
    expect(notice).toHaveTextContent('so the password stays fixed.');
    expect(notice).not.toHaveTextContent(/recovery codes/i);
    expect(
      screen.queryByRole('button', { name: 'Set up two-step verification' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change password' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New recovery codes' })).not.toBeInTheDocument();
    // Sessions stay visible; demo accounts never get new-sign-in emails, so none is promised.
    const sessionsCard = await screen.findByRole('region', { name: 'Where you’re signed in' });
    const revokeOthers = within(sessionsCard).getByRole('button', {
      name: 'Sign out other devices',
    });
    expect(revokeOthers).toHaveAccessibleDescription(/treated as a new browser\.$/);
    const alerts = screen.getByRole('region', { name: 'New sign-ins and cookies' });
    expect(alerts).toHaveTextContent('Demo accounts are shared, so they don’t get emails');
    expect(within(alerts).getByRole('list', { name: 'Cookies we use' })).toBeInTheDocument();
  });

  it('maps a 403 demo-account refusal to the same notice', async () => {
    // A stale session that still says "pilot" while the server knows the account is a demo one.
    const user = demoUser(['founder'], { accountMode: 'pilot' });
    const api = securityApi(user);
    installFakeApi({
      user,
      routes: (m, p, b) =>
        p === '/auth/mfa/totp/setup'
          ? {
              status: 403,
              body: {
                error: {
                  code: 'FORBIDDEN',
                  message: 'Demo accounts are shared and cannot be changed.',
                },
                requestId: 'r',
              },
            }
          : api.routes(m, p, b),
    });
    renderRoute('/founder/account');
    const section = await screen.findByRole('region', { name: /Two-step verification/ });
    await userEvent.click(
      within(section).getByRole('button', { name: 'Set up two-step verification' }),
    );
    const notice = await screen.findByRole('region', {
      name: /Password and two-step verification/,
    });
    // The forms are replaced by the notice and focus moves to its explanation.
    expect(document.activeElement).toHaveTextContent(
      'Demo accounts are shared and cannot be changed.',
    );
    expect(within(notice).getByText('Demo account')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: /Two-step verification/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change password' })).not.toBeInTheDocument();
    expect(screen.queryByText('Could not start the setup')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Where you’re signed in' })).toBeInTheDocument();
  });

  const DEMO_REFUSAL = {
    status: 403,
    body: {
      error: { code: 'FORBIDDEN', message: 'Demo accounts are shared and cannot be changed.' },
      requestId: 'r',
    },
  };
  const twoStep = () => screen.findByRole('region', { name: /Two-step verification/ });
  const fillCode = async (section: HTMLElement) =>
    userEvent.type(within(section).getByLabelText(/Code from your authenticator app/), '246810');

  it.each([
    {
      form: 'turning two-step verification on',
      path: '/auth/mfa/totp/enable',
      mfaEnabled: false,
      submit: async () => {
        const section = await twoStep();
        await userEvent.click(
          within(section).getByRole('button', { name: 'Set up two-step verification' }),
        );
        await within(section).findByRole('img', { name: /QR code/ });
        await fillCode(section);
        await userEvent.type(within(section).getByLabelText(/^Your password/), 'my-password');
        await userEvent.click(within(section).getByRole('button', { name: 'Turn on' }));
      },
    },
    {
      form: 'turning two-step verification off',
      path: '/auth/mfa/totp/disable',
      mfaEnabled: true,
      submit: async () => {
        const section = await twoStep();
        await userEvent.click(
          within(section).getByRole('button', { name: 'Turn off two-step verification' }),
        );
        await userEvent.type(within(section).getByLabelText(/^Password/), 'my-password');
        await fillCode(section);
        await userEvent.click(
          within(section).getByRole('button', { name: 'Turn off and sign out' }),
        );
      },
    },
    {
      form: 'new recovery codes',
      path: '/auth/mfa/recovery-codes',
      mfaEnabled: true,
      submit: async () => {
        const section = await twoStep();
        await userEvent.click(within(section).getByRole('button', { name: 'New recovery codes' }));
        await fillCode(section);
        await userEvent.click(within(section).getByRole('button', { name: 'Create new codes' }));
      },
    },
    {
      form: 'changing the password',
      path: '/auth/password/change',
      mfaEnabled: false,
      submit: async () => {
        const section = await screen.findByRole('region', { name: 'Password' });
        await userEvent.type(within(section).getByLabelText(/^Current password/), 'my-password');
        await userEvent.type(
          within(section).getByLabelText(/^New password/),
          'a brand new passphrase',
        );
        await userEvent.click(within(section).getByRole('button', { name: 'Change password' }));
      },
    },
  ])('maps the demo refusal from $form to the notice', async ({ path, mfaEnabled, submit }) => {
    const user = demoUser(['founder'], { accountMode: 'pilot', mfaEnabled });
    const api = securityApi(user);
    const { state } = installFakeApi({
      user,
      routes: (m, p, b) => (p === path ? DEMO_REFUSAL : api.routes(m, p, b)),
    });
    renderRoute('/founder/account');
    await submit();

    const notice = await screen.findByRole('region', {
      name: /Password and two-step verification/,
    });
    expect(state.calls.some((c) => c.method === 'POST' && c.path === path)).toBe(true);
    // The forms are replaced by the notice and focus moves to its explanation.
    expect(document.activeElement).toHaveTextContent(
      'Demo accounts are shared and cannot be changed.',
    );
    expect(within(notice).getByText('Demo account')).toBeInTheDocument();
    // Shown once, in the notice: no generic error box repeating the refusal.
    expect(screen.getAllByText('Demo accounts are shared and cannot be changed.')).toHaveLength(1);
    expect(screen.queryByText(/^Could not/)).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: /Two-step verification/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change password' })).not.toBeInTheDocument();
    // Nothing changed on the server, so this device stays signed in (no "turned off" sign-out).
    expect(state.user).not.toBeNull();
    expect(screen.queryByText('Two-step verification is off')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Where you’re signed in' })).toBeInTheDocument();
  });

  it('keeps other 403 answers as ordinary errors', async () => {
    const user = demoUser(['founder'], { accountMode: 'pilot' });
    const api = securityApi(user);
    installFakeApi({
      user,
      routes: (m, p, b) =>
        p === '/auth/mfa/totp/setup'
          ? {
              status: 403,
              body: { error: { code: 'FORBIDDEN', message: 'Not allowed.' }, requestId: 'r' },
            }
          : api.routes(m, p, b),
    });
    renderRoute('/founder/account');
    const section = await screen.findByRole('region', { name: /Two-step verification/ });
    await userEvent.click(
      within(section).getByRole('button', { name: 'Set up two-step verification' }),
    );
    expect(await within(section).findByText('Not allowed.')).toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: /Password and two-step verification/ }),
    ).not.toBeInTheDocument();
  });

  it('the fake server refuses credential changes for demo accounts like the real one', async () => {
    installFakeApi({ user: demoUser(['founder']) });
    const refusal = await apiClient
      .send('POST', '/auth/password/change', { currentPassword: 'a', newPassword: 'b' })
      .catch((e: unknown) => e);
    expect(refusal).toBeInstanceOf(ApiError);
    expect(refusal).toMatchObject({
      status: 403,
      code: 'FORBIDDEN',
      message: 'Demo accounts are shared and cannot be changed.',
    });
  });
});

const ASK_SUPPORT =
  "Authenticator codes can't be checked for your account right now. Contact support to reset two-step verification.";
const askSupport = {
  status: 422,
  body: {
    error: {
      code: 'VALIDATION_FAILED',
      message: ASK_SUPPORT,
      fieldErrors: { 'body.code': [ASK_SUPPORT] },
    },
    requestId: 'r',
  },
};

describe('two-step verification that is on', () => {
  const mfaUser = () => demoUser(['founder'], { accountMode: 'pilot', mfaEnabled: true });

  it('explains what to do when the phone and the recovery codes are lost', async () => {
    const user = mfaUser();
    installFakeApi({ user, routes: securityApi(user).routes });
    renderRoute('/founder/account');
    const section = await screen.findByRole('region', { name: /Two-step verification/ });
    expect(section).toHaveTextContent('Lost your phone? Sign in with one of your recovery codes.');
    // Setup is refused while it is on, and turning it off or new codes need the old authenticator:
    // without it, the way out is a support reset (never "just set it up again").
    expect(section).toHaveTextContent(
      'Turning two-step verification off, moving it to a new phone and creating new recovery codes all need a code from your old authenticator app.',
    );
    expect(section).toHaveTextContent(
      'Without it, contact support to reset two-step verification, then set it up again.',
    );
    expect(section).not.toHaveTextContent('recovery codes, then set up two-step verification');
    expect(section).toHaveTextContent('Lost your recovery codes too? Contact support.');
    expect(section).toHaveTextContent('they reset two-step verification for your account');
    expect(section).toHaveTextContent('After repeated wrong codes at sign-in we email you');
    expect(section).toHaveTextContent(
      'paused until you sign in with a recovery code or reset your password',
    );
  });

  it('shows the “contact support” answer as a field error when creating new recovery codes', async () => {
    const user = mfaUser();
    const base = securityApi(user);
    installFakeApi({
      user,
      routes: (m, p, b) => (p === '/auth/mfa/recovery-codes' ? askSupport : base.routes(m, p, b)),
    });
    renderRoute('/founder/account');
    const section = await screen.findByRole('region', { name: /Two-step verification/ });
    await userEvent.click(within(section).getByRole('button', { name: 'New recovery codes' }));
    await userEvent.type(
      within(section).getByLabelText(/Code from your authenticator app/),
      '123456',
    );
    await userEvent.click(within(section).getByRole('button', { name: 'Create new codes' }));
    const field = within(section).getByLabelText(/Code from your authenticator app/);
    await waitFor(() => expect(field).toHaveAccessibleDescription(ASK_SUPPORT));
    expect(field).toHaveAttribute('aria-invalid', 'true');
    // Shown once, at the field: no second generic error box.
    expect(within(section).getAllByText(ASK_SUPPORT)).toHaveLength(1);
  });

  it('shows the “contact support” answer as a field error when turning it off', async () => {
    const user = mfaUser();
    const base = securityApi(user);
    installFakeApi({
      user,
      routes: (m, p, b) => (p === '/auth/mfa/totp/disable' ? askSupport : base.routes(m, p, b)),
    });
    renderRoute('/founder/account');
    const section = await screen.findByRole('region', { name: /Two-step verification/ });
    await userEvent.click(
      within(section).getByRole('button', { name: 'Turn off two-step verification' }),
    );
    await userEvent.type(within(section).getByLabelText(/^Password/), 'my-password');
    await userEvent.type(
      within(section).getByLabelText(/Code from your authenticator app/),
      '123456',
    );
    await userEvent.click(within(section).getByRole('button', { name: 'Turn off and sign out' }));
    const field = within(section).getByLabelText(/Code from your authenticator app/);
    await waitFor(() => expect(field).toHaveAccessibleDescription(ASK_SUPPORT));
    expect(within(section).getAllByText(ASK_SUPPORT)).toHaveLength(1);
    // Still signed in: the server changed nothing.
    expect(screen.queryByText('Two-step verification is off')).not.toBeInTheDocument();
  });
});

describe('new sign-ins and cookies', () => {
  it('says new browsers trigger an email and lists the strictly necessary cookies', async () => {
    const user = demoUser(['founder'], { accountMode: 'pilot' });
    installFakeApi({ user, routes: securityApi(user).routes });
    renderRoute('/founder/account');
    const card = await screen.findByRole('region', { name: 'New sign-ins and cookies' });
    expect(card).toHaveTextContent(
      'We email you when your account is signed in to from a new browser or device.',
    );
    const cookies = within(card).getByRole('list', { name: 'Cookies we use' });
    const items = within(cookies).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    const device = items.find((li) => li.textContent?.includes('__Host-cofoundry-device'));
    expect(device).toBeDefined();
    expect(device).toHaveTextContent('cofoundry-device on development servers');
    expect(device).toHaveTextContent('for one year');
    expect(device).toHaveTextContent('HttpOnly');
    expect(device).toHaveTextContent('Strictly necessary');
    expect(device).toHaveTextContent(
      'strangers guessing your password from elsewhere can’t lock you out',
    );
  });
});

describe('sessions', () => {
  it('lists sessions, marks this device and signs out the others', async () => {
    const user = demoUser(['candidate'], { accountMode: 'pilot' });
    const api = securityApi(user);
    installFakeApi({ user, routes: api.routes });
    renderRoute('/candidate/account');
    const section = await screen.findByRole('region', { name: 'Where you’re signed in' });
    expect(await within(section).findByText('Chrome on Windows')).toBeInTheDocument();
    expect(within(section).getByText('This device')).toBeInTheDocument();
    expect(
      within(section).getByRole('button', { name: /Sign out Safari on iOS/ }),
    ).toBeInTheDocument();
    const revokeOthers = within(section).getByRole('button', { name: 'Sign out other devices' });
    // Next to the button: other browsers will be treated as new at their next sign-in.
    expect(revokeOthers).toHaveAccessibleDescription(
      'Signing out other devices also makes us forget those browsers: their next sign-in is treated as a new browser and may send you a new-sign-in email.',
    );
    await userEvent.click(revokeOthers);
    expect(await within(section).findByText('Other devices were signed out.')).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === '/auth/sessions/revoke-others')).toBe(true);
  });

  it('describes user agents in plain words', () => {
    expect(describeUserAgent(null)).toBe('Unknown device');
    expect(describeUserAgent('Mozilla/5.0 (Macintosh; Intel Mac OS X) Firefox/130.0')).toBe(
      'Firefox on macOS',
    );
  });
});

describe('moderator and admin security page', () => {
  it('is reachable from the admin workspace', async () => {
    const user = demoUser(['admin']);
    installFakeApi({ user, routes: securityApi(user).routes });
    renderRoute('/admin/account');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Account security' }),
    ).toBeInTheDocument();
  });

  const MFA_REQUIRED = {
    status: 403,
    body: {
      error: {
        code: 'MFA_REQUIRED',
        message: 'Turn on two-step verification and sign in with it to use this area.',
      },
      requestId: 'r',
    },
  };

  it('tells a personal moderator account how to pass two-step verification', async () => {
    installFakeApi({
      user: demoUser(['moderator'], { accountMode: 'pilot' }),
      routes: (_m, p) => (p === '/admin/cases' ? MFA_REQUIRED : undefined),
    });
    renderRoute('/moderator/cases');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Two-step verification required');
    expect(alert).toHaveTextContent('Turn it on in account security');
    expect(within(alert).getByRole('link', { name: /Go to account security/ })).toHaveAttribute(
      'href',
      '/moderator/account',
    );
  });

  it('tells a shared demo moderator to use a personal account instead', async () => {
    installFakeApi({
      user: demoUser(['moderator']),
      routes: (_m, p) => (p === '/admin/cases' ? MFA_REQUIRED : undefined),
    });
    renderRoute('/moderator/cases');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Two-step verification required');
    expect(alert).toHaveTextContent(
      'This area needs two-step verification, which shared demo accounts can’t use. Sign in with your own moderator or admin account instead.',
    );
    // Demo accounts can neither turn it on nor sign in with a code: no such advice.
    expect(alert).not.toHaveTextContent('Turn it on in account security');
    expect(alert).not.toHaveTextContent('authenticator code');
    // The account page it links to explains the same (demo accounts never use two-step).
    expect(within(alert).getByRole('link', { name: /Go to account security/ })).toHaveAttribute(
      'href',
      '/moderator/account',
    );
  });
});
