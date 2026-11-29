/**
 * Compensation offers and negotiation (FastAPI backend).
 *
 * A founder offers paid work to a contributor they already know (interviewed, matched or recently
 * recommended). The two take turns: accept, counter with a new amount, or decline (the founder can
 * also withdraw). Every response names the round it answers (`expectedRound`), so nobody accepts
 * an amount that changed under them (VERSION_CONFLICT otherwise).
 *
 * No unpaid work: work starts only once the agreed Berry is held in escrow (`funded`). Accepting
 * the submitted work — or the founder not responding before `autoReleaseAt` — pays the
 * contributor. A contributor cancelling before submission returns the Berry at once. A founder
 * cancelling funded work opens a claim window (`cancellation_pending`, until `claimDeadline`): the
 * Berry stays held while the contributor accepts the cancellation or claims payment for the work
 * already done (a dispute); without a claim it returns to the founder at the deadline. An
 * administrator resolves every dispute.
 */

export const OFFER_STATUSES = [
  'awaiting_contributor',
  'awaiting_founder',
  'rejected',
  'withdrawn',
  'expired',
  'agreed',
  'funded',
  'cancellation_pending',
  'submitted',
  'completed',
  'cancelled',
  'disputed',
  'resolved',
] as const;
export type OfferStatus = (typeof OFFER_STATUSES)[number];

export const OFFER_STATUS_LABELS: Readonly<Record<OfferStatus, string>> = {
  awaiting_contributor: 'Waiting for the contributor',
  awaiting_founder: 'Waiting for the founder',
  rejected: 'Declined',
  withdrawn: 'Withdrawn',
  expired: 'Expired',
  agreed: 'Agreed — waiting for Berry',
  funded: 'Berry held — work in progress',
  cancellation_pending: 'Cancelled — waiting for the contributor',
  submitted: 'Work submitted',
  completed: 'Paid',
  cancelled: 'Cancelled',
  disputed: 'In dispute',
  resolved: 'Dispute resolved',
};

export const OFFER_NEGOTIATING: readonly OfferStatus[] = [
  'awaiting_contributor',
  'awaiting_founder',
];

export type OfferParty = 'founder' | 'contributor';

/**
 * What the viewer may do now (`OfferView.allowedActions`); each names `POST /offers/{id}/<route>`:
 * accept / reject / counter -> `respond` (as `action`), withdraw, fund, submit, complete, cancel,
 * dispute (also the contributor's claim for work done while a cancellation is pending) and
 * accept_cancellation -> `accept-cancellation`.
 */
export type OfferAction =
  | 'accept'
  | 'reject'
  | 'counter'
  | 'withdraw'
  | 'fund'
  | 'submit'
  | 'complete'
  | 'cancel'
  | 'dispute'
  | 'accept_cancellation';

/**
 * `OfferView.closedReason` as participants see it (administrators see the raw value, which may
 * also be `blocked` or `account_suspended`; participants read those as `unavailable`).
 */
export type OfferClosedReason =
  | 'rejected_by_founder'
  | 'rejected_by_contributor'
  | 'withdrawn'
  | 'expired'
  | 'cancelled_by_founder'
  | 'cancelled_by_contributor'
  | 'unavailable';

export const OFFER_CLOSED_REASON_LABELS: Readonly<Record<OfferClosedReason, string>> = {
  rejected_by_founder: 'Declined by the founder',
  rejected_by_contributor: 'Declined by the contributor',
  withdrawn: 'Withdrawn by the founder',
  expired: 'Nobody responded in time',
  cancelled_by_founder: 'Cancelled by the founder',
  cancelled_by_contributor: 'Cancelled by the contributor',
  unavailable: 'This collaboration is no longer available',
};
export type OfferRoundAction = 'offer' | 'counter' | 'accept' | 'reject' | 'withdraw';

export const OFFER_ROUND_ACTION_LABELS: Readonly<Record<OfferRoundAction, string>> = {
  offer: 'Offered',
  counter: 'Countered',
  accept: 'Accepted',
  reject: 'Declined',
  withdraw: 'Withdrew the offer',
};

export interface OfferRoundView {
  number: number;
  by: OfferParty;
  action: OfferRoundAction;
  amountBerry: number | null;
  message: string;
  at: string;
}

export interface OfferPartyView {
  id: string;
  displayName: string;
}

/** GET /offers/{id}; every offer action answers the updated view. */
export interface OfferView {
  id: string;
  status: OfferStatus;
  myRole: OfferParty;
  founder: OfferPartyView;
  contributor: OfferPartyView;
  briefId: string | null;
  title: string;
  description: string;
  deliverables: string[];
  dueDate: string | null;
  currentAmountBerry: number;
  /** Number of rounds so far; send it back as `expectedRound`. */
  round: number;
  yourTurn: boolean;
  /*
   * The fields marked "FastAPI" below are always sent by the backend. They are optional here only
   * so views and fixtures written before they existed still type-check; read them with a fallback.
   */
  /** FastAPI: the negotiation round limit; at `round >= maxRounds` only accept or decline remain. */
  maxRounds?: number;
  /** FastAPI: whether the viewer may counter now (their turn, before the round limit and expiry). */
  canCounter?: boolean;
  /** FastAPI: what the viewer may do now (empty for closed offers). Drive every button from it. */
  allowedActions?: OfferAction[];
  rounds: OfferRoundView[];
  respondBy: string | null;
  agreedAmountBerry: number | null;
  termsHash: string | null;
  agreedAt: string | null;
  fundedAt: string | null;
  submittedAt: string | null;
  submissionNote: string | null;
  submissionLink: string | null;
  autoReleaseAt: string | null;
  completedAt: string | null;
  /** Why the offer closed (or is closing): an `OfferClosedReason` for participants. */
  closedReason: string | null;
  /** FastAPI: who cancelled the agreement (null when it ended for another reason). */
  cancelledBy?: OfferParty | null;
  cancelReason?: string | null;
  /**
   * FastAPI: founder-cancelled funded work (`cancellation_pending`): when the cancellation started
   * and until when the contributor may claim payment for the work done (`dispute`). Without a
   * claim the held Berry returns to the founder at `claimDeadline`.
   */
  cancelRequestedAt?: string | null;
  claimDeadline?: string | null;
  disputeReason: string | null;
  /** FastAPI: `system` when CoFoundry holds the payment for review (e.g. an account was suspended). */
  disputedBy?: OfferParty | 'system' | null;
  disputedAt?: string | null;
  resolution: string | null;
  /** FastAPI: Berry released to the contributor by an administrator's resolution. */
  releasedBerry?: number | null;
  createdAt: string;
  updatedAt: string;
}

export type EligibleContributorReason = 'matched' | 'interviewed' | 'recommended';

/**
 * GET /offers/eligible-contributors?briefId= (founder only): contributors the founder may make an
 * offer to right now (the same rule as POST /offers), strongest relationship first, at most 100.
 */
export interface EligibleContributor {
  userId: string;
  displayName: string;
  /** The strongest relationship: matched, then interviewed, then recommended. */
  reason: EligibleContributorReason;
  /** Every relationship, strongest first. */
  reasons: EligibleContributorReason[];
  /** The brief the strongest relationship belongs to (pre-fills the offer form). */
  briefId: string | null;
}

/** GET /offers/summary: counts for the navigation badge and the workspace overview. */
export interface OfferSummary {
  /** Negotiations waiting for the viewer's answer (not expired). */
  yourTurn: number;
  /** Of `yourTurn`, those that expire within 24 hours. */
  expiringSoon: number;
  /** Agreed offers the viewer (as founder) must fund before the work can start. */
  awaitingFunding: number;
  /** Submitted work the viewer (as founder) should accept or dispute. */
  awaitingReview: number;
  /** Funded work the viewer (as contributor) is delivering. */
  inProgress: number;
  /** Founder-cancelled work the viewer (as contributor) may accept or claim payment for. */
  cancellationPending: number;
  /** Badge total: yourTurn + awaitingFunding + awaitingReview + cancellationPending. */
  actionRequired: number;
}

/** POST /offers (founder, Idempotency-Key required). */
export interface CreateOfferRequest {
  contributorUserId: string;
  briefId?: string | null;
  title: string;
  description: string;
  deliverables: string[];
  dueDate?: string | null;
  amountBerry: number;
  message?: string;
}

/** POST /offers/{id}/respond. `amountBerry` only with `counter`. */
export interface RespondOfferRequest {
  action: 'accept' | 'reject' | 'counter';
  expectedRound: number;
  amountBerry?: number;
  message?: string;
}

/** POST /offers/{id}/submit (contributor, once funded). */
export interface SubmitWorkRequest {
  note: string;
  link?: string | null;
}

export const OFFER_LIMITS = {
  titleMin: 3,
  titleMax: 120,
  descriptionMin: 10,
  descriptionMax: 4000,
  deliverablesMax: 10,
  deliverableMin: 2,
  deliverableMax: 200,
  messageMax: 500,
  noteMax: 2000,
  reasonMax: 1000,
  amountMin: 1,
  amountMax: 10_000_000,
} as const;
