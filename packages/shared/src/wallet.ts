/**
 * Berry wallet, payments and payouts (FastAPI backend).
 *
 * Berry is the in-app unit for paying contributors: whole numbers only, 1 Berry = ₹1. Founders add
 * Berry through Razorpay Checkout; agreed work is paid by holding Berry in escrow and releasing it
 * to the contributor. Berry is credited only after the server verifies the payment.
 */

/**
 * `symbol` mirrors the API's WalletView.symbol and is kept for parity; the web UI does not render it
 * (it shows the vector Berry mark instead).
 */
export const BERRY = { symbol: '🍓', name: 'Berry', inrPerBerry: 1 } as const;

/** GET /wallet. All amounts are whole Berry. */
export interface WalletView {
  currency: 'BERRY';
  symbol: string;
  inrPerBerry: number;
  /** Berry added by top-ups (and returned from cancelled agreements). */
  funds: number;
  /** Berry received for completed work. */
  earnings: number;
  available: number;
  /** Berry this user holds in funded agreements (as payer). */
  held: number;
  /** Berry held for this user in funded agreements (as payee). */
  incoming: number;
  withdrawable: number;
  withdrawalsEnabled: boolean;
  paymentsEnabled: boolean;
  topupMin: number;
  topupMax: number;
}

/** GET /wallet/transactions item (cursor-paged, newest first). */
export interface WalletTransactionView {
  id: string;
  kind: string;
  label: string;
  /** Signed: positive into this user's wallet, negative out of it. */
  amount: number;
  direction: 'in' | 'out' | 'internal';
  referenceType: string;
  referenceId: string;
  createdAt: string;
  /**
   * What the row belongs to: a receipt number ("Receipt CF-…"), an offer title, "Trial sprint:
   * <scope>" or "To <masked payout destination>". Null when there is nothing to name. Optional:
   * servers before the FastAPI port did not send it.
   */
  referenceLabel?: string | null;
  /**
   * The app page for this viewer (/founder/wallet/receipts/{orderId},
   * /{founder|candidate}/offers/{offerId}, /{founder|candidate}/matches/{matchId}), or null.
   */
  referencePath?: string | null;
}

/** POST /wallet/topups (Idempotency-Key required). */
export interface TopupRequest {
  amountBerry: number;
}

/** Answer of POST /wallet/topups and POST /billing/subscription/checkout: open Checkout with it. */
export interface CheckoutData {
  /** Our payment order id (used for confirm / mock-pay / receipts). */
  orderId: string;
  provider: 'razorpay';
  keyId: string;
  /** Razorpay order id, passed to Checkout as `order_id`. */
  providerOrderId: string;
  amountPaise: number;
  currency: 'INR';
  name: string;
  description: string;
  prefillEmail: string;
  prefillName: string;
  /** Test mode: no Razorpay script; complete the payment with POST …/mock-pay. */
  mock: boolean;
}

/** POST /payments/orders/{id}/confirm body; also what POST …/mock-pay returns. */
export interface CheckoutConfirmRequest {
  razorpayOrderId: string;
  razorpayPaymentId: string;
  razorpaySignature: string;
}

export const PAYMENT_ORDER_STATUSES = [
  'created',
  'paid',
  'failed',
  'expired',
  'refund_pending',
  'refunded',
] as const;
export type PaymentOrderStatus = (typeof PAYMENT_ORDER_STATUSES)[number];

export const PAYMENT_ORDER_STATUS_LABELS: Readonly<Record<PaymentOrderStatus, string>> = {
  created: 'Awaiting payment',
  paid: 'Paid',
  failed: 'Payment failed',
  expired: 'Expired',
  refund_pending: 'Refund in progress',
  refunded: 'Refunded',
};

export type PaymentPurpose = 'berry_topup' | 'subscription';

export const PAYMENT_PURPOSE_LABELS: Readonly<Record<PaymentPurpose, string>> = {
  berry_topup: 'Berry top-up',
  subscription: 'Founder plan',
};

/**
 * A second (or later) payment on an order that was already paid. It is never credited and never
 * kept: an uncaptured one is returned by Razorpay (`not_captured`), a captured one is refunded
 * automatically (`refund_due` → `refund_pending` → `refunded`); `refund_failed` waits for an
 * administrator, and `flagged` ones were recorded before duplicates were tracked (reviewed by an
 * administrator).
 */
export type DuplicatePaymentStatus =
  'flagged' | 'not_captured' | 'refund_due' | 'refund_pending' | 'refunded' | 'refund_failed';

export interface DuplicatePaymentView {
  paymentId: string;
  amountInr: number;
  status: DuplicatePaymentStatus;
  detectedAt: string | null;
  refundedAt: string | null;
}

/** GET /payments/orders(/{id}): order status and receipt details. */
export interface PaymentOrderView {
  id: string;
  purpose: PaymentPurpose;
  status: PaymentOrderStatus;
  amountInr: number;
  amountPaise: number;
  berry: number | null;
  description: string;
  receiptNumber: string;
  providerOrderId: string | null;
  providerPaymentId: string | null;
  failureReason: string | null;
  createdAt: string;
  paidAt: string | null;
  refundedAt: string | null;
  /** An unspent top-up inside the refund window. */
  refundable: boolean;
  /**
   * Extra payments on this order (normally empty); never credited. The server always sends it
   * (default []); optional so older fixtures and servers still type-check.
   */
  duplicatePayments?: DuplicatePaymentView[];
}

/** POST /payments/orders/{id}/refund (founder) — reason optional, at most 200 characters. */
export interface RefundRequest {
  reason?: string;
}

export type PayoutAccountType = 'bank_account' | 'vpa';

/** GET/PUT /payouts/account. Only a masked `display` ever comes back. */
export interface PayoutAccountView {
  type: PayoutAccountType;
  status: 'pending_verification' | 'verified' | 'failed';
  display: string;
  ifsc: string | null;
  holderName: string;
  registeredName: string | null;
  createdAt: string;
  verifiedAt: string | null;
  /** When the verification was last checked with RazorpayX (null: not yet). */
  verificationCheckedAt?: string | null;
  /** POST /payouts/account/recheck is useful: the details are still being verified. */
  canRecheck?: boolean;
}

/** GET /admin/payouts/accounts(/{userId}) item: masked details plus RazorpayX bookkeeping. */
export interface AdminPayoutAccountView extends PayoutAccountView {
  id: string;
  userId: string;
  active: boolean;
  fundAccountId: string;
  validationId: string | null;
  validationError: string | null;
  validationChecks: number;
  replacedAt: string | null;
  removedAt: string | null;
}

/** PUT /payouts/account (password required). */
export type PayoutAccountRequest =
  | {
      type: 'bank_account';
      holderName: string;
      accountNumber: string;
      ifsc: string;
      password: string;
    }
  | { type: 'vpa'; holderName: string; vpa: string; password: string };

/**
 * `processing` → `processed` (paid out) or `failed`; a bank can still return a processed payout
 * later (`reversed`). Failed and reversed withdrawals put the Berry back in the earnings.
 */
export interface WithdrawalView {
  id: string;
  amountBerry: number;
  status: 'processing' | 'processed' | 'failed' | 'reversed';
  createdAt: string;
  updatedAt: string;
  failureReason: string | null;
}

/** GET /admin/payouts/withdrawals item (processing ones oldest first). */
export interface AdminWithdrawalView extends WithdrawalView {
  userId: string;
  accountType: string | null;
  payoutId: string | null;
  /** RazorpayX `reference_id` ("cfw_<id>"): search the RazorpayX dashboard with it. */
  referenceId: string;
  payoutAttempts: number;
  needsReview: boolean;
  checkedAt: string | null;
  processedAt: string | null;
}

/** POST /wallet/withdrawals (Idempotency-Key and password required). */
export interface WithdrawRequest {
  amountBerry: number;
  password: string;
}

export const PAYOUT_LIMITS = {
  holderNameMin: 2,
  holderNameMax: 80,
  accountNumberMax: 24,
  ifscLength: 11,
  vpaMax: 100,
  refundReasonMax: 200,
} as const;

/**
 * "1,250 Berry" — whole Berry with Indian digit grouping, as plain text (no symbol). Where an
 * amount is shown as a figure, the web app renders the Berry mark next to it instead.
 */
export function formatBerry(amount: number): string {
  return `${amount.toLocaleString('en-IN')} Berry`;
}

/** "₹1,250" — whole rupees with Indian digit grouping (formatInr in brief.ts takes paise). */
export function formatRupees(amount: number): string {
  return `₹${amount.toLocaleString('en-IN')}`;
}

/*
 * Payout detail checks. They mirror the server (apps/api payments/payouts.py IFSC_RE, ACCOUNT_RE,
 * VPA_RE), which stays authoritative; keep them identical.
 */

/** IFSC: 4 letters, a zero, then 6 letters or digits. */
export function isValidIfsc(value: string): boolean {
  return /^[A-Z]{4}0[A-Z0-9]{6}$/.test(value.trim().toUpperCase());
}

/** Bank account number: 9 to 18 digits (spaces are ignored). `accountNumberMax` is input length. */
export function isValidAccountNumber(value: string): boolean {
  return /^[0-9]{9,18}$/.test(value.replace(/ /g, ''));
}

/** UPI id such as name@bank: the handle starts with a letter and has 3 to 65 letters/digits. */
export function isValidVpa(value: string): boolean {
  return /^[a-zA-Z0-9.\-_]{2,256}@[a-zA-Z][a-zA-Z0-9]{2,64}$/.test(value.trim());
}
