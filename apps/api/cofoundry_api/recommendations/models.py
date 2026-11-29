"""Recommendation DTOs and the stored RecommendationBatch record (Sections 04, 05, 15, 17, 19).

Port of the recommendation interfaces in ``packages/shared/src/matching.ts`` and of
``apps/server/src/recommendations/{models,store}.ts``. Wire and document field names are
camelCase (``ApiModel`` aliases); the factor keys ``S``/``A``/``I``/``P`` keep their upper-case
names. Field order follows the TS objects so serialised JSON has the same key order.

Numbers are typed ``int | float`` (smart union) so whole values stay integers, exactly as
``JSON.stringify`` and the Node BSON serializer write them (``100``, not ``100.0``).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field
from pydantic.alias_generators import to_camel

from ..core.models import ApiModel, ObjectIdStr, UtcDateTime
from ..shared.matching import GateCode, MatchGroup

Num = int | float


class MatchComponents(ApiModel):
    #: Weighted skill-gap coverage, 0-100.
    S: Num = Field(alias="S")
    #: Availability, 0-100 (surplus time earns nothing).
    A: Num = Field(alias="A")
    #: Interest overlap, 0-100.
    I: Num = Field(alias="I")  # noqa: E741
    #: Best project's weighted gap coverage, 0-100; None when no projects were supplied.
    P: Num | None = Field(alias="P")


class MatchWeights(ApiModel):
    """Factor weights actually applied (renormalised by 0.80 when P is missing)."""

    S: Num = Field(alias="S")
    A: Num = Field(alias="A")
    I: Num = Field(alias="I")  # noqa: E741
    P: Num | None = Field(alias="P")


class NearMatchDeficit(ApiModel):
    factor: Literal["hours", "months"]
    required: Num
    offered: Num


class SkillMatchDetail(ApiModel):
    """Per-skill explanation of S (gap skills only contribute)."""

    skill_id: str
    required_level: Num
    team_level: Num
    gap: Num
    importance: Num
    mandatory: bool
    #: 0 when the candidate does not list the skill (Section 03: unknown skill = level 0).
    candidate_level: Num
    fit: Num
    #: Share of the S denominator, 0-1 (importance x gap / sum of importance x gap).
    weight_share: Num


class ProjectRelevance(ApiModel):
    project_id: str
    title: str
    #: P for this project, 0-100.
    score: Num
    #: Gap skills the project is tagged with (self-reported tags only).
    matched_gap_skills: list[str]


class RecommendationEntry(ApiModel):
    """One scored candidate as stored in a RecommendationBatch (Section 15)."""

    candidate_user_id: str
    profile_revision: int
    #: Unrounded score; display with two decimals.
    score: Num
    components: MatchComponents
    weights: MatchWeights
    coverage_weight: Num
    provisional: bool
    missing_factors: list[Literal["projectRelevance"]]
    near_match_deficits: list[NearMatchDeficit]
    #: Deterministic template sentences: top three positive contributions, then every deficit.
    reasons: list[str]
    skills: list[SkillMatchDetail]
    projects: list[ProjectRelevance]
    best_project_id: str | None
    group: MatchGroup


class GateCount(ApiModel):
    code: GateCode
    count: int


class MatchExclusions(ApiModel):
    #: Gate-failing candidates; one candidate may fail several gates.
    total_excluded: int
    gates: list[GateCount]


class RecommendationProfile(ApiModel):
    """Privacy-safe profile shown with an entry (ProfilePublic candidate fields only)."""

    display_name: str
    demo_account: bool
    headline: str
    bio: str
    skills: list[dict[str, Any]]
    industry_tags: list[str]
    mission_tags: list[str]
    available_hours_per_week: int | None
    commitment_months: int | None
    projects: list[dict[str, Any]]


class RecommendationEntryView(RecommendationEntry):
    profile: RecommendationProfile


class RecommendationSearchResponse(ApiModel):
    """POST/GET /startups/:id/recommendations (Section 17 search response)."""

    batch_id: str
    brief_id: str
    brief_version: int
    generated_at: str
    expires_at: str
    algorithm_version: str
    recommendations: list[RecommendationEntryView]
    provisional: list[RecommendationEntryView]
    near_matches: list[RecommendationEntryView]
    #: Gate counts from the search; candidates who later became invisible are never reported.
    exclusions: MatchExclusions


class RecommendationBatchRecord(ApiModel):
    """Section 15 RecommendationBatch (collection ``recommendation_batches``).

    Entries are the computed match snapshot (scores, components, explanations and each
    candidate's profileRevision) - never profile text, contact data, resume data or brief
    content. Entries are removed after 24 hours (Section 24) while the batch record stays
    referenceable by id.
    """

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")

    id: ObjectIdStr
    brief_id: ObjectIdStr
    brief_version: int
    founder_user_id: ObjectIdStr
    algorithm_version: str
    generated_at: UtcDateTime
    expires_at: UtcDateTime
    total_excluded: int
    gate_counts: list[GateCount]
    entries: list[RecommendationEntry] = []
    #: Set when the 24-hour retention job removed the personal entries.
    entries_purged_at: UtcDateTime | None = None
    created_at: UtcDateTime | None = None
    updated_at: UtcDateTime | None = None
