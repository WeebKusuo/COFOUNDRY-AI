"""Trust and safety contracts (Phase 14; Implementation Contract v3.0 Sections 16, 21, 24).

Port of ``packages/shared/src/safety.ts``.

Blocks are directed records; either direction blocks interaction between the pair. Reports
and corrections open a SafetyCase that only its reporter and the assigned moderator can read.
Moderators claim a case, read the minimum evidence (audited) and resolve it; they cannot edit
answers, numeric scores or consent history. Nothing here is decided automatically or by AI.

The view and request interfaces (``BlockView``, ``CaseReporterView``, ``CaseContextView``,
``ResolveCaseBody``, ...) are API models owned by the safety module. Rules from their TS doc
comments: a reporter's case is a user claim, not a verified finding, until a moderator resolves
it; moderators are attributed by role ("moderator" / "CoFoundry moderator"), not personal
identity, in exported views; related-case counts give context and are never used to infer guilt.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Literal

__all__ = [
    "SAFETY_LIMITS",
    "UNAVAILABLE_NOTICE",
    "CASE_KINDS",
    "CaseKind",
    "REPORT_TARGET_TYPES",
    "ReportTargetType",
    "CORRECTION_TARGET_TYPES",
    "CorrectionTargetType",
    "CASE_TARGET_TYPE_LABELS",
    "REPORT_CATEGORIES",
    "ReportCategory",
    "REPORT_CATEGORY_LABELS",
    "CASE_STATUSES",
    "CaseStatus",
    "CASE_STATUS_LABELS",
]

SAFETY_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "textMin": 10,
        "textMax": 2_000,
        "casesPerUserPerDay": 10,
        "resolutionMin": 1,
        "resolutionMax": 2_000,
        "noteMax": 2_000,
        "correctionMax": 2_000,
        # Dispute holds are reviewed every 30 days (Section 24).
        "holdReviewMs": 30 * 24 * 3600_000,
    }
)

# Shown to the other person instead of any reason (Section 21).
UNAVAILABLE_NOTICE: Final = "This collaboration is no longer available."

CASE_KINDS: Final = ("report", "correction")
CaseKind = Literal["report", "correction"]

REPORT_TARGET_TYPES: Final = ("user", "profile", "brief", "report", "sprint")
ReportTargetType = Literal["user", "profile", "brief", "report", "sprint"]

CORRECTION_TARGET_TYPES: Final = ("profile", "report")
CorrectionTargetType = Literal["profile", "report"]

CASE_TARGET_TYPE_LABELS: Final[Mapping[ReportTargetType, str]] = MappingProxyType(
    {
        "user": "Person",
        "profile": "Profile",
        "brief": "Startup brief",
        "report": "Interview report",
        "sprint": "Trial sprint",
    }
)

REPORT_CATEGORIES: Final = (
    "harassment_or_abuse",
    "inappropriate_content",
    "misrepresentation",
    "spam_or_scam",
    "privacy_violation",
    "sprint_dispute",
    "assessment_error",
    "other",
)
ReportCategory = Literal[
    "harassment_or_abuse",
    "inappropriate_content",
    "misrepresentation",
    "spam_or_scam",
    "privacy_violation",
    "sprint_dispute",
    "assessment_error",
    "other",
]

REPORT_CATEGORY_LABELS: Final[Mapping[ReportCategory, str]] = MappingProxyType(
    {
        "harassment_or_abuse": "Harassment or abuse",
        "inappropriate_content": "Inappropriate content",
        "misrepresentation": "Misrepresentation",
        "spam_or_scam": "Spam or scam",
        "privacy_violation": "Privacy violation",
        "sprint_dispute": "Trial sprint dispute",
        "assessment_error": "Incorrect assessment evidence",
        "other": "Other",
    }
)

CASE_STATUSES: Final = ("open", "in_review", "resolved", "dismissed")
CaseStatus = Literal["open", "in_review", "resolved", "dismissed"]

CASE_STATUS_LABELS: Final[Mapping[CaseStatus, str]] = MappingProxyType(
    {
        "open": "Open — waiting for a moderator",
        "in_review": "In review",
        "resolved": "Resolved",
        "dismissed": "Dismissed",
    }
)
