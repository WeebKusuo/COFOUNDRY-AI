"""Profile and consent records, wire projections and request bodies (port of
apps/server/src/profiles/{models,store}.ts, the profile types of packages/shared/src/profile.ts
and the zod schemas of apps/server/src/http/routes/profiles.ts).

Section 14 persistence for profiles and consent. Indexes come from migration 3. Server-owned
fields (userId, revision, evidenceStatus, timestamps) are never taken from request bodies.

Collections: ``candidate_profiles``, ``founder_profiles``, ``consent_records`` (documents keep
the Express shape: ObjectId ``userId``/``targetId``, project subdocuments with ``_id``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from ..core.models import ApiModel, StrictInput, UtcDateTime
from ..shared import INDUSTRY_TAGS, MISSION_TAGS, PROFILE_LIMITS as L
from .schemas import (
    HttpsUrlOrNull,
    JsBool,
    OptionalObjectId,
    Revision,
    SkillIdField,
    distinct,
    enum_of,
    js_int,
    max_items,
    min_items,
    text,
)

EvidenceStatus = Literal["self_reported", "project_linked"]

#: Section 14 purposes plus resume_processing (Phase 4 amendment: resume upload consent).
CONSENT_PURPOSES = ("profile_discovery", "assessment", "brief_access", "resume_processing")
ConsentPurpose = Literal["profile_discovery", "assessment", "brief_access", "resume_processing"]


def consent_active_key(user_id: str, purpose: str, target_id: str) -> str:
    """Storage-internal uniqueness key, present only while the record is active (unset on
    withdrawal). A unique sparse index on it enforces "one active record per
    user/purpose/target" on every MongoDB version without partial-index support."""
    return f"{purpose}:{user_id}:{target_id}"


@dataclass(frozen=True)
class ConsentKey:
    user_id: str
    purpose: ConsentPurpose
    target_id: str


# ------------------------------------------------------------------ records
class SkillEntry(ApiModel):
    skill_id: str
    level: int


class ProjectRecord(ApiModel):
    id: str
    title: str
    description: str
    skill_tags: list[str]
    url: str | None = None
    evidence_status: EvidenceStatus


class CandidateProfileFields(ApiModel):
    headline: str = ""
    bio: str = ""
    skills: list[SkillEntry] = []
    industry_tags: list[str] = []
    mission_tags: list[str] = []
    available_hours_per_week: int | None = None
    commitment_months: int | None = None
    opportunity_types: list[Literal["contributor"]] = []
    projects: list[ProjectRecord] = []
    discovery_enabled: bool = False


class CandidateProfileRecord(CandidateProfileFields):
    user_id: str
    revision: int
    updated_at: UtcDateTime

    def fields(self) -> CandidateProfileFields:
        return CandidateProfileFields.model_validate(
            self.model_dump(exclude={"user_id", "revision", "updated_at"})
        )


class FounderProfileFields(ApiModel):
    bio: str = ""
    company_url: str | None = None


class FounderProfileRecord(FounderProfileFields):
    user_id: str
    revision: int
    updated_at: UtcDateTime


# ------------------------------------------------------------------ wire projections
class CandidateProfileData(ApiModel):
    """GET/PUT /candidate/profile."""

    user_id: str
    revision: int
    headline: str
    bio: str
    skills: list[SkillEntry]
    industry_tags: list[str]
    mission_tags: list[str]
    available_hours_per_week: int | None
    commitment_months: int | None
    opportunity_types: list[str]
    projects: list[ProjectRecord]
    discovery_enabled: bool
    discovery_consent: bool
    updated_at: UtcDateTime | None


class FounderProfileData(ApiModel):
    user_id: str
    revision: int
    bio: str
    company_url: str | None
    updated_at: UtcDateTime | None


class PublicCandidate(ApiModel):
    headline: str
    bio: str
    skills: list[SkillEntry]
    industry_tags: list[str]
    mission_tags: list[str]
    available_hours_per_week: int | None
    commitment_months: int | None
    projects: list[ProjectRecord]


class PublicFounder(ApiModel):
    bio: str
    company_url: str | None


class ProfilePublic(ApiModel):
    """GET /profiles/:userId (Section 18): never email, revision, consent or cohort."""

    user_id: str
    display_name: str
    demo_account: bool
    candidate: PublicCandidate | None
    founder: PublicFounder | None


# ------------------------------------------------------------------ request bodies
class SkillInput(StrictInput):
    skill_id: SkillIdField
    level: js_int(
        L["skillLevelMin"], L["skillLevelMax"], int_message="Level must be a whole number."
    )


class ProjectInput(StrictInput):
    id: OptionalObjectId = None
    title: text(1, L["projectTitleMax"], "Title")
    description: text(L["projectDescriptionMin"], L["projectDescriptionMax"], "Description")
    skill_tags: Annotated[
        list[SkillIdField],
        min_items(L["projectSkillTagsMin"], "Tag at least one skill."),
        max_items(L["projectSkillTagsMax"], f"Tag at most {L['projectSkillTagsMax']} skills."),
        distinct("skill tags"),
    ]
    url: HttpsUrlOrNull


_INDUSTRY = enum_of(INDUSTRY_TAGS, f"Choose from: {', '.join(INDUSTRY_TAGS)}.")
_MISSION = enum_of(MISSION_TAGS, f"Choose from: {', '.join(MISSION_TAGS)}.")
_OPPORTUNITY = enum_of(("contributor",), "Only contributor roles exist in this version.")
_HOURS = f"Use {L['hoursMin']}-{L['hoursMax']} hours."
_MONTHS = f"Use {L['monthsMin']}-{L['monthsMax']} months."


class CandidateProfileBody(StrictInput):
    """PUT /candidate/profile. Discovery requirements (Section 03) are checked by the route
    once the fields themselves are valid, like the zod object-level refinement."""

    expected_revision: Revision
    headline: text(0, L["headlineMax"], "Headline")
    bio: text(0, L["bioMax"], "Bio")
    skills: Annotated[
        list[SkillInput],
        max_items(L["skillsMax"], f"Add at most {L['skillsMax']} skills."),
        distinct("skills", key=lambda s: s.skill_id),
    ]
    industry_tags: Annotated[
        list[_INDUSTRY],
        max_items(L["interestTagsMax"], f"Choose at most {L['interestTagsMax']} industries."),
        distinct("industries"),
    ]
    mission_tags: Annotated[
        list[_MISSION],
        max_items(L["interestTagsMax"], f"Choose at most {L['interestTagsMax']} missions."),
        distinct("missions"),
    ]
    available_hours_per_week: js_int(
        L["hoursMin"], L["hoursMax"], nullable=True, int_message="Use whole hours.",
        min_message=_HOURS, max_message=_HOURS,
    )
    commitment_months: js_int(
        L["monthsMin"], L["monthsMax"], nullable=True, int_message="Use whole months.",
        min_message=_MONTHS, max_message=_MONTHS,
    )
    opportunity_types: Annotated[
        list[_OPPORTUNITY], max_items(1), distinct("opportunity types")
    ]
    projects: Annotated[
        list[ProjectInput], max_items(L["projectsMax"], f"Add at most {L['projectsMax']} projects.")
    ]
    discovery_enabled: JsBool
    discovery_consent: JsBool


class FounderProfileBody(StrictInput):
    expected_revision: Revision
    bio: text(0, L["bioMax"], "Bio")
    company_url: HttpsUrlOrNull
