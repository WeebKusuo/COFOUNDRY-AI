"""Brief lifecycle (Sections 03, 06, 14, 18) — port of apps/server/src/briefs/service.ts.

draft -> open -> closed, owner-only edits on drafts, immutable published version 1, explicit
clone for new terms. Visibility:

- the founder who owns a brief sees everything, in every state;
- an active candidate in the founder's cohort sees the teaser projection of an OPEN brief;
- everyone else gets 404, so the existence of drafts and other cohorts' briefs is never
  confirmed. Problem and solution are never part of the teaser.

Closing cascades to interviews and collaboration requests from the route (``on_closed``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Generic, TypeVar

from ..auth.models import UserRecord
from ..auth.store import IdentityStore
from ..core.errors import AppError
from ..core.models import utcnow
from ..core.pagination import PagePosition, PageRequest
from ..profiles.store import ProfileStore
from ..shared import (
    NO_SKILL_GAP_MESSAGE,
    TRIAL_CAP_HOURS,
    brief_publish_gaps,
    compensation_draft_from_terms,
    has_skill_gap,
    to_compensation_terms,
)
from .models import (
    BRIEF_CONSTANTS,
    BriefDraftFields,
    BriefOwnerSummary,
    BriefPreview,
    BriefRecord,
    BriefView,
    CompensationDraft,
    OwnerBriefView,
    PreviewBriefView,
    PreviewFounder,
    StartupBriefData,
)
from .store import BriefStore, NewDraft

T = TypeVar("T")


@dataclass
class Page(Generic[T]):
    items: list[T]
    next: PagePosition | None


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def _version_conflict() -> AppError:
    return AppError(
        "VERSION_CONFLICT",
        "This brief changed since you opened it. Reload to see the latest version.",
    )


def _not_draft() -> AppError:
    return AppError(
        "INVALID_STATE",
        "Published briefs cannot be edited. Clone it to create a new draft with different terms.",
    )


def to_brief_data(r: BriefRecord) -> StartupBriefData:
    return StartupBriefData(
        id=r.id,
        status=r.status,
        version=r.version,
        role_key=BRIEF_CONSTANTS["roleKey"],
        opportunity_type=BRIEF_CONSTANTS["opportunityType"],
        work_mode=BRIEF_CONSTANTS["workMode"],
        ip_policy_version=BRIEF_CONSTANTS["ipPolicyVersion"],
        **r.content().model_dump(),
        published_at=r.published_at,
        closed_at=r.closed_at,
        close_reason=r.close_reason,
        cloned_from_id=r.cloned_from_id,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


def to_summary(r: BriefRecord) -> BriefOwnerSummary:
    return BriefOwnerSummary(
        id=r.id, status=r.status, version=r.version, title=r.title, teaser=r.teaser,
        published_at=r.published_at, closed_at=r.closed_at, cloned_from_id=r.cloned_from_id,
        created_at=r.created_at, updated_at=r.updated_at,
    )


def next_position(records: list[BriefRecord], limit: int) -> PagePosition | None:
    if len(records) <= limit:
        return None
    last = records[limit - 1]
    return PagePosition(created_at=last.created_at, id=last.id)


async def _no_trials(_founder_user_id: str) -> int:
    return 0


class BriefService:
    def __init__(
        self,
        briefs: BriefStore,
        identity: IdentityStore,
        profiles: ProfileStore,
        now: Callable[[], datetime] = utcnow,
    ):
        self.briefs = briefs
        self.identity = identity
        self.profiles = profiles
        self._now = now
        self._completed_trials: Callable[[str], Awaitable[int]] = _no_trials

    def attach_completed_trials(self, count: Callable[[str], Awaitable[int]]) -> None:
        """Phase 13: completed-trial counts come from sprint records (wired after construction)."""
        self._completed_trials = count

    async def _owned(self, user: UserRecord, brief_id: str) -> BriefRecord:
        record = await self.briefs.find_by_id(brief_id)
        if record is None or record.founder_user_id != user.id:
            raise _not_found()
        return record

    async def create(
        self, user: UserRecord, brief_id: str, fields: BriefDraftFields
    ) -> StartupBriefData:
        record, _ = await self.briefs.insert_draft(
            NewDraft(id=brief_id, founder_user_id=user.id, fields=fields, cloned_from_id=None)
        )
        # An idempotent retry may find the record already created; it must still be ours.
        if record.founder_user_id != user.id:
            raise _not_found()
        return to_brief_data(record)

    async def clone(self, user: UserRecord, source_id: str, new_id: str) -> StartupBriefData:
        source = await self._owned(user, source_id)
        record, _ = await self.briefs.insert_draft(
            NewDraft(id=new_id, founder_user_id=user.id, fields=source.content(),
                     cloned_from_id=source.id)
        )
        if record.founder_user_id != user.id:
            raise _not_found()
        return to_brief_data(record)

    async def get_owned(self, user: UserRecord, brief_id: str) -> StartupBriefData:
        return to_brief_data(await self._owned(user, brief_id))

    async def list_mine(self, user: UserRecord, page: PageRequest) -> Page[BriefOwnerSummary]:
        records = await self.briefs.list_by_founder(user.id, page)
        return Page([to_summary(r) for r in records[: page.limit]],
                    next_position(records, page.limit))

    async def discover(self, user: UserRecord, page: PageRequest) -> Page[BriefPreview]:
        """Teaser previews of open briefs from active founders in the candidate's cohort."""
        founders = [
            i for i in await self.identity.list_active_user_ids_in_cohort(user.cohort_id, "founder")
            if i != user.id  # self-pairing is prohibited (Section 01)
        ]
        records = await self.briefs.list_open_by_founders(founders, page)
        items: list[BriefPreview] = []
        for record in records[: page.limit]:
            founder = await self.identity.find_user_by_id(record.founder_user_id)
            if founder is not None:
                items.append(await self.preview(record, founder))
        return Page(items, next_position(records, page.limit))

    async def get(self, user: UserRecord, brief_id: str) -> BriefView:
        record = await self.briefs.find_by_id(brief_id)
        if record is None:
            raise _not_found()
        if record.founder_user_id == user.id:
            return OwnerBriefView(brief=to_brief_data(record), preview=await self.preview(record, user))
        if "candidate" not in user.roles or record.status != "open":
            raise _not_found()
        founder = await self.identity.find_user_by_id(record.founder_user_id)
        if (
            founder is None
            or founder.status != "active"
            or "founder" not in founder.roles
            or founder.cohort_id != user.cohort_id
        ):
            raise _not_found()
        return PreviewBriefView(preview=await self.preview(record, founder))

    async def patch(
        self, user: UserRecord, brief_id: str, expected_version: int, changes: dict[str, Any]
    ) -> StartupBriefData:
        """``changes``: document (camelCase) values of the writable draft fields sent."""
        updated = await self.briefs.update_draft(brief_id, user.id, expected_version, changes)
        if updated is not None:
            return to_brief_data(updated)
        current = await self._owned(user, brief_id)
        if current.status != "draft":
            raise _not_draft()
        raise _version_conflict()

    async def publish(
        self, user: UserRecord, brief_id: str, expected_version: int
    ) -> StartupBriefData:
        current = await self._owned(user, brief_id)
        # Repeating a successful transition returns the existing resource (Section 25).
        if current.status == "open":
            return to_brief_data(current)
        if current.status == "closed":
            raise AppError(
                "INVALID_STATE", "A closed brief cannot be published again. Clone it instead."
            )
        if current.version != expected_version:
            raise _version_conflict()

        shared = current.as_shared()
        gaps = brief_publish_gaps(shared)
        if gaps:
            field_errors: dict[str, list[str]] = {}
            for gap in gaps:
                field_errors.setdefault(f"brief.{gap['field']}", []).append(gap["message"])
            raise AppError(
                "VALIDATION_FAILED",
                "Complete the highlighted fields before publishing.",
                field_errors=field_errors,
            )
        if not has_skill_gap(shared):
            raise AppError("NO_SKILL_GAP", NO_SKILL_GAP_MESSAGE,
                           field_errors={"brief.requiredSkills": [NO_SKILL_GAP_MESSAGE]})
        terms = to_compensation_terms(shared["compensation"])
        assert terms is not None
        published = await self.briefs.publish(
            brief_id, user.id, expected_version,
            CompensationDraft.model_validate(compensation_draft_from_terms(terms)), self._now(),
        )
        if published is not None:
            return to_brief_data(published)
        # Lost a race: re-read and answer as if we had arrived second.
        after = await self._owned(user, brief_id)
        if after.status == "open":
            return to_brief_data(after)
        if after.status == "closed":
            raise AppError("INVALID_STATE", "This brief is closed.")
        raise _version_conflict()

    async def close(self, user: UserRecord, brief_id: str, reason: str) -> StartupBriefData:
        current = await self._owned(user, brief_id)
        if current.status == "closed":
            return to_brief_data(current)
        if current.status == "draft":
            raise AppError("INVALID_STATE", "Only published briefs can be closed.")
        closed = await self.briefs.close(brief_id, user.id, reason, self._now())
        if closed is not None:
            return to_brief_data(closed)
        after = await self._owned(user, brief_id)
        if after.status == "closed":
            return to_brief_data(after)
        raise AppError("INVALID_STATE", "This brief cannot be closed.")

    async def preview(self, record: BriefRecord, founder: UserRecord) -> BriefPreview:
        """Section 06 teaser projection."""
        founder_profile = await self.profiles.find_founder(founder.id)
        terms = to_compensation_terms(record.compensation.model_dump(by_alias=True))
        return BriefPreview(
            id=record.id,
            status=record.status,
            version=record.version,
            title=record.title,
            teaser=record.teaser,
            role_key=BRIEF_CONSTANTS["roleKey"],
            opportunity_type=BRIEF_CONSTANTS["opportunityType"],
            work_mode=BRIEF_CONSTANTS["workMode"],
            required_skills=[s.model_copy() for s in record.required_skills],
            hours_required_per_week=record.hours_required_per_week,
            commitment_months=record.commitment_months,
            compensation=dict(terms) if terms is not None else None,
            ip_policy_version=BRIEF_CONSTANTS["ipPolicyVersion"],
            trial_cap_hours=TRIAL_CAP_HOURS,
            founder=PreviewFounder(
                display_name=founder.display_name,
                demo_account=founder.account_mode == "demo",
                company_url=founder_profile.company_url if founder_profile else None,
                # "Completed trials": completed sprint records irrespective of outcome.
                completed_sprint_count=await self._completed_trials(founder.id),
            ),
            published_at=record.published_at,
        )
