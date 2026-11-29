import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CheckoutData } from '@cofoundry/shared';
import { RAZORPAY_SCRIPT_URL, openRazorpayCheckout } from './razorpay';

/**
 * Razorpay Checkout helper with window.Razorpay stubbed: nothing is loaded from Razorpay and no
 * payment is made. The server verifies every real payment; this only checks what the browser
 * hands to Checkout and what it posts back to POST /payments/orders/{id}/confirm.
 */

interface RazorpaySuccess {
  razorpay_payment_id: string;
  razorpay_order_id: string;
  razorpay_signature: string;
}

interface CapturedOptions {
  key: string;
  order_id: string;
  amount: number;
  currency: string;
  name: string;
  description: string;
  prefill: { name: string; email: string };
  handler: (response: RazorpaySuccess) => void;
  modal: { ondismiss: () => void; escape?: boolean; confirm_close?: boolean };
}

type FailureCallback = (response: { error?: { description?: string } }) => void;

interface FakeInstance {
  options: CapturedOptions;
  open: ReturnType<typeof vi.fn>;
  failed: FailureCallback | undefined;
}

/** Installs a fake Razorpay constructor and returns the instances it creates. */
function stubRazorpay() {
  const instances: FakeInstance[] = [];
  class FakeRazorpay implements FakeInstance {
    options: CapturedOptions;
    open = vi.fn();
    failed: FailureCallback | undefined;
    constructor(options: CapturedOptions) {
      this.options = options;
      instances.push(this);
    }
    on(event: string, cb: FailureCallback) {
      if (event === 'payment.failed') this.failed = cb;
    }
  }
  vi.stubGlobal('Razorpay', FakeRazorpay);
  return { instances, FakeRazorpay };
}

const checkout: CheckoutData = {
  orderId: 'f'.repeat(24),
  provider: 'razorpay',
  keyId: 'rzp_test_publishable',
  providerOrderId: 'order_TEST123',
  amountPaise: 49_900,
  currency: 'INR',
  name: 'CoFoundry AI',
  description: 'CoFoundry AI founder plan · 30 days',
  prefillEmail: 'founder@demo.cofoundry.test',
  prefillName: 'Rohan',
  mock: false,
};

function scripts() {
  return Array.from(document.head.querySelectorAll<HTMLScriptElement>('script')).filter(
    (s) => s.src === RAZORPAY_SCRIPT_URL,
  );
}

afterEach(() => {
  for (const s of scripts()) s.remove();
});

async function opened(instances: FakeInstance[]): Promise<FakeInstance> {
  await vi.waitFor(() => expect(instances).toHaveLength(1));
  return instances[0]!;
}

describe('openRazorpayCheckout', () => {
  it('passes the server order to Checkout and maps the handler payload to the confirm body', async () => {
    const { instances } = stubRazorpay();
    const outcome = openRazorpayCheckout(checkout);
    const rzp = await opened(instances);

    expect(rzp.options).toMatchObject({
      key: 'rzp_test_publishable',
      order_id: 'order_TEST123',
      amount: 49_900,
      currency: 'INR',
      name: 'CoFoundry AI',
      description: 'CoFoundry AI founder plan · 30 days',
      prefill: { name: 'Rohan', email: 'founder@demo.cofoundry.test' },
      modal: { confirm_close: true },
    });
    expect(rzp.open).toHaveBeenCalledTimes(1);
    // Already on the page: checkout.js is not injected again.
    expect(scripts()).toHaveLength(0);

    rzp.options.handler({
      razorpay_payment_id: 'pay_TEST456',
      razorpay_order_id: 'order_TEST123',
      razorpay_signature: 'a1b2c3',
    });
    await expect(outcome).resolves.toEqual({
      kind: 'paid',
      payload: {
        razorpayOrderId: 'order_TEST123',
        razorpayPaymentId: 'pay_TEST456',
        razorpaySignature: 'a1b2c3',
      },
    });
  });

  it('keeps the window open after a failed attempt and reports it when closed', async () => {
    const { instances } = stubRazorpay();
    const outcome = openRazorpayCheckout(checkout);
    const rzp = await opened(instances);
    rzp.failed?.({ error: { description: 'Your bank declined this payment.' } });
    rzp.failed?.({ error: { description: 'Payment was cancelled at the UPI app.' } });
    rzp.options.modal.ondismiss();
    // The last failure wins; nothing is reported as paid.
    await expect(outcome).resolves.toEqual({
      kind: 'dismissed',
      lastFailure: 'Payment was cancelled at the UPI app.',
    });
  });

  it('uses a generic reason when Razorpay gives none, and null when nothing failed', async () => {
    const first = stubRazorpay();
    const failedOutcome = openRazorpayCheckout(checkout);
    const rzp = await opened(first.instances);
    rzp.failed?.({});
    rzp.options.modal.ondismiss();
    await expect(failedOutcome).resolves.toEqual({
      kind: 'dismissed',
      lastFailure: 'The payment did not go through.',
    });

    const second = stubRazorpay();
    const closedOutcome = openRazorpayCheckout(checkout);
    const closed = await opened(second.instances);
    closed.options.modal.ondismiss();
    await expect(closedOutcome).resolves.toEqual({ kind: 'dismissed', lastFailure: null });
  });
});

describe('loadRazorpay', () => {
  // The helper caches the loading promise at module level: each test gets a fresh module.
  async function freshModule() {
    vi.resetModules();
    return import('./razorpay');
  }

  it('injects checkout.js once and resolves when it has loaded', async () => {
    const mod = await freshModule();
    const first = mod.loadRazorpay();
    const second = mod.loadRazorpay();
    expect(scripts()).toHaveLength(1);
    const script = scripts()[0]!;
    expect(script.async).toBe(true);
    expect(script.src).toBe('https://checkout.razorpay.com/v1/checkout.js');

    const { FakeRazorpay } = stubRazorpay();
    script.dispatchEvent(new Event('load'));
    await expect(first).resolves.toBe(FakeRazorpay);
    await expect(second).resolves.toBe(FakeRazorpay);
  });

  it('rejects when the script fails, and a later call tries again', async () => {
    const mod = await freshModule();
    const failed = mod.loadRazorpay();
    scripts()[0]!.dispatchEvent(new Event('error'));
    await expect(failed).rejects.toThrow('Razorpay did not load');

    const retry = mod.loadRazorpay();
    expect(scripts()).toHaveLength(2);
    // Loaded, but blocked from defining Razorpay (e.g. an extension): still a failure.
    scripts()[1]!.dispatchEvent(new Event('load'));
    await expect(retry).rejects.toThrow('Razorpay did not load');
  });

  it('makes openRazorpayCheckout reject, so the caller can say the window could not open', async () => {
    const mod = await freshModule();
    const outcome = mod.openRazorpayCheckout(checkout);
    await vi.waitFor(() => expect(scripts()).toHaveLength(1));
    scripts()[0]!.dispatchEvent(new Event('error'));
    await expect(outcome).rejects.toThrow('Razorpay did not load');
  });
});
