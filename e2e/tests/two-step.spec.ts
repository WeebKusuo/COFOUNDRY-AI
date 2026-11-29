import { expect, test, type Page } from '@playwright/test';
import { createVerifiedAccount, emailsTo, signIn, signOut, submitPassword } from '../flows';
import { totp, totpStep } from '../totp';

/**
 * Two-step verification against the FastAPI backend: a personal founder account (demo accounts
 * can't use it) turns on an authenticator from Safety & account, then signs in with its password
 * plus a code, and later with one-time recovery codes. The spec is the authenticator app: codes
 * come from e2e/totp.ts (RFC 6238, the parameters the server checks).
 */

const verify = (page: Page) => page.getByRole('button', { name: 'Verify and sign in' }).click();

test('turn on two-step verification, then sign in with a code and with recovery codes', async ({
  page,
}) => {
  test.setTimeout(90_000);
  const { email, password } = await createVerifiedAccount(
    page.request,
    'founder',
    'Meera (E2E two-step)',
  );
  await signIn(page, email, password);
  await page
    .getByRole('navigation')
    .first()
    .getByRole('link', { name: 'Safety & account' })
    .click();
  const mfa = page.getByRole('region', { name: /^Two-step verification/ });
  await expect(mfa.getByText('Off', { exact: true })).toBeVisible();

  // Setup: the steps replace the start button (focus moves to them), with a QR code and the key.
  await mfa.getByRole('button', { name: 'Set up two-step verification' }).click();
  await expect(mfa.getByText('Set up your authenticator app in two steps')).toBeFocused();
  await expect(mfa.getByRole('img', { name: /QR code/ })).toBeVisible();
  const secret = (await mfa.getByLabel('Setup key').innerText()).replace(/\s+/g, '');
  expect(secret).toMatch(/^[A-Z2-7]{32}$/);

  // A wrong password is refused on its field and nothing is turned on.
  await mfa.getByLabel('Code from your authenticator app').fill(totp(secret));
  await mfa.getByLabel('Your password').fill('not the account password');
  await mfa.getByRole('button', { name: 'Turn on' }).click();
  await expect(mfa.getByText('The password is incorrect.')).toBeVisible();

  const enabledStep = totpStep();
  await mfa.getByLabel('Code from your authenticator app').fill(totp(secret, enabledStep));
  await mfa.getByLabel('Your password').fill(password);
  await mfa.getByRole('button', { name: 'Turn on' }).click();

  // Ten one-time recovery codes, shown once; "Done" waits for the saved confirmation.
  await expect(mfa.getByRole('heading', { name: 'Your recovery codes' })).toBeFocused();
  const codeItems = mfa.getByRole('list', { name: 'Recovery codes' }).getByRole('listitem');
  await expect(codeItems).toHaveCount(10);
  const recovery = (await codeItems.allInnerTexts()).map((c) => c.trim());
  for (const code of recovery) expect(code).toMatch(/^[a-z0-9]{5}-[a-z0-9]{5}$/);
  await expect(mfa.getByRole('button', { name: 'Done' })).toBeDisabled();
  await mfa.getByLabel('I saved my recovery codes somewhere safe').check();
  await mfa.getByRole('button', { name: 'Done' }).click();
  await expect(mfa.getByText('On', { exact: true })).toBeVisible();
  await expect(mfa.getByRole('list', { name: 'Recovery codes' })).toHaveCount(0);
  // This session proved the second factor; the owner is told by email.
  await expect(
    page.getByRole('region', { name: /^Where you/ }).getByText('Two-step verified'),
  ).toBeVisible();
  await expect
    .poll(() => emailsTo(email, 'security_notice').map((m) => m.subject))
    .toContain('Two-step verification is on');

  // Password + authenticator code. Replaying the code that turned it on is refused.
  await signOut(page);
  await submitPassword(page, email, password);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Two-step verification' }),
  ).toBeVisible();
  const codeField = page.getByLabel('Authenticator code');
  await codeField.fill(totp(secret, enabledStep));
  await verify(page);
  await expect(page.getByText('The code is incorrect or was already used.')).toBeVisible();
  await codeField.fill(totp(secret, Math.max(enabledStep + 1, totpStep())));
  await verify(page);
  await expect(page).toHaveURL(/\/founder$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Founder workspace' })).toBeVisible();
  const sessions = (await (await page.request.get('/api/v1/auth/sessions')).json()) as {
    data: Array<{ current: boolean; mfaVerified: boolean }>;
  };
  expect(sessions.data.find((s) => s.current)?.mfaVerified).toBe(true);

  // Password + a recovery code (lost phone).
  await signOut(page);
  await submitPassword(page, email, password);
  await page.getByRole('button', { name: 'Use a recovery code instead' }).click();
  await page.getByLabel('Recovery code').fill(recovery[0]!);
  await verify(page);
  await expect(page).toHaveURL(/\/founder$/);

  // Each recovery code works once; the next one still works.
  await signOut(page);
  await submitPassword(page, email, password);
  await page.getByRole('button', { name: 'Use a recovery code instead' }).click();
  await page.getByLabel('Recovery code').fill(recovery[0]!);
  await verify(page);
  await expect(page.getByText('The code is incorrect or was already used.')).toBeVisible();
  await page.getByLabel('Recovery code').fill(recovery[1]!);
  await verify(page);
  await expect(page).toHaveURL(/\/founder$/);

  // The password alone never signs in: without the second step there is no session.
  await signOut(page);
  await submitPassword(page, email, password);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Two-step verification' }),
  ).toBeVisible();
  expect((await page.request.get('/api/v1/me')).status()).toBe(401);
});
