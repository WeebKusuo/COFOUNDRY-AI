import type { CheckoutConfirmRequest, CheckoutData } from '@cofoundry/shared';

/**
 * Razorpay Standard Checkout, loaded on demand from Razorpay's CDN (the production CSP allows
 * exactly this origin when payments are on). Nothing about the payment is trusted client-side:
 * the handler's ids and signature are posted to the server, which verifies them with Razorpay.
 */

export const RAZORPAY_SCRIPT_URL = 'https://checkout.razorpay.com/v1/checkout.js';

interface RazorpaySuccess {
  razorpay_payment_id: string;
  razorpay_order_id: string;
  razorpay_signature: string;
}

interface RazorpayFailure {
  error?: { description?: string; reason?: string };
}

interface RazorpayOptions {
  key: string;
  order_id: string;
  amount: number;
  currency: string;
  name: string;
  description: string;
  prefill: { name: string; email: string };
  theme?: { color?: string };
  handler: (response: RazorpaySuccess) => void;
  modal: { ondismiss: () => void; escape?: boolean; confirm_close?: boolean };
}

interface RazorpayInstance {
  open: () => void;
  on: (event: 'payment.failed', cb: (response: RazorpayFailure) => void) => void;
}

type RazorpayConstructor = new (options: RazorpayOptions) => RazorpayInstance;

declare global {
  interface Window {
    Razorpay?: RazorpayConstructor;
  }
}

let loading: Promise<RazorpayConstructor> | null = null;

/** Injects checkout.js once; a failed load can be retried. */
export function loadRazorpay(): Promise<RazorpayConstructor> {
  if (window.Razorpay) return Promise.resolve(window.Razorpay);
  loading ??= new Promise<RazorpayConstructor>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = RAZORPAY_SCRIPT_URL;
    script.async = true;
    script.onload = () =>
      window.Razorpay ? resolve(window.Razorpay) : reject(new Error('Razorpay did not load'));
    script.onerror = () => reject(new Error('Razorpay did not load'));
    document.head.appendChild(script);
  }).catch((err: unknown) => {
    loading = null;
    throw err;
  });
  return loading;
}

export type CheckoutOutcome =
  | { kind: 'paid'; payload: CheckoutConfirmRequest }
  | { kind: 'dismissed'; lastFailure: string | null };

/**
 * Opens Checkout for one order and settles when the customer pays or closes the window. A failed
 * attempt keeps the window open (Razorpay lets them retry); its reason is reported on close.
 */
export async function openRazorpayCheckout(checkout: CheckoutData): Promise<CheckoutOutcome> {
  const Razorpay = await loadRazorpay();
  return new Promise<CheckoutOutcome>((resolve) => {
    let lastFailure: string | null = null;
    const rzp = new Razorpay({
      key: checkout.keyId,
      order_id: checkout.providerOrderId,
      amount: checkout.amountPaise,
      currency: checkout.currency,
      name: checkout.name,
      description: checkout.description,
      prefill: { name: checkout.prefillName, email: checkout.prefillEmail },
      handler: (r) =>
        resolve({
          kind: 'paid',
          payload: {
            razorpayOrderId: r.razorpay_order_id,
            razorpayPaymentId: r.razorpay_payment_id,
            razorpaySignature: r.razorpay_signature,
          },
        }),
      modal: { ondismiss: () => resolve({ kind: 'dismissed', lastFailure }), confirm_close: true },
    });
    rzp.on('payment.failed', (r) => {
      lastFailure = r.error?.description ?? 'The payment did not go through.';
    });
    rzp.open();
  });
}
