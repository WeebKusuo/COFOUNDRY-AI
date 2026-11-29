import { expect, test, type Page } from '@playwright/test';
import { ACCOUNTS } from '../shared';
import { userIdFor } from '../db';
import { addBerry, apiSend, createVerifiedAccount, emailsTo, signIn } from '../flows';
import { totp } from '../totp';

/**
 * The admin console against the FastAPI backend, as the administrator that
 * apps/api/scripts/e2e_server.py creates at startup (MFA_REQUIRED_FOR_PRIVILEGED is off on that
 * development-mode server): exact user lookup, a two-step verification reset for a person who
 * lost their authenticator and recovery codes, the audit log of those actions and the payment
 * reconciliation.
 */

const nav = (page: Page, name: string) =>
  page.getByRole('navigation').first().getByRole('link', { name, exact: true }).click();

test('an administrator looks up a user, resets their two-step verification, and reads the audit log and reconciliation', async ({
  page,
  browser,
}) => {
  test.setTimeout(120_000);
  // A personal founder account with a paid top-up and two-step verification on (turned on
  // through the API here; two-step.spec.ts covers the screens), signed in on its own browser.
  const person = await browser.newPage();
  const name = 'Leela (E2E support case)';
  const { email, password } = await createVerifiedAccount(person.request, 'founder', name);
  await signIn(person, email, password);
  await addBerry(person, 500);
  const setup = await apiSend(person.request, 'POST', '/auth/mfa/totp/setup');
  expect(setup.status()).toBe(200);
  const { secret } = ((await setup.json()) as { data: { secret: string } }).data;
  const enable = await apiSend(person.request, 'POST', '/auth/mfa/totp/enable', {
    code: totp(secret),
    password,
  });
  expect(enable.status()).toBe(200);
  const personId = await userIdFor(email);
  // Only administrators reach the admin API.
  expect(
    (await person.request.get(`/api/v1/admin/users?q=${encodeURIComponent(email)}`)).status(),
  ).toBe(403);

  await signIn(page, ACCOUNTS.admin);
  await expect(page).toHaveURL(/\/admin$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Admin workspace' })).toBeVisible();

  // Exact lookup: a partial address finds nothing, the full one finds the account.
  await nav(page, 'Users');
  await expect(page.getByRole('heading', { level: 1, name: 'Users' })).toBeVisible();
  const lookup = page.getByLabel('Email or user id');
  await lookup.fill(email.split('@')[0]!);
  await page.getByRole('button', { name: 'Look up' }).click();
  await expect(page.getByText('No account with that exact email or id')).toBeVisible();
  await lookup.fill(email.toUpperCase());
  await page.getByRole('button', { name: 'Look up' }).click();
  const card = page.getByRole('region', { name: new RegExp(`^${name.replace(/[()]/g, '\\$&')}`) });
  await expect(card.getByText(email, { exact: true })).toBeVisible();
  await expect(card.getByText(personId, { exact: true })).toBeVisible();
  await expect(card.getByText('Demo account')).toHaveCount(0);
  const orders = card.getByRole('table', { name: 'Recent payment orders' });
  await expect(orders.getByRole('row').filter({ hasText: 'Berry top-up' })).toContainText('Paid');

  // Two-step verification reset after the support procedure's identity check.
  await card.getByRole('button', { name: 'Reset two-step verification…' }).click();
  const resetForm = card.getByRole('form', { name: `Reset two-step verification for ${name}?` });
  await expect(
    resetForm.getByRole('heading', { name: `Reset two-step verification for ${name}?` }),
  ).toBeFocused();
  const confirm = resetForm.getByRole('button', {
    name: 'Reset two-step verification',
    exact: true,
  });
  // Nothing is sent before the identity check is confirmed and the ticket and reason given.
  await confirm.click();
  await expect(
    resetForm.getByText('Confirm that the identity check of the support procedure is done.'),
  ).toBeVisible();
  await resetForm
    .getByLabel('I completed the identity check of the support procedure for this request.')
    .check();
  await resetForm.getByLabel(/^Support ticket/).fill('TICKET-4242');
  await resetForm
    .getByLabel(/^Reason/)
    .fill('Lost the phone and every recovery code; identity checked on a video call.');
  await confirm.click();
  await expect(card.getByText('Two-step verification was reset')).toBeVisible();

  // The person was signed out everywhere and told by email; the password alone signs in now.
  expect((await person.request.get('/api/v1/me')).status()).toBe(401);
  await expect
    .poll(() => emailsTo(email, 'security_notice').map((m) => m.subject))
    .toContain('Two-step verification was reset on your CoFoundry AI account');
  await signIn(person, email, password);
  await expect(person).toHaveURL(/\/founder$/);
  await person.close();

  // A fresh lookup shows two-step verification off.
  await page.reload();
  await page.getByLabel('Email or user id').fill(personId);
  await page.getByRole('button', { name: 'Look up' }).click();
  await expect(card.getByText(email, { exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Reset two-step verification…' })).toHaveCount(0);

  // The audit log holds the lookup and the reset with its support ticket.
  await nav(page, 'Audit log');
  await expect(page.getByRole('heading', { level: 1, name: 'Audit log' })).toBeVisible();
  await page.getByLabel('Action prefix').fill('admin.');
  await page.getByRole('button', { name: 'Apply' }).click();
  const events = page.getByRole('table', { name: 'Audit events starting with admin.' });
  const reset = events.getByRole('row').filter({ hasText: 'admin.mfa_reset' });
  await expect(reset).toHaveCount(1);
  await expect(reset).toContainText(`user:${personId}`);
  await expect(reset).toContainText('supportReference=TICKET-4242');
  await expect(
    events.getByRole('row').filter({ hasText: 'admin.user_lookup' }).first(),
  ).toBeVisible();
  // The reason itself is not stored: the ticket holds the details.
  await expect(events).not.toContainText('video call');

  // Reconciliation: the ledger balances and the paid top-up is counted.
  await nav(page, 'Payments');
  const recon = page.getByRole('region', { name: 'Reconciliation' });
  await expect(recon.getByText('Ledger OK')).toBeVisible();
  await expect(recon.getByText(/sum of balances 0 \(must be 0\)/)).toBeVisible();
  await expect(
    recon
      .getByRole('table', { name: 'Payment orders' })
      .getByRole('row')
      .filter({ hasText: 'Berry top-up' })
      .filter({ hasText: 'Paid' }),
  ).toBeVisible();
  await recon.getByRole('button', { name: 'Run reconciliation now' }).click();
  await expect(
    recon.getByText(/^Checked \d+ unpaid orders with the payment gateway/),
  ).toBeVisible();
  await expect(recon.getByText('Ledger OK')).toBeVisible();
});
