"""Startup brief records, projections and request bodies (port of
apps/server/src/briefs/{models,store}.ts, the brief projections of packages/shared/src/brief.ts
and the zod schemas of apps/server/src/http/routes/briefs.ts).

Section 14 StartupBrief (collection ``startup_briefs``, indexes from migration 4). Role,
opportunity, work mode and IP policy are server constants; version, transitionRevision, status
and timestamps are server-owned and never taken from request bodies.

Note: the ``compensation`` field supports paid, credit/reference and unpaid terms exactly as in
the TS contract (product changes to compensation come in a later step).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import model_validator

from ..core.models import ApiModel, StrictInput, UtcDateTime
from ..profiles.schemas import (
    JsBool,
    Revision,
    SAFE_INTEGER_MAX,
    SkillIdField,
    distinct,
    enum_of,
    int_range,
    js_int,
    max_items,
    text,
)
from ..shared import (
    BRIEF_LIMITS as L,
    COMPENSATION_TYPES,
    INDUSTRY_TAGS,
    MISSION_TAGS,
    OPPORTUNITY_TYPE,
    ROLE_KEY,
    SKILL_IDS,
    VERSIONS,
    WORK_MODE,
)

BriefStatus = Literal["draft", "open", "closed"]

#: Server constants written on every new brief (Section 14).
BRIEF_CONSTANTS: dict[str, str] = {
    "roleKey": ROLE_KEY,
    "opportunityType": OPPORTUNITY_TYPE,
    "workMode": WORK_MODE,
    "ipPolicyVersion": VERSIONS["ipPolicy"],
}


# ------------------------------------------------------------------ records
class TeamSkill(ApiModel):
    skill_id: str
    #: Founder-declared coverage 0-5; not computed from teammates. Missing skill = 0.
    level: int


class RequiredSkill(ApiModel):
    skill_id: str
    level: int
    importance: int
    mandatory: bool


class CompensationDraft(ApiModel):
    type: Literal["paid", "credit_reference", "unpaid"] = "paid"
    amount_minor: int | None = None
    payment_due_days: int | None = None
    method_note: str = ""
    benefit_description: str = ""


class BriefDraftFields(ApiModel):
    """Writable draft fields (Section 14 minus server fields)."""

    title: str
    teaser: str = ""
    problem: str = ""
    solution: str = ""
    industry_tags: list[str] = []
    mission_tags: list[str] = []
    team_skills: list[TeamSkill] = []
    required_skills: list[RequiredSkill] = []
    hours_required_per_week: int | None = None
    commitment_months: int | None = None
    mandatory_availability: bool = False
    mandatory_commitment: bool = False
    compensation: CompensationDraft = CompensationDraft()

    def as_shared(self) -> dict[str, Any]:
        """camelCase mapping for the shared helpers (brief_publish_gaps, has_skill_gap...)."""
        return self.model_dump(by_alias=True, include=set(BriefDraftFields.model_fields))


CONTENT_FIELDS = tuple(BriefDraftFields.model_fields)


class BriefRecord(BriefDraftFields):
    id: str
    founder_user_id: str
    status: BriefStatus
    #: Draft: 0, +1 per edit. Published: 1 (snapshot reset).
    version: int
    #: Incremented by every status transition; later relationship writes guard on it.
    transition_revision: int = 0
    published_at: UtcDateTime | None = None
    closed_at: UtcDateTime | None = None
    #: The reason accepted by POST /startups/:id/close (0-500 chars).
    close_reason: str | None = None
    cloned_from_id: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime

    def content(self) -> BriefDraftFields:
        """Content fields copied by clone (everything a founder wrote)."""
        return BriefDraftFields.model_validate(self.model_dump(include=set(CONTENT_FIELDS)))


# ------------------------------------------------------------------ projections
class StartupBriefData(ApiModel):
    """The owner's full brief."""

    id: str
    status: BriefStatus
    version: int
    role_key: str
    opportunity_type: str
    work_mode: str
    ip_policy_version: str
    title: str
    teaser: str
    problem: str
    solution: str
    industry_tags: list[str]
    mission_tags: list[str]
    team_skills: list[TeamSkill]
    required_skills: list[RequiredSkill]
    hours_required_per_week: int | None
    commitment_months: int | None
    mandatory_availability: bool
    mandatory_commitment: bool
    compensation: CompensationDraft
    published_at: UtcDateTime | None
    closed_at: UtcDateTime | None
    close_reason: str | None
    cloned_from_id: str | None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class BriefOwnerSummary(ApiModel):
    id: str
    status: BriefStatus
    version: int
    title: str
    teaser: str
    published_at: UtcDateTime | None
    closed_at: UtcDateTime | None
    cloned_from_id: str | None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class PreviewFounder(ApiModel):
    display_name: str
    demo_account: bool
    company_url: str | None
    #: "Completed trials": completed sprint records irrespective of outcome (Section 13).
    completed_sprint_count: int


class BriefPreview(ApiModel):
    """Section 06 teaser projection: never problem, solution, team skills or owner ids."""

    id: str
    status: BriefStatus
    version: int
    title: str
    teaser: str
    role_key: str
    opportunity_type: str
    work_mode: str
    required_skills: list[RequiredSkill]
    hours_required_per_week: int | None
    commitment_months: int | None
    #: Validated terms, or null while a draft's terms are incomplete.
    compensation: dict[str, Any] | None
    ip_policy_version: str
    trial_cap_hours: int
    founder: PreviewFounder
    published_at: UtcDateTime | None


class OwnerBriefView(ApiModel):
    access: Literal["owner"] = "owner"
    brief: StartupBriefData
    preview: BriefPreview


class PreviewBriefView(ApiModel):
    access: Literal["preview"] = "preview"
    preview: BriefPreview


BriefView = OwnerBriefView | PreviewBriefView


# ------------------------------------------------------------------ request bodies
def _tags(values, label: str):
    return Annotated[
        list[enum_of(values, f"Choose from: {', '.join(values)}.")],
        max_items(L["interestTagsMax"], f"Choose at most {L['interestTagsMax']} {label}."),
        distinct(label),
    ]


def _level(minimum: int, maximum: int):
    return js_int(
        minimum, maximum, type_message="Choose a level.", int_message="Use a whole number.",
        min_message=f"Use {minimum}-{maximum}.", max_message=f"Use {minimum}-{maximum}.",
    )


class TeamSkillInput(StrictInput):
    skill_id: SkillIdField
    level: _level(L["teamLevelMin"], L["teamLevelMax"])


class RequiredSkillInput(StrictInput):
    skill_id: SkillIdField
    level: _level(L["requiredLevelMin"], L["requiredLevelMax"])
    importance: _level(L["importanceMin"], L["importanceMax"])
    mandatory: JsBool


class CompensationInput(StrictInput):
    """Draft compensation: complete-for-type is checked at publish, not while drafting."""

    type: enum_of(COMPENSATION_TYPES, "Choose paid, credit_reference or unpaid.")
    amount_minor: js_int(
        1, SAFE_INTEGER_MAX, nullable=True, type_message="Enter the amount in paise.",
        int_message="Amounts are whole paise.", min_message="Amount must be at least ₹0.01.",
    )
    payment_due_days: int_range(L["paymentDueDaysMin"], L["paymentDueDaysMax"], "days",
                                nullable=True)
    method_note: text(0, L["methodNoteMax"], "Payment method")
    benefit_description: text(0, L["benefitDescriptionMax"], "Benefit description")


_TeamSkills = Annotated[
    list[TeamSkillInput], max_items(len(SKILL_IDS)),
    distinct("team skills", key=lambda s: s.skill_id),
]
_RequiredSkills = Annotated[
    list[RequiredSkillInput],
    max_items(L["requiredSkillsMax"], f"Add at most {L['requiredSkillsMax']} required skills."),
    distinct("required skills", key=lambda s: s.skill_id),
]
_Title = text(1, L["titleMax"], "Title")


class _DraftFieldsInput(StrictInput):
    """Every writable draft field, each optional (absent = unchanged/default; an explicit null
    is only accepted where the field itself is nullable)."""

    teaser: text(0, L["teaserMax"], "Teaser") = None  # type: ignore[assignment]
    problem: text(0, L["problemMax"], "Problem") = None  # type: ignore[assignment]
    solution: text(0, L["solutionMax"], "Solution") = None  # type: ignore[assignment]
    industry_tags: _tags(INDUSTRY_TAGS, "industries") = None  # type: ignore[assignment]
    mission_tags: _tags(MISSION_TAGS, "missions") = None  # type: ignore[assignment]
    team_skills: _TeamSkills = None  # type: ignore[assignment]
    required_skills: _RequiredSkills = None  # type: ignore[assignment]
    hours_required_per_week: int_range(L["hoursMin"], L["hoursMax"], "hours", nullable=True) = None
    commitment_months: int_range(L["monthsMin"], L["monthsMax"], "months", nullable=True) = None
    mandatory_availability: JsBool = None  # type: ignore[assignment]
    mandatory_commitment: JsBool = None  # type: ignore[assignment]
    compensation: CompensationInput = None  # type: ignore[assignment]

    def provided(self) -> dict[str, Any]:
        """Only the fields the client sent, as wire/document (camelCase) values."""
        return self.model_dump(by_alias=True, exclude_unset=True, mode="json")


class CreateBriefBody(_DraftFieldsInput):
    title: _Title


class BriefChanges(_DraftFieldsInput):
    title: _Title = None  # type: ignore[assignment]

    @model_validator(mode="after")
    def _at_least_one(self):
        if not self.model_fields_set:
            raise ValueError("Change at least one field.")
        return self


class PatchBriefBody(StrictInput):
    expected_version: Revision
    changes: BriefChanges


class PublishBody(StrictInput):
    expected_version: Revision


class CloseBody(StrictInput):
    reason: text(0, L["closeReasonMax"], "Reason")


class EmptyBody(StrictInput):
    pass
