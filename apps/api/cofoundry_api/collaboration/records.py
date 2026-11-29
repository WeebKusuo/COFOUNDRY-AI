"""Stored shapes of the collaboration collections (Contract Section 16). Port of
``apps/server/src/collaboration/records.ts``.

Every record carries a ``rev`` counter: each change is one conditional replace on (id, rev),
inside a transaction when two records change together. Timelines hold display events only (no
message or note text). Terms snapshots, sprint terms and compensation stay plain camelCase
dicts so the canonical terms hash is computed over exactly what is stored.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from ..core.models import ApiModel, ObjectIdStr, UtcDateTime

Actor = Literal["founder", "candidate", "system", "moderator"]


class TimelineRecord(ApiModel):
    at: UtcDateTime
    event: str
    actor: Actor


class ProfileSnapshot(ApiModel):
    """Minimal frozen profile facts; never contact details."""

    user_id: str
    display_name: str
    revision: int | None = None
    headline: str | None = None


class ProfileSnapshots(ApiModel):
    candidate: ProfileSnapshot
    founder: ProfileSnapshot


class MatchRequestRecord(ApiModel):
    id: ObjectIdStr
    rev: int = 0
    brief_id: str
    candidate_user_id: str
    founder_user_id: str
    interview_id: str
    report_version: int
    #: Report facts frozen at request time (the report itself stays in the interview).
    report_score: int | float | None = None
    report_evidence_level: str | None = None
    message: str
    terms_snapshot: dict[str, Any]
    profile_snapshots: ProfileSnapshots
    status: str
    expires_at: UtcDateTime
    responded_at: UtcDateTime | None = None
    response_reason: str | None = None
    withdraw_reason: str | None = None
    match_id: str | None = None
    timeline: list[TimelineRecord] = []
    created_at: UtcDateTime
    updated_at: UtcDateTime


class MatchRecord(ApiModel):
    id: ObjectIdStr
    rev: int = 0
    request_id: str
    brief_id: str
    founder_user_id: str
    candidate_user_id: str
    interview_id: str
    status: str
    terms_snapshot: dict[str, Any]
    started_at: UtcDateTime
    ended_at: UtcDateTime | None = None
    end_reason: str | None = None
    #: Free-text reason given by the participant who ended it (visible to both participants).
    end_note: str | None = None
    sprint_id: str | None = None
    timeline: list[TimelineRecord] = []
    created_at: UtcDateTime
    updated_at: UtcDateTime


class ApprovalRecord(ApiModel):
    user_id: str
    version: int
    terms_hash: str
    approved_at: UtcDateTime


class SprintVersionRecord(ApiModel):
    version: int
    terms: dict[str, Any]
    terms_hash: str
    changed_at: UtcDateTime
    changed_by: str


class SubmissionRecord(ApiModel):
    url: str
    note: str
    share_permission_acknowledged: bool = True
    submitted_at: UtcDateTime


class CriterionResultRecord(ApiModel):
    criterion_id: str
    outcome: str
    reason: str


class ReviewRecord(ApiModel):
    version: int = 1
    criteria_results: list[CriterionResultRecord]
    overall_outcome: str
    summary: str
    reviewed_at: UtcDateTime


class AcknowledgementRecord(ApiModel):
    user_id: str
    review_version: int
    disagreement_note: str
    at: UtcDateTime


class TrialSprintRecord(ApiModel):
    id: ObjectIdStr
    rev: int = 0
    match_id: str
    founder_user_id: str
    candidate_user_id: str
    proposer_user_id: str
    #: Always the candidate (Section 12).
    contributor_user_id: str
    #: Always the founder (Section 12).
    reviewer_user_id: str
    version: int
    terms_hash: str
    terms: dict[str, Any]
    #: The brief compensation copied from the match: the minimum promise.
    minimum_compensation: dict[str, Any]
    approvals: list[ApprovalRecord] = []
    history: list[SprintVersionRecord] = []
    status: str
    sent_at: UtcDateTime | None = None
    started_at: UtcDateTime | None = None
    submitted_at: UtcDateTime | None = None
    reviewed_at: UtcDateTime | None = None
    completed_at: UtcDateTime | None = None
    cancelled_at: UtcDateTime | None = None
    submission: SubmissionRecord | None = None
    review: ReviewRecord | None = None
    acknowledgements: list[AcknowledgementRecord] = []
    terminal_reason: str | None = None
    terminal_note: str | None = None
    #: Paid sprints: an administrator's resolution of Berry kept in escrow (dispute).
    payment_resolution: str | None = None
    #: Paid sprints the FOUNDER ended (cancel, match end, block, suspension) after the work had
    #: started but before submission: the Berry stays held until this time so the contributor
    #: can claim payment for work done (a sprint safety case); without a claim it returns.
    payment_claim_deadline: UtcDateTime | None = None
    #: ``open`` (window running) | ``claimed`` (the contributor claimed: an administrator
    #: settles) | ``admin_review`` (a sprint case was open when the window ended) |
    #: ``returned`` (no claim: Berry back to the founder) | ``settled`` (settled otherwise).
    payment_claim_state: str | None = None
    timeline: list[TimelineRecord] = []
    created_at: UtcDateTime
    updated_at: UtcDateTime


def with_event(rec: Any, event: str, actor: Actor, at: datetime, **changes: Any) -> Any:
    """``{...rec, ...changes, timeline: [...rec.timeline, {at, event, actor}]}``."""
    base = rec.model_copy(update=changes) if changes else rec
    return base.model_copy(
        update={"timeline": [*base.timeline, TimelineRecord(at=at, event=event, actor=actor)]}
    )
