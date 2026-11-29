"""Fixed product constants from Implementation Contract v3.0.

Port of ``packages/shared/src/constants.ts``, plus the constants of the TS modules added with
the FastAPI backend that have no Python mirror module (``admin.ts``, ``wallet.ts``,
``offers.ts``) and the few constants of ``auth.ts``, ``report.ts`` and ``collaboration.ts``
that were never ported (each section names its TS source).

Changing any of these requires a versioned decision record (Section 30, change control).
TS ``as const`` arrays are tuples; TS objects are read-only mappings with the same (camelCase)
keys, e.g. ``VERSIONS["algorithm"]``, ``LIMITS["urlMaxChars"]``.

``tests/shared/test_constants_parity.py`` compares every exported UPPER_CASE constant of
``packages/shared`` with this package (and the backend's runtime copies, such as the request
body limits, with these constants), so the frontend and backend rules cannot drift silently.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Literal

__all__ = [
    "CONTRACT_VERSION",
    "API_PREFIX",
    "ROLE_KEY",
    "OPPORTUNITY_TYPE",
    "WORK_MODE",
    "USER_ROLES",
    "UserRole",
    "SELF_SERVICE_ROLES",
    "SelfServiceRole",
    "SKILL_IDS",
    "SkillId",
    "SKILL_ALIASES",
    "INDUSTRY_TAGS",
    "IndustryTag",
    "MISSION_TAGS",
    "MissionTag",
    "VERSIONS",
    "CURRENCY",
    "LIMITS",
    "SESSION",
    # auth.ts
    "MFA_LIMITS",
    # admin.ts
    "ADMIN_LIMITS",
    # wallet.ts
    "BERRY",
    "PAYMENT_ORDER_STATUSES",
    "PaymentOrderStatus",
    "PAYMENT_ORDER_STATUS_LABELS",
    "PaymentPurpose",
    "PAYMENT_PURPOSE_LABELS",
    "PAYOUT_LIMITS",
    # offers.ts
    "OFFER_STATUSES",
    "OfferStatus",
    "OFFER_STATUS_LABELS",
    "OFFER_NEGOTIATING",
    "OfferClosedReason",
    "OFFER_CLOSED_REASON_LABELS",
    "OfferRoundAction",
    "OFFER_ROUND_ACTION_LABELS",
    "OFFER_LIMITS",
    # collaboration.ts (paid trial sprints)
    "SPRINT_PAID_NOTICE",
    "MINOR_PER_BERRY",
    "SprintPaymentStatus",
    "SPRINT_PAYMENT_STATUS_LABELS",
    # report.ts (founder review of a report)
    "SkillAssessmentStatus",
    "SKILL_ASSESSMENT_STATUS_LABELS",
    "EvidenceStrength",
    "EVIDENCE_STRENGTH_LABELS",
    "REVIEW_VERDICTS",
    "ReviewVerdict",
    "REVIEW_VERDICT_LABELS",
    "ANSWER_CONCERNS",
    "AnswerConcern",
    "ANSWER_CONCERN_LABELS",
    "REVIEW_DECISIONS",
    "ReviewDecision",
    "REVIEW_DECISION_LABELS",
    "REVIEW_LIMITS",
]

CONTRACT_VERSION: Final = "v3.0"
API_PREFIX: Final = "/api/v1"

# Section 01: the only role family and opportunity offered in the MVP.
ROLE_KEY: Final = "backend-node-v1"
OPPORTUNITY_TYPE: Final = "contributor"
WORK_MODE: Final = "remote"

#: Account roles. ``candidate`` is the contributor role (shown as "Contributor" where the UI uses
#: friendlier wording). ``moderator`` and ``admin`` are granted by an administrator, never chosen.
USER_ROLES: Final = ("founder", "candidate", "moderator", "admin")
UserRole = Literal["founder", "candidate", "moderator", "admin"]

#: Roles a person may choose when signing up.
SELF_SERVICE_ROLES: Final = ("founder", "candidate")
SelfServiceRole = Literal["founder", "candidate"]

# Section 03: canonical skill IDs.
SKILL_IDS: Final = (
    "nodejs",
    "javascript",
    "typescript",
    "rest-api",
    "authentication",
    "mongodb",
    "sql",
    "testing",
    "debugging",
    "docker",
    "git",
    "system-design",
)
SkillId = Literal[
    "nodejs",
    "javascript",
    "typescript",
    "rest-api",
    "authentication",
    "mongodb",
    "sql",
    "testing",
    "debugging",
    "docker",
    "git",
    "system-design",
]

# Section 03: the only accepted case-insensitive aliases. Anything else is rejected.
SKILL_ALIASES: Final[Mapping[str, SkillId]] = MappingProxyType(
    {
        "node": "nodejs",
        "node.js": "nodejs",
        "js": "javascript",
        "ts": "typescript",
        "rest": "rest-api",
        "rest api": "rest-api",
        "auth": "authentication",
        "mongo": "mongodb",
    }
)

INDUSTRY_TAGS: Final = (
    "fintech",
    "education",
    "health",
    "commerce",
    "climate",
    "productivity",
    "developer-tools",
    "other",
)
IndustryTag = Literal[
    "fintech",
    "education",
    "health",
    "commerce",
    "climate",
    "productivity",
    "developer-tools",
    "other",
]

MISSION_TAGS: Final = (
    "access",
    "affordability",
    "privacy",
    "sustainability",
    "automation",
    "reliability",
)
MissionTag = Literal[
    "access",
    "affordability",
    "privacy",
    "sustainability",
    "automation",
    "reliability",
]

# Version identifiers recorded on stored artefacts (Sections 04, 06, 08, 13).
VERSIONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "algorithm": "match-v3.0",
        "anchors": "backend-anchors-v3.0",
        "rubric": "rubric-v3.0",
        "confidentialityNotice": "conf-v3.0",
        "assessmentPolicy": "assessment-v3.0",
        "ipPolicy": "creator-owned-v3.0",
    }
)

# Section 03: money is integer minor units, INR only.
CURRENCY: Final = "INR"

# Section 23: request/input limits.
LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "jsonBodyBytes": 128 * 1024,
        "urlMaxChars": 2048,
        "pageDefault": 20,
        "pageMax": 50,
    }
)

# Section 22: session lifetimes.
SESSION: Final[Mapping[str, int]] = MappingProxyType(
    {
        "absoluteSeconds": 28_800,
        "idleSeconds": 1_800,
        "csrfBootstrapSeconds": 900,
    }
)

# --- auth.ts: two-step verification -----------------------------------------------------------
MFA_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {"codeLength": 6, "recoveryMin": 8, "recoveryMax": 20}
)

# --- admin.ts ---------------------------------------------------------------------------------
#: Request limits of the administrator routes. ``adjustmentMax`` is the schema bound of a ledger
#: adjustment; the deployment cap (``ADMIN_ADJUSTMENT_MAX_BERRY``) is usually lower.
ADMIN_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "reasonMin": 3,
        "reasonMax": 500,
        "adjustmentReasonMin": 5,
        "adjustmentReasonMax": 200,
        "adjustmentMax": 1_000_000,
        "resolutionMin": 5,
        "resolutionMax": 1000,
    }
)

# --- wallet.ts: Berry, payment orders, payouts ------------------------------------------------
#: Berry is the in-app unit for paying contributors: whole numbers only, 1 Berry = ₹1.
BERRY: Final[Mapping[str, str | int]] = MappingProxyType(
    {"symbol": "\U0001f353", "name": "Berry", "inrPerBerry": 1}
)

PAYMENT_ORDER_STATUSES: Final = (
    "created",
    "paid",
    "failed",
    "expired",
    "refund_pending",
    "refunded",
)
PaymentOrderStatus = Literal["created", "paid", "failed", "expired", "refund_pending", "refunded"]
PAYMENT_ORDER_STATUS_LABELS: Final[Mapping[PaymentOrderStatus, str]] = MappingProxyType(
    {
        "created": "Awaiting payment",
        "paid": "Paid",
        "failed": "Payment failed",
        "expired": "Expired",
        "refund_pending": "Refund in progress",
        "refunded": "Refunded",
    }
)

PaymentPurpose = Literal["berry_topup", "subscription"]
PAYMENT_PURPOSE_LABELS: Final[Mapping[PaymentPurpose, str]] = MappingProxyType(
    {"berry_topup": "Berry top-up", "subscription": "Founder plan"}
)

PAYOUT_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "holderNameMin": 2,
        "holderNameMax": 80,
        "accountNumberMax": 24,
        "ifscLength": 11,
        "vpaMax": 100,
        "refundReasonMax": 200,
    }
)

# --- offers.ts: compensation offers and negotiation -------------------------------------------
OFFER_STATUSES: Final = (
    "awaiting_contributor",
    "awaiting_founder",
    "rejected",
    "withdrawn",
    "expired",
    "agreed",
    "funded",
    "cancellation_pending",
    "submitted",
    "completed",
    "cancelled",
    "disputed",
    "resolved",
)
OfferStatus = Literal[
    "awaiting_contributor",
    "awaiting_founder",
    "rejected",
    "withdrawn",
    "expired",
    "agreed",
    "funded",
    "cancellation_pending",
    "submitted",
    "completed",
    "cancelled",
    "disputed",
    "resolved",
]
OFFER_STATUS_LABELS: Final[Mapping[OfferStatus, str]] = MappingProxyType(
    {
        "awaiting_contributor": "Waiting for the contributor",
        "awaiting_founder": "Waiting for the founder",
        "rejected": "Declined",
        "withdrawn": "Withdrawn",
        "expired": "Expired",
        "agreed": "Agreed — waiting for Berry",
        "funded": "Berry held — work in progress",
        "cancellation_pending": "Cancelled — waiting for the contributor",
        "submitted": "Work submitted",
        "completed": "Paid",
        "cancelled": "Cancelled",
        "disputed": "In dispute",
        "resolved": "Dispute resolved",
    }
)
OFFER_NEGOTIATING: Final[tuple[OfferStatus, ...]] = ("awaiting_contributor", "awaiting_founder")

#: ``OfferView.closedReason`` as participants see it (administrators see the raw value, which may
#: also be ``blocked`` or ``account_suspended``; participants read those as ``unavailable``).
OfferClosedReason = Literal[
    "rejected_by_founder",
    "rejected_by_contributor",
    "withdrawn",
    "expired",
    "cancelled_by_founder",
    "cancelled_by_contributor",
    "unavailable",
]
OFFER_CLOSED_REASON_LABELS: Final[Mapping[OfferClosedReason, str]] = MappingProxyType(
    {
        "rejected_by_founder": "Declined by the founder",
        "rejected_by_contributor": "Declined by the contributor",
        "withdrawn": "Withdrawn by the founder",
        "expired": "Nobody responded in time",
        "cancelled_by_founder": "Cancelled by the founder",
        "cancelled_by_contributor": "Cancelled by the contributor",
        "unavailable": "This collaboration is no longer available",
    }
)

OfferRoundAction = Literal["offer", "counter", "accept", "reject", "withdraw"]
OFFER_ROUND_ACTION_LABELS: Final[Mapping[OfferRoundAction, str]] = MappingProxyType(
    {
        "offer": "Offered",
        "counter": "Countered",
        "accept": "Accepted",
        "reject": "Declined",
        "withdraw": "Withdrew the offer",
    }
)

OFFER_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "titleMin": 3,
        "titleMax": 120,
        "descriptionMin": 10,
        "descriptionMax": 4000,
        "deliverablesMax": 10,
        "deliverableMin": 2,
        "deliverableMax": 200,
        "messageMax": 500,
        "noteMax": 2000,
        "reasonMax": 1000,
        "amountMin": 1,
        "amountMax": 10_000_000,
    }
)

# --- collaboration.ts: paid trial sprints -----------------------------------------------------
#: Shown wherever sprint terms are written or approved.
SPRINT_PAID_NOTICE: Final = (
    "Trial sprints are always paid. The Berry is held when work starts and released when the "
    "sprint completes."
)
#: 1 Berry = ₹1 = 100 paise: sprint amounts are whole Berry.
MINOR_PER_BERRY: Final = 100

#: ``legacy_*``: an Express-era sprint that started without escrow (nothing held for it).
SprintPaymentStatus = Literal[
    "not_funded", "legacy_unpaid", "legacy_unfunded", "held", "released", "returned", "split",
]
SPRINT_PAYMENT_STATUS_LABELS: Final[Mapping[SprintPaymentStatus, str]] = MappingProxyType(
    {
        "not_funded": "Not funded yet",
        "legacy_unpaid": "Unpaid (older terms)",
        "legacy_unfunded": "Paid outside CoFoundry",
        "held": "Berry held in escrow",
        "released": "Paid to the contributor",
        "returned": "Returned to the founder",
        "split": "Split by CoFoundry",
    }
)

# --- report.ts: skill assessment, evidence strength and the founder's review ------------------
SkillAssessmentStatus = Literal["assessed", "partially_assessed", "not_assessed"]
SKILL_ASSESSMENT_STATUS_LABELS: Final[Mapping[SkillAssessmentStatus, str]] = MappingProxyType(
    {
        "assessed": "Assessed",
        "partially_assessed": "Partially assessed",
        "not_assessed": "Not assessed",
    }
)

EvidenceStrength = Literal["strong", "moderate", "limited", "insufficient"]
EVIDENCE_STRENGTH_LABELS: Final[Mapping[EvidenceStrength, str]] = MappingProxyType(
    {
        "strong": "Strong evidence",
        "moderate": "Moderate evidence",
        "limited": "Limited evidence",
        "insufficient": "Insufficient evidence",
    }
)

REVIEW_VERDICTS: Final = ("agree", "disagree", "unsure")
ReviewVerdict = Literal["agree", "disagree", "unsure"]
REVIEW_VERDICT_LABELS: Final[Mapping[ReviewVerdict, str]] = MappingProxyType(
    {"agree": "Agree", "disagree": "Disagree", "unsure": "Unsure"}
)

ANSWER_CONCERNS: Final = (
    "score_too_high",
    "score_too_low",
    "evidence_misread",
    "transcription_error",
    "question_unfair",
    "other",
)
AnswerConcern = Literal[
    "score_too_high",
    "score_too_low",
    "evidence_misread",
    "transcription_error",
    "question_unfair",
    "other",
]
ANSWER_CONCERN_LABELS: Final[Mapping[AnswerConcern, str]] = MappingProxyType(
    {
        "score_too_high": "Score too high",
        "score_too_low": "Score too low",
        "evidence_misread": "Evidence misread",
        "transcription_error": "Transcription error",
        "question_unfair": "Unfair question",
        "other": "Other",
    }
)

REVIEW_DECISIONS: Final = ("advance", "hold", "decline")
ReviewDecision = Literal["advance", "hold", "decline"]
REVIEW_DECISION_LABELS: Final[Mapping[ReviewDecision, str]] = MappingProxyType(
    {"advance": "Advance", "hold": "Hold", "decline": "Decline"}
)

REVIEW_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "noteMax": 2000,
        "overallNoteMax": 4000,
        "scoreMin": 0,
        "scoreMax": 100,
        "areasMax": 40,
        "flagsMax": 60,
    }
)
