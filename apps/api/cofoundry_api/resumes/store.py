"""Resume metadata and extracted text persistence (port of apps/server/src/resumes/store.ts).

Writes are single conditional document updates: ``save`` succeeds only when the stored version
equals ``expected_version``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.models import is_object_id, utcnow
from ..db.mongo import Mongo
from .models import CurrentResume, ResumeRecord, ResumeText

COLLECTION = "candidate_resumes"
_WITHOUT_TEXT = {"current.extractedText": 0}


@dataclass
class SavedResume:
    record: ResumeRecord
    #: Storage key of the replaced file (to delete), if any.
    replaced_storage_key: str | None


def _to_current(doc: dict[str, Any]) -> CurrentResume:
    return CurrentResume.model_validate({k: v for k, v in doc.items() if k != "extractedText"})


def _to_record(doc: dict[str, Any]) -> ResumeRecord:
    cur = doc.get("current")
    return ResumeRecord(user_id=str(doc["userId"]), version=doc["version"],
                        current=_to_current(cur) if cur else None)


class ResumeStore:
    def __init__(self, mongo: Mongo, now: Callable[[], datetime] = utcnow):
        self.mongo = mongo
        self._now = now

    @property
    def col(self):
        return self.mongo.db[COLLECTION]

    async def find(self, user_id: str) -> ResumeRecord | None:
        if not is_object_id(user_id):
            return None
        doc = await self.col.find_one({"userId": ObjectId(user_id)}, _WITHOUT_TEXT)
        return _to_record(doc) if doc else None

    async def find_with_text(self, user_id: str) -> ResumeText | None:
        if not is_object_id(user_id):
            return None
        doc = await self.col.find_one({"userId": ObjectId(user_id)})
        if not doc or not doc.get("current"):
            return None
        return ResumeText(version=doc["version"], current=_to_current(doc["current"]),
                          text=doc["current"].get("extractedText") or "")

    async def save(
        self, user_id: str, expected_version: int, current: CurrentResume, text: str
    ) -> SavedResume | Literal["conflict"]:
        value = {**current.model_dump(by_alias=True), "extractedText": text}
        now = self._now()
        if expected_version == 0:
            doc = {"_id": ObjectId(), "userId": ObjectId(user_id), "version": 1, "current": value,
                   "createdAt": now, "updatedAt": now}
            try:
                await self.col.insert_one(doc)
            except DuplicateKeyError:
                return "conflict"
            return SavedResume(_to_record(doc), None)
        # Pre-image: the replaced file's key is read atomically with the update.
        before = await self.col.find_one_and_update(
            {"userId": ObjectId(user_id), "version": expected_version},
            {"$set": {"version": expected_version + 1, "current": value, "updatedAt": now}},
            return_document=ReturnDocument.BEFORE,
        )
        if before is None:
            return "conflict"
        prev = before.get("current") or {}
        return SavedResume(
            ResumeRecord(user_id=user_id, version=expected_version + 1, current=current),
            prev.get("storageKey"),
        )

    async def clear(self, user_id: str) -> str | None:
        """Removes the live resume and its text and increments the version; returns the
        removed storage key, or None if none."""
        if not is_object_id(user_id):
            return None
        before = await self.col.find_one_and_update(
            {"userId": ObjectId(user_id), "current": {"$ne": None}},
            # Deletion also issues a new version, so an upload started against the old version
            # (e.g. in another tab) conflicts instead of resurrecting a resume without consent.
            {"$set": {"current": None, "updatedAt": self._now()}, "$inc": {"version": 1}},
            return_document=ReturnDocument.BEFORE,
        )
        return ((before or {}).get("current") or {}).get("storageKey")
