"""Persistence for profiles and consent (port of apps/server/src/profiles/store.ts).

Each method is one atomic single-document write (``withdraw_consent`` is one ``updateMany``).
``save_*`` methods use optimistic concurrency: they succeed only when the stored revision
equals ``expected_revision`` (0 = create) and return ``"conflict"`` otherwise.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Literal

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.models import is_object_id, utcnow
from ..db.mongo import Mongo
from .models import (
    CandidateProfileFields,
    CandidateProfileRecord,
    ConsentKey,
    FounderProfileFields,
    FounderProfileRecord,
    ProjectRecord,
    SkillEntry,
    consent_active_key,
)

Conflict = Literal["conflict"]


def _oid(value: str) -> ObjectId:
    return ObjectId(value)


def to_candidate(doc: dict[str, Any]) -> CandidateProfileRecord:
    """Optional fields missing from old documents read as their TS default."""
    return CandidateProfileRecord(
        user_id=str(doc["userId"]),
        revision=doc["revision"],
        headline=doc.get("headline") or "",
        bio=doc.get("bio") or "",
        skills=[SkillEntry(skill_id=s["skillId"], level=s["level"]) for s in doc.get("skills") or []],
        industry_tags=list(doc.get("industryTags") or []),
        mission_tags=list(doc.get("missionTags") or []),
        available_hours_per_week=doc.get("availableHoursPerWeek"),
        commitment_months=doc.get("commitmentMonths"),
        opportunity_types=list(doc.get("opportunityTypes") or []),
        projects=[
            ProjectRecord(
                id=str(p["_id"]),
                title=p["title"],
                description=p["description"],
                skill_tags=list(p.get("skillTags") or []),
                url=p.get("url"),
                evidence_status=p["evidenceStatus"],
            )
            for p in doc.get("projects") or []
        ],
        discovery_enabled=bool(doc.get("discoveryEnabled", False)),
        updated_at=doc["updatedAt"],
    )


def to_founder(doc: dict[str, Any]) -> FounderProfileRecord:
    return FounderProfileRecord(
        user_id=str(doc["userId"]),
        revision=doc["revision"],
        bio=doc.get("bio") or "",
        company_url=doc.get("companyUrl"),
        updated_at=doc["updatedAt"],
    )


def _candidate_set(fields: CandidateProfileFields) -> dict[str, Any]:
    return {
        "headline": fields.headline,
        "bio": fields.bio,
        "skills": [{"skillId": s.skill_id, "level": s.level} for s in fields.skills],
        "industryTags": list(fields.industry_tags),
        "missionTags": list(fields.mission_tags),
        "availableHoursPerWeek": fields.available_hours_per_week,
        "commitmentMonths": fields.commitment_months,
        "opportunityTypes": list(fields.opportunity_types),
        "projects": [
            {
                "_id": _oid(p.id),
                "title": p.title,
                "description": p.description,
                "skillTags": list(p.skill_tags),
                "url": p.url,
                "evidenceStatus": p.evidence_status,
            }
            for p in fields.projects
        ],
        "discoveryEnabled": fields.discovery_enabled,
    }


class ProfileStore:
    def __init__(self, mongo: Mongo, now: Callable[[], datetime] = utcnow):
        self.mongo = mongo
        self._now = now

    @property
    def candidates(self):
        return self.mongo.db["candidate_profiles"]

    @property
    def founders(self):
        return self.mongo.db["founder_profiles"]

    @property
    def consents(self):
        return self.mongo.db["consent_records"]

    # ---------------------------------------------------------------- candidate
    async def find_candidate(self, user_id: str) -> CandidateProfileRecord | None:
        if not is_object_id(user_id):
            return None
        doc = await self.candidates.find_one({"userId": _oid(user_id)})
        return to_candidate(doc) if doc else None

    async def save_candidate(
        self, user_id: str, expected_revision: int, fields: CandidateProfileFields
    ) -> CandidateProfileRecord | Conflict:
        now = self._now()
        if expected_revision == 0:
            doc = {
                "_id": ObjectId(),
                "userId": _oid(user_id),
                "revision": 1,
                **_candidate_set(fields),
                "createdAt": now,
                "updatedAt": now,
            }
            try:
                await self.candidates.insert_one(doc)
            except DuplicateKeyError:
                return "conflict"
            return to_candidate(doc)
        doc = await self.candidates.find_one_and_update(
            {"userId": _oid(user_id), "revision": expected_revision},
            {"$set": {**_candidate_set(fields), "revision": expected_revision + 1, "updatedAt": now}},
            return_document=ReturnDocument.AFTER,
        )
        return to_candidate(doc) if doc else "conflict"

    async def find_candidates(
        self,
        user_ids: Sequence[str],
        *,
        discoverable_only: bool = False,
        limit: int | None = None,
    ) -> list[CandidateProfileRecord]:
        """Bulk read for matching: candidate profiles of these users (one query)."""
        ids = [_oid(i) for i in user_ids if is_object_id(i)]
        if not ids:
            return []
        q: dict[str, Any] = {"userId": {"$in": ids}}
        if discoverable_only:
            q["discoveryEnabled"] = True
        cursor = self.candidates.find(q).sort([("userId", 1)])
        if limit is not None:
            cursor = cursor.limit(limit)
        return [to_candidate(d) async for d in cursor]

    # ---------------------------------------------------------------- founder
    async def find_founder(self, user_id: str) -> FounderProfileRecord | None:
        if not is_object_id(user_id):
            return None
        doc = await self.founders.find_one({"userId": _oid(user_id)})
        return to_founder(doc) if doc else None

    async def save_founder(
        self, user_id: str, expected_revision: int, fields: FounderProfileFields
    ) -> FounderProfileRecord | Conflict:
        now = self._now()
        values = {"bio": fields.bio, "companyUrl": fields.company_url}
        if expected_revision == 0:
            doc = {
                "_id": ObjectId(),
                "userId": _oid(user_id),
                "revision": 1,
                **values,
                "createdAt": now,
                "updatedAt": now,
            }
            try:
                await self.founders.insert_one(doc)
            except DuplicateKeyError:
                return "conflict"
            return to_founder(doc)
        doc = await self.founders.find_one_and_update(
            {"userId": _oid(user_id), "revision": expected_revision},
            {"$set": {**values, "revision": expected_revision + 1, "updatedAt": now}},
            return_document=ReturnDocument.AFTER,
        )
        return to_founder(doc) if doc else "conflict"

    # ---------------------------------------------------------------- consent
    async def active_self_consent_user_ids(
        self, purpose: str, user_ids: Sequence[str]
    ) -> set[str]:
        """Bulk read: which of these users hold an active consent for ``purpose`` about
        themselves."""
        ids = [_oid(i) for i in user_ids if is_object_id(i)]
        if not ids:
            return set()
        cursor = self.consents.find(
            {"userId": {"$in": ids}, "purpose": purpose, "withdrawnAt": None},
            {"userId": 1, "targetId": 1},
        )
        return {str(d["userId"]) async for d in cursor if d["userId"] == d.get("targetId")}

    async def has_active_consent(self, key: ConsentKey) -> bool:
        if not (is_object_id(key.user_id) and is_object_id(key.target_id)):
            return False
        found = await self.consents.find_one(
            {
                "userId": _oid(key.user_id),
                "purpose": key.purpose,
                "targetId": _oid(key.target_id),
                "withdrawnAt": None,
            },
            {"_id": 1},
        )
        return found is not None

    async def grant_consent(self, key: ConsentKey, policy_version: str, at: datetime) -> None:
        """Idempotent: does nothing when an active record already exists."""
        active_key = consent_active_key(key.user_id, key.purpose, key.target_id)
        try:
            await self.consents.update_one(
                {"activeKey": active_key},
                {
                    "$setOnInsert": {
                        "userId": _oid(key.user_id),
                        "purpose": key.purpose,
                        "targetId": _oid(key.target_id),
                        "policyVersion": policy_version,
                        "grantedAt": at,
                        "withdrawnAt": None,
                        "createdAt": self._now(),
                    },
                    "$set": {"updatedAt": self._now()},
                },
                upsert=True,
            )
        except DuplicateKeyError:
            # A concurrent grant created the active record first: the outcome is the same.
            pass

    async def withdraw_consent(self, key: ConsentKey, at: datetime) -> int:
        """Marks every active record for the key withdrawn; returns how many were withdrawn."""
        if not (is_object_id(key.user_id) and is_object_id(key.target_id)):
            return 0
        res = await self.consents.update_many(
            {
                "userId": _oid(key.user_id),
                "purpose": key.purpose,
                "targetId": _oid(key.target_id),
                "withdrawnAt": None,
            },
            {"$set": {"withdrawnAt": at, "updatedAt": self._now()}, "$unset": {"activeKey": ""}},
        )
        return res.modified_count
