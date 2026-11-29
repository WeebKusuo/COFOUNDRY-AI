import { expect, test } from '@playwright/test';
import { createVerifiedAccount, emailedLink, emailsTo, signIn, submitPassword } from '../flows';

/**
 * Password reset through the emailed link against the FastAPI backend: the console email
 * provider writes the reset email to the E2E outbox, its #token link sets a new password, every
 * existing session ends, the old password stops working and the link works only once.
 */
test('reset a forgotten password from the emailed link', async ({ page, browser }) => {
  test.setTimeout(90_000);
  const { email, password } = await createVerifiedAccount(
    page.request,
    'candidate',
    'Kiran (E2E reset)',
  );
  // Signed in elsewhere before the reset: that session must end with it.
  const other = await browser.newPage();
  await signIn(other, email, password);
  expect((await other.request.get('/api/v1/me')).status()).toBe(200);

  await page.goto('/sign-in');
  await page.getByRole('link', { name: 'Forgot your password?' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Reset your password' })).toBeVisible();
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(
    page.getByText(`If ${email} can receive email, a message is on its way.`),
  ).toBeVisible();

  const link = await emailedLink(email, '/reset-password');
  await page.goto(link);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Choose a new password' }),
  ).toBeVisible();
  // The single-use token leaves the address bar as soon as the page loads.
  await expect.poll(() => new URL(page.url()).hash).toBe('');

  const newPassword = 'a brand new e2e passphrase';
  // The two entries must match before anything is sent.
  await page.getByLabel(/^New password/).fill(newPassword);
  await page.getByLabel('Repeat the new password').fill(`${newPassword}!`);
  await page.getByRole('button', { name: 'Save new password' }).click();
  await expect(page.getByText('The two passwords don’t match.')).toBeVisible();
  await page.getByLabel('Repeat the new password').fill(newPassword);
  await page.getByRole('button', { name: 'Save new password' }).click();
  await expect(page).toHaveURL(/\/sign-in\?reason=password-reset$/);
  await expect(page.getByText('Your password was changed')).toBeVisible();

  // Every device was signed out, and the owner gets a security notice.
  expect((await other.request.get('/api/v1/me')).status()).toBe(401);
  await other.close();
  await expect
    .poll(() => emailsTo(email, 'security_notice').map((m) => m.subject))
    .toContain('Your CoFoundry AI password was reset');

  // The old password no longer works; the new one does.
  await submitPassword(page, email, password);
  await expect(page.getByText('Email or password is incorrect.')).toBeVisible();
  await signIn(page, email, newPassword);
  await expect(page).toHaveURL(/\/candidate$/);

  // The link worked once: using it again asks for a new one.
  const again = await browser.newPage();
  await again.goto(link);
  await again.getByLabel(/^New password/).fill('yet another e2e passphrase');
  await again.getByLabel('Repeat the new password').fill('yet another e2e passphrase');
  await again.getByRole('button', { name: 'Save new password' }).click();
  await expect(again.getByText('This link is invalid or has expired')).toBeVisible();
  await expect(again.getByRole('link', { name: 'Request a new link' })).toHaveAttribute(
    'href',
    '/forgot-password',
  );
  await again.close();
});
