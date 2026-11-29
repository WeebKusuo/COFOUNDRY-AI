"""Profile rules (Sections 03, 06, 14, 18) — port of apps/server/src/profiles/service.ts.

Profile and consent live in separate collections and are written in an order that keeps the
privacy invariant "discoverable => active disclosure consent" true after every single write:
consent is granted before a profile is made discoverable, and withdrawn only after the profile
write (which the validator forces to discovery off) has succeeded. A failure between the two
writes therefore never exposes a profile without consent, and repeating the request completes
it. No multi-document transaction is needed for this; transactions are used where two users'
records change together (later phases).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime

from ..auth.models import UserRecord
from ..auth.store import IdentityStore
from ..core.errors import AppError
from ..core.models import new_id, utcnow
from ..shared import PROFILE_DISCLOSURE_POLICY_VERSION, discovery_gaps
from .models import (
    CandidateProfileBody,
    CandidateProfileData,
    CandidateProfileFields,
    CandidateProfileRecord,
    ConsentKey,
    FounderProfileBody,
    FounderProfileData,
    FounderProfileFields,
    FounderProfileRecord,
    ProfilePublic,
    ProjectRecord,
    PublicCandidate,
    PublicFounder,
    SkillEntry,
)
from .store import ProfileStore


def _conflict() -> AppError:
    return AppError(
        "VERSION_CONFLICT",
        "Your profile changed since you opened it. Reload to see the latest version.",
    )


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def discovery_key(user_id: str) -> ConsentKey:
    # The consent covers disclosing this user's own profile, so the user is the target.
    return ConsentKey(user_id=user_id, purpose="profile_discovery", target_id=user_id)


def gaps_input(record: CandidateProfileRecord | CandidateProfileFields, consent: bool) -> dict:
    return {
        "skills": record.skills,
        "industryTags": record.industry_tags,
        "missionTags": record.mission_tags,
        "availableHoursPerWeek": record.available_hours_per_week,
        "commitmentMonths": record.commitment_months,
        "opportunityTypes": record.opportunity_types,
        "discoveryConsent": consent,
    }


class ProfileService:
    def __init__(
        self,
        profiles: ProfileStore,
        identity: IdentityStore,
        now: Callable[[], datetime] = utcnow,
    ):
        self.profiles = profiles
        self.identity = identity
        self._now = now
        self._is_blocked: Callable[[str, str], Awaitable[bool]] = _never_blocked

    def attach_blocks(self, is_blocked: Callable[[str, str], Awaitable[bool]]) -> None:
        """Phase 14: a block in either direction hides current profiles (Sections 18, 21)."""
        self._is_blocked = is_blocked

    async def _to_candidate_data(
        self, user_id: str, record: CandidateProfileRecord | None
    ) -> CandidateProfileData:
        consent = await self.profiles.has_active_consent(discovery_key(user_id))
        if record is None:
            return CandidateProfileData(
                user_id=user_id, revision=0, headline="", bio="", skills=[], industry_tags=[],
                mission_tags=[], available_hours_per_week=None, commitment_months=None,
                opportunity_types=[], projects=[], discovery_enabled=False,
                discovery_consent=consent, updated_at=None,
            )
        return CandidateProfileData(
            user_id=user_id,
            revision=record.revision,
            headline=record.headline,
            bio=record.bio,
            skills=record.skills,
            industry_tags=record.industry_tags,
            mission_tags=record.mission_tags,
            available_hours_per_week=record.available_hours_per_week,
            commitment_months=record.commitment_months,
            opportunity_types=list(record.opportunity_types),
            projects=record.projects,
            # Defence in depth: never report discoverable without an active consent record.
            discovery_enabled=record.discovery_enabled and consent,
            discovery_consent=consent,
            updated_at=record.updated_at,
        )

    async def get_candidate(self, user: UserRecord) -> CandidateProfileData:
        return await self._to_candidate_data(user.id, await self.profiles.find_candidate(user.id))

    async def update_candidate(
        self, user: UserRecord, body: CandidateProfileBody
    ) -> CandidateProfileData:
        current = await self.profiles.find_candidate(user.id)
        if (current.revision if current else 0) != body.expected_revision:
            raise _conflict()

        # Project ids are server-generated; a supplied id must name one of this profile's projects.
        existing_ids = {p.id for p in current.projects} if current else set()
        field_errors: dict[str, list[str]] = {}
        projects: list[ProjectRecord] = []
        for i, p in enumerate(body.projects):
            if p.id is not None and p.id not in existing_ids:
                field_errors[f"body.projects.{i}.id"] = ["Unknown project."]
            projects.append(
                ProjectRecord(
                    id=p.id or new_id(),
                    title=p.title,
                    description=p.description,
                    skill_tags=list(p.skill_tags),
                    url=p.url,
                    # Derived: a syntactically valid HTTPS link — never means fetched or verified.
                    evidence_status="project_linked" if p.url else "self_reported",
                )
            )
        if field_errors:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=field_errors)

        fields = CandidateProfileFields(
            headline=body.headline,
            bio=body.bio,
            skills=[SkillEntry(skill_id=s.skill_id, level=s.level) for s in body.skills],
            industry_tags=list(body.industry_tags),
            mission_tags=list(body.mission_tags),
            available_hours_per_week=body.available_hours_per_week,
            commitment_months=body.commitment_months,
            opportunity_types=list(body.opportunity_types),  # type: ignore[arg-type]
            projects=projects,
            discovery_enabled=body.discovery_enabled,
        )

        key = discovery_key(user.id)
        at = self._now()
        # Order matters — see the module comment.
        if body.discovery_consent and body.discovery_enabled:
            await self.profiles.grant_consent(key, PROFILE_DISCLOSURE_POLICY_VERSION, at)
        saved = await self.profiles.save_candidate(user.id, body.expected_revision, fields)
        if saved == "conflict":
            raise _conflict()
        if body.discovery_consent and not body.discovery_enabled:
            await self.profiles.grant_consent(key, PROFILE_DISCLOSURE_POLICY_VERSION, at)
        if not body.discovery_consent:
            await self.profiles.withdraw_consent(key, at)
        return await self._to_candidate_data(user.id, saved)  # type: ignore[arg-type]

    @staticmethod
    def _to_founder_data(user_id: str, record: FounderProfileRecord | None) -> FounderProfileData:
        if record is None:
            return FounderProfileData(
                user_id=user_id, revision=0, bio="", company_url=None, updated_at=None
            )
        return FounderProfileData(
            user_id=user_id, revision=record.revision, bio=record.bio,
            company_url=record.company_url, updated_at=record.updated_at,
        )

    async def get_founder(self, user: UserRecord) -> FounderProfileData:
        return self._to_founder_data(user.id, await self.profiles.find_founder(user.id))

    async def update_founder(self, user: UserRecord, body: FounderProfileBody) -> FounderProfileData:
        saved = await self.profiles.save_founder(
            user.id, body.expected_revision,
            FounderProfileFields(bio=body.bio, company_url=body.company_url),
        )
        if saved == "conflict":
            raise _conflict()
        return self._to_founder_data(user.id, saved)  # type: ignore[arg-type]

    async def get_public(self, viewer: UserRecord, target_user_id: str) -> ProfilePublic:
        """GET /profiles/:userId (Section 18). Visible only when:

        - it is the viewer's own profile, or
        - the target is an active candidate in the viewer's cohort whose profile is
          discoverable with an active disclosure consent.

        Everything else — unknown, private, suspended, other-cohort or founder profiles — is
        404, so existence is never confirmed. A block in either direction also hides it.
        """
        target = (
            viewer if target_user_id == viewer.id
            else await self.identity.find_user_by_id(target_user_id)
        )
        if target is None or target.status != "active":
            raise _not_found()
        is_self = target.id == viewer.id
        if not is_self and target.cohort_id != viewer.cohort_id:
            raise _not_found()
        if not is_self and await self._is_blocked(viewer.id, target.id):
            raise _not_found()

        candidate: PublicCandidate | None = None
        if "candidate" in target.roles:
            record = await self.profiles.find_candidate(target.id)
            discoverable = (
                record is not None
                and record.discovery_enabled
                and await self.profiles.has_active_consent(discovery_key(target.id))
            )
            if record is not None and (is_self or discoverable):
                candidate = PublicCandidate(
                    headline=record.headline,
                    bio=record.bio,
                    skills=record.skills,
                    industry_tags=record.industry_tags,
                    mission_tags=record.mission_tags,
                    available_hours_per_week=record.available_hours_per_week,
                    commitment_months=record.commitment_months,
                    projects=record.projects,
                )

        founder: PublicFounder | None = None
        if is_self and "founder" in target.roles:
            frecord = await self.profiles.find_founder(target.id)
            if frecord is not None:
                founder = PublicFounder(bio=frecord.bio, company_url=frecord.company_url)

        if not is_self and candidate is None:
            raise _not_found()
        return ProfilePublic(
            user_id=target.id,
            display_name=target.display_name,
            demo_account=target.account_mode == "demo",
            candidate=candidate,
            founder=founder,
        )

    async def summaries(self, user: UserRecord) -> list[dict]:
        """GET /me profile summaries: one entry per held role that has a saved profile."""
        out: list[dict] = []
        if "founder" in user.roles:
            founder = await self.profiles.find_founder(user.id)
            if founder is not None:
                out.append({"role": "founder", "revision": founder.revision, "complete": True})
        if "candidate" in user.roles:
            record = await self.profiles.find_candidate(user.id)
            if record is not None:
                gaps = discovery_gaps(gaps_input(record, True))
                out.append(
                    {"role": "candidate", "revision": record.revision, "complete": len(gaps) == 0}
                )
        return out


async def _never_blocked(_a: str, _b: str) -> bool:
    return False
