import { describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderBrowserRoute, renderRoute } from '../../test/render';
import { FAKE_MFA_CODES_MESSAGES, installFakeApi } from '../../test/fake-api';

const EMAIL = 'founder@demo.cofoundry.test';
const TOKEN = 'tok_'.padEnd(43, 'A');
const accepted = {
  status: 202,
  body: {
    data: { status: 'accepted', message: 'If the address can receive email…' },
    requestId: 'r',
  },
};

async function signInWithPassword() {
  await userEvent.type(await screen.findByLabelText(/Email/), EMAIL);
  await userEvent.type(screen.getByLabelText(/^Password/), 'right-password');
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
}

describe('sign-up', () => {
  it('validates, posts a contributor sign-up and always shows "check your email"', async () => {
    const { state } = installFakeApi({
      publicRoutes: (m, p) => (m === 'POST' && p === '/auth/register' ? accepted : undefined),
    });
    renderRoute('/sign-up');
    await userEvent.click(await screen.findByRole('button', { name: 'Create account' }));
    expect(screen.getByText('Choose a password.')).toBeInTheDocument();
    expect(screen.getByText('Choose how you will use CoFoundry.')).toBeInTheDocument();
    expect(screen.getByText('Accept the terms to create an account.')).toBeInTheDocument();
    expect(state.calls.some((c) => c.path === '/auth/register')).toBe(false);

    await userEvent.type(screen.getByLabelText(/^Email/), 'asha@example.com');
    await userEvent.type(screen.getByLabelText(/^Display name/), 'Asha');
    await userEvent.type(screen.getByLabelText(/^Password/), 'too short');
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
    expect(screen.getByText('Use at least 12 characters.')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^Password/), ' but now long enough');
    await userEvent.click(screen.getByRole('radio', { name: /Contributor/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: /I accept/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));

    const heading = await screen.findByRole('heading', { level: 1, name: 'Check your email' });
    // The form was replaced in place: focus moves to the new heading for screen readers.
    expect(document.activeElement).toBe(heading);
    const call = state.calls.find((c) => c.path === '/auth/register');
    expect(call?.csrf).toMatch(/^csrf-/);
    expect(call?.body).toEqual({
      email: 'asha@example.com',
      password: 'too short but now long enough',
      displayName: 'Asha',
      role: 'candidate',
      acceptTerms: true,
    });
  });

  it('lists the strictly necessary cookies next to the terms', async () => {
    installFakeApi();
    renderRoute('/sign-up');
    const cookies = await screen.findByRole('list', { name: 'Cookies we use' });
    expect(cookies).toHaveTextContent('__Host-cofoundry-device');
    expect(cookies).toHaveTextContent('__Host-cofoundry');
  });

  it('is linked from the landing page', async () => {
    installFakeApi();
    renderRoute('/');
    expect(await screen.findByRole('link', { name: 'Create an account' })).toHaveAttribute(
      'href',
      '/sign-up',
    );
  });
});

describe('sign-in notices', () => {
  it('says new browsers trigger an email and offers the cookie notice', async () => {
    installFakeApi();
    renderRoute('/sign-in');
    expect(
      await screen.findByText(
        /We email you when your account is signed in to from a new browser or device/,
      ),
    ).toBeInTheDocument();
    const summary = screen.getByText('Cookies we use', { selector: 'summary' });
    await userEvent.click(summary);
    const cookies = screen.getByRole('list', { name: 'Cookies we use' });
    expect(cookies).toBeVisible();
    expect(cookies).toHaveTextContent('Device cookie: __Host-cofoundry-device');
    expect(cookies).toHaveTextContent('for one year');
  });
});

describe('two-step sign-in', () => {
  it('asks for the authenticator code after the password, with a fresh CSRF token', async () => {
    const { state } = installFakeApi({ mfa: { code: '123456' } });
    renderRoute('/sign-in');
    await signInWithPassword();
    const step = await screen.findByRole('heading', { level: 1, name: 'Two-step verification' });
    // Keyboard and screen-reader users land on the new step, not on <body>.
    expect(document.activeElement).toBe(step);

    await userEvent.type(screen.getByLabelText(/Authenticator code/), '999999');
    await userEvent.click(screen.getByRole('button', { name: 'Verify and sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The code is incorrect or was already used.',
    );
    // A wrong code is a form error, not an expired session.
    expect(screen.queryByText('Your session ended')).not.toBeInTheDocument();

    await userEvent.type(screen.getByLabelText(/Authenticator code/), '123456');
    await userEvent.click(screen.getByRole('button', { name: 'Verify and sign in' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Founder workspace' }),
    ).toBeInTheDocument();

    const loginIdx = state.calls.findIndex((c) => c.path === '/auth/login');
    const mfaIdx = state.calls.findIndex((c) => c.path === '/auth/login/mfa');
    const csrfBetween = state.calls
      .slice(loginIdx + 1, mfaIdx)
      .some((c) => c.path === '/auth/csrf');
    expect(csrfBetween).toBe(true);
    expect(state.calls[mfaIdx]?.body).toEqual({ code: '999999' });
  });

  it('accepts a recovery code instead', async () => {
    const { state } = installFakeApi({ mfa: { code: '123456', recoveryCode: 'abcde-23456' } });
    renderRoute('/sign-in');
    await signInWithPassword();
    await userEvent.click(
      await screen.findByRole('button', { name: 'Use a recovery code instead' }),
    );
    await userEvent.type(screen.getByLabelText(/Recovery code/), 'abcde-23456');
    await userEvent.click(screen.getByRole('button', { name: 'Verify and sign in' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Founder workspace' }),
    ).toBeInTheDocument();
    expect(state.calls.find((c) => c.path === '/auth/login/mfa')?.body).toEqual({
      recoveryCode: 'abcde-23456',
    });
  });

  it('switches to recovery codes when authenticator codes are paused, with a reset link', async () => {
    const { state } = installFakeApi({
      mfa: { code: '123456', recoveryCode: 'abcde-23456', codes: 'paused' },
    });
    renderRoute('/sign-in');
    await signInWithPassword();
    // Even the right authenticator code is refused while codes are paused. Submitted with Enter,
    // so focus was in the authenticator field that the recovery-code field replaces.
    await userEvent.type(await screen.findByLabelText(/Authenticator code/), '123456{Enter}');

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Authenticator codes are paused');
    // Keyboard focus lands on the field to use next, not on <body>.
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByLabelText(/Recovery code/)),
    );
    expect(alert).toHaveTextContent(FAKE_MFA_CODES_MESSAGES.paused);
    expect(within(alert).getByRole('link', { name: 'Reset your password' })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
    expect(screen.getByLabelText(/Recovery code/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Authenticator code/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Use your authenticator app instead' }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Lost your recovery codes too\? Contact support\./),
    ).toBeInTheDocument();
    // No promise that a new authenticator can simply be set up: with two-step on, that needs a
    // code from the old one (or a support reset).
    expect(screen.getByLabelText(/Recovery code/)).toHaveAccessibleDescription(
      'Each recovery code works once.',
    );
    expect(screen.queryByText(/Set up a new authenticator/)).not.toBeInTheDocument();

    await userEvent.type(screen.getByLabelText(/Recovery code/), 'abcde-23456');
    await userEvent.click(screen.getByRole('button', { name: 'Verify and sign in' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Founder workspace' }),
    ).toBeInTheDocument();
    const mfaBodies = state.calls.filter((c) => c.path === '/auth/login/mfa').map((c) => c.body);
    expect(mfaBodies).toEqual([{ code: '123456' }, { recoveryCode: 'abcde-23456' }]);
  });

  it('switches to recovery codes and mentions support when codes cannot be checked', async () => {
    installFakeApi({ mfa: { code: '123456', recoveryCode: 'abcde-23456', codes: 'unavailable' } });
    renderRoute('/sign-in');
    await signInWithPassword();
    await userEvent.type(await screen.findByLabelText(/Authenticator code/), '123456{Enter}');

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Authenticator codes can’t be checked right now');
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByLabelText(/Recovery code/)),
    );
    expect(alert).toHaveTextContent(FAKE_MFA_CODES_MESSAGES.unavailable);
    expect(alert).toHaveTextContent('Contact support.');
    expect(alert).toHaveTextContent('they can reset two-step verification for your account');
    expect(screen.getByLabelText(/Recovery code/)).toBeInTheDocument();
    // Not mistaken for a wrong code.
    expect(
      screen.queryByText('The code is incorrect or was already used.'),
    ).not.toBeInTheDocument();
    // The support hint is in the alert only, not repeated under the field.
    expect(screen.getAllByText(/Contact support\./)).toHaveLength(1);
  });

  it('keeps ordinary wrong codes as a form error in authenticator mode', async () => {
    installFakeApi({ mfa: { code: '123456' } });
    renderRoute('/sign-in');
    await signInWithPassword();
    await userEvent.type(await screen.findByLabelText(/Authenticator code/), '000000');
    await userEvent.click(screen.getByRole('button', { name: 'Verify and sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The code is incorrect or was already used.',
    );
    expect(screen.getByLabelText(/Authenticator code/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Use a recovery code instead' })).toBeInTheDocument();
  });

  it('answers an unverified account like a wrong password, with a resend hint', async () => {
    // The server gives unverified accounts the generic 401 (no enumeration).
    const { state } = installFakeApi({
      password: 'some-other-password',
      publicRoutes: (m, p) => (m === 'POST' && p === '/auth/email/resend' ? accepted : undefined),
    });
    renderRoute('/sign-in');
    await signInWithPassword();
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Email or password is incorrect.');
    expect(alert).toHaveTextContent('Signed up recently? Confirm your email first');
    // Sign-in re-sends the link at most every 15 minutes: no promise that one was just sent.
    expect(alert).toHaveTextContent('at most once every 15 minutes');
    expect(alert).not.toHaveTextContent('we’ve sent you a new link');
    await userEvent.click(screen.getByRole('button', { name: 'Resend the verification email' }));
    expect(await screen.findByText(/another link is on its way/)).toBeInTheDocument();
    expect(state.calls.find((c) => c.path === '/auth/email/resend')?.body).toEqual({
      email: EMAIL,
    });
  });
});

describe('emailed links', () => {
  it('verifies the email only after a click, with the token from the URL fragment, exactly once', async () => {
    const { state } = installFakeApi({
      publicRoutes: (m, p) =>
        m === 'POST' && p === '/auth/email/verify'
          ? { status: 200, body: { data: { verified: true }, requestId: 'r' } }
          : undefined,
    });
    renderRoute(`/verify-email#token=${TOKEN}`);
    const confirm = await screen.findByRole('button', { name: 'Verify my email' });
    // Opening the link (as a mail scanner would) never submits the token by itself.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(state.calls.some((c) => c.path === '/auth/email/verify')).toBe(false);
    await userEvent.click(confirm);
    expect(await screen.findByText('Your email address is verified')).toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole('heading', { level: 1, name: 'Email verified' }),
    );
    const posts = state.calls.filter((c) => c.path === '/auth/email/verify');
    expect(posts).toHaveLength(1);
    expect(posts[0]?.body).toEqual({ token: TOKEN });
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/sign-in');
  });

  it('explains an expired link and offers a resend form', async () => {
    installFakeApi({
      publicRoutes: (_m, p) =>
        p === '/auth/email/verify'
          ? {
              status: 409,
              body: { error: { code: 'EXPIRED', message: 'expired' }, requestId: 'r' },
            }
          : p === '/auth/email/resend'
            ? accepted
            : undefined,
    });
    renderRoute(`/verify-email#token=${TOKEN}`);
    await userEvent.click(await screen.findByRole('button', { name: 'Verify my email' }));
    expect(await screen.findByText('This link is invalid or has expired')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Email/), 'asha@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Send a new verification link' }));
    expect(
      await screen.findByText('If asha@example.com can receive email, a message is on its way.'),
    ).toBeInTheDocument();
  });

  it('removes the token from the address bar and history as soon as the page loads', async () => {
    const { state } = installFakeApi({
      publicRoutes: (m, p) =>
        m === 'POST' && p === '/auth/email/verify'
          ? { status: 200, body: { data: { verified: true }, requestId: 'r' } }
          : undefined,
    });
    const before = window.history.length;
    try {
      const { router } = renderBrowserRoute(`/verify-email#token=${TOKEN}`);
      await screen.findByRole('button', { name: 'Verify my email' });
      await waitFor(() => expect(window.location.hash).toBe(''));
      expect(window.location.pathname).toBe('/verify-email');
      expect(window.location.href).not.toContain(TOKEN);
      // Replaced, not pushed: Back can't return to the URL that held the token.
      expect(window.history.length).toBe(before);
      expect(router.state.historyAction).toBe('REPLACE');
      // The token is still used, from memory, once the person confirms.
      await userEvent.click(screen.getByRole('button', { name: 'Verify my email' }));
      expect(await screen.findByText('Your email address is verified')).toBeInTheDocument();
      expect(state.calls.find((c) => c.path === '/auth/email/verify')?.body).toEqual({
        token: TOKEN,
      });
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it('removes the reset token from the address bar too', async () => {
    installFakeApi();
    try {
      renderBrowserRoute(`/reset-password#token=${TOKEN}`);
      expect(await screen.findByLabelText(/^New password/)).toBeInTheDocument();
      await waitFor(() => expect(window.location.hash).toBe(''));
      expect(window.location.href).not.toContain(TOKEN);
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it('resets the password with the fragment token and returns to sign-in', async () => {
    const { state } = installFakeApi({
      publicRoutes: (m, p) =>
        m === 'POST' && p === '/auth/password/reset' ? { status: 204 } : undefined,
    });
    renderRoute(`/reset-password#token=${TOKEN}`);
    await userEvent.type(await screen.findByLabelText(/^New password/), 'brand new passphrase');
    await userEvent.type(screen.getByLabelText(/^Repeat the new password/), 'brand new passphrase');
    await userEvent.click(screen.getByRole('button', { name: 'Save new password' }));
    expect(await screen.findByText('Your password was changed')).toBeInTheDocument();
    expect(state.calls.find((c) => c.path === '/auth/password/reset')?.body).toEqual({
      token: TOKEN,
      newPassword: 'brand new passphrase',
    });
  });

  it('treats a 409 EXPIRED reset (for example a demo account’s link) like any expired link', async () => {
    installFakeApi({
      publicRoutes: (m, p) =>
        m === 'POST' && p === '/auth/password/reset'
          ? {
              status: 409,
              body: {
                error: { code: 'EXPIRED', message: 'This link is invalid or has expired.' },
                requestId: 'r',
              },
            }
          : undefined,
    });
    renderRoute(`/reset-password#token=${TOKEN}`);
    await userEvent.type(await screen.findByLabelText(/^New password/), 'brand new passphrase');
    await userEvent.type(screen.getByLabelText(/^Repeat the new password/), 'brand new passphrase');
    await userEvent.click(screen.getByRole('button', { name: 'Save new password' }));
    expect(await screen.findByText('This link is invalid or has expired')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Request a new link' })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
    expect(screen.queryByText(/demo/i)).not.toBeInTheDocument();
  });

  it('gives the same confirmation for a demo account, which gets no email', async () => {
    const { state } = installFakeApi();
    renderRoute('/forgot-password');
    await userEvent.type(await screen.findByLabelText(/Email/), EMAIL);
    await userEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
    expect(
      await screen.findByText(`If ${EMAIL} can receive email, a message is on its way.`),
    ).toBeInTheDocument();
    expect(state.emails).toEqual([]);
  });

  it('sends a reset email for an ordinary account', async () => {
    const { state } = installFakeApi();
    state.pendingUser = { ...state.pendingUser, accountMode: 'pilot' };
    renderRoute('/forgot-password');
    await userEvent.type(await screen.findByLabelText(/Email/), EMAIL);
    await userEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
    expect(
      await screen.findByText(`If ${EMAIL} can receive email, a message is on its way.`),
    ).toBeInTheDocument();
    expect(state.emails).toEqual([{ kind: 'reset_password', to: EMAIL }]);
  });

  it('sends a reset link from the forgot-password page', async () => {
    const { state } = installFakeApi({
      publicRoutes: (_m, p) => (p === '/auth/password/forgot' ? accepted : undefined),
    });
    renderRoute('/forgot-password');
    await userEvent.type(await screen.findByLabelText(/Email/), 'asha@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
    await waitFor(() =>
      expect(state.calls.some((c) => c.path === '/auth/password/forgot')).toBe(true),
    );
    expect(await screen.findByText(/a message is on its way/)).toBeInTheDocument();
  });
});
