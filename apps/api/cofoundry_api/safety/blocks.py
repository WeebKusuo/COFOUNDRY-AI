"""Block relationships: the BlockPolicy port and the read side of the block store.

Port of ``apps/server/src/safety/blocks.ts`` and of the ``blocks`` part of
``apps/server/src/safety/{store,records}.ts``.

Block relationships (Section 04: removed in either direction BEFORE aggregation). Matching,
recommendation reads, invitations, interviews, requests, matches and sprints ask this port at
every sensitive boundary. Phase 14 backs it with the Block collection.

``BlockStore`` holds the reads needed by recommendations and interviews plus the writes
(``insert``, ``remove``) used by the safety service.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from bson import ObjectId
from pymongo import ReturnDocument

from ..core.models import ApiModel, ObjectIdStr, UtcDateTime, is_object_id
from ..db.mongo import Mongo
from ..db.records import RecordCollection
from ..db.transactions import Tx, session_opt

#: Collection names of the safety phase (``SAFETY_COLLECTIONS`` in TS).
SAFETY_COLLECTIONS = {
    "blocks": "blocks",
    "guards": "relationship_guards",
    "cases": "safety_cases",
}


class BlockRecord(ApiModel):
    """Section 16 Block: a directed (blocker -> blocked) pair."""

    id: ObjectIdStr
    blocker_user_id: ObjectIdStr
    blocked_user_id: ObjectIdStr
    created_at: UtcDateTime


def _oid(value: str) -> ObjectId:
    return ObjectId(value)


class BlockStore:
    """Persistence for blocks (collection ``blocks``; both user ids stored as ObjectIds)."""

    def __init__(self, mongo: Mongo):
        self.records: RecordCollection[BlockRecord] = RecordCollection(
            mongo,
            SAFETY_COLLECTIONS["blocks"],
            BlockRecord,
            id_fields=("blockerUserId", "blockedUserId"),
        )

    @staticmethod
    def either(a: str, b: str) -> dict[str, Any]:
        """Filter for a block in either direction between ``a`` and ``b``."""
        return {
            "$or": [
                {"blockerUserId": _oid(a), "blockedUserId": _oid(b)},
                {"blockerUserId": _oid(b), "blockedUserId": _oid(a)},
            ]
        }

    async def insert(self, b: BlockRecord, tx: Tx | None = None) -> BlockRecord:
        """Idempotent on the directed pair: returns the stored block (the first one wins)."""
        doc = await self.records.col.find_one_and_update(
            {"blockerUserId": _oid(b.blocker_user_id), "blockedUserId": _oid(b.blocked_user_id)},
            {"$setOnInsert": self.records.to_doc(b)},
            upsert=True,
            return_document=ReturnDocument.AFTER,
            **session_opt(tx),
        )
        return self.records.from_doc(doc)

    async def remove(self, blocker_user_id: str, blocked_user_id: str) -> bool:
        """Removes only the blocker's own directed record."""
        if not is_object_id(blocker_user_id) or not is_object_id(blocked_user_id):
            return False
        res = await self.records.col.delete_one(
            {"blockerUserId": _oid(blocker_user_id), "blockedUserId": _oid(blocked_user_id)}
        )
        return res.deleted_count > 0

    async def list_by_blocker(self, blocker_user_id: str) -> list[BlockRecord]:
        """Blocks created by ``blocker_user_id``, newest first."""
        if not is_object_id(blocker_user_id):
            return []
        return await self.records.find(
            {"blockerUserId": blocker_user_id}, sort=[("createdAt", -1), ("_id", -1)]
        )

    async def exists_either(self, a: str, b: str, tx: Tx | None = None) -> bool:
        """A block in either direction between a and b."""
        if not is_object_id(a) or not is_object_id(b):
            return False
        return await self.records.col.find_one(self.either(a, b), **session_opt(tx)) is not None

    async def blocked_among(self, user_id: str, others: Sequence[str]) -> set[str]:
        """Of ``others``, those with a block in either direction with ``user_id``."""
        ids = [_oid(o) for o in others if is_object_id(o)]
        if not ids or not is_object_id(user_id):
            return set()
        me = _oid(user_id)
        cursor = self.records.col.find(
            {
                "$or": [
                    {"blockerUserId": me, "blockedUserId": {"$in": ids}},
                    {"blockedUserId": me, "blockerUserId": {"$in": ids}},
                ]
            }
        )
        out: set[str] = set()
        async for d in cursor:
            b = self.records.from_doc(d)
            out.add(b.blocked_user_id if b.blocker_user_id == user_id else b.blocker_user_id)
        return out


@runtime_checkable
class BlockPolicy(Protocol):
    """The port asked at every sensitive boundary.

    ``blocked_among(user_id, others)``: of ``others``, those with a block in either direction.
    Implementations may also provide ``is_blocked(a, b)`` (a block in either direction);
    use ``is_pair_blocked`` to ask about one pair.
    """

    async def blocked_among(self, user_id: str, other_user_ids: Sequence[str]) -> set[str]: ...


class _NoBlocks:
    """No blocks at all (unit tests that do not exercise safety)."""

    async def blocked_among(self, user_id: str, other_user_ids: Sequence[str]) -> set[str]:  # noqa: ARG002
        return set()

    async def is_blocked(self, a: str, b: str) -> bool:  # noqa: ARG002
        return False


NO_BLOCKS_YET: BlockPolicy = _NoBlocks()


class StoreBlockPolicy:
    """BlockPolicy backed by the Block collection."""

    def __init__(self, store: BlockStore):
        self.store = store

    async def blocked_among(self, user_id: str, other_user_ids: Sequence[str]) -> set[str]:
        return await self.store.blocked_among(user_id, other_user_ids)

    async def is_blocked(self, a: str, b: str) -> bool:
        return await self.store.exists_either(a, b)


def block_policy_from_store(store: BlockStore) -> BlockPolicy:
    return StoreBlockPolicy(store)


async def is_pair_blocked(policy: BlockPolicy, a: str, b: str) -> bool:
    is_blocked = getattr(policy, "is_blocked", None)
    if is_blocked is not None:
        return await is_blocked(a, b)
    return b in await policy.blocked_among(a, [b])
