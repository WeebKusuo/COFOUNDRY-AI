"""Startup brief contracts (Sections 03, 06, 13, 14, 18).

Port of ``packages/shared/src/brief.ts``.

A brief moves draft -> open -> closed. Only its founder edits a draft; publishing validates
every required field and snapshots the draft as version 1. Published briefs are immutable —
changing terms means cloning into a new draft. Problem and solution are the confidential "full
idea": they are never part of the teaser projection.

Ported as ``TypedDict``: the draft fields and compensation shapes the helpers operate on. The
projections (``StartupBriefData``, ``BriefOwnerSummary``, ``BriefPreview``, ``BriefView``) and
request bodies are API models owned by the briefs module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict

from ._jscompat import format_en_in, is_safe_integer, js_number_to_string
from .constants import CURRENCY, IndustryTag, MissionTag, SkillId

__all__ = [
    "BRIEF_STATUSES",
    "BriefStatus",
    "BRIEF_LIMITS",
    "TRIAL_CAP_HOURS",
    "COMPENSATION_TYPES",
    "CompensationType",
    "COMPENSATION_TYPE_LABELS",
    "IP_POLICY_NOTICE",
    "NO_MONETARY_PAYMENT_NOTICE",
    "EXTERNAL_PAYMENT_NOTICE",
    "CONFIDENTIALITY_NOTICE",
    "CompensationDraft",
    "PaidTerms",
    "CreditReferenceTerms",
    "UnpaidTerms",
    "CompensationTerms",
    "DEFAULT_COMPENSATION",
    "TeamSkill",
    "RequiredSkill",
    "BriefDraftFields",
    "BRIEF_WRITABLE_FIELDS",
    "BriefPublishGap",
    "empty_brief_draft",
    "to_compensation_terms",
    "compensation_draft_from_terms",
    "team_level_for",
    "has_skill_gap",
    "brief_publish_gaps",
    "NO_SKILL_GAP_MESSAGE",
    "format_inr",
    "compensation_summary",
]

BRIEF_STATUSES: Final = ("draft", "open", "closed")
BriefStatus = Literal["draft", "open", "closed"]

BRIEF_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "titleMax": 100,
        "teaserMin": 50,
        "teaserMax": 500,
        "problemMin": 50,
        "problemMax": 3000,
        "solutionMin": 50,
        "solutionMax": 3000,
        "interestTagsMin": 1,
        "interestTagsMax": 5,
        "requiredSkillsMin": 1,
        "requiredSkillsMax": 8,
        "requiredLevelMin": 1,
        "requiredLevelMax": 5,
        "importanceMin": 1,
        "importanceMax": 5,
        "teamLevelMin": 0,
        "teamLevelMax": 5,
        "hoursMin": 1,
        "hoursMax": 40,
        "monthsMin": 1,
        "monthsMax": 12,
        "closeReasonMax": 500,
        "paymentDueDaysMin": 1,
        "paymentDueDaysMax": 30,
        "methodNoteMax": 300,
        "benefitDescriptionMin": 20,
        "benefitDescriptionMax": 500,
    }
)

# Section 13: the trial cap is a policy constant, not founder-adjustable.
TRIAL_CAP_HOURS: Final = 10

COMPENSATION_TYPES: Final = ("paid", "credit_reference", "unpaid")
CompensationType = Literal["paid", "credit_reference", "unpaid"]

COMPENSATION_TYPE_LABELS: Final[Mapping[CompensationType, str]] = MappingProxyType(
    {
        "paid": "Paid",
        "credit_reference": "Credit or reference",
        "unpaid": "Unpaid",
    }
)

# Section 13: fixed creator-owned IP default (ipPolicyVersion creator-owned-v3.0).
IP_POLICY_NOTICE: Final = (
    "You retain ownership of what you create. The founder may evaluate the submission but has no "
    "permission from this platform to use it in production. Any transfer, production licence or "
    "different arrangement must be agreed separately in writing."
)

# Section 13: shown for credit/reference and unpaid terms.
NO_MONETARY_PAYMENT_NOTICE: Final = "No monetary payment promised"

# How work agreed on CoFoundry is paid: offers and trial sprints through Berry escrow. Only other
# payments for the role that the founder arranges directly (e.g. the long-term role terms of a
# brief) are recorded without being processed or verified. The name is kept for compatibility.
EXTERNAL_PAYMENT_NOTICE: Final = (
    "Agreed work (offers) and trial sprints are paid in Berry through CoFoundry escrow: the "
    "founder’s Berry is held before the work starts and released when the work is accepted. "
    "1 Berry = ₹1. Any other payment for this role that you agree directly with the founder is "
    "not processed or verified by CoFoundry."
)

# Section 06: the full-brief acknowledgement (conf-v3.0). Used when access grants arrive.
CONFIDENTIALITY_NOTICE: Final = (
    "This acknowledgement is not a signed NDA. Do not disclose secrets; arrange any legal "
    "agreement separately."
)


class CompensationDraft(TypedDict):
    """Compensation as stored on a draft.

    Paid is preselected, but every paid detail must be completed explicitly before publication;
    fields that do not belong to the chosen type are cleared on publish so the published record
    is unambiguous.
    """

    type: CompensationType
    amountMinor: int | None
    paymentDueDays: int | None
    methodNote: str
    benefitDescription: str


class PaidTerms(TypedDict):
    type: Literal["paid"]
    amountMinor: int
    currency: Literal["INR"]
    payer: Literal["founder"]
    paymentDueDays: int
    methodNote: str


class CreditReferenceTerms(TypedDict):
    type: Literal["credit_reference"]
    benefitDescription: str


class UnpaidTerms(TypedDict):
    type: Literal["unpaid"]


#: Complete, validated terms (published briefs; later request/sprint snapshots).
CompensationTerms = PaidTerms | CreditReferenceTerms | UnpaidTerms

DEFAULT_COMPENSATION: Final[Mapping[str, Any]] = MappingProxyType(
    {
        "type": "paid",
        "amountMinor": None,
        "paymentDueDays": None,
        "methodNote": "",
        "benefitDescription": "",
    }
)


class TeamSkill(TypedDict):
    skillId: SkillId
    #: Founder-declared coverage 0-5; not computed from teammates. Missing skill = 0.
    level: int


class RequiredSkill(TypedDict):
    skillId: SkillId
    level: int
    importance: int
    mandatory: bool


class BriefDraftFields(TypedDict):
    """Writable draft fields (PATCH changes / POST create). Server fields are never accepted."""

    title: str
    teaser: str
    problem: str
    solution: str
    industryTags: list[IndustryTag]
    missionTags: list[MissionTag]
    teamSkills: list[TeamSkill]
    requiredSkills: list[RequiredSkill]
    hoursRequiredPerWeek: int | None
    commitmentMonths: int | None
    mandatoryAvailability: bool
    mandatoryCommitment: bool
    compensation: CompensationDraft


BRIEF_WRITABLE_FIELDS: Final = (
    "title",
    "teaser",
    "problem",
    "solution",
    "industryTags",
    "missionTags",
    "teamSkills",
    "requiredSkills",
    "hoursRequiredPerWeek",
    "commitmentMonths",
    "mandatoryAvailability",
    "mandatoryCommitment",
    "compensation",
)


class BriefPublishGap(TypedDict):
    """Field path (relative to the brief) -> message, for one unmet publish requirement."""

    field: str
    message: str


def empty_brief_draft(title: str = "") -> BriefDraftFields:
    """Empty draft content for a new brief (title is the only required create field)."""
    return {
        "title": title,
        "teaser": "",
        "problem": "",
        "solution": "",
        "industryTags": [],
        "missionTags": [],
        "teamSkills": [],
        "requiredSkills": [],
        "hoursRequiredPerWeek": None,
        "commitmentMonths": None,
        "mandatoryAvailability": False,
        "mandatoryCommitment": False,
        "compensation": dict(DEFAULT_COMPENSATION),  # type: ignore[typeddict-item]
    }


def _chars(value: str) -> int:
    # Array.from(value).length: code points.
    return len(value)


def to_compensation_terms(c: CompensationDraft | Mapping[str, Any]) -> CompensationTerms | None:
    """Validated compensation terms, or None when the draft is incomplete for its type."""
    return None if len(_compensation_gaps(c)) > 0 else _normalized_compensation(c)


def _normalized_compensation(c: Mapping[str, Any]) -> CompensationTerms:
    kind = c["type"]
    if kind == "paid":
        return {
            "type": "paid",
            "amountMinor": c["amountMinor"] if c["amountMinor"] is not None else 0,
            "currency": CURRENCY,
            "payer": "founder",
            "paymentDueDays": c["paymentDueDays"] if c["paymentDueDays"] is not None else 0,
            "methodNote": c["methodNote"],
        }
    if kind == "credit_reference":
        return {"type": "credit_reference", "benefitDescription": c["benefitDescription"]}
    if kind == "unpaid":
        return {"type": "unpaid"}
    # The TS switch is exhaustive over CompensationType and falls through to undefined.
    return None  # type: ignore[return-value]


def compensation_draft_from_terms(t: CompensationTerms | Mapping[str, Any]) -> CompensationDraft:
    """The stored draft shape of validated terms: irrelevant fields cleared."""
    paid = t["type"] == "paid"
    return {
        "type": t["type"],
        "amountMinor": t["amountMinor"] if paid else None,  # type: ignore[typeddict-item]
        "paymentDueDays": t["paymentDueDays"] if paid else None,  # type: ignore[typeddict-item]
        "methodNote": t["methodNote"] if paid else "",  # type: ignore[typeddict-item]
        "benefitDescription": (
            t["benefitDescription"] if t["type"] == "credit_reference" else ""  # type: ignore[typeddict-item]
        ),
    }


def _compensation_gaps(c: Mapping[str, Any]) -> list[BriefPublishGap]:
    lim = BRIEF_LIMITS
    gaps: list[BriefPublishGap] = []
    if c["type"] == "paid":
        amount = c["amountMinor"]
        if amount is None or not is_safe_integer(amount) or amount < 1:
            gaps.append({"field": "compensation.amountMinor", "message": "Enter the amount in INR."})
        due = c["paymentDueDays"]
        if due is None or due < lim["paymentDueDaysMin"] or due > lim["paymentDueDaysMax"]:
            gaps.append(
                {
                    "field": "compensation.paymentDueDays",
                    "message": (
                        f"Set payment due {lim['paymentDueDaysMin']}-{lim['paymentDueDaysMax']} "
                        "days after submission."
                    ),
                }
            )
        note = _chars(c["methodNote"])
        if note < 1 or note > lim["methodNoteMax"]:
            gaps.append({"field": "compensation.methodNote", "message": "Describe how you will pay."})
    elif c["type"] == "credit_reference":
        n = _chars(c["benefitDescription"])
        if n < lim["benefitDescriptionMin"] or n > lim["benefitDescriptionMax"]:
            gaps.append(
                {
                    "field": "compensation.benefitDescription",
                    "message": (
                        "Describe the credit or reference in "
                        f"{lim['benefitDescriptionMin']}-{lim['benefitDescriptionMax']} characters."
                    ),
                }
            )
    return gaps


def team_level_for(team_skills: Sequence[TeamSkill | Mapping[str, Any]], skill_id: str) -> int:
    """Section 03: team coverage for a skill; a missing entry means level 0."""
    for s in team_skills:
        if s["skillId"] == skill_id:
            level = s["level"]
            return level if level is not None else 0
    return 0


def has_skill_gap(brief: BriefDraftFields | Mapping[str, Any]) -> bool:
    """Section 03: at least one required skill must exceed the team's declared coverage."""
    return any(
        r["level"] > team_level_for(brief["teamSkills"], r["skillId"])
        for r in brief["requiredSkills"]
    )


def brief_publish_gaps(brief: BriefDraftFields | Mapping[str, Any]) -> list[BriefPublishGap]:
    """Publish validator (Sections 03, 06, 13).

    Returns every unmet requirement except the skill gap, which is reported separately as
    NO_SKILL_GAP once everything else is complete.
    """
    lim = BRIEF_LIMITS
    gaps: list[BriefPublishGap] = []

    def check_range(field: str, value: str, minimum: int, maximum: int) -> None:
        n = _chars(value)
        if n < minimum or n > maximum:
            gaps.append(
                {
                    "field": field,
                    # Only the maximum is locale-formatted (en-IN), exactly as in the TS source.
                    "message": f"Use {js_number_to_string(minimum)}-{format_en_in(maximum)} characters.",
                }
            )

    if _chars(brief["title"]) < 1 or _chars(brief["title"]) > lim["titleMax"]:
        gaps.append({"field": "title", "message": "Add a title."})
    check_range("teaser", brief["teaser"], lim["teaserMin"], lim["teaserMax"])
    check_range("problem", brief["problem"], lim["problemMin"], lim["problemMax"])
    check_range("solution", brief["solution"], lim["solutionMin"], lim["solutionMax"])
    if len(brief["industryTags"]) < lim["interestTagsMin"]:
        gaps.append({"field": "industryTags", "message": "Choose at least one industry."})
    if len(brief["missionTags"]) < lim["interestTagsMin"]:
        gaps.append({"field": "missionTags", "message": "Choose at least one mission."})
    if len(brief["requiredSkills"]) < lim["requiredSkillsMin"]:
        gaps.append({"field": "requiredSkills", "message": "Add at least one required skill."})
    if brief["hoursRequiredPerWeek"] is None:
        gaps.append({"field": "hoursRequiredPerWeek", "message": "Set the weekly hours you need."})
    if brief["commitmentMonths"] is None:
        gaps.append({"field": "commitmentMonths", "message": "Set the commitment in months."})
    gaps.extend(_compensation_gaps(brief["compensation"]))
    return gaps


NO_SKILL_GAP_MESSAGE: Final = "At least one required skill must be above your team’s current level."


def format_inr(amount_minor: int | float) -> str:
    """Display amount for integer minor units (INR paise), e.g. ``200000 -> "₹2,000"``.

    Port of ``toLocaleString('en-IN', {minimumFractionDigits: 0|2, maximumFractionDigits: 2})``:
    Indian digit grouping and half-away-from-zero rounding of the shortest decimal.
    """
    rupees = float(amount_minor) / 100
    whole = rupees.is_integer()
    return "₹" + format_en_in(rupees, 0 if whole else 2, 2)


def compensation_summary(terms: CompensationTerms | Mapping[str, Any]) -> str:
    """Human-readable one-line summary of terms, e.g. for previews and cards. It describes the
    terms as stated and never says where a payment happens: trial sprints and offers are paid
    through Berry escrow (``EXTERNAL_PAYMENT_NOTICE``), with ``paymentDueDays`` informational."""
    kind = terms["type"]
    if kind == "paid":
        return (
            f"Paid · {format_inr(terms['amountMinor'])} within "  # type: ignore[typeddict-item]
            f"{js_number_to_string(terms['paymentDueDays'])} days of submission"  # type: ignore[typeddict-item]
        )
    if kind == "credit_reference":
        return f"Credit or reference · {NO_MONETARY_PAYMENT_NOTICE}"
    if kind == "unpaid":
        return f"Unpaid · {NO_MONETARY_PAYMENT_NOTICE}"
    return None  # type: ignore[return-value]  # TS exhaustive switch falls through to undefined
