import { randomUUID } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { expect, type APIRequestContext, type APIResponse, type Page } from '@playwright/test';
import { BASE_URL, E2E_PASSWORD, OUTBOX_DIR } from './shared';

/** Shared browser steps for the E2E specs. */

/** Fills and submits the password step of the sign-in form (no wait for the result). */
export async function submitPassword(page: Page, email: string, password = E2E_PASSWORD) {
  await page.goto('/sign-in');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password', { exact: false }).first().fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
}

export async function signIn(page: Page, email: string, password = E2E_PASSWORD) {
  await submitPassword(page, email, password);
  await expect(page).toHaveURL(/\/(founder|candidate|moderator|admin)$/);
}

/** Signs out from the workspace shell (desktop layout). */
export async function signOut(page: Page) {
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await expect(page.getByText('You signed out')).toBeVisible();
}

/**
 * An API mutation the way the SPA sends it: same Origin and a fresh CSRF token (fetched per call,
 * because signing in rotates the session).
 */
export async function apiSend(
  request: APIRequestContext,
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  apiPath: string,
  data: unknown = {},
  headers: Record<string, string> = {},
): Promise<APIResponse> {
  const csrf = (await (await request.get('/api/v1/auth/csrf')).json()).data.csrfToken as string;
  return request.fetch(`/api/v1${apiPath}`, {
    method,
    headers: { Origin: BASE_URL, 'X-CSRF-Token': csrf, ...headers },
    data,
  });
}

/**
 * A fresh, email-verified personal (non-demo) account, made through the real API: sign-up, then
 * the verification link from the console outbox. Demo accounts can't use two-step verification,
 * password resets or subscriptions of their own, so those journeys need one of these.
 */
export async function createVerifiedAccount(
  request: APIRequestContext,
  role: 'founder' | 'candidate',
  displayName: string,
): Promise<{ email: string; password: string }> {
  const email = `e2e-${role}-${randomUUID().slice(0, 8)}@example.test`;
  const password = `e2e ${role} passphrase ${randomUUID().slice(0, 8)}`;
  const register = await apiSend(request, 'POST', '/auth/register', {
    email,
    password,
    displayName,
    role,
    acceptTerms: true,
  });
  expect(register.status()).toBe(202);
  const token = new URL(await emailedLink(email, '/verify-email')).hash.replace(/^#token=/, '');
  const verify = await apiSend(request, 'POST', '/auth/email/verify', { token });
  expect(verify.status()).toBe(200);
  return { email, password };
}

/** "1,500 Berry", as the UI formats it (the Berry mark next to it is an SVG, not text). */
export const berry = (n: number) => `${n.toLocaleString('en-IN')} Berry`;

/** The signed-in user's wallet as the API reports it. */
export async function wallet(page: Page): Promise<{ funds: number; earnings: number }> {
  const res = await page.request.get('/api/v1/wallet');
  expect(res.ok()).toBe(true);
  return ((await res.json()) as { data: { funds: number; earnings: number } }).data;
}

/**
 * Founder: adds Berry through the mock Razorpay checkout ("Test payment (no money moves)") and
 * waits for the server-confirmed result. Returns the receipt link.
 */
export async function addBerry(page: Page, amount: number) {
  await page.goto('/founder/wallet');
  const add = page.getByRole('region', { name: 'Add Berry' });
  await add.getByLabel('Berry to add').fill(String(amount));
  await add.getByRole('button', { name: 'Add Berry', exact: true }).click();
  await expect(add.getByRole('heading', { name: 'Test payment (no money moves)' })).toBeVisible();
  await add.getByRole('button', { name: 'Complete test payment' }).click();
  await expect(add.getByText(`${berry(amount)} added to your wallet`)).toBeVisible();
  return add.getByRole('link', { name: /View receipt CF-/ });
}

/** Decodes the text part of a .eml written by the console email provider. */
function decodeEml(raw: string): string {
  const [head = '', ...rest] = raw.split(/\r?\n\r?\n/);
  const body = rest.join('\n\n');
  if (/content-transfer-encoding:\s*quoted-printable/i.test(head)) {
    return body
      .replace(/=\r?\n/g, '')
      .replace(/=([0-9A-F]{2})/gi, (_, h: string) => String.fromCharCode(parseInt(h, 16)));
  }
  if (/content-transfer-encoding:\s*base64/i.test(head)) {
    return Buffer.from(body.replace(/\s+/g, ''), 'base64').toString('utf8');
  }
  return body;
}

/** The newest emailed link to `pathname` (e.g. /verify-email) sent to `to`, waiting for it. */
export async function emailedLink(to: string, pathname: string): Promise<string> {
  let found: string | null = null;
  await expect
    .poll(
      () => {
        if (!fs.existsSync(OUTBOX_DIR)) return null;
        const files = fs
          .readdirSync(OUTBOX_DIR)
          .filter((f) => f.endsWith('.eml'))
          .sort()
          .reverse();
        for (const f of files) {
          const text = decodeEml(fs.readFileSync(path.join(OUTBOX_DIR, f), 'utf8'));
          const raw = fs.readFileSync(path.join(OUTBOX_DIR, f), 'utf8');
          if (!raw.toLowerCase().includes(to.toLowerCase())) continue;
          const m = new RegExp(`https?://[^\\s]+${pathname}#token=[A-Za-z0-9_-]+`).exec(text);
          if (m) {
            found = m[0];
            return found;
          }
        }
        return null;
      },
      { timeout: 15_000 },
    )
    .not.toBeNull();
  return found!;
}

/**
 * Emails of one kind (the outbox file suffix, e.g. `security_notice`) sent to `to`, newest first,
 * as their Subject header and decoded text.
 */
export function emailsTo(to: string, kind: string): Array<{ subject: string; text: string }> {
  if (!fs.existsSync(OUTBOX_DIR)) return [];
  return fs
    .readdirSync(OUTBOX_DIR)
    .filter((f) => f.endsWith(`-${kind}.eml`))
    .sort()
    .reverse()
    .map((f) => fs.readFileSync(path.join(OUTBOX_DIR, f), 'utf8'))
    .map((raw) => {
      const head = (raw.split(/\r?\n\r?\n/)[0] ?? '').split(/\r?\n/);
      const header = (name: string) =>
        head
          .find((l) => l.toLowerCase().startsWith(`${name}:`))
          ?.slice(name.length + 1)
          .trim();
      return { raw, to: header('to') ?? '', subject: header('subject') ?? '' };
    })
    .filter((m) => m.to.toLowerCase() === to.toLowerCase())
    .map((m) => ({ subject: m.subject, text: decodeEml(m.raw) }));
}
