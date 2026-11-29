import { useQuery } from '@tanstack/react-query';
import type { CheckoutData, PlanView } from '@cofoundry/shared';
import { api } from '../../lib/api/client';
import { useWallet } from '../wallet/api';

export const billingKeys = {
  plan: ['billing', 'plan'] as const,
};

/** GET /billing/plan (founders): interview allowance and subscription. */
export function usePlan(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: billingKeys.plan,
    queryFn: ({ signal }) => api.get<PlanView>('/billing/plan', { signal }),
    enabled: options.enabled ?? true,
  });
}

/**
 * Whether payments can be made on this server: the plan's flag when the server sends it, else
 * GET /wallet's. Undefined while unknown — callers then keep the normal UI (the server still
 * answers SERVICE_UNAVAILABLE, which the checkout shows plainly).
 */
export function usePaymentsEnabled(): boolean | undefined {
  const plan = usePlan();
  const wallet = useWallet();
  return plan.data?.paymentsEnabled ?? wallet.data?.paymentsEnabled;
}

/** One subscription period through Razorpay (Idempotency-Key reused on retry). */
export async function createSubscriptionCheckout(idempotencyKey: string): Promise<CheckoutData> {
  return (await api.send<CheckoutData>(
    'POST',
    '/billing/subscription/checkout',
    {},
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )) as CheckoutData;
}
