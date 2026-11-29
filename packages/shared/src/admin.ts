import type { UserRole } from './constants.js';
import type { AccountMode, AccountStatus } from './auth.js';
import type { OfferView } from './offers.js';
import type { DuplicatePaymentStatus, DuplicatePaymentView, PaymentOrderView } from './wallet.js';
import type {
  CriterionOutcome,
  SprintPaymentStatus,
  SprintPaymentView,
  SprintStatus,
} from './collaboration.js';

/**
 * Administration (FastAPI backend, role `admin`). Every route also needs a session that passed
 * two-step verification when the server enforces it (MFA_REQUIRED otherwise), and every action
 * is audited.
 */

/** GET /admin/users?q= (exact email or id), PUT …/roles, POST …/suspend | …/reactivate. */
export interface AdminUserView {
  id: string;
  email: string;
  displayName: string;
  roles: UserRole[];
  status: AccountStatus;
  accountMode: AccountMode;
  emailVerifiedAt: string | null;
  mfaEnabled: boolean;
  createdAt: string | null;
  lastLoginAt: string | null;
}

export interface AdminRolesRequest {
  roles: UserRole[];
}

/**
 * Suspend, reactivate and admin refunds: a reason of 3-500 characters (the server trims it and
 * rejects one that is shorter than 3 characters once the spaces are removed).
 */
export interface AdminReasonRequest {
  reason: string;
}

/**
 * POST /admin/users/{id}/mfa/reset (answers AdminUserView with mfaEnabled false). Account
 * recovery after the identity check of the support procedure. `supportReference` is the support
 * ticket id (^[A-Za-z0-9_-]{1,40}$, required): the audit row keeps it, never the reason. 403 on
 * the admin's own account, 409 INVALID_STATE when two-step verification is already off.
 */
export interface AdminMfaResetRequest extends AdminReasonRequest {
  supportReference: string;
}

/** GET /admin/audit?action=&limit= item. */
export interface AuditEventView {
  id: string;
  actorId: string | null;
  action: string;
  targetType: string;
  targetId: string;
  requestId: string | null;
  time: string;
  metadata: Record<string, string | number | boolean | null>;
}

/** GET /admin/payments/reconciliation */
export interface ReconciliationData {
  ledger: {
    ok: boolean;
    mismatches: Array<{ account: string; stored: number | null; journal: number }>;
    sumOfBalances: number;
    negativeUserAccounts: number;
    checkedAt: string;
  };
  payments: {
    /** Keyed "purpose:status", e.g. "berry_topup:paid". */
    orders: Record<string, { count: number; amountInr: number }>;
    ordersWithExtraPayments: number;
    /**
     * Second payments on an already-paid order (never credited), counted by how they were
     * handled, e.g. {"refunded": 2, "refund_failed": 1}. Empty when there are none.
     */
    duplicatePayments: Partial<Record<DuplicatePaymentStatus, number>>;
  };
  /**
   * The largest Berry adjustment one administrator may post, in either direction
   * (ADMIN_ADJUSTMENT_MAX_BERRY). ADMIN_LIMITS.adjustmentMax is only the schema bound.
   */
  adjustmentMaxBerry: number;
  /**
   * Administrative adjustments recently posted by every administrator (the one way Berry
   * enters or leaves without a payment), reviewed with the ledger.
   */
  adjustments: {
    lastDay: AdjustmentActivity;
    lastWeek: AdjustmentActivity;
    /** Most Berry one administrator may adjust in any 24 hours (ADMIN_ADJUSTMENT_DAILY_MAX_BERRY). */
    dailyMaxBerry: number;
  };
}

/** Adjustments in a period; ``berry`` adds up credits and debits. */
export interface AdjustmentActivity {
  count: number;
  berry: number;
}

/** POST /admin/payments/reconcile-now: counts of this run (zeros filled in). */
export interface ReconcileRunData {
  checked: number;
  paid: number;
  expired: number;
  refundsSettled: number;
  /** Duplicate-payment refunds handled in this run (only when the payments service reports it). */
  duplicatePayments?: number;
  /** Orders or payments that could not be checked with Razorpay in this run. */
  errors?: number;
}

/** POST /admin/wallet/adjustments (Idempotency-Key required). Signed, never 0. */
export interface AdjustmentRequest {
  userId: string;
  amountBerry: number;
  reason: string;
}

export interface AdjustmentData {
  entryId: string | null;
  amountBerry: number;
}

/** POST /admin/offers/{id}/resolve: Berry released to the contributor; the rest returns. */
export interface ResolveDisputeRequest {
  releaseBerry: number;
  resolution: string;
}

export const ADMIN_LIMITS = {
  reasonMin: 3,
  reasonMax: 500,
  adjustmentReasonMin: 5,
  adjustmentReasonMax: 200,
  adjustmentMax: 1_000_000,
  resolutionMin: 5,
  resolutionMax: 1000,
} as const;

/**
 * GET /admin/offers?status=disputed|submitted|funded|cancellation_pending and GET
 * /admin/offers/{id}.
 */
export interface AdminOfferView extends Omit<
  OfferView,
  | 'myRole'
  | 'disputedBy'
  | 'disputedAt'
  | 'cancelledBy'
  | 'cancelReason'
  | 'cancelRequestedAt'
  | 'claimDeadline'
  | 'releasedBerry'
> {
  /** Administrators read agreements; they are never a party. */
  myRole: 'admin';
  /** Berry currently held in escrow for this agreement (0 when nothing is held). */
  heldBerry: number;
  /**
   * Who opened the dispute. `system`: CoFoundry holds the payment for review because the
   * collaboration ended after the work was submitted (a block or a suspension); nobody disputed.
   */
  disputedBy: 'founder' | 'contributor' | 'system' | null;
  disputedAt: string | null;
  /** Who cancelled the agreement (null when it ended for another reason). */
  cancelledBy: 'founder' | 'contributor' | null;
  cancelReason: string | null;
  /**
   * A founder cancelled funded work: when, and until when the contributor could claim payment
   * for the work done (a dispute from `cancellation_pending` is that claim).
   */
  cancelRequestedAt: string | null;
  claimDeadline: string | null;
  /** Berry released to the contributor by an administrator's resolution. */
  releasedBerry: number | null;
}

/**
 * The state an agreement was disputed from. The server stores it but does not send it; it follows
 * from the agreement: submitted work (`submittedAt`), a founder's cancellation of funded work
 * (`cancelRequestedAt`, a claim for the work done) or funded work in progress.
 */
export type AdminDisputeStage = 'funded' | 'cancellation_pending' | 'submitted';

/**
 * The `?status=` of GET /admin/offers: every state in which Berry is (or may still be) held.
 * `cancellation_pending`: the founder cancelled funded work (or a block or suspension on the
 * founder's side ended it) and the Berry stays held until `claimDeadline` for the contributor's
 * claim.
 */
export type AdminOfferStatusFilter = 'disputed' | 'submitted' | 'funded' | 'cancellation_pending';

/**
 * GET /admin/payments/orders/{id}: any user's order, with its owner. GET
 * /admin/payments/duplicates and POST .../extra-payments/{paymentId}/refund answer the same shape.
 */
export interface AdminPaymentOrderView extends PaymentOrderView {
  userId: string;
  extraPaymentIds: string[];
  /** Second payments on this order (normally empty): each is refunded, never credited. */
  duplicatePayments: DuplicatePaymentView[];
}

/** GET /admin/users/{id}/wallet: balances and the 20 most recent payment orders. */
export interface AdminUserWalletView {
  userId: string;
  funds: number;
  earnings: number;
  held: number;
  incoming: number;
  orders: PaymentOrderView[];
}

/** POST /admin/sprints/{id}/resolve: split Berry still held for an ENDED sprint. */
export interface SprintResolveRequest {
  /** To the contributor; the rest of the held amount returns to the founder. */
  releaseBerry: number;
  resolution: string;
}

export interface SprintResolveData {
  id: string;
  status: SprintStatus;
  resolution: string;
  payment: AdminSprintPaymentView | null;
}

/** The sprint's escrow state as administrators see it. */
export interface AdminSprintPaymentView extends Omit<
  SprintPaymentView,
  'status' | 'claimDeadline' | 'claimState'
> {
  /** `legacy_*`: a sprint from before trial sprints were paid (it started without escrow). */
  status: SprintPaymentStatus | 'legacy_unpaid' | 'legacy_unfunded';
  /**
   * The founder ended a started sprint before submission: the contributor may claim payment for
   * the work done until `claimDeadline`.
   */
  claimDeadline: string | null;
  claimState: 'open' | 'claimed' | 'admin_review' | 'returned' | 'settled' | null;
}

/** Who ended a sprint (`system`: timeouts and completion). */
export type AdminSprintActor = 'founder' | 'candidate' | 'system' | 'moderator';

/**
 * GET /admin/sprints (Berry still held, oldest hold first) and GET /admin/sprints/{id}:
 * everything an administrator reads before splitting held Berry.
 */
export interface AdminSprintView {
  id: string;
  status: SprintStatus;
  matchId: string;
  founder: { id: string; displayName: string };
  contributor: { id: string; displayName: string };
  title: string | null;
  scope: string | null;
  deadline: string | null;
  version: number;
  termsHash: string;
  /** The agreed terms, exactly as stored and hashed. */
  terms: {
    title: string;
    scope: string;
    deliverables: string[];
    criteria: Array<{ id: string; text: string }>;
    expectedHours: number;
    deadline: string;
    compensation: Record<string, unknown>;
    ipPolicyVersion?: string | null;
  };
  startedAt: string | null;
  submittedAt: string | null;
  reviewedAt: string | null;
  completedAt: string | null;
  cancelledAt: string | null;
  /** Contributor-supplied HTTPS link (never fetched by the server): render it as an external link. */
  submission: { url: string; note: string; submittedAt: string } | null;
  /** The founder's review: one result per acceptance criterion. */
  review: {
    version: number;
    criteriaResults: Array<{
      criterionId: string;
      /** The criterion's text from the terms (null if the terms no longer list it). */
      criterionText: string | null;
      outcome: CriterionOutcome;
      reason: string;
    }>;
    overallOutcome: CriterionOutcome;
    summary: string;
    reviewedAt: string;
  } | null;
  acknowledgements: Array<{
    role: 'founder' | 'candidate';
    reviewVersion: number;
    /** Empty when the participant acknowledged without disagreeing. */
    disagreementNote: string;
    at: string;
  }>;
  /** The stored reason, unmasked (`blocked` and `account_suspended` included). */
  terminalReason: string | null;
  /** The note given by whoever ended the sprint (cancel or reject reason). */
  terminalNote: string | null;
  /** Null while the sprint runs (or when unknown). */
  endedBy: AdminSprintActor | null;
  /** Open or in-review safety cases about this sprint (a dispute keeps its Berry held). */
  openCaseIds: string[];
  timeline: Array<{ at: string; event: string; actor: AdminSprintActor }>;
  /** Only an ended sprint can be settled; a running one settles itself when it ends (409). */
  ended: boolean;
  payment: AdminSprintPaymentView;
}
