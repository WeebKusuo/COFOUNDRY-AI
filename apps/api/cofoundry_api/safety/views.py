"""Wire models of the safety and moderation API (blocks, reports, corrections, cases).

``service.py`` builds these shapes as camelCase dicts; the routes declare them as
``response_model`` (OpenAPI contract) and ``tests/safety/test_response_models.py`` checks live
responses against them field for field. Reporters see their own case; moderators see summaries
without content until they claim a case, then its minimum evidence.
"""

from __future__ import annotations

from typing import Literal

from ..core.models import ApiModel, UtcDateTime
from ..shared import CaseKind, CaseStatus, ReportCategory, ReportTargetType


class BlockView(ApiModel):
    target_user_id: str
    display_name: str
    created_at: UtcDateTime


class ReporterHoldView(ApiModel):
    reason: str
    scope: ReportTargetType
    review_at: UtcDateTime


class ReporterCaseView(ApiModel):
    """The reporter's own case (``POST /reports``, ``POST /corrections``, ``GET /cases``)."""

    id: str
    kind: CaseKind
    category: ReportCategory | None
    target_type: ReportTargetType
    target_id: str
    text: str
    status: CaseStatus
    #: A moderator resolved (upheld) the case; a claim is never a verified finding before.
    verified: bool
    resolution_text: str | None
    display_correction: str | None
    hold: ReporterHoldView | None
    opened_at: UtcDateTime
    resolved_at: UtcDateTime | None
    #: Only on a repeat submission (200): it was linked to the reporter's open case.
    linked: bool | None = None


class CaseSummaryView(ApiModel):
    """Moderation queue entry (no content)."""

    id: str
    kind: CaseKind
    category: ReportCategory | None
    target_type: ReportTargetType
    status: CaseStatus
    assigned_to_me: bool
    assigned: bool
    opened_at: UtcDateTime
    resolved_at: UtcDateTime | None


class ModeratorHoldView(ApiModel):
    reason: str
    scope: ReportTargetType
    set_at: UtcDateTime
    review_at: UtcDateTime
    released_at: UtcDateTime | None


class CaseNoteView(ApiModel):
    text: str
    at: UtcDateTime
    by: Literal["moderator"]


class ModeratorCaseView(CaseSummaryView):
    text: str
    reporter_user_id: str
    target_user_id: str | None
    target_id: str
    resolution_text: str | None
    display_correction: str | None
    hold: ModeratorHoldView | None
    notes: list[CaseNoteView]
    quarantined_report: bool
    suspended_target: bool


class CaseParticipantView(ApiModel):
    user_id: str
    display_name: str
    role: Literal["reporter", "target", "participant"]
    status: str


class EvidenceItemView(ApiModel):
    label: str
    value: str


class CaseContextView(ApiModel):
    """The assigned moderator's view of one case (reading it is audited)."""

    case: ModeratorCaseView
    participants: list[CaseParticipantView]
    evidence: list[EvidenceItemView]
    related_open_cases: int
