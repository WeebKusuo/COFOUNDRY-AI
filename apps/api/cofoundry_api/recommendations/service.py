"""Recommendation batches (Sections 04-06, 15, 19, 25).

Port of ``apps/server/src/recommendations/service.ts``.

* Searches run on the founder's own OPEN brief, over active, discoverable, consenting candidates
  of the founder's cohort (never the founder, never blocked), loaded with bulk queries. The pure
  engine scores them; the batch stores only computed results and each candidate's
  profileRevision, and expires after 15 minutes.
* Every read re-checks visibility first and silently withholds candidates who became hidden,
  inactive, blocked or non-consenting (without refilling or revealing them). If any remaining
  candidate's profile revision changed, or the batch expired, or the brief is no longer the open
  version searched, the batch is stale: 409 STALE_RECOMMENDATION. Withheld candidates are not
  counted or marked in the response.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ..auth.models import UserRecord
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import iso, utcnow
from ..core.pagination import PageRequest
from ..safety.blocks import NO_BLOCKS_YET, BlockPolicy
from ..shared.matching import (
    DISCOVERY_POOL_MAX,
    MATCH_ALGORITHM_VERSION,
    RECOMMENDATION_ENTRY_RETENTION_MS,
    RECOMMENDATION_TTL_MS,
)
from .matching import (
    MatchBrief,
    MatchBriefError,
    MatchCandidate,
    evaluate_candidate,
    match_candidates,
    prepare_brief,
)
from .models import (
    MatchExclusions,
    RecommendationBatchRecord,
    RecommendationEntry,
    RecommendationEntryView,
    RecommendationProfile,
    RecommendationSearchResponse,
)
from .store import RecommendationStore

log = get_logger("recommendations")


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def _stale(message: str = "These results are out of date. Run a new search.") -> AppError:
    return AppError("STALE_RECOMMENDATION", message)


def _plain(value: Any) -> Any:
    """Store values (pydantic records or dicts) as camelCase plain data."""
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True, mode="python")
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _wire(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True, mode="json")
    if isinstance(value, (list, tuple)):
        return [_wire(v) for v in value]
    return value


@dataclass
class VisibleCandidate:
    user: UserRecord
    profile: Any  # profiles.models.CandidateProfileRecord


def to_match_brief(b: Any) -> MatchBrief:
    return MatchBrief(
        required_skills=[_plain(s) for s in b.required_skills],
        team_skills=[_plain(s) for s in b.team_skills],
        hours_required_per_week=b.hours_required_per_week if b.hours_required_per_week is not None else 0,
        commitment_months=b.commitment_months if b.commitment_months is not None else 0,
        mandatory_availability=b.mandatory_availability,
        mandatory_commitment=b.mandatory_commitment,
        industry_tags=list(b.industry_tags),
        mission_tags=list(b.mission_tags),
    )


def to_match_candidate(v: VisibleCandidate) -> MatchCandidate | None:
    p = v.profile
    # A discoverable profile always has these (Section 03); anything else is not matchable.
    if p.available_hours_per_week is None or p.commitment_months is None:
        return None
    return MatchCandidate(
        user_id=v.user.id,
        profile_revision=p.revision,
        skills=[_plain(s) for s in p.skills],
        available_hours_per_week=p.available_hours_per_week,
        commitment_months=p.commitment_months,
        opportunity_types=list(p.opportunity_types),
        industry_tags=list(p.industry_tags),
        mission_tags=list(p.mission_tags),
        projects=[
            {"id": pr.id, "title": pr.title, "skillTags": list(pr.skill_tags)} for pr in p.projects
        ],
    )


def _to_profile(v: VisibleCandidate) -> RecommendationProfile:
    """ProfilePublic candidate fields only (Section 17): no email, consent, account or resume."""
    p = v.profile
    return RecommendationProfile(
        display_name=v.user.display_name,
        demo_account=v.user.account_mode == "demo",
        headline=p.headline,
        bio=p.bio,
        skills=_wire(list(p.skills)),
        industry_tags=list(p.industry_tags),
        mission_tags=list(p.mission_tags),
        available_hours_per_week=p.available_hours_per_week,
        commitment_months=p.commitment_months,
        projects=_wire(list(p.projects)),
    )


@dataclass(frozen=True)
class ResolvedInvitation:
    entry: RecommendationEntry
    profile_revision: int
    brief_version: int


class RecommendationService:
    def __init__(
        self,
        batches: RecommendationStore,
        briefs: Any,  # briefs.store.BriefStore
        identity: Any,  # auth.store.IdentityStore
        profiles: Any,  # profiles.store.ProfileStore
        blocks: BlockPolicy = NO_BLOCKS_YET,
        now: Callable[[], datetime] = utcnow,
    ):
        self.batches = batches
        self.briefs = briefs
        self.identity = identity
        self.profiles = profiles
        self.blocks = blocks
        self.now = now

    async def _owned_brief(self, founder: UserRecord, brief_id: str) -> Any:
        brief = await self.briefs.find_by_id(brief_id)
        if brief is None or brief.founder_user_id != founder.id:
            raise _not_found()
        return brief

    async def _visible_candidates(
        self, founder: UserRecord, user_ids: Sequence[str] | None = None
    ) -> dict[str, VisibleCandidate]:
        """Visible candidates among ``user_ids`` (or the founder's whole cohort when omitted).

        Visibility = active candidate in the founder's cohort, not the founder, not blocked,
        discovery on and an active profile-discovery consent.
        """
        if user_ids is not None:
            users = [
                u
                for u in await self.identity.find_users_by_ids(list(user_ids))
                if u.status == "active"
                and "candidate" in u.roles
                and u.cohort_id == founder.cohort_id
                and u.id != founder.id
            ]
        else:
            ids = [
                i
                for i in await self.identity.list_active_user_ids_in_cohort(
                    founder.cohort_id, "candidate"
                )
                if i != founder.id
            ]
            users = await self.identity.find_users_by_ids(ids)
        blocked = await self.blocks.blocked_among(founder.id, [u.id for u in users])
        users = [u for u in users if u.id not in blocked]
        # Discoverable = discovery on AND an active consent: consent first, so the capacity
        # check below counts only discoverable people (never those who did not consent).
        consenting = await self.profiles.active_self_consent_user_ids(
            "profile_discovery", [u.id for u in users]
        )
        options: dict[str, Any] = {"discoverable_only": True}
        if user_ids is None:
            options["limit"] = DISCOVERY_POOL_MAX + 1
        profiles = await self.profiles.find_candidates(
            [u.id for u in users if u.id in consenting], **options
        )
        if user_ids is None and len(profiles) > DISCOVERY_POOL_MAX:
            # Section 23: reject an oversized cohort rather than silently sampling it.
            raise AppError("CAPACITY_LIMIT", "This cohort is too large to search in this version.")
        by_id = {u.id: u for u in users}
        out: dict[str, VisibleCandidate] = {}
        for profile in profiles:
            user = by_id.get(profile.user_id)
            if user is not None and profile.user_id in consenting:
                out[user.id] = VisibleCandidate(user=user, profile=profile)
        return out

    async def generate(
        self, founder: UserRecord, brief_id: str, batch_id: str
    ) -> RecommendationSearchResponse:
        """POST /startups/:id/recommendations: compute and persist a new batch for ``batch_id``."""
        brief = await self._owned_brief(founder, brief_id)
        if brief.status != "open":
            raise AppError("INVALID_STATE", "Only open briefs can be searched. Publish it first.")
        visible = await self._visible_candidates(founder)
        pool = [c for c in (to_match_candidate(v) for v in visible.values()) if c is not None]
        try:
            result = match_candidates(to_match_brief(brief), pool)
        except MatchBriefError as err:
            if err.problem == "no_skill_gap":
                raise AppError(
                    "NO_SKILL_GAP", "This brief has no skill gap to match against."
                ) from None
            raise AppError(
                "VALIDATION_FAILED",
                "This brief cannot be matched.",
                field_errors={"brief": [err.problem]},
            ) from None
        at = self.now()
        record = await self.batches.insert(
            RecommendationBatchRecord(
                id=batch_id,
                brief_id=brief.id,
                brief_version=brief.version,
                founder_user_id=founder.id,
                algorithm_version=MATCH_ALGORITHM_VERSION,
                generated_at=at,
                expires_at=at + timedelta(milliseconds=RECOMMENDATION_TTL_MS),
                total_excluded=result.exclusions.total_excluded,
                gate_counts=result.exclusions.gates,
                entries=[*result.recommendations, *result.provisional, *result.near_matches],
                entries_purged_at=None,
            ),
            at,
        )
        # An idempotent retry may have found an existing batch: read it like any stored batch.
        if record.generated_at != at:
            return await self._read(founder, record)
        return self._view(record, visible)

    async def latest(self, founder: UserRecord, brief_id: str) -> RecommendationSearchResponse:
        """GET /startups/:id/recommendations: the latest batch, if still valid."""
        await self._owned_brief(founder, brief_id)
        batch = await self.batches.find_latest_for_brief(brief_id)
        if batch is None or batch.founder_user_id != founder.id:
            raise _stale("No current results for this brief. Run a search.")
        return await self._read(founder, batch)

    async def by_id(
        self, founder: UserRecord, brief_id: str, batch_id: str
    ) -> RecommendationSearchResponse:
        """A specific batch (idempotent replay of a search)."""
        await self._owned_brief(founder, brief_id)
        batch = await self.batches.find_by_id(batch_id)
        if batch is None or batch.founder_user_id != founder.id or batch.brief_id != brief_id:
            raise _not_found()
        return await self._read(founder, batch)

    async def _assert_usable(self, batch: RecommendationBatchRecord) -> None:
        """Validity checks that make a stored batch unusable as a whole."""
        if batch.expires_at <= self.now() or batch.entries_purged_at:
            raise _stale("These results expired after 15 minutes. Run a new search.")
        brief = await self.briefs.find_by_id(batch.brief_id)
        if brief is None or brief.status != "open" or brief.version != batch.brief_version:
            raise _stale("The brief changed or closed since this search.")

    async def _read(
        self, founder: UserRecord, batch: RecommendationBatchRecord
    ) -> RecommendationSearchResponse:
        await self._assert_usable(batch)
        ids = [e.candidate_user_id for e in batch.entries]
        # Privacy first (Section 06): silently drop entries whose candidate is no longer
        # visible - no count or marker, so a founder cannot learn that someone hid, left or
        # blocked them...
        visible = await self._visible_candidates(founder, ids)
        kept = [e for e in batch.entries if e.candidate_user_id in visible]
        # ...then any revision change among the remaining entries invalidates the batch.
        if any(visible[e.candidate_user_id].profile.revision != e.profile_revision for e in kept):
            raise _stale(
                "A candidate updated their profile since this search. Run a new search."
            )
        return self._view(batch.model_copy(update={"entries": kept}), visible)

    def _view(
        self, batch: RecommendationBatchRecord, visible: dict[str, VisibleCandidate]
    ) -> RecommendationSearchResponse:
        entries: list[RecommendationEntryView] = []
        for e in batch.entries:
            v = visible.get(e.candidate_user_id)
            if v is not None:
                entries.append(
                    RecommendationEntryView.model_validate(
                        {**e.model_dump(), "profile": _to_profile(v)}
                    )
                )

        def group(g: str) -> list[RecommendationEntryView]:
            return [e for e in entries if e.group == g]

        return RecommendationSearchResponse(
            batch_id=batch.id,
            brief_id=batch.brief_id,
            brief_version=batch.brief_version,
            generated_at=iso(batch.generated_at),  # type: ignore[arg-type]
            expires_at=iso(batch.expires_at),  # type: ignore[arg-type]
            algorithm_version=batch.algorithm_version,
            recommendations=group("recommendations"),
            provisional=group("provisional"),
            near_matches=group("nearMatches"),
            exclusions=MatchExclusions(total_excluded=batch.total_excluded, gates=batch.gate_counts),
        )

    async def resolve_for_invitation(
        self, founder: UserRecord, *, brief_id: str, batch_id: str, candidate_user_id: str
    ) -> ResolvedInvitation:
        """Invitation boundary (used by the interview phase, MAT-08).

        An invitation may only be created from an unexpired batch of the founder's open brief,
        for a listed, still-visible candidate whose profile revision is unchanged and who still
        passes every hard gate. Anything else is 409 STALE_RECOMMENDATION.
        """
        await self._owned_brief(founder, brief_id)
        batch = await self.batches.find_by_id(batch_id)
        if batch is None or batch.founder_user_id != founder.id or batch.brief_id != brief_id:
            raise _stale()
        await self._assert_usable(batch)
        entry = next((e for e in batch.entries if e.candidate_user_id == candidate_user_id), None)
        if entry is None:
            raise _stale("This candidate is not in the current results.")
        visible = await self._visible_candidates(founder, [candidate_user_id])
        current = visible.get(candidate_user_id)
        if current is None or current.profile.revision != entry.profile_revision:
            raise _stale()
        brief = await self.briefs.find_by_id(brief_id)
        candidate = to_match_candidate(current)
        if (
            brief is None
            or candidate is None
            or not evaluate_candidate(prepare_brief(to_match_brief(brief)), candidate).passed
        ):
            raise _stale("This candidate no longer meets the brief’s requirements.")
        return ResolvedInvitation(
            entry=entry, profile_revision=entry.profile_revision, brief_version=batch.brief_version
        )

    async def recently_recommended(self, founder_user_id: str, candidate_user_id: str) -> bool:
        """Phase 14: whether ``candidate_user_id`` appears in the latest recommendation batch of
        one of the founder's briefs (legitimate visibility for blocking or reporting from the
        results page)."""
        briefs = await self.briefs.list_by_founder(
            founder_user_id, PageRequest(after=None, limit=50)
        )
        for b in briefs:
            batch = await self.batches.find_latest_for_brief(b.id)
            if batch is not None and any(
                e.candidate_user_id == candidate_user_id for e in batch.entries
            ):
                return True
        return False

    async def purge_expired_entries(self) -> int:
        """Retention job (Section 24): personal entry contents are removed after 24 hours."""
        at = self.now()
        return await self.batches.purge_entries_before(
            at - timedelta(milliseconds=RECOMMENDATION_ENTRY_RETENTION_MS), at
        )
