import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  CheckoutConfirmRequest,
  CheckoutData,
  PaymentOrderView,
  PayoutAccountRequest,
  PayoutAccountView,
  RefundRequest,
  WalletTransactionView,
  WalletView,
  WithdrawalView,
  WithdrawRequest,
} from '@cofoundry/shared';
import { ApiError, api, pollHeaders } from '../../lib/api/client';

/** Berry wallet, payment orders and payouts. */

export const walletKeys = {
  all: ['wallet'] as const,
  wallet: ['wallet', 'summary'] as const,
  transactions: ['wallet', 'transactions'] as const,
  withdrawals: ['wallet', 'withdrawals'] as const,
  orders: ['payments', 'orders'] as const,
  order: (id: string) => ['payments', 'order', id] as const,
  payout: ['payouts', 'account'] as const,
};

export function useWallet() {
  return useQuery({
    queryKey: walletKeys.wallet,
    queryFn: ({ signal }) => api.get<WalletView>('/wallet', { signal }),
  });
}

export function useTransactions() {
  return useInfiniteQuery({
    queryKey: walletKeys.transactions,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      api.list<WalletTransactionView>('/wallet/transactions', {
        query: { limit: 20, cursor: pageParam ?? undefined },
        signal,
      }),
    getNextPageParam: (last) => last.nextCursor,
  });
}

export function usePaymentOrders() {
  return useInfiniteQuery({
    queryKey: walletKeys.orders,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      api.list<PaymentOrderView>('/payments/orders', {
        query: { limit: 20, cursor: pageParam ?? undefined },
        signal,
      }),
    getNextPageParam: (last) => last.nextCursor,
  });
}

export function usePaymentOrder(id: string, options: { poll?: boolean; enabled?: boolean } = {}) {
  return useQuery({
    queryKey: walletKeys.order(id),
    queryFn: (ctx) =>
      api.get<PaymentOrderView>(`/payments/orders/${encodeURIComponent(id)}`, {
        signal: ctx.signal,
        headers: pollHeaders(ctx),
      }),
    enabled: options.enabled ?? true,
    refetchInterval: options.poll ? 3000 : false,
  });
}

/** Everything a successful payment can change. */
export function invalidatePaymentState(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: walletKeys.all });
  void qc.invalidateQueries({ queryKey: ['payments'] });
  void qc.invalidateQueries({ queryKey: ['billing'] });
}

export const paymentApi = {
  createTopup: async (amountBerry: number, idempotencyKey: string) =>
    (await api.send<CheckoutData>(
      'POST',
      '/wallet/topups',
      { amountBerry },
      { headers: { 'Idempotency-Key': idempotencyKey } },
    )) as CheckoutData,
  mockPay: async (orderId: string) =>
    (await api.send<CheckoutConfirmRequest>(
      'POST',
      `/payments/orders/${encodeURIComponent(orderId)}/mock-pay`,
      {},
    )) as CheckoutConfirmRequest,
  confirm: async (orderId: string, body: CheckoutConfirmRequest) =>
    (await api.send<PaymentOrderView>(
      'POST',
      `/payments/orders/${encodeURIComponent(orderId)}/confirm`,
      body,
    )) as PaymentOrderView,
  getOrder: (orderId: string) =>
    api.get<PaymentOrderView>(`/payments/orders/${encodeURIComponent(orderId)}`),
};

export function useRequestRefund() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ orderId, reason }: { orderId: string } & RefundRequest) =>
      (await api.send<PaymentOrderView>(
        'POST',
        `/payments/orders/${encodeURIComponent(orderId)}/refund`,
        { reason: reason ?? '' },
      )) as PaymentOrderView,
    onSuccess: (order) => {
      qc.setQueryData(walletKeys.order(order.id), order);
    },
    // A refusal can mean the cached order or balance was stale (Berry already used): re-read.
    onSettled: () => invalidatePaymentState(qc),
  });
}

export function usePayoutAccount() {
  return useQuery({
    queryKey: walletKeys.payout,
    queryFn: ({ signal }) => api.get<PayoutAccountView | null>('/payouts/account', { signal }),
  });
}

/**
 * Not a useMutation: mutation state would keep the raw account number and password in memory
 * (as `variables`) after the request. Callers clear their own fields straight away.
 */
export async function savePayoutAccount(body: PayoutAccountRequest): Promise<PayoutAccountView> {
  return (await api.send<PayoutAccountView>('PUT', '/payouts/account', body)) as PayoutAccountView;
}

/**
 * POST /payouts/account/recheck: asks RazorpayX again about details still being verified
 * (settled details come back unchanged). A 404 means the details are gone: re-read them.
 */
export function useRecheckPayoutAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      (await api.send<PayoutAccountView>(
        'POST',
        '/payouts/account/recheck',
        {},
      )) as PayoutAccountView,
    onSuccess: (account) => qc.setQueryData(walletKeys.payout, account),
    onError: (err) => {
      if (err instanceof ApiError && err.status === 404)
        void qc.invalidateQueries({ queryKey: walletKeys.payout });
    },
  });
}

export function useRemovePayoutAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await api.send('DELETE', '/payouts/account', {});
    },
    onSuccess: () => qc.setQueryData(walletKeys.payout, null),
  });
}

export function useWithdrawals() {
  return useQuery({
    queryKey: walletKeys.withdrawals,
    queryFn: ({ signal }) => api.get<WithdrawalView[]>('/wallet/withdrawals', { signal }),
  });
}

/** Like savePayoutAccount: the password never enters cached mutation state. */
export async function requestWithdrawal(
  body: WithdrawRequest,
  idempotencyKey: string,
): Promise<WithdrawalView> {
  return (await api.send<WithdrawalView>('POST', '/wallet/withdrawals', body, {
    headers: { 'Idempotency-Key': idempotencyKey },
  })) as WithdrawalView;
}
