import { expect, test, type Page } from '@playwright/test';
import type { PlanView } from '@cofoundry/shared';
import { createVerifiedAccount, signIn } from '../flows';

/**
 * The founder plan against the FastAPI backend with RAZORPAY_MODE=mock: a new founder has the
 * free interview allowance, buys one subscription period through the test checkout (no money
 * moves) and sees the plan active until its end date, with a receipt.
 */

async function plan(page: Page): Promise<PlanView> {
  const res = await page.request.get('/api/v1/billing/plan');
  expect(res.status()).toBe(200);
  return ((await res.json()) as { data: PlanView }).data;
}

/** The page's own date format (formatDate in apps/web), in the browser's locale and zone. */
function formatDateIn(page: Page, iso: string): Promise<string> {
  return page.evaluate(
    (value) =>
      new Date(value).toLocaleString(undefined, {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        timeZoneName: 'short',
      }),
    iso,
  );
}

test('a founder checks the free allowance and subscribes through the test checkout', async ({
  page,
}) => {
  test.setTimeout(60_000);
  const { email, password } = await createVerifiedAccount(
    page.request,
    'founder',
    'Anil (E2E plan)',
  );
  await signIn(page, email, password);
  await page.getByRole('navigation').first().getByRole('link', { name: 'Plan' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Plan' })).toBeVisible();

  // A new founder: every free request left, no subscription.
  const before = await plan(page);
  expect(before.plan).toBe('free');
  expect(before.freeUsed).toBe(0);
  expect(before.freeRemaining).toBe(before.freeQuota);
  expect(before.subscription.status).toBe('none');
  expect(before.paymentsEnabled).toBe(true);
  const allowance = page.getByRole('region', { name: 'Interview requests' });
  await expect(
    allowance.getByText(`${before.freeQuota} of ${before.freeQuota} left`),
  ).toBeVisible();
  await expect(allowance.getByText('0 used', { exact: true })).toBeVisible();
  await expect(allowance.getByText('This period')).toHaveCount(0);
  const sub = page.getByRole('region', { name: /^Founder plan/ });
  await expect(sub.getByText('Not subscribed', { exact: true })).toBeVisible();

  // One period through the mock Razorpay checkout.
  await sub.getByRole('button', { name: `Subscribe for ₹${before.priceInr}` }).click();
  await expect(sub.getByRole('heading', { name: 'Test payment (no money moves)' })).toBeVisible();
  await sub.getByRole('button', { name: 'Complete test payment' }).click();
  await expect(sub.getByText('Your founder plan is active')).toBeVisible();

  const after = await plan(page);
  expect(after.plan).toBe('subscribed');
  expect(after.subscription.status).toBe('active');
  expect(after.subscription.renewsManually).toBe(true);
  expect(after.freeRemaining).toBe(before.freeQuota);
  const end = after.subscription.currentPeriodEnd!;
  const expectedEnd = Date.now() + before.periodDays * 24 * 60 * 60 * 1000;
  expect(Math.abs(new Date(end).getTime() - expectedEnd)).toBeLessThan(5 * 60 * 1000);
  expect(after.subscription.daysLeft).toBe(before.periodDays);

  // The plan shows as active until its end date (it does not renew by itself).
  const until = await formatDateIn(page, end);
  await expect(sub.getByText('Active', { exact: true })).toBeVisible();
  await expect(
    sub.getByText(`Active until ${until} (${before.periodDays} days left)`),
  ).toBeVisible();
  await expect(sub.getByText('It does not renew automatically.')).toBeVisible();
  await expect(sub.getByRole('button', { name: `Renew for ₹${before.priceInr}` })).toBeVisible();
  await expect(allowance.getByText('This period')).toBeVisible();

  // The receipt for the payment.
  await sub.getByRole('link', { name: /View receipt CF-/ }).click();
  await expect(page.getByRole('heading', { level: 1, name: /Receipt CF-/ })).toBeVisible();
  await expect(page.getByText(`₹${before.priceInr.toLocaleString('en-IN')}`).first()).toBeVisible();

  // Still active after a reload.
  await page.goto('/founder/plan');
  await expect(
    page.getByRole('region', { name: /^Founder plan/ }).getByText(`Active until ${until}`),
  ).toBeVisible();
});
