"""Profile contracts (Sections 03, 14, 18).

Port of ``packages/shared/src/profile.ts``.

Profiles hold self-reported data only. Projects with a syntactically valid HTTPS link are
labelled "project_linked", which never means the link was fetched or checked. The optional
private resume (Phase 4 amendment) lives in resume.py and is never part of any profile
projection.

Only the shapes used by helpers are ported as ``TypedDict``; the request/response payloads
(``CandidateProfileData``, ``CandidateProfileUpdate``, ``FounderProfileData``, ``ProfilePublic``,
...) are API models owned by the profile module.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict

from .constants import IndustryTag, MissionTag, SkillId

__all__ = [
    "PROFILE_LIMITS",
    "PROFILE_DISCLOSURE_POLICY_VERSION",
    "PROFILE_DISCLOSURE_NOTICE",
    "EvidenceStatus",
    "SkillEntry",
    "CandidateProject",
    "DiscoveryRequirement",
    "DiscoveryGapsInput",
    "discovery_requirement_message",
    "discovery_gaps",
    "SKILL_LABELS",
    "INDUSTRY_LABELS",
    "MISSION_LABELS",
    "SKILL_LEVEL_LABELS",
]

PROFILE_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "headlineMax": 160,
        "bioMax": 1000,
        "skillsMax": 12,
        "skillLevelMin": 1,
        "skillLevelMax": 5,
        "hoursMin": 1,
        "hoursMax": 40,
        "monthsMin": 1,
        "monthsMax": 12,
        "interestTagsMax": 5,
        "projectsMax": 5,
        "projectTitleMax": 100,
        "projectDescriptionMin": 50,
        "projectDescriptionMax": 1500,
        "projectSkillTagsMin": 1,
        "projectSkillTagsMax": 8,
    }
)

# Version of the profile-disclosure notice the candidate consents to before discovery.
PROFILE_DISCLOSURE_POLICY_VERSION: Final = "profile-disclosure-v3.0"

PROFILE_DISCLOSURE_NOTICE: Final = (
    "Founders searching in this cohort can see your display name, headline, bio, skills, "
    "availability, interests and projects (including links you add). Your email and account "
    "details are never shown. You can turn discovery off at any time."
)

EvidenceStatus = Literal["self_reported", "project_linked"]


class SkillEntry(TypedDict):
    skillId: SkillId
    level: int


class CandidateProject(TypedDict):
    id: str
    title: str
    description: str
    skillTags: list[SkillId]
    url: str | None
    evidenceStatus: EvidenceStatus


DiscoveryRequirement = Literal[
    "skills",
    "industryTags",
    "missionTags",
    "availableHoursPerWeek",
    "commitmentMonths",
    "opportunityTypes",
    "discoveryConsent",
]

_REQUIREMENT_MESSAGES: Final[Mapping[DiscoveryRequirement, str]] = MappingProxyType(
    {
        "skills": "Add at least one skill.",
        "industryTags": "Choose at least one industry.",
        "missionTags": "Choose at least one mission.",
        "availableHoursPerWeek": "Set your weekly hours.",
        "commitmentMonths": "Set how many months you can commit.",
        "opportunityTypes": "Confirm you are open to contributor roles.",
        "discoveryConsent": "Agree to the profile disclosure notice.",
    }
)


def discovery_requirement_message(requirement: DiscoveryRequirement) -> str:
    return _REQUIREMENT_MESSAGES[requirement]


class DiscoveryGapsInput(TypedDict):
    """The profile fields ``discovery_gaps`` reads (a structural subset of the candidate profile)."""

    skills: Sequence[Any]
    industryTags: Sequence[Any]
    missionTags: Sequence[Any]
    availableHoursPerWeek: int | float | None
    commitmentMonths: int | float | None
    opportunityTypes: Sequence[str]
    discoveryConsent: bool


def discovery_gaps(profile: DiscoveryGapsInput | Mapping[str, Any]) -> list[DiscoveryRequirement]:
    """Section 03: discovery can be enabled only when every non-project field is complete and the
    disclosure consent is granted.

    Projects are optional (missing projects make a provisional score later, never a hidden
    profile). Returns the unmet requirements, empty when ready.
    """
    gaps: list[DiscoveryRequirement] = []
    if len(profile["skills"]) < 1:
        gaps.append("skills")
    if len(profile["industryTags"]) < 1:
        gaps.append("industryTags")
    if len(profile["missionTags"]) < 1:
        gaps.append("missionTags")
    if profile["availableHoursPerWeek"] is None:
        gaps.append("availableHoursPerWeek")
    if profile["commitmentMonths"] is None:
        gaps.append("commitmentMonths")
    if "contributor" not in profile["opportunityTypes"]:
        gaps.append("opportunityTypes")
    if not profile["discoveryConsent"]:
        gaps.append("discoveryConsent")
    return gaps


# Display labels for the canonical tags (Section 03).
SKILL_LABELS: Final[Mapping[SkillId, str]] = MappingProxyType(
    {
        "nodejs": "Node.js",
        "javascript": "JavaScript",
        "typescript": "TypeScript",
        "rest-api": "REST APIs",
        "authentication": "Authentication",
        "mongodb": "MongoDB",
        "sql": "SQL",
        "testing": "Testing",
        "debugging": "Debugging",
        "docker": "Docker",
        "git": "Git",
        "system-design": "System design",
    }
)

INDUSTRY_LABELS: Final[Mapping[IndustryTag, str]] = MappingProxyType(
    {
        "fintech": "Fintech",
        "education": "Education",
        "health": "Health",
        "commerce": "Commerce",
        "climate": "Climate",
        "productivity": "Productivity",
        "developer-tools": "Developer tools",
        "other": "Other",
    }
)

MISSION_LABELS: Final[Mapping[MissionTag, str]] = MappingProxyType(
    {
        "access": "Access",
        "affordability": "Affordability",
        "privacy": "Privacy",
        "sustainability": "Sustainability",
        "automation": "Automation",
        "reliability": "Reliability",
    }
)

# Self-assessed proficiency, 1-5 (Section 03).
SKILL_LEVEL_LABELS: Final[Mapping[int, str]] = MappingProxyType(
    {
        1: "Beginner",
        2: "Working",
        3: "Solid",
        4: "Strong",
        5: "Expert",
    }
)
