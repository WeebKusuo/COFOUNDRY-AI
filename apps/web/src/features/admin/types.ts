import type { AdminPayoutAccountView, AdminWithdrawalView } from '@cofoundry/shared';

/**
 * Small wire types of the admin billing and payout routes (apps/api/cofoundry_api/admin/billing.py)
 * that packages/shared does not carry. The views themselves (AdminPlanView, AdminWithdrawalView,
 * AdminPayoutAccountView) come from packages/shared.
 */

/** POST /admin/billing/founders/{userId}/subscription/extend (Idempotency-Key required). */
export interface AdminExtendPlanRequest {
  /** 1-366 days. */
  days: number;
  /** 5-300 characters. */
  reason: string;
}

export type AdminWithdrawalStatus = AdminWithdrawalView['status'];

export type AdminPayoutAccountStatus = AdminPayoutAccountView['status'];
