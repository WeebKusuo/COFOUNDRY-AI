import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';
import { emailedLink, signIn } from '../flows';

/**
 * Self-service sign-up against the FastAPI backend: the verification email is written to the
 * console provider's outbox (E2E_OUTBOX_DIR), its #token link opens a confirmation page whose
 * button verifies the address, and only then can the new account sign in (unverified accounts
 * get the generic sign-in error).
 */
test('sign up, verify the email from the emailed link, then sign in', async ({ page }) => {
  const email = `e2e-${randomUUID().slice(0, 8)}@example.test`;
  const password = 'a long e2e sign-up passphrase';

  await page.goto('/');
  await page.getByRole('link', { name: 'Create an account' }).first().click();
  await expect(page.getByRole('heading', { level: 1, name: 'Create your account' })).toBeVisible();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Display name').fill('Priya (E2E)');
  await page.getByLabel('Password', { exact: false }).first().fill(password);
  await page.getByRole('radio', { name: /Founder/ }).check();
  await page.getByLabel(/I accept the CoFoundry AI terms/).check();
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Check your email' })).toBeVisible();

  // Before verification the account gets the same answer as a wrong password, plus the hint.
  await page.goto('/sign-in');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: false }).first().fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toContainText('Email or password is incorrect.');
  await expect(page.getByRole('alert')).toContainText('Confirm your email first');

  const link = await emailedLink(email, '/verify-email');
  await page.goto(link);
  // Opening the link alone verifies nothing (mail scanners open links): the owner confirms.
  await expect(
    page.getByRole('heading', { level: 1, name: 'Confirm your email address' }),
  ).toBeVisible();
  // The single-use token is removed from the address bar as soon as the page loads.
  await expect.poll(() => new URL(page.url()).hash).toBe('');
  await page.getByRole('button', { name: 'Verify my email' }).click();
  await expect(page.getByText('Your email address is verified')).toBeVisible();

  await signIn(page, email, password);
  await expect(page).toHaveURL(/\/founder$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Founder workspace' })).toBeVisible();
});
