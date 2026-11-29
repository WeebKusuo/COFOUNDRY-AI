import { useCallback } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  API_PREFIX,
  INTERVIEW_CLIENT_HEADER,
  INTERVIEW_CONSENT_POLICY_VERSION,
  TERMINAL_PRE_SUBMIT_STATUSES,
  VERSIONS,
  type AnswerSubmitRequest,
  type CodeLanguage,
  type InterviewAvailability,
  type InterviewConsentItem,
  type InterviewSessionView,
  type InterviewSummary,
  type HumanReviewView,
  type ReportResponse,
  type ReviewData,
  type SaveReviewRequest,
} from '@cofoundry/shared';
import {
  ApiError,
  BACKGROUND_ACTIVITY_HEADERS,
  api,
  newIdempotencyKey,
  pollHeaders,
} from '../../lib/api/client';

export const interviewKeys = {
  availability: ['interview-availability'] as const,
  list: (role: 'founder' | 'candidate', briefId?: string) =>
    ['interviews', role, briefId ?? 'all'] as const,
  one: (id: string) => ['interview', id] as const,
  report: (id: string) => ['interview', id, 'report'] as const,
  review: (id: string) => ['interview', id, 'review'] as const,
};

/**
 * Per-tab live-room client id (sessionStorage). Reloading the same tab keeps it, so a reconnect
 * is not treated as a second window; a new tab gets a new id and must take over explicitly.
 */
export function roomClientId(interviewId: string): string {
  const key = `cofoundry-room-${interviewId}`;
  try {
    const existing = window.sessionStorage.getItem(key);
    if (existing) return existing;
    const id = crypto.randomUUID();
    window.sessionStorage.setItem(key, id);
    return id;
  } catch {
    return crypto.randomUUID();
  }
}

const clientHeaders = (clientId?: string): Record<string, string> =>
  clientId ? { [INTERVIEW_CLIENT_HEADER]: clientId } : {};

export function useInterviews(role: 'founder' | 'candidate', briefId?: string) {
  return useQuery({
    queryKey: interviewKeys.list(role, briefId),
    queryFn: async ({ signal }) =>
      (
        await api.list<InterviewSummary>('/interviews', {
          signal,
          query: { role, ...(briefId ? { briefId } : {}), limit: 50 },
        })
      ).data,
  });
}

/**
 * GET /interviews/availability: whether interviews can be requested on this server at all. While
 * it is loading, or when it can't be read (older servers), callers keep the normal UI; the server
 * still answers 503 SERVICE_UNAVAILABLE.
 */
export function useInterviewAvailability(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: interviewKeys.availability,
    queryFn: ({ signal }) => api.get<InterviewAvailability>('/interviews/availability', { signal }),
    enabled: options.enabled ?? true,
    staleTime: 60_000,
  });
}

/** Session state. Polls while the server is preparing a question or evaluating. */
export function useInterview(id: string, options: { clientId?: string; poll?: boolean } = {}) {
  const qc = useQueryClient();
  return useQuery({
    queryKey: interviewKeys.one(id),
    queryFn: async (ctx) => {
      const before = qc.getQueryData<InterviewSessionView>(interviewKeys.one(id))?.status;
      const view = await api.get<InterviewSessionView>(`/interviews/${encodeURIComponent(id)}`, {
        signal: ctx.signal,
        headers: { ...pollHeaders(ctx), ...clientHeaders(options.clientId) },
      });
      // An invitation that expired (or was ended elsewhere) before the interview started may
      // have given the founder's interview request back: re-read the plan.
      if (
        view.viewerRole === 'founder' &&
        before !== undefined &&
        before !== view.status &&
        TERMINAL_PRE_SUBMIT_STATUSES.has(view.status)
      ) {
        void qc.invalidateQueries({ queryKey: ['billing'] });
      }
      return view;
    },
    refetchInterval: (q) => {
      const d = q.state.data;
      if (!d) return false;
      if (d.generation.status === 'running') return 1_500;
      if (d.status === 'coding' && !d.coding) return 1_500;
      if (d.status === 'submitted' && ['queued', 'running'].includes(d.evaluationStatus))
        return 5_000;
      return options.poll ? 15_000 : false;
    },
  });
}

function useSessionMutation<V>(
  id: string,
  fn: (vars: V) => Promise<InterviewSessionView | undefined>,
  options: {
    /** The transition can give the founder's interview request back: re-read the plan. */
    refreshPlan?: boolean;
    /**
     * A failed call can still change the session (a refused recording uses up an attempt):
     * re-read it before the error reaches the caller.
     */
    refreshOnError?: boolean;
  } = {},
) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      if (data) qc.setQueryData(interviewKeys.one(id), data);
      void qc.invalidateQueries({ queryKey: ['interviews'] });
      if (options.refreshPlan) void qc.invalidateQueries({ queryKey: ['billing'] });
    },
    // Returned (not voided) so mutateAsync rejects only after the session was re-read.
    onError: () =>
      options.refreshOnError
        ? qc.invalidateQueries({ queryKey: interviewKeys.one(id) })
        : undefined,
  });
}

const path = (id: string, rest: string) => `/interviews/${encodeURIComponent(id)}${rest}`;

export function useInvite(briefId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { candidateUserId: string; batchId: string }) =>
      api.send<InterviewSessionView>(
        'POST',
        '/interviews',
        { briefId, ...vars },
        { headers: { 'Idempotency-Key': newIdempotencyKey() } },
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['interviews'] }),
    onError: (err) => {
      // 503: the AI interviewer is not configured; the availability check was stale.
      if (err instanceof ApiError && err.code === 'SERVICE_UNAVAILABLE') {
        void qc.invalidateQueries({ queryKey: interviewKeys.availability });
      }
    },
    // Success uses one request of the allowance; a 402 means the cached allowance was stale.
    // Either way the plan badge must be re-read from the server.
    onSettled: () => void qc.invalidateQueries({ queryKey: ['billing'] }),
  });
}

export function useInterviewActions(id: string, clientId?: string) {
  const h = { headers: clientHeaders(clientId) };
  const send = (rest: string, body: unknown = {}) =>
    api.send<InterviewSessionView>('POST', path(id, rest), body, h);
  return {
    acknowledge: useSessionMutation(id, () =>
      send('/brief-access', {
        confidentialityAcknowledged: true,
        noticeVersion: VERSIONS.confidentialityNotice,
      }),
    ),
    accept: useSessionMutation(
      id,
      (v: {
        briefVersion: number;
        profileRevision: number;
        items: Record<InterviewConsentItem, boolean>;
      }) =>
        send('/accept', {
          briefVersion: v.briefVersion,
          profileRevision: v.profileRevision,
          consent: { policyVersion: INTERVIEW_CONSENT_POLICY_VERSION, items: v.items },
        }),
    ),
    // Ending an invitation before the interview starts gives the founder's request back.
    decline: useSessionMutation(
      id,
      (reason: string) => send('/decline', reason ? { reason } : {}),
      { refreshPlan: true },
    ),
    cancel: useSessionMutation(id, (reason: string) => send('/cancel', { reason }), {
      refreshPlan: true,
    }),
    withdraw: useSessionMutation(id, () => send('/consent/withdraw'), { refreshPlan: true }),
    prepare: useSessionMutation(id, () => send('/prepare')),
    start: useSessionMutation(id, () => send('/start')),
    attach: useSessionMutation(id, () => send('/attach')),
    nextQuestion: useSessionMutation(id, () => send('/next-question')),
    finish: useSessionMutation(id, () => send('/conversation/finish', { confirm: true })),
    answer: useSessionMutation(id, (v: AnswerSubmitRequest & { turn: number }) =>
      send(`/turns/${v.turn}/answer`, {
        text: v.text,
        inputMode: v.inputMode,
        ...(v.skip ? { skip: true } : {}),
      }),
    ),
    // Refused or failed recordings can still count toward the per-question limit.
    upload: useSessionMutation(
      id,
      (v: { turn: number; audio: Blob }) =>
        api.upload<InterviewSessionView>(
          path(id, `/turns/${v.turn}/audio`),
          v.audio,
          v.audio.type || 'audio/webm',
          clientHeaders(clientId),
          'POST',
        ),
      { refreshOnError: true },
    ),
    saveCode: useSessionMutation(
      id,
      (v: { language: CodeLanguage; code: string; explanation: string }) =>
        api.send<InterviewSessionView>('PUT', path(id, '/coding/draft'), v, h),
    ),
    runCode: useSessionMutation(id, (v: { language: CodeLanguage; code: string }) =>
      send('/coding/run', v),
    ),
    submitCode: useSessionMutation(
      id,
      (v: { language: CodeLanguage; code: string; explanation: string }) =>
        send('/coding/submit', { ...v, confirm: true }),
    ),
  };
}

/**
 * Live-room heartbeat. Sent by a timer, so it is marked as background: an unattended room must
 * not keep the sign-in session alive past its idle timeout. Answers, recordings and code saves
 * are the candidate's activity. The function is stable, so the room's 1-second countdown
 * re-render does not restart the heartbeat interval.
 */
export function useHeartbeat() {
  return useCallback(
    (id: string, clientId: string) =>
      api.send<{ serverNow: string; activeElsewhere: boolean }>(
        'POST',
        path(id, '/heartbeat'),
        {},
        { headers: { ...BACKGROUND_ACTIVITY_HEADERS, ...clientHeaders(clientId) } },
      ),
    [],
  );
}

export function useReport(id: string, enabled: boolean) {
  return useQuery({
    queryKey: interviewKeys.report(id),
    enabled,
    queryFn: (ctx) =>
      api.get<ReportResponse>(path(id, '/report'), {
        signal: ctx.signal,
        headers: pollHeaders(ctx),
      }),
    refetchInterval: (q) => (q.state.data?.state === 'pending' ? 5_000 : false),
  });
}

export function useRetryEvaluation(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.send('POST', path(id, '/evaluation/retry'), {}),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: interviewKeys.report(id) });
      void qc.invalidateQueries({ queryKey: interviewKeys.one(id) });
    },
  });
}

/** Same-origin audio for a turn (or the voice check); the session cookie authorises it. */
export async function fetchSpeech(id: string, turn: number | 'voice-test'): Promise<ArrayBuffer> {
  const url =
    turn === 'voice-test'
      ? `${API_PREFIX}${path(id, '/voice-test')}`
      : `${API_PREFIX}${path(id, `/turns/${turn}/speech`)}`;
  const res = await fetch(url, { credentials: 'same-origin', cache: 'no-store' });
  if (!res.ok) throw new Error('Speech unavailable');
  return res.arrayBuffer();
}

/** GET /interviews/{id}/review — the founder's private review of an evaluated report. */
export function useReview(id: string) {
  return useQuery({
    queryKey: interviewKeys.review(id),
    queryFn: ({ signal }) => api.get<ReviewData>(path(id, '/review'), { signal }),
  });
}

/** PUT /interviews/{id}/review — revision-checked; never changes the AI scores. */
export function useSaveReview(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: SaveReviewRequest) =>
      (await api.send<HumanReviewView>('PUT', path(id, '/review'), body)) as HumanReviewView,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: interviewKeys.review(id) });
      void qc.invalidateQueries({ queryKey: interviewKeys.report(id) });
    },
  });
}
