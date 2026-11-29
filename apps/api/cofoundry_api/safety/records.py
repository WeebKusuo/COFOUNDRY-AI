"""Stored shapes for Phase 14 (Contract Section 16): SafetyCase. Port of
``apps/server/src/safety/records.ts`` (``BlockRecord`` lives in ``blocks.py``; audit events are
written by ``core/audit.py`` in the same ``audit_events`` document shape)."""

from __future__ import annotations

from ..core.models import ApiModel, ObjectIdStr, UtcDateTime
from ..shared import CaseKind, CaseStatus, ReportCategory, ReportTargetType


class CaseHoldRecord(ApiModel):
    reason: str
    scope: ReportTargetType
    set_at: UtcDateTime
    review_at: UtcDateTime
    released_at: UtcDateTime | None = None


class CaseNoteRecord(ApiModel):
    text: str
    at: UtcDateTime
    moderator_id: str


class CorrectionOverlayRecord(ApiModel):
    """Section 16 correctionOverlay: corrected display text only, attributed to a moderator."""

    text: str
    moderator_id: str
    at: UtcDateTime


class SafetyCaseRecord(ApiModel):
    id: ObjectIdStr
    rev: int = 0
    kind: CaseKind
    category: ReportCategory | None = None
    reporter_user_id: str
    target_user_id: str | None = None
    target_type: ReportTargetType
    target_id: str
    text: str
    status: CaseStatus
    assigned_moderator_id: str | None = None
    resolution_text: str | None = None
    correction_overlay: CorrectionOverlayRecord | None = None
    quarantined_report: bool = False
    suspended_target: bool = False
    hold: CaseHoldRecord | None = None
    notes: list[CaseNoteRecord] = []
    opened_at: UtcDateTime
    resolved_at: UtcDateTime | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime
