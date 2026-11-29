import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  CreateOfferRequest,
  EligibleContributor,
  OfferParty,
  OfferSummary,
  OfferView,
  RespondOfferRequest,
  SubmitWorkRequest,
} from '@cofoundry/shared';
import { ApiError, BACKGROUND_ACTIVITY_HEADERS, api } from '../../lib/api/client';
import { walletKeys } from '../wallet/api';

export const offerKeys = {
  all: ['offers'] as const,
  list: (role: OfferParty) => ['offers', 'list', role] as const,
  detail: (id: string) => ['offers', 'detail', id] as const,
  summary: ['offers', 'summary'] as const,
  eligible: (briefId: string | null) => ['offers', 'eligible', briefId ?? 'all'] as const,
};

/** How often the offers badge and overview re-check what waits for the viewer. */
export const OFFER_SUMMARY_POLL_MS = 60_000;
/** After a 429 the poll slows down instead of adding to the per-account budget. */
export const OFFER_SUMMARY_BACKOFF_MS = 5 * 60_000;

export function useOffers(role: OfferParty) {
  return useQuery({
    queryKey: offerKeys.list(role),
    queryFn: ({ signal }) => api.get<OfferView[]>('/offers', { query: { role }, signal }),
  });
}

export function useOffer(id: string) {
  return useQuery({
    queryKey: offerKeys.detail(id),
    queryFn: ({ signal }) => api.get<OfferView>(`/offers/${encodeURIComponent(id)}`, { signal }),
  });
}

/**
 * Counts of the viewer's offers that wait for them (navigation badge, workspace overview).
 * Polled, so every request is marked as background activity: it never keeps an idle session
 * alive. A 429 slows the poll down.
 */
export function useOffersSummary(enabled = true) {
  return useQuery({
    queryKey: offerKeys.summary,
    enabled,
    queryFn: ({ signal }) =>
      api.get<OfferSummary>('/offers/summary', {
        signal,
        headers: { ...BACKGROUND_ACTIVITY_HEADERS },
      }),
    refetchInterval: (query) =>
      query.state.error instanceof ApiError && query.state.error.status === 429
        ? OFFER_SUMMARY_BACKOFF_MS
        : OFFER_SUMMARY_POLL_MS,
    retry: false,
  });
}

/** Founder: contributors they may make an offer to now, optionally for one of their briefs. */
export function useEligibleContributors(briefId: string | null, enabled = true) {
  return useQuery({
    queryKey: offerKeys.eligible(briefId),
    enabled,
    queryFn: ({ signal }) =>
      api.get<EligibleContributor[]>('/offers/eligible-contributors', {
        query: { briefId: briefId ?? undefined },
        signal,
      }),
  });
}

/** Creates an offer; the Idempotency-Key is made once per form and reused on retry. */
export function useCreateOffer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({
      body,
      idempotencyKey,
    }: {
      body: CreateOfferRequest;
      idempotencyKey: string;
    }) =>
      (await api.send<OfferView>('POST', '/offers', body, {
        headers: { 'Idempotency-Key': idempotencyKey },
      })) as OfferView,
    onSuccess: (offer) => {
      qc.setQueryData(offerKeys.detail(offer.id), offer);
      void qc.invalidateQueries({ queryKey: offerKeys.all });
    },
  });
}

/** One state change on an offer (each maps to `POST /offers/{id}/<route>`). */
export type OfferMutation =
  | { kind: 'respond'; body: RespondOfferRequest }
  | { kind: 'withdraw' }
  | { kind: 'fund' }
  | { kind: 'submit'; body: SubmitWorkRequest }
  | { kind: 'complete' }
  | { kind: 'cancel'; reason: string }
  | { kind: 'dispute'; reason: string }
  | { kind: 'accept_cancellation' };

function pathAndBody(action: OfferMutation): [string, unknown] {
  switch (action.kind) {
    case 'respond':
      return ['respond', action.body];
    case 'submit':
      return ['submit', action.body];
    case 'cancel':
    case 'dispute':
      return [action.kind, { reason: action.reason }];
    case 'accept_cancellation':
      return ['accept-cancellation', {}];
    default:
      return [action.kind, {}];
  }
}

/** Every state change on one offer; each answers the updated view. */
export function useOfferAction(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (action: OfferMutation) => {
      const [segment, body] = pathAndBody(action);
      return (await api.send<OfferView>(
        'POST',
        `/offers/${encodeURIComponent(id)}/${segment}`,
        body,
      )) as OfferView;
    },
    onSuccess: (offer) => {
      qc.setQueryData(offerKeys.detail(id), offer);
      void qc.invalidateQueries({ queryKey: ['offers', 'list'] });
      // What waits for the viewer (badge, overview) changes with every step.
      void qc.invalidateQueries({ queryKey: offerKeys.summary });
      // Funding, payment and cancellation move Berry.
      void qc.invalidateQueries({ queryKey: walletKeys.all });
      // The match screens list the offers made in that collaboration.
      void qc.invalidateQueries({ queryKey: ['collab'] });
    },
    onError: () => {
      // Whatever went wrong (e.g. INSUFFICIENT_BALANCE), show the server's current state next.
      void qc.invalidateQueries({ queryKey: offerKeys.detail(id) });
      void qc.invalidateQueries({ queryKey: walletKeys.all });
    },
  });
}
