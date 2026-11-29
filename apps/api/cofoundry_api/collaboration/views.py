"""Wire models of the collaboration API (requests, matches, trial sprints).

The services build these shapes as camelCase dicts (``requests.py`` / ``sprints.py`` /
``payments.py``); the routes declare them as ``response_model`` so the OpenAPI document carries
the real contract, and ``tests/collaboration/test_response_models.py`` checks live responses
against them field for field. Terms, compensation and sprint deadlines are the stored values
(the canonical terms hash is computed over exactly these).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..core.models import ApiModel, UtcDateTime
from ..shared import (
    CriterionOutcome,
    MatchAction,
    MatchEndReason,
    MatchRequestAction,
    MatchRequestStatus,
    MatchStatus,
    SprintAction,
    SprintStatus,
    SprintTerminalReason,
)

ViewerRole = Literal["founder", "candidate"]


class PaidCompensationView(ApiModel):
    type: Literal["paid"]
    amount_minor: int
    currency: str
    payer: str
    payment_due_days: int
    method_note: str | None


class UnpaidCompensationView(ApiModel):
    """Legacy (Express-era) terms only: trial sprints are paid now."""

    type: Literal["unpaid"]


class CreditCompensationView(ApiModel):
    """Legacy (Express-era) terms only: trial sprints are paid now."""

    type: Literal["credit_reference"]
    benefit_description: str | None


CompensationView = Annotated[
    PaidCompensationView | UnpaidCompensationView | CreditCompensationView,
    Field(discriminator="type"),
]


class ParticipantView(ApiModel):
    user_id: str
    display_name: str
    demo_account: bool


class TimelineEventView(ApiModel):
    at: UtcDateTime
    event: str
    actor: Literal["founder", "candidate", "system", "moderator"]


class MatchTermsView(ApiModel):
    """The brief's terms frozen when the request was sent."""

    brief_id: str
    brief_version: int
    title: str
    hours_required_per_week: int
    commitment_months: int
    compensation: CompensationView
    ip_policy_version: str
    trial_cap_hours: int


class RequestReportView(ApiModel):
    interview_id: str
    report_version: int
    #: Hidden (null) from the founder once assessment consent is withdrawn or a block exists.
    overall_score: int | float | None
    evidence_level: str | None
    open_corrections: int
    quarantined: bool


class MatchRequestView(ApiModel):
    id: str
    status: MatchRequestStatus
    viewer_role: ViewerRole
    brief_id: str
    brief_title: str | None
    interview_id: str
    report_version: int
    message: str
    terms: MatchTermsView
    founder: ParticipantView
    candidate: ParticipantView
    created_at: UtcDateTime
    expires_at: UtcDateTime
    responded_at: UtcDateTime | None
    response_reason: str | None
    #: ``founder_withdrew`` | ``brief_closed`` | ``unavailable`` (blocks and suspensions).
    withdraw_reason: str | None
    match_id: str | None
    report: RequestReportView
    timeline: list[TimelineEventView]
    allowed_actions: list[MatchRequestAction]
    unavailable: bool
    server_now: UtcDateTime


class SprintSummaryView(ApiModel):
    id: str
    status: SprintStatus
    version: int
    title: str | None
    deadline: str | None


class MatchView(ApiModel):
    id: str
    request_id: str
    status: MatchStatus
    viewer_role: ViewerRole
    brief_id: str
    brief_title: str | None
    terms: MatchTermsView
    founder: ParticipantView
    candidate: ParticipantView
    interview_id: str
    started_at: UtcDateTime
    ended_at: UtcDateTime | None
    end_reason: MatchEndReason | None
    end_note: str | None
    sprint: SprintSummaryView | None
    allowed_actions: list[MatchAction]
    unavailable: bool
    server_now: UtcDateTime


class AcceptRequestView(ApiModel):
    """``POST /match-requests/{id}/accept``: the accepted request and the match it created."""

    request: MatchRequestView
    match: MatchView


class CriterionView(ApiModel):
    id: str
    text: str


class SprintTermsView(ApiModel):
    title: str
    scope: str
    deliverables: list[str]
    criteria: list[CriterionView]
    expected_hours: int | float
    #: ISO-8601 date-time with an offset, exactly as stored (part of the terms hash).
    deadline: str
    compensation: CompensationView
    ip_policy_version: str


class SprintApprovalView(ApiModel):
    role: ViewerRole
    version: int
    terms_hash: str
    approved_at: UtcDateTime


class SprintVersionView(ApiModel):
    version: int
    terms: SprintTermsView
    terms_hash: str
    changed_at: UtcDateTime
    changed_by: ViewerRole


class SubmissionView(ApiModel):
    url: str
    note: str
    share_permission_acknowledged: bool
    submitted_at: UtcDateTime


class CriterionResultView(ApiModel):
    criterion_id: str
    outcome: CriterionOutcome
    reason: str


class ReviewView(ApiModel):
    version: int
    criteria_results: list[CriterionResultView]
    overall_outcome: CriterionOutcome
    summary: str
    reviewed_at: UtcDateTime


class AcknowledgementView(ApiModel):
    role: ViewerRole
    review_version: int
    disagreement_note: str
    at: UtcDateTime


SprintPaymentStatus = Literal[
    "not_funded", "held", "released", "returned", "split",
    # Express-era sprints that started without escrow (see payments.py).
    "legacy_unpaid", "legacy_unfunded",
]
ClaimState = Literal["open", "claimed", "admin_review", "returned", "settled"]


class SprintPaymentView(ApiModel):
    amount_berry: int
    status: SprintPaymentStatus
    held_at: UtcDateTime | None
    settled_at: UtcDateTime | None
    released_berry: int
    returned_berry: int
    #: Founder only, before funding: whether the wallet covers the amount (never the balance).
    funds_available: bool | None
    resolution: str | None
    #: The founder ended the started sprint before submission: the contributor may claim
    #: payment for work done (a sprint report) until ``claimDeadline``.
    claim_deadline: UtcDateTime | None
    claim_state: ClaimState | None
    notice: str


class SprintView(ApiModel):
    id: str
    match_id: str
    status: SprintStatus
    viewer_role: ViewerRole
    proposer_role: ViewerRole
    version: int
    terms_hash: str
    terms: SprintTermsView
    minimum_compensation: CompensationView
    approvals: list[SprintApprovalView]
    history: list[SprintVersionView]
    created_at: UtcDateTime
    sent_at: UtcDateTime | None
    started_at: UtcDateTime | None
    submitted_at: UtcDateTime | None
    reviewed_at: UtcDateTime | None
    completed_at: UtcDateTime | None
    cancelled_at: UtcDateTime | None
    submission: SubmissionView | None
    review: ReviewView | None
    acknowledgements: list[AcknowledgementView]
    terminal_reason: SprintTerminalReason | None
    terminal_note: str | None
    review_due_at: UtcDateTime | None
    acknowledgement_due_at: UtcDateTime | None
    timeline: list[TimelineEventView]
    #: ``claim_payment``: open a sprint report (``POST /reports``) to claim payment for work done.
    allowed_actions: list[SprintAction | Literal["claim_payment"]]
    founder: ParticipantView
    candidate: ParticipantView
    payment: SprintPaymentView
    server_now: UtcDateTime
