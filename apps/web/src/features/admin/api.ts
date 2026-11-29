import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  AdjustmentData,
  AdjustmentRequest,
  DuplicatePaymentStatus,
  AdminMfaResetRequest,
  AdminOfferStatusFilter,
  AdminOfferView,
  AdminPaymentOrderView,
  AdminPayoutAccountView,
  AdminPlanView,
  AdminSprintView,
  AdminUserView,
  AdminUserWalletView,
  AdminWithdrawalView,
  AuditEventView,
  PaymentOrderView,
  ReconcileRunData,
  ReconciliationData,
  ResolveDisputeRequest,
  SprintResolveData,
  SprintResolveRequest,
  UserRole,
} from '@cofoundry/shared';
import { ApiError, api } from '../../lib/api/client';
import type {
  AdminExtendPlanRequest,
  AdminPayoutAccountStatus,
  AdminWithdrawalStatus,
} from './types';

/** Admin routes. Every one may answer MFA_REQUIRED (screens show how to fix that). */

export const adminKeys = {
  all: ['admin'] as const,
  user: (q: string) => ['admin', 'users', q] as const,
  audit: (action: string, limit: number) => ['admin', 'audit', action, limit] as const,
  reconciliation: ['admin', 'reconciliation'] as const,
  offers: (status: string) => ['admin', 'offers', status] as const,
  offer: (id: string) => ['admin', 'offer', id] as const,
  order: (id: string) => ['admin', 'order', id] as const,
  wallet: (userId: string) => ['admin', 'wallet', userId] as const,
  sprints: ['admin', 'sprints'] as const,
  sprint: (id: string) => ['admin', 'sprint', id] as const,
  plan: (userId: string) => ['admin', 'plan', userId] as const,
  duplicates: (status: string) => ['admin', 'duplicates', status] as const,
  withdrawals: (status: string, needsReview: boolean) =>
    ['admin', 'withdrawals', status, needsReview] as const,
  payoutAccounts: (status: string) => ['admin', 'payout-accounts', status] as const,
};

export function useAdminUserLookup(q: string) {
  return useQuery({
    queryKey: adminKeys.user(q),
    queryFn: ({ signal }) => api.get<AdminUserView[]>('/admin/users', { query: { q }, signal }),
    enabled: q.length >= 3,
  });
}

function useUserMutation<T>(run: (vars: T) => Promise<AdminUserView>, q: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: (user) => qc.setQueryData(adminKeys.user(q), [user]),
  });
}

export function useSetRoles(userId: string, q: string) {
  return useUserMutation(
    async (roles: UserRole[]) =>
      (await api.send<AdminUserView>('PUT', `/admin/users/${encodeURIComponent(userId)}/roles`, {
        roles,
      })) as AdminUserView,
    q,
  );
}

export function useSuspension(userId: string, q: string) {
  return useUserMutation(
    async ({ action, reason }: { action: 'suspend' | 'reactivate'; reason: string }) =>
      (await api.send<AdminUserView>(
        'POST',
        `/admin/users/${encodeURIComponent(userId)}/${action}`,
        { reason },
      )) as AdminUserView,
    q,
  );
}

/**
 * POST /admin/users/{id}/mfa/reset. The answer (mfaEnabled false) replaces the looked-up user; a
 * 409 (two-step verification is already off) re-reads the user so the screen shows the truth.
 */
export function useMfaReset(userId: string, q: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: AdminMfaResetRequest) =>
      (await api.send<AdminUserView>(
        'POST',
        `/admin/users/${encodeURIComponent(userId)}/mfa/reset`,
        body,
      )) as AdminUserView,
    onSuccess: (user) => qc.setQueryData(adminKeys.user(q), [user]),
    onError: (error) => {
      if (error instanceof ApiError && error.code === 'INVALID_STATE') {
        void qc.invalidateQueries({ queryKey: adminKeys.user(q) });
      }
    },
  });
}

export function useAuditLog(action: string, limit = 50) {
  return useQuery({
    queryKey: adminKeys.audit(action, limit),
    queryFn: ({ signal }) =>
      api.get<AuditEventView[]>('/admin/audit', {
        query: { action: action || undefined, limit },
        signal,
      }),
  });
}

export function useReconciliation() {
  return useQuery({
    queryKey: adminKeys.reconciliation,
    queryFn: ({ signal }) =>
      api.get<ReconciliationData>('/admin/payments/reconciliation', { signal }),
  });
}

export function useReconcileNow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      (await api.send<ReconcileRunData>(
        'POST',
        '/admin/payments/reconcile-now',
        {},
      )) as ReconcileRunData,
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminKeys.reconciliation }),
  });
}

export function useAdminRefund() {
  const qc = useQueryClient();
  return useMutation({
    onSuccess: (order: PaymentOrderView) => {
      void qc.invalidateQueries({ queryKey: adminKeys.order(order.id) });
      void qc.invalidateQueries({ queryKey: ['admin', 'wallet'] });
      void qc.invalidateQueries({ queryKey: adminKeys.reconciliation });
      // Refunding a plan payment removes the period that order bought.
      if (order.purpose === 'subscription')
        void qc.invalidateQueries({ queryKey: ['admin', 'plan'] });
    },
    mutationFn: async ({ orderId, reason }: { orderId: string; reason: string }) =>
      (await api.send<PaymentOrderView>(
        'POST',
        `/admin/payments/orders/${encodeURIComponent(orderId)}/refund`,
        { reason },
      )) as PaymentOrderView,
  });
}

export function useAdjustment() {
  const qc = useQueryClient();
  return useMutation({
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ['admin', 'wallet'] });
      void qc.invalidateQueries({ queryKey: adminKeys.reconciliation });
    },
    mutationFn: async ({
      body,
      idempotencyKey,
    }: {
      body: AdjustmentRequest;
      idempotencyKey: string;
    }) =>
      (await api.send<AdjustmentData>('POST', '/admin/wallet/adjustments', body, {
        headers: { 'Idempotency-Key': idempotencyKey },
      })) as AdjustmentData,
  });
}

export function useResolveDispute() {
  const qc = useQueryClient();
  return useMutation({
    onSuccess: (
      _data: { id: string; status: string },
      vars: { offerId: string; body: ResolveDisputeRequest },
    ) => {
      void qc.invalidateQueries({ queryKey: ['admin', 'offers'] });
      void qc.invalidateQueries({ queryKey: adminKeys.offer(vars.offerId) });
      // Resolving moves held Berry to the contributor and back to the founder.
      void qc.invalidateQueries({ queryKey: ['admin', 'wallet'] });
      void qc.invalidateQueries({ queryKey: adminKeys.reconciliation });
    },
    mutationFn: async ({ offerId, body }: { offerId: string; body: ResolveDisputeRequest }) =>
      (await api.send<{ id: string; status: string }>(
        'POST',
        `/admin/offers/${encodeURIComponent(offerId)}/resolve`,
        body,
      )) as { id: string; status: string },
  });
}

export function useAdminOffers(status: AdminOfferStatusFilter) {
  return useQuery({
    queryKey: adminKeys.offers(status),
    queryFn: ({ signal }) =>
      api.get<AdminOfferView[]>('/admin/offers', { query: { status }, signal }),
  });
}

export function useAdminOffer(id: string) {
  return useQuery({
    queryKey: adminKeys.offer(id),
    queryFn: ({ signal }) =>
      api.get<AdminOfferView>(`/admin/offers/${encodeURIComponent(id)}`, { signal }),
  });
}

/** Looks up any payment order (before an admin refund). */
export function useAdminOrder(id: string) {
  return useQuery({
    queryKey: adminKeys.order(id),
    queryFn: ({ signal }) =>
      api.get<AdminPaymentOrderView>(`/admin/payments/orders/${encodeURIComponent(id)}`, {
        signal,
      }),
    enabled: /^[a-f0-9]{24}$/i.test(id),
  });
}

export function useAdminUserWallet(userId: string) {
  return useQuery({
    queryKey: adminKeys.wallet(userId),
    queryFn: ({ signal }) =>
      api.get<AdminUserWalletView>(`/admin/users/${encodeURIComponent(userId)}/wallet`, {
        signal,
      }),
  });
}

/** POST /admin/sprints/{id}/resolve — splits Berry still held for an ENDED trial sprint. */
export function useResolveSprint() {
  const qc = useQueryClient();
  return useMutation({
    onSuccess: (_d: SprintResolveData, vars: { sprintId: string; body: SprintResolveRequest }) => {
      void qc.invalidateQueries({ queryKey: adminKeys.sprints });
      void qc.invalidateQueries({ queryKey: adminKeys.sprint(vars.sprintId) });
      void qc.invalidateQueries({ queryKey: ['admin', 'wallet'] });
      void qc.invalidateQueries({ queryKey: adminKeys.reconciliation });
    },
    mutationFn: async ({ sprintId, body }: { sprintId: string; body: SprintResolveRequest }) =>
      (await api.send<SprintResolveData>(
        'POST',
        `/admin/sprints/${encodeURIComponent(sprintId)}/resolve`,
        body,
      )) as SprintResolveData,
  });
}

export function useHeldSprints() {
  return useQuery({
    queryKey: adminKeys.sprints,
    queryFn: ({ signal }) => api.get<AdminSprintView[]>('/admin/sprints', { signal }),
  });
}

export function useAdminSprint(id: string | null) {
  return useQuery({
    queryKey: adminKeys.sprint(id ?? 'none'),
    queryFn: ({ signal }) =>
      api.get<AdminSprintView>(`/admin/sprints/${encodeURIComponent(id ?? '')}`, { signal }),
    enabled: id !== null,
  });
}

// --- founder plans ------------------------------------------------------------------------------

/** GET /admin/billing/founders/{id}/plan: allowance, period, grants and recent usage (audited). */
export function useFounderPlan(userId: string) {
  return useQuery({
    queryKey: adminKeys.plan(userId),
    queryFn: ({ signal }) =>
      api.get<AdminPlanView>(`/admin/billing/founders/${encodeURIComponent(userId)}/plan`, {
        signal,
      }),
  });
}

/** POST …/subscription/extend (Idempotency-Key): days added without a payment. */
export function useExtendPlan(userId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      body,
      idempotencyKey,
    }: {
      body: AdminExtendPlanRequest;
      idempotencyKey: string;
    }) =>
      (await api.send<AdminPlanView>(
        'POST',
        `/admin/billing/founders/${encodeURIComponent(userId)}/subscription/extend`,
        body,
        { headers: { 'Idempotency-Key': idempotencyKey } },
      )) as AdminPlanView,
    onSuccess: (plan) => qc.setQueryData(adminKeys.plan(userId), plan),
  });
}

/** POST …/interview-requests/{interviewId}/return: gives one charged request back. */
export function useReturnInterviewRequest(userId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ interviewId, reason }: { interviewId: string; reason: string }) =>
      (await api.send<AdminPlanView>(
        'POST',
        `/admin/billing/founders/${encodeURIComponent(userId)}/interview-requests/${encodeURIComponent(interviewId)}/return`,
        { reason },
      )) as AdminPlanView,
    onSuccess: (plan) => qc.setQueryData(adminKeys.plan(userId), plan),
  });
}

// --- duplicate payments ---------------------------------------------------------------------------

/** GET /admin/payments/duplicates?status= (newest first); '' lists every order with one. */
export function useDuplicatePayments(status: DuplicatePaymentStatus | '') {
  return useQuery({
    queryKey: adminKeys.duplicates(status),
    queryFn: ({ signal }) =>
      api.get<AdminPaymentOrderView[]>('/admin/payments/duplicates', {
        query: { status: status || undefined, limit: 50 },
        signal,
      }),
  });
}

/**
 * POST /admin/payments/orders/{id}/extra-payments/{paymentId}/refund. Refreshes the lists either
 * way: a refusal (502 UPSTREAM_FAILED) leaves the payment in refund_failed for a later retry.
 */
export function useRefundDuplicate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      orderId,
      paymentId,
      reason,
    }: {
      orderId: string;
      paymentId: string;
      reason: string;
    }) =>
      (await api.send<AdminPaymentOrderView>(
        'POST',
        `/admin/payments/orders/${encodeURIComponent(orderId)}/extra-payments/${encodeURIComponent(paymentId)}/refund`,
        { reason },
      )) as AdminPaymentOrderView,
    onSettled: (_data, _error, vars) => {
      void qc.invalidateQueries({ queryKey: ['admin', 'duplicates'] });
      void qc.invalidateQueries({ queryKey: adminKeys.order(vars.orderId) });
      void qc.invalidateQueries({ queryKey: adminKeys.reconciliation });
    },
  });
}

// --- withdrawals and payout details -----------------------------------------------------------

/** GET /admin/payouts/withdrawals (processing: oldest first). */
export function useAdminWithdrawals(status: AdminWithdrawalStatus | '', needsReview: boolean) {
  return useQuery({
    queryKey: adminKeys.withdrawals(status, needsReview),
    queryFn: ({ signal }) =>
      api.get<AdminWithdrawalView[]>('/admin/payouts/withdrawals', {
        query: {
          status: status || undefined,
          needsReview: needsReview ? true : undefined,
          limit: 50,
        },
        signal,
      }),
  });
}

/** POST /admin/payouts/withdrawals/{id}/recheck | /fail, each with a reason. */
export function useWithdrawalAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      withdrawalId,
      action,
      reason,
    }: {
      withdrawalId: string;
      action: 'recheck' | 'fail';
      reason: string;
    }) =>
      (await api.send<AdminWithdrawalView>(
        'POST',
        `/admin/payouts/withdrawals/${encodeURIComponent(withdrawalId)}/${action}`,
        { reason },
      )) as AdminWithdrawalView,
    // Also after an error: a 409 (already settled) means the listed row is stale, and the
    // refetch updates its status and which actions it offers.
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ['admin', 'withdrawals'] });
      // Marking a withdrawal failed returns its Berry; the ledger summary changes.
      void qc.invalidateQueries({ queryKey: ['admin', 'wallet'] });
      void qc.invalidateQueries({ queryKey: adminKeys.reconciliation });
    },
  });
}

/** GET /admin/payouts/accounts?status= (active details, oldest first; masked only). */
export function useAdminPayoutAccounts(status: AdminPayoutAccountStatus | '') {
  return useQuery({
    queryKey: adminKeys.payoutAccounts(status),
    queryFn: ({ signal }) =>
      api.get<AdminPayoutAccountView[]>('/admin/payouts/accounts', {
        query: { status: status || undefined, limit: 50 },
        signal,
      }),
  });
}

/** POST /admin/payouts/accounts/{userId}/recheck (409 unless verification is pending). */
export function useRecheckPayoutAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ userId, reason }: { userId: string; reason: string }) =>
      (await api.send<AdminPayoutAccountView>(
        'POST',
        `/admin/payouts/accounts/${encodeURIComponent(userId)}/recheck`,
        { reason },
      )) as AdminPayoutAccountView,
    // Also after an error: a 409 (not waiting for verification) means the listed row is stale.
    onSettled: () => void qc.invalidateQueries({ queryKey: ['admin', 'payout-accounts'] }),
  });
}
