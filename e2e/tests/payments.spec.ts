import { expect, test } from '@playwright/test';
import { ACCOUNTS } from '../shared';
import { addBerry, berry, signIn, wallet } from '../flows';

/**
 * Berry payments end to end against the FastAPI backend with RAZORPAY_MODE=mock: a founder tops
 * up through the test checkout and reads the receipt, then pays a contributor for agreed work
 * through an offer (negotiation -> escrow -> submission -> acceptance -> earnings).
 */

test.describe.configure({ mode: 'serial' });

test('a founder adds Berry through the test checkout and reads the receipt', async ({ page }) => {
  await signIn(page, ACCOUNTS.founder);
  const before = (await wallet(page)).funds;

  const receipt = await addBerry(page, 1500);
  expect((await wallet(page)).funds).toBe(before + 1500);
  await expect(
    page.getByRole('listitem').filter({ hasText: 'Berry you added, ready to fund work' }),
  ).toContainText(berry(before + 1500));

  // The payment and its receipt are listed; the receipt carries the payment id.
  const payments = page.getByRole('region', { name: 'Payments and receipts' });
  await expect(payments.getByText(/Berry top-up · 🍓 1,500 Berry/).first()).toBeVisible();
  await receipt.click();
  await expect(page.getByRole('heading', { level: 1, name: /Receipt CF-/ })).toBeVisible();
  await expect(page.getByText('₹1,500', { exact: true })).toBeVisible();
  await expect(page.getByText(/^pay_/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Print receipt' })).toBeVisible();
});

test('an offer is negotiated, funded with Berry, delivered and paid', async ({ browser }) => {
  test.setTimeout(150_000);
  const founder = await browser.newPage();
  await signIn(founder, ACCOUNTS.founder);

  // A fresh search makes Dev a recommended candidate: a genuine relationship for an offer.
  await founder.goto('/founder/candidates');
  await founder.getByLabel('Brief').selectOption({ label: 'PayPilot payment reconciliation API' });
  await founder.getByRole('button', { name: /Find candidates|Run a new search/ }).click();
  await expect(founder.getByRole('article', { name: /^Dev, score/ })).toBeVisible();

  // "Make an offer" on Dev's card opens the offer form pre-filled for Dev and this brief.
  await founder
    .getByRole('article', { name: /^Dev, score/ })
    .getByRole('link', { name: 'Make an offer to Dev' })
    .click();
  await expect(
    founder.getByRole('heading', { level: 1, name: 'Make an offer to Dev' }),
  ).toBeVisible();
  await expect(founder.getByText(/Work starts only once the agreed Berry is held/)).toBeVisible();
  await founder.getByLabel('Title').fill('Payout webhook retries');
  await founder
    .getByLabel('Description')
    .fill('Add retries with exponential backoff to the payout webhook consumer, with tests.');
  await founder.getByLabel('Deliverables').fill('Retry worker\nTests for retries');
  const funds = (await wallet(founder)).funds;
  // More than the wallet holds, so funding needs a second top-up below.
  const agreed = funds + 1000;
  await founder.getByLabel('Amount (Berry)').fill(String(agreed - 500));
  await founder.getByRole('button', { name: 'Send offer' }).click();
  await expect(founder.getByRole('heading', { name: 'Waiting for Dev' })).toBeVisible();
  const offerPath = new URL(founder.url()).pathname;
  const offerId = offerPath.split('/').pop()!;

  // Dev counters with a higher amount.
  const dev = await browser.newPage();
  await signIn(dev, ACCOUNTS.dev);
  await dev.goto('/candidate/offers');
  await dev.getByRole('link', { name: 'Payout webhook retries' }).click();
  await expect(dev.getByText('No unpaid work')).toBeVisible();
  await dev.getByRole('button', { name: 'Counter' }).click();
  await dev.getByLabel('Your amount (Berry)').fill(String(agreed));
  await dev.getByLabel('Message (optional)').fill('Retries need a load test as well.');
  await dev.getByRole('button', { name: 'Send counter-offer' }).click();
  await expect(dev.getByRole('heading', { name: /^Waiting for Rohan/ })).toBeVisible();

  // The founder accepts; the wallet does not cover it, so the agreement waits for Berry.
  await founder.reload();
  await founder.getByRole('button', { name: `Accept ${berry(agreed)}` }).click();
  await expect(
    founder.getByRole('heading', { name: 'Hold the Berry to start the work' }),
  ).toBeVisible();
  await founder.getByRole('button', { name: 'Fund with Berry' }).click();
  await expect(founder.getByText('Not enough Berry in your wallet')).toBeVisible();
  await expect(founder.getByRole('link', { name: 'Add Berry' })).toHaveAttribute(
    'href',
    '/founder/wallet',
  );

  // Contributor must not start before the Berry is held.
  await dev.reload();
  await expect(dev.getByText(/Don’t start yet/)).toBeVisible();

  await addBerry(founder, 1000);
  await founder.goto(`/founder/offers/${offerId}`);
  await founder.getByRole('button', { name: 'Fund with Berry' }).click();
  await expect(founder.getByRole('heading', { name: 'Work in progress' })).toBeVisible();
  await expect(founder.getByText(`${berry(agreed)} is held`)).toBeVisible();

  // Dev delivers the work.
  const earningsBefore = (await wallet(dev)).earnings;
  await dev.reload();
  await expect(dev.getByRole('heading', { name: 'Berry held — you can start' })).toBeVisible();
  await dev.getByLabel('What you delivered').fill('Retry worker merged with load and unit tests.');
  await dev
    .getByLabel('Link to the work (optional)')
    .fill('https://github.com/dev-demo/payouts/pull/12');
  await dev.getByRole('button', { name: 'Submit work' }).click();
  await expect(
    dev.getByRole('heading', { name: 'Waiting for the founder’s review' }),
  ).toBeVisible();

  // The founder accepts the work and the contributor is paid.
  await founder.reload();
  await expect(founder.getByText(/the contributor is paid automatically/)).toBeVisible();
  await founder.getByRole('button', { name: `Accept work & pay ${berry(agreed)}` }).click();
  await expect(founder.getByRole('heading', { name: 'Paid', exact: true })).toBeVisible();

  expect((await wallet(dev)).earnings).toBe(earningsBefore + agreed);
  await dev.goto('/candidate/wallet');
  await expect(
    dev.getByRole('listitem').filter({ hasText: 'Berry paid to you for work' }),
  ).toContainText(berry(earningsBefore + agreed));
  await expect(
    dev.getByRole('region', { name: 'Transaction history' }).getByText('Payment for work').first(),
  ).toBeVisible();

  // Only the two parties can read the offer.
  const asha = await browser.newPage();
  await signIn(asha, ACCOUNTS.candidate);
  expect((await asha.request.get(`/api/v1/offers/${offerId}`)).status()).toBe(404);
  await asha.close();
  await dev.close();
  await founder.close();
});
