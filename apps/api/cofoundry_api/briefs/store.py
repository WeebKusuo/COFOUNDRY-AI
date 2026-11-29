"""Brief persistence (port of apps/server/src/briefs/store.ts).

Every mutation is one conditional single-document write, so ownership, status and version are
checked atomically with the change; ``None`` means the condition did not hold (the service
re-reads to choose 404 / 409). The idempotency store lives in ``core/idempotency.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.models import is_object_id, utcnow
from ..core.pagination import PageRequest, page_filter
from ..db.mongo import Mongo
from .models import (
    BRIEF_CONSTANTS,
    BriefDraftFields,
    BriefRecord,
    CompensationDraft,
    RequiredSkill,
    TeamSkill,
)

COLLECTION = "startup_briefs"


@dataclass
class NewDraft:
    #: Pre-generated id so an idempotent retry recreates the same resource.
    id: str
    founder_user_id: str
    fields: BriefDraftFields
    cloned_from_id: str | None = None


def _oid(value: str) -> ObjectId:
    return ObjectId(value)


def to_brief_record(doc: dict[str, Any]) -> BriefRecord:
    """Optional fields missing from old documents read as their TS default."""
    comp = doc.get("compensation") or {}
    return BriefRecord(
        id=str(doc["_id"]),
        founder_user_id=str(doc["founderUserId"]),
        status=doc["status"],
        version=doc["version"],
        transition_revision=doc.get("transitionRevision") or 0,
        title=doc["title"],
        teaser=doc.get("teaser") or "",
        problem=doc.get("problem") or "",
        solution=doc.get("solution") or "",
        industry_tags=list(doc.get("industryTags") or []),
        mission_tags=list(doc.get("missionTags") or []),
        team_skills=[TeamSkill(skill_id=s["skillId"], level=s["level"])
                     for s in doc.get("teamSkills") or []],
        required_skills=[
            RequiredSkill(skill_id=s["skillId"], level=s["level"], importance=s["importance"],
                          mandatory=s["mandatory"])
            for s in doc.get("requiredSkills") or []
        ],
        hours_required_per_week=doc.get("hoursRequiredPerWeek"),
        commitment_months=doc.get("commitmentMonths"),
        mandatory_availability=bool(doc.get("mandatoryAvailability", False)),
        mandatory_commitment=bool(doc.get("mandatoryCommitment", False)),
        compensation=CompensationDraft(
            type=comp.get("type", "paid"),
            amount_minor=comp.get("amountMinor"),
            payment_due_days=comp.get("paymentDueDays"),
            method_note=comp.get("methodNote") or "",
            benefit_description=comp.get("benefitDescription") or "",
        ),
        published_at=doc.get("publishedAt"),
        closed_at=doc.get("closedAt"),
        close_reason=doc.get("closeReason"),
        cloned_from_id=str(doc["clonedFromId"]) if doc.get("clonedFromId") else None,
        created_at=doc["createdAt"],
        updated_at=doc["updatedAt"],
    )


def content_doc(fields: BriefDraftFields | dict[str, Any]) -> dict[str, Any]:
    """Document values (camelCase) of draft content."""
    if isinstance(fields, BriefDraftFields):
        return fields.model_dump(by_alias=True, include=set(BriefDraftFields.model_fields))
    return dict(fields)


class BriefStore:
    def __init__(self, mongo: Mongo, now: Callable[[], datetime] = utcnow):
        self.mongo = mongo
        self._now = now

    @property
    def col(self):
        return self.mongo.db[COLLECTION]

    async def insert_draft(self, draft: NewDraft) -> tuple[BriefRecord, bool]:
        """Inserts a draft; when the id already exists the stored record is returned unchanged.
        Returns ``(record, created)``."""
        now = self._now()
        doc: dict[str, Any] = {
            "_id": _oid(draft.id),
            "founderUserId": _oid(draft.founder_user_id),
            "version": 0,
            "transitionRevision": 0,
            "status": "draft",
            **BRIEF_CONSTANTS,
            **content_doc(draft.fields),
            "publishedAt": None,
            "closedAt": None,
            "closeReason": None,
            "createdAt": now,
            "updatedAt": now,
        }
        if draft.cloned_from_id:
            doc["clonedFromId"] = _oid(draft.cloned_from_id)
        try:
            await self.col.insert_one(doc)
            return to_brief_record(doc), True
        except DuplicateKeyError:
            existing = await self.col.find_one({"_id": _oid(draft.id)})
            if existing is None:
                raise
            return to_brief_record(existing), False

    async def insert_seeded(
        self, seed_key: str, founder_user_id: str, fields: BriefDraftFields, at: datetime
    ) -> BriefRecord:
        """Section 26 demo brief, created directly as published version 1 (seeding only)."""
        doc: dict[str, Any] = {
            "_id": ObjectId(),
            "seedKey": seed_key,
            "founderUserId": _oid(founder_user_id),
            "status": "open",
            "version": 1,
            "transitionRevision": 1,
            **BRIEF_CONSTANTS,
            **content_doc(fields),
            "publishedAt": at,
            "closedAt": None,
            "closeReason": None,
            "createdAt": at,
            "updatedAt": at,
        }
        await self.col.insert_one(doc)
        return to_brief_record(doc)

    async def find_by_id(self, brief_id: str) -> BriefRecord | None:
        if not is_object_id(brief_id):
            return None
        doc = await self.col.find_one({"_id": _oid(brief_id)})
        return to_brief_record(doc) if doc else None

    async def _page(self, q: dict[str, Any], page: PageRequest) -> list[BriefRecord]:
        cursor = (
            self.col.find({**q, **page_filter(page.after)})
            .sort([("createdAt", -1), ("_id", -1)])
            .limit(page.limit + 1)
        )
        return [to_brief_record(d) async for d in cursor]

    async def list_by_founder(self, founder_user_id: str, page: PageRequest) -> list[BriefRecord]:
        """Returns up to limit + 1 records so the caller can tell whether another page exists."""
        return await self._page({"founderUserId": _oid(founder_user_id)}, page)

    async def list_open_by_founders(
        self, founder_user_ids: list[str], page: PageRequest
    ) -> list[BriefRecord]:
        ids = [_oid(i) for i in founder_user_ids if is_object_id(i)]
        if not ids:
            return []
        return await self._page({"status": "open", "founderUserId": {"$in": ids}}, page)

    async def _update(self, q: dict[str, Any], update: dict[str, Any]) -> BriefRecord | None:
        update.setdefault("$set", {})["updatedAt"] = self._now()
        doc = await self.col.find_one_and_update(q, update, return_document=ReturnDocument.AFTER)
        return to_brief_record(doc) if doc else None

    async def update_draft(
        self, brief_id: str, founder_user_id: str, expected_version: int, changes: dict[str, Any]
    ) -> BriefRecord | None:
        """``changes`` are document (camelCase) values of writable draft fields."""
        return await self._update(
            {"_id": _oid(brief_id), "founderUserId": _oid(founder_user_id), "status": "draft",
             "version": expected_version},
            {"$set": dict(changes), "$inc": {"version": 1}},
        )

    async def publish(
        self,
        brief_id: str,
        founder_user_id: str,
        expected_version: int,
        compensation: CompensationDraft | dict[str, Any],
        at: datetime,
    ) -> BriefRecord | None:
        comp = (compensation.model_dump(by_alias=True)
                if isinstance(compensation, CompensationDraft) else dict(compensation))
        return await self._update(
            {"_id": _oid(brief_id), "founderUserId": _oid(founder_user_id), "status": "draft",
             "version": expected_version},
            {"$set": {"compensation": comp, "status": "open", "version": 1, "publishedAt": at},
             "$inc": {"transitionRevision": 1}},
        )

    async def close(
        self, brief_id: str, founder_user_id: str, reason: str, at: datetime
    ) -> BriefRecord | None:
        return await self._update(
            {"_id": _oid(brief_id), "founderUserId": _oid(founder_user_id), "status": "open"},
            {"$set": {"status": "closed", "closedAt": at, "closeReason": reason},
             "$inc": {"transitionRevision": 1}},
        )
