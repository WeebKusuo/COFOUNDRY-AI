"""RecommendationBatch persistence (port of apps/server/src/recommendations/store.ts).

Collection ``recommendation_batches``; ``briefId`` and ``founderUserId`` are ObjectIds, entries
are plain sub-documents (bounded to 9 entries). Indexes come from migration 6.
"""

from __future__ import annotations

from datetime import datetime

from bson import ObjectId

from ..core.models import is_object_id
from ..db.mongo import Mongo
from ..db.records import RecordCollection
from .models import RecommendationBatchRecord

COLLECTION = "recommendation_batches"


class RecommendationStore:
    def __init__(self, mongo: Mongo):
        self.records: RecordCollection[RecommendationBatchRecord] = RecordCollection(
            mongo, COLLECTION, RecommendationBatchRecord, id_fields=("briefId", "founderUserId")
        )

    async def insert(
        self, batch: RecommendationBatchRecord, at: datetime | None = None
    ) -> RecommendationBatchRecord:
        """Inserts with a pre-generated id; an existing id returns the stored batch (retry)."""
        stamp = at or batch.generated_at
        record = batch.model_copy(update={"created_at": stamp, "updated_at": stamp})
        outcome = await self.records.insert(record)
        if outcome == "created":
            return record
        existing = await self.records.find_by_id(batch.id)
        if existing is None:
            raise RuntimeError("recommendation batch insert conflicted on another key")
        return existing

    async def find_by_id(self, batch_id: str) -> RecommendationBatchRecord | None:
        if not is_object_id(batch_id):
            return None
        return await self.records.find_by_id(batch_id)

    async def find_latest_for_brief(self, brief_id: str) -> RecommendationBatchRecord | None:
        """Most recent batch for a brief (generatedAt, then id, descending)."""
        if not is_object_id(brief_id):
            return None
        found = await self.records.find(
            {"briefId": brief_id}, sort=[("generatedAt", -1), ("_id", -1)], limit=1
        )
        return found[0] if found else None

    async def purge_entries_before(self, cutoff: datetime, at: datetime) -> int:
        """Section 24: remove personal entries from batches generated before ``cutoff``."""
        res = await self.records.col.update_many(
            {"generatedAt": {"$lt": cutoff}, "entriesPurgedAt": None},
            {"$set": {"entries": [], "entriesPurgedAt": at, "updatedAt": at}},
        )
        return res.modified_count

    async def delete_for_founders(self, founder_user_ids: list[str]) -> int:
        """Removes every batch of these founders (demo seed reset)."""
        ids = [ObjectId(i) for i in founder_user_ids if is_object_id(i)]
        if not ids:
            return 0
        res = await self.records.col.delete_many({"founderUserId": {"$in": ids}})
        return res.deleted_count
