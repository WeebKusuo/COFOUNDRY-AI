"""Persistence for collaboration (Contract Section 16). Port of
``apps/server/src/collaboration/store.ts``.

Lifetime pair uniqueness and "one match per request / per pair" and "one sprint per match" are
unique indexes (migration 8), the final protection against concurrent writers; services add
transactions on top. Id fields are stored as ObjectIds exactly like the Express server.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId

from ..core.models import is_object_id
from ..core.pagination import PageRequest, page_filter
from ..db.mongo import Mongo
from ..db.records import RecordCollection
from ..db.transactions import Tx
from .records import MatchRecord, MatchRequestRecord, TrialSprintRecord

COLLABORATION_COLLECTIONS = {
    "requests": "match_requests",
    "matches": "matches",
    "sprints": "trial_sprints",
}

NEWEST = [("createdAt", -1), ("_id", -1)]


def _oid(v: str) -> Any:
    return ObjectId(v) if is_object_id(v) else v


def involving(user_id: str, other_user_id: str | None = None) -> dict[str, Any]:
    if other_user_id:
        return {"$or": [
            {"founderUserId": _oid(user_id), "candidateUserId": _oid(other_user_id)},
            {"founderUserId": _oid(other_user_id), "candidateUserId": _oid(user_id)},
        ]}
    return {"$or": [{"founderUserId": _oid(user_id)}, {"candidateUserId": _oid(user_id)}]}


class MatchRequestStore:
    def __init__(self, mongo: Mongo):
        self.c: RecordCollection[MatchRequestRecord] = RecordCollection(
            mongo, COLLABORATION_COLLECTIONS["requests"], MatchRequestRecord,
            id_fields=("briefId", "candidateUserId", "founderUserId", "interviewId", "matchId"),
        )

    async def insert(self, r: MatchRequestRecord, tx: Tx | None = None) -> str:
        return await self.c.insert(r, tx)

    async def find_by_id(self, rid: str, tx: Tx | None = None) -> MatchRequestRecord | None:
        return await self.c.find_by_id(rid, tx)

    async def find_by_pair(self, brief_id: str, candidate_user_id: str,
                           tx: Tx | None = None) -> MatchRequestRecord | None:
        return await self.c.find_one({"briefId": brief_id, "candidateUserId": candidate_user_id}, tx)

    async def replace(self, nxt: MatchRequestRecord, expected_rev: int,
                      tx: Tx | None = None) -> MatchRequestRecord | None:
        return await self.c.replace(nxt, expected_rev, tx)

    async def list(self, *, founder_user_id: str | None = None,
                   candidate_user_id: str | None = None, status: str | None = None,
                   interview_id: str | None = None, page: PageRequest) -> list[MatchRequestRecord]:
        """Newest first; up to limit + 1."""
        q: dict[str, Any] = {}
        if founder_user_id:
            q["founderUserId"] = founder_user_id
        if candidate_user_id:
            q["candidateUserId"] = candidate_user_id
        if status:
            q["status"] = status
        if interview_id:
            q["interviewId"] = interview_id
        q.update(page_filter(page.after))
        return await self.c.find(q, sort=NEWEST, limit=page.limit + 1)

    async def count_created_since(self, founder_user_id: str, since: datetime) -> int:
        return await self.c.count({"founderUserId": founder_user_id, "createdAt": {"$gte": since}})

    async def find_pending_involving(self, user_id: str, other_user_id: str | None = None,
                                     tx: Tx | None = None) -> list[MatchRequestRecord]:
        return await self.c.find({"status": "pending", **involving(user_id, other_user_id)}, tx=tx)

    async def find_pending_for_brief(self, brief_id: str) -> list[MatchRequestRecord]:
        return await self.c.find({"briefId": brief_id, "status": "pending"})

    async def find_expired_pending_ids(self, now: datetime, limit: int) -> list[str]:
        rows = await self.c.find({"status": "pending", "expiresAt": {"$lte": now}}, limit=limit)
        return [r.id for r in rows]

    async def find_recently_accepted_ids(self, since: datetime, limit: int) -> list[str]:
        """Requests accepted since ``since`` (the sweep checks each one has its match)."""
        rows = await self.c.find({"status": "accepted", "respondedAt": {"$gte": since}},
                                 sort=[("respondedAt", -1)], limit=limit)
        return [r.id for r in rows]


class MatchStore:
    def __init__(self, mongo: Mongo):
        self.c: RecordCollection[MatchRecord] = RecordCollection(
            mongo, COLLABORATION_COLLECTIONS["matches"], MatchRecord,
            id_fields=("requestId", "briefId", "founderUserId", "candidateUserId", "interviewId",
                       "sprintId"),
        )

    async def insert(self, m: MatchRecord, tx: Tx | None = None) -> str:
        return await self.c.insert(m, tx)

    async def find_by_id(self, mid: str, tx: Tx | None = None) -> MatchRecord | None:
        return await self.c.find_by_id(mid, tx)

    async def find_by_request(self, request_id: str, tx: Tx | None = None) -> MatchRecord | None:
        return await self.c.find_one({"requestId": request_id}, tx)

    async def replace(self, nxt: MatchRecord, expected_rev: int,
                      tx: Tx | None = None) -> MatchRecord | None:
        return await self.c.replace(nxt, expected_rev, tx)

    async def list(self, *, user_id: str, role: str, status: str | None = None,
                   page: PageRequest) -> list[MatchRecord]:
        q: dict[str, Any] = {"founderUserId" if role == "founder" else "candidateUserId": user_id}
        if status:
            q["status"] = status
        q.update(page_filter(page.after))
        return await self.c.find(q, sort=NEWEST, limit=page.limit + 1)

    async def find_active_involving(self, user_id: str, other_user_id: str | None = None,
                                    tx: Tx | None = None) -> list[MatchRecord]:
        return await self.c.find({"status": "active", **involving(user_id, other_user_id)}, tx=tx)

    async def find_active_for_brief(self, brief_id: str) -> list[MatchRecord]:
        return await self.c.find({"briefId": brief_id, "status": "active"})

    async def find_dormant_ids(self, cutoff: datetime, limit: int) -> list[str]:
        """Active matches with no sprint that started before ``cutoff``."""
        rows = await self.c.find(
            {"status": "active", "sprintId": None, "startedAt": {"$lte": cutoff}}, limit=limit
        )
        return [m.id for m in rows]

    async def exists_between(self, a: str, b: str) -> bool:
        """Any match (any status) between the two users."""
        return await self.c.count(involving(a, b)) > 0


class SprintStore:
    def __init__(self, mongo: Mongo):
        self.c: RecordCollection[TrialSprintRecord] = RecordCollection(
            mongo, COLLABORATION_COLLECTIONS["sprints"], TrialSprintRecord,
            id_fields=("matchId", "founderUserId", "candidateUserId", "proposerUserId",
                       "contributorUserId", "reviewerUserId"),
        )

    async def insert(self, s: TrialSprintRecord, tx: Tx | None = None) -> str:
        return await self.c.insert(s, tx)

    async def find_by_id(self, sid: str, tx: Tx | None = None) -> TrialSprintRecord | None:
        return await self.c.find_by_id(sid, tx)

    async def find_by_match(self, match_id: str, tx: Tx | None = None) -> TrialSprintRecord | None:
        return await self.c.find_one({"matchId": match_id}, tx)

    async def replace(self, nxt: TrialSprintRecord, expected_rev: int,
                      tx: Tx | None = None) -> TrialSprintRecord | None:
        return await self.c.replace(nxt, expected_rev, tx)

    async def find_due_ids(self, now: datetime, review_cutoff: datetime, ack_cutoff: datetime,
                           limit: int) -> list[str]:
        """Non-terminal sprints whose deadline, review window or acknowledgement window passed."""
        from ..core.models import iso

        rows = await self.c.find({"$or": [
            {"status": {"$in": ["proposed", "awaiting_approval", "active"]},
             "terms.deadline": {"$lte": iso(now)}},
            {"status": "submitted", "submittedAt": {"$lte": review_cutoff}},
            {"status": "reviewed", "reviewedAt": {"$lte": ack_cutoff}},
        ]}, limit=limit)
        return [s.id for s in rows]

    async def count_completed_for_founder(self, founder_user_id: str) -> int:
        return await self.c.count({"founderUserId": founder_user_id, "status": "completed"})

    async def find_claim_due_ids(self, now: datetime, limit: int) -> list[str]:
        """Ended sprints whose payment claim window is still open but has passed."""
        rows = await self.c.find({"status": "cancelled", "paymentClaimState": "open",
                                  "paymentClaimDeadline": {"$lte": now}},
                                 sort=[("paymentClaimDeadline", 1)], limit=limit)
        return [s.id for s in rows]

    async def find_started(self, statuses: tuple[str, ...], limit: int) -> list[TrialSprintRecord]:
        """Sprints in ``statuses`` that have started (``startedAt`` set), oldest first."""
        return await self.c.find({"status": {"$in": list(statuses)}, "startedAt": {"$ne": None}},
                                 sort=[("startedAt", 1), ("_id", 1)], limit=limit)
