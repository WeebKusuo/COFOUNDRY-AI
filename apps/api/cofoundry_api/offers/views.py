"""Wire models of the offers API (camelCase on the wire; see ``service.py`` for the rules).

``OfferView`` is what every offer route answers. Besides the negotiation and agreement facts it
tells the viewer what they may do next (``allowedActions``, ``canCounter``) and carries the
claim window of founder-cancelled work (``claimDeadline``): see ``service.py``.
"""

from __future__ import annotations

from typing import Literal

from ..core.models import ApiModel, UtcDateTime

OfferStatus = Literal[
    "awaiting_contributor", "awaiting_founder", "rejected", "withdrawn", "expired",
    "agreed", "funded", "cancellation_pending", "submitted", "completed", "cancelled",
    "disputed", "resolved",
]
Party = Literal["founder", "contributor"]
#: What the viewer may do now; each value names the route ``POST /offers/{id}/<route>``:
#: accept/reject/counter -> ``respond`` (``action``), withdraw, fund, submit, complete, cancel,
#: dispute (also "claim payment for work done" while a cancellation is pending) and
#: accept_cancellation -> ``accept-cancellation``.
OfferAction = Literal[
    "accept", "reject", "counter", "withdraw", "fund", "submit", "complete", "cancel",
    "dispute", "accept_cancellation",
]


class RoundView(ApiModel):
    number: int
    by: Party
    action: Literal["offer", "counter", "accept", "reject", "withdraw"]
    amount_berry: int | None
    message: str
    at: UtcDateTime


class PartyView(ApiModel):
    id: str
    display_name: str


class OfferView(ApiModel):
    id: str
    status: OfferStatus
    my_role: Literal["founder", "contributor", "admin"]
    founder: PartyView
    contributor: PartyView
    brief_id: str | None
    title: str
    description: str
    deliverables: list[str]
    due_date: UtcDateTime | None
    current_amount_berry: int
    round: int
    #: Negotiation: the viewer must answer (accept, counter or decline) before ``respondBy``.
    your_turn: bool
    #: The negotiation round limit; at ``round >= maxRounds`` only accept or decline remain.
    max_rounds: int
    #: Whether the viewer may counter now (their turn, before the round limit and the expiry).
    can_counter: bool
    #: Actions the viewer may take now (empty for administrators and closed offers).
    allowed_actions: list[OfferAction]
    rounds: list[RoundView]
    respond_by: UtcDateTime | None
    agreed_amount_berry: int | None
    terms_hash: str | None
    agreed_at: UtcDateTime | None
    funded_at: UtcDateTime | None
    submitted_at: UtcDateTime | None
    submission_note: str | None
    submission_link: str | None
    auto_release_at: UtcDateTime | None
    completed_at: UtcDateTime | None
    #: Why the offer closed (or is closing). Blocks and suspensions read ``unavailable``.
    closed_reason: str | None
    #: Who cancelled the agreement (None when it ended for another reason).
    cancelled_by: Party | None
    cancel_reason: str | None
    #: Founder-cancelled funded work: when the cancellation started and until when the
    #: contributor may claim payment for work already done (``dispute``). Without a claim the
    #: held Berry returns to the founder at ``claimDeadline``.
    cancel_requested_at: UtcDateTime | None
    claim_deadline: UtcDateTime | None
    dispute_reason: str | None
    #: ``system`` when CoFoundry holds the payment for review (e.g. an account was suspended).
    disputed_by: Literal["founder", "contributor", "system"] | None
    disputed_at: UtcDateTime | None
    resolution: str | None
    #: Berry released to the contributor by an administrator's resolution.
    released_berry: int | None
    created_at: UtcDateTime
    updated_at: UtcDateTime


EligibleReason = Literal["matched", "interviewed", "recommended"]


class EligibleContributorView(ApiModel):
    """A contributor the founder may make an offer to (``GET /offers/eligible-contributors``)."""

    user_id: str
    display_name: str
    #: The strongest relationship: matched, then interviewed, then recommended.
    reason: EligibleReason
    reasons: list[EligibleReason]
    #: The brief the strongest relationship belongs to (pre-fills the offer form).
    brief_id: str | None


class OfferSummaryView(ApiModel):
    """``GET /offers/summary``: counts for the navigation badge and the workspace overview."""

    #: Negotiations waiting for the viewer's answer (``yourTurn`` offers that have not expired).
    your_turn: int
    #: Of ``yourTurn``, those that expire within 24 hours.
    expiring_soon: int
    #: Agreed offers the viewer (as founder) must fund before the work can start.
    awaiting_funding: int
    #: Submitted work the viewer (as founder) should accept or dispute.
    awaiting_review: int
    #: Funded work the viewer (as contributor) is delivering.
    in_progress: int
    #: Founder-cancelled work where the viewer (as contributor) may accept or claim payment.
    cancellation_pending: int
    #: Badge total: yourTurn + awaitingFunding + awaitingReview + cancellationPending.
    action_required: int
