/**
 * Founder plan (FastAPI backend): a free allowance of interview requests, then one paid
 * subscription bought through Razorpay for a fixed period. Paying again while active extends the
 * period (manual renewal). The allowance is enforced by the server when an interview invitation is
 * created; it answers SUBSCRIPTION_REQUIRED (402) once nothing is left.
 */

export interface SubscriptionView {
  status: 'none' | 'active' | 'expired';
  currentPeriodStart: string | null;
  currentPeriodEnd: string | null;
  renewsManually: boolean;
  daysLeft: number;
}

/** GET /billing/plan (founder). */
export interface PlanView {
  plan: 'free' | 'subscribed';
  freeQuota: number;
  freeUsed: number;
  freeRemaining: number;
  subscription: SubscriptionView;
  /** Requests per period while subscribed; null when unlimited or not subscribed. */
  periodQuota: number | null;
  periodUsed: number;
  /** Requests left in total; null means unlimited. */
  remainingRequests: number | null;
  canRequestInterview: boolean;
  /**
   * False when this server can't take payments (Razorpay disabled), so the plan can't be bought.
   * Optional: older servers don't send it; GET /wallet `paymentsEnabled` says the same.
   */
  paymentsEnabled?: boolean;
  priceInr: number;
  periodDays: number;
  /** Only what the paid plan adds over the free allowance (derived from the configuration). */
  benefits: string[];
  /**
   * Subscribed with a per-period cap: when the next period's allowance starts. Null when
   * unlimited, not subscribed, or the plan ends before another period begins. Optional: older
   * servers don't send it.
   */
  periodResetsAt?: string | null;
  /**
   * Why no request can be made right now (null while `canRequestInterview`): subscribe, or this
   * period's requests are used (wait for `periodResetsAt`, or renew into the next period).
   */
  blockedReason?: PlanBlockedReason | null;
}

export type PlanBlockedReason = 'subscription_required' | 'period_quota_used';

/** One plan extension granted by an administrator (newest first). */
export interface AdminPlanGrant {
  id: string;
  days: number;
  byUserId: string | null;
  at: string;
  reason: string;
  periodEnd: string | null;
}

/** One charged interview request ("backfill": interviews from before the founder plan). */
export interface AdminPlanUsageRow {
  interviewId: string;
  source: 'free' | 'subscription' | 'backfill';
  at: string | null;
  periodStart: string | null;
}

/**
 * GET /admin/billing/founders/{userId}/plan; also the answer of …/subscription/extend and
 * …/interview-requests/{interviewId}/return.
 */
export interface AdminPlanView {
  userId: string;
  displayName: string;
  email: string;
  plan: PlanView;
  /** Razorpay orders that bought or renewed the plan (latest last). */
  appliedOrderIds: string[];
  grants: AdminPlanGrant[];
  /** Most recent charged interview requests (newest first). */
  usage: AdminPlanUsageRow[];
}

/** One-line summary of the interview allowance, e.g. "2 of 3 free interview requests left". */
export function interviewAllowanceText(plan: PlanView): string {
  if (plan.plan === 'subscribed') {
    if (plan.remainingRequests === null) return 'Unlimited interview requests';
    return `${plan.remainingRequests} interview request${plan.remainingRequests === 1 ? '' : 's'} left`;
  }
  return `${plan.freeRemaining} of ${plan.freeQuota} free interview request${plan.freeQuota === 1 ? '' : 's'} left`;
}
