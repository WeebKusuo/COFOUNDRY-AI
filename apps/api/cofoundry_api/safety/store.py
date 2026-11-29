"""Persistence for the relationship guard and safety cases (Section 16). Port of
``apps/server/src/safety/store.ts`` (the block store is ``blocks.py``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.pagination import PageRequest, page_filter
from ..db.mongo import Mongo
from ..db.records import RecordCollection
from ..db.transactions import Tx, session_opt
from .blocks import SAFETY_COLLECTIONS
from .records import SafetyCaseRecord

OPEN_CASE_STATUSES = ("open", "in_review")


def guard_key(a: str, b: str) -> tuple[str, str, str]:
    low, high = (a, b) if a < b else (b, a)
    return low, high, f"{low}:{high}"


class RelationshipGuardStore:
    """Section 25 RelationshipGuard: one row per unordered user pair, written by every block or
    relationship mutation inside its transaction. Two transactions touching the same pair
    therefore write-conflict and one retries, re-reading block and account state."""

    def __init__(self, mongo: Mongo):
        self.mongo = mongo

    @property
    def col(self):
        return self.mongo.db[SAFETY_COLLECTIONS["guards"]]

    async def touch(self, a: str, b: str, tx: Tx | None = None) -> int:
        low, high, key = guard_key(a, b)
        if tx is not None and tx.session is not None:
            # Create the row outside the transaction first: concurrent transactional upserts of a
            # missing row would fail on the unique _id instead of raising a retryable write conflict.
            try:
                await self.col.update_one(
                    {"_id": key},
                    {"$setOnInsert": {"lowUserId": low, "highUserId": high, "revision": 0}},
                    upsert=True,
                )
            except DuplicateKeyError:
                pass
        res = await self.col.find_one_and_update(
            {"_id": key},
            {"$inc": {"revision": 1}, "$setOnInsert": {"lowUserId": low, "highUserId": high}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
            **session_opt(tx),
        )
        return int((res or {}).get("revision", 1))


class SafetyCaseStore:
    def __init__(self, mongo: Mongo):
        self.c: RecordCollection[SafetyCaseRecord] = RecordCollection(
            mongo,
            SAFETY_COLLECTIONS["cases"],
            SafetyCaseRecord,
            id_fields=("reporterUserId", "targetUserId", "assignedModeratorId"),
        )

    async def insert(self, r: SafetyCaseRecord) -> str:
        res = await self.c.insert(r)
        return "created" if res == "created" else "exists"

    async def find_by_id(self, cid: str, tx: Tx | None = None) -> SafetyCaseRecord | None:
        return await self.c.find_by_id(cid, tx)

    async def replace(self, nxt: SafetyCaseRecord, expected_rev: int,
                      tx: Tx | None = None) -> SafetyCaseRecord | None:
        return await self.c.replace(nxt, expected_rev, tx)

    async def list(self, *, reporter_user_id: str | None = None, status: str | None = None,
                   page: PageRequest) -> list[SafetyCaseRecord]:
        q: dict[str, Any] = {}
        if reporter_user_id:
            q["reporterUserId"] = reporter_user_id
        if status:
            q["status"] = status
        q.update(page_filter(page.after))
        return await self.c.find(q, sort=[("createdAt", -1), ("_id", -1)], limit=page.limit + 1)

    async def count_by_reporter_since(self, reporter_user_id: str, since: datetime) -> int:
        return await self.c.count({"reporterUserId": reporter_user_id, "createdAt": {"$gte": since}})

    async def find_open_duplicate(self, reporter_user_id: str, kind: str, target_type: str,
                                  target_id: str) -> SafetyCaseRecord | None:
        return await self.c.find_one({
            "reporterUserId": reporter_user_id,
            "kind": kind,
            "targetType": target_type,
            "targetId": target_id,
            "status": {"$in": list(OPEN_CASE_STATUSES)},
        })

    async def find_for_target(self, target_type: str, target_id: str) -> list[SafetyCaseRecord]:
        return await self.c.find({"targetType": target_type, "targetId": target_id},
                                 sort=[("createdAt", 1), ("_id", 1)])

    async def find_active_holds(self) -> list[SafetyCaseRecord]:
        """Cases holding evidence under a dispute hold that has not been released."""
        return await self.c.find({"hold": {"$ne": None}, "hold.releasedAt": None})

    async def open_for_target(self, target_type: str, target_id: str, tx: Tx | None = None) -> bool:
        """Any open or in-review case about the target (a sprint dispute keeps its Berry held)."""
        doc = await self.c.col.find_one(
            {"targetType": target_type, "targetId": target_id,
             "status": {"$in": list(OPEN_CASE_STATUSES)}},
            {"_id": 1},
            **session_opt(tx),
        )
        return doc is not None
