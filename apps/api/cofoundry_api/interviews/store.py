"""MongoDB persistence for interviews (port of apps/server/src/interviews/store.ts).

Every session mutation is ONE conditional replace on ``rev``, so concurrent requests (two tabs,
the deadline sweeper, background generation) can never overwrite each other's changes; the
loser re-reads and re-decides. Jobs use leases so a crashed worker's job is picked up again;
step results are saved as they finish, which makes retries idempotent (completed steps are not
re-run). Collections, index names and document shapes are those of the Express server
(migration 7); ``report_reviews`` (founder human review, migration 14) is new.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.models import iso
from ..db.mongo import Mongo
from ..db.transactions import Tx, session_opt
from .records import PRE_SUBMIT_STATUSES

_SESSION_IDS = ("briefId", "candidateUserId", "founderUserId", "recommendationBatchId")


def _oid(v: str) -> ObjectId:
    return ObjectId(v)


def _hex(v: Any) -> str:
    return str(v)


def session_to_doc(r: dict[str, Any]) -> dict[str, Any]:
    d = dict(r)
    _id = _oid(d.pop("id"))
    for f in _SESSION_IDS:
        d[f] = _oid(d[f])
    return {"_id": _id, **d}


def session_from_doc(d: dict[str, Any]) -> dict[str, Any]:
    r = dict(d)
    rid = _hex(r.pop("_id"))
    for f in _SESSION_IDS:
        r[f] = _hex(r[f])
    return {"id": rid, **r}


class InterviewStore:
    def __init__(self, mongo: Mongo):
        self.col = mongo.db["interview_sessions"]

    async def insert(self, record: dict[str, Any], tx: Tx | None = None) -> str:
        """'created' | 'exists' (same id: idempotent retry) | 'duplicate_pair'. Inside a
        transaction the duplicate-key error is re-raised (it aborts the transaction)."""
        try:
            await self.col.insert_one(session_to_doc(record), **session_opt(tx))
            return "created"
        except DuplicateKeyError:
            if tx is not None and tx.session is not None:
                raise
            same = await self.col.find_one({"_id": _oid(record["id"])}, {"_id": 1})
            return "exists" if same else "duplicate_pair"

    async def find_by_id(self, rid: str) -> dict[str, Any] | None:
        d = await self.col.find_one({"_id": _oid(rid)})
        return session_from_doc(d) if d else None

    async def find_by_pair(self, brief_id: str, candidate_user_id: str) -> dict[str, Any] | None:
        d = await self.col.find_one(
            {"briefId": _oid(brief_id), "candidateUserId": _oid(candidate_user_id)}
        )
        return session_from_doc(d) if d else None

    async def count_invited_since(self, founder_user_id: str, since: datetime) -> int:
        return await self.col.count_documents(
            {"founderUserId": _oid(founder_user_id), "invitedAt": {"$gte": since}}
        )

    async def list(
        self, filt: dict[str, Any], after: tuple[datetime, str] | None, limit: int
    ) -> list[dict[str, Any]]:
        """Newest first; returns up to limit + 1 so callers can tell whether another page exists."""
        q: dict[str, Any] = {}
        for k in ("founderUserId", "candidateUserId", "briefId"):
            if filt.get(k):
                q[k] = _oid(filt[k])
        if filt.get("status"):
            q["status"] = filt["status"]
        if after is not None:
            at, aid = after
            q["$or"] = [
                {"invitedAt": {"$lt": at}},
                {"invitedAt": at, "_id": {"$lt": _oid(aid)}},
            ]
        cursor = self.col.find(q).sort([("invitedAt", -1), ("_id", -1)]).limit(limit + 1)
        return [session_from_doc(d) async for d in cursor]

    async def replace(self, nxt: dict[str, Any], expected_rev: int) -> dict[str, Any] | None:
        """Writes ``nxt`` with rev = expected_rev + 1 only if the stored rev equals expected_rev."""
        doc = session_to_doc({**nxt, "rev": expected_rev + 1})
        _id = doc.pop("_id")
        res = await self.col.find_one_and_replace(
            {"_id": _id, "rev": expected_rev}, doc, return_document=ReturnDocument.AFTER
        )
        return session_from_doc(res) if res else None

    async def find_ids_needing_reconcile(self, now: datetime, limit: int) -> list[str]:
        cursor = self.col.find(
            {
                "$or": [
                    {"status": {"$in": ["invited", "accepted"]}, "expiresAt": {"$lte": now}},
                    {"status": "in_progress", "conversationDeadline": {"$lte": now}},
                    {"status": {"$in": ["in_progress", "coding"]}, "globalDeadline": {"$lte": now}},
                    {"status": "coding", "codingDeadline": {"$lte": now}},
                    {"generation.status": "running", "generation.leaseUntil": {"$lte": iso(now)}},
                    {"status": "submitted", "evaluationStatus": "none"},
                ]
            },
            {"_id": 1},
        ).limit(limit)
        return [_hex(d["_id"]) async for d in cursor]

    async def find_awaiting_evaluation(self, submitted_before: datetime, limit: int) -> list[str]:
        cursor = (
            self.col.find(
                {
                    "status": "submitted",
                    "evaluationStatus": "queued",
                    "submittedAt": {"$lte": submitted_before},
                },
                {"_id": 1},
            )
            .sort([("submittedAt", 1)])
            .limit(limit)
        )
        return [_hex(d["_id"]) async for d in cursor]

    async def find_pre_submit_for_brief(self, brief_id: str) -> list[dict[str, Any]]:
        cursor = self.col.find(
            {"briefId": _oid(brief_id), "status": {"$in": list(PRE_SUBMIT_STATUSES)}}
        )
        return [session_from_doc(d) async for d in cursor]

    async def find_pending_request_refunds(self, limit: int) -> list[str]:
        """Ended, never-started invitations whose interview request is still to be given back
        (``requestRefundPending``, written in the same replace as the ended status)."""
        cursor = self.col.find(
            {"status": {"$in": ["declined", "expired", "cancelled"]},
             "requestRefundPending": {"$exists": True}},
            {"_id": 1},
        ).limit(limit)
        return [_hex(d["_id"]) async for d in cursor]

    async def clear_request_refund(self, rid: str) -> None:
        """Marks the refund done. No ``rev`` bump: a concurrent replace from an older copy may
        write the marker back, which only causes one more (idempotent) release attempt."""
        await self.col.update_one({"_id": _oid(rid)}, {"$unset": {"requestRefundPending": ""}})

    async def find_terminal_to_minimize(self, cutoff: datetime, limit: int) -> list[str]:
        cursor = self.col.find(
            {
                "status": {"$in": ["declined", "expired", "cancelled"]},
                "minimizedAt": None,
                "updatedAt": {"$lt": cutoff},
            },
            {"_id": 1},
        ).limit(limit)
        return [_hex(d["_id"]) async for d in cursor]

    async def delete_invited_before(
        self, cutoff: datetime, except_ids: Iterable[str] = ()
    ) -> list[str]:
        """Hard delete (retention ceiling); sessions under a dispute hold are kept."""
        keep = set(except_ids)
        docs = [
            d["_id"]
            async for d in self.col.find({"invitedAt": {"$lt": cutoff}}, {"_id": 1})
            if _hex(d["_id"]) not in keep
        ]
        if not docs:
            return []
        await self.col.delete_many({"_id": {"$in": docs}})
        return [_hex(d) for d in docs]


def _job_from_doc(d: dict[str, Any]) -> dict[str, Any]:
    r = dict(d)
    rid = _hex(r.pop("_id"))
    r["sessionId"] = _hex(r["sessionId"])
    r["founderUserId"] = _hex(r["founderUserId"])
    return {"id": rid, **r}


class EvaluationJobStore:
    def __init__(self, mongo: Mongo, now=None):
        self.col = mongo.db["evaluation_jobs"]
        self._now = now

    def _clock(self) -> datetime:
        from ..core.models import utcnow

        return self._now() if self._now else utcnow()

    async def enqueue(self, job: dict[str, Any]) -> dict[str, Any]:
        """Idempotent per session: returns the existing job when one exists."""
        d = dict(job)
        doc = {
            "_id": _oid(d.pop("id")),
            **d,
            "sessionId": _oid(job["sessionId"]),
            "founderUserId": _oid(job["founderUserId"]),
        }
        try:
            await self.col.insert_one(doc)
            return job
        except DuplicateKeyError:
            existing = await self.col.find_one({"sessionId": _oid(job["sessionId"])})
            if existing is None:
                raise
            return _job_from_doc(existing)

    async def find_by_session(self, session_id: str) -> dict[str, Any] | None:
        d = await self.col.find_one({"sessionId": _oid(session_id)})
        return _job_from_doc(d) if d else None

    async def claim(self, now: datetime, owner: str, lease_ms: float) -> dict[str, Any] | None:
        """Claims the next runnable job (queued and due, or running with an expired lease)."""
        res = await self.col.find_one_and_update(
            {
                "$or": [
                    {"status": "queued", "nextRunAt": {"$lte": now}},
                    {"status": "running", "leaseUntil": {"$lte": now}},
                ]
            },
            {
                "$set": {
                    "status": "running",
                    "leaseOwner": owner,
                    "leaseUntil": now + timedelta(milliseconds=lease_ms),
                    "updatedAt": now,
                },
                "$inc": {"attempts": 1},
            },
            sort=[("nextRunAt", 1)],
            return_document=ReturnDocument.AFTER,
        )
        return _job_from_doc(res) if res else None

    async def save_steps(
        self, job_id: str, owner: str, steps: dict[str, Any], lease_until: datetime
    ) -> bool:
        res = await self.col.update_one(
            {"_id": _oid(job_id), "leaseOwner": owner, "status": "running"},
            {"$set": {"steps": steps, "leaseUntil": lease_until, "updatedAt": self._clock()}},
        )
        return res.modified_count == 1

    async def finish(
        self, job_id: str, owner: str, status: str, last_error_code: str | None, at: datetime
    ) -> bool:
        res = await self.col.update_one(
            {"_id": _oid(job_id), "leaseOwner": owner, "status": "running"},
            {
                "$set": {
                    "status": status,
                    "lastErrorCode": last_error_code,
                    "finishedAt": at,
                    "leaseOwner": None,
                    "leaseUntil": None,
                    "updatedAt": at,
                }
            },
        )
        return res.modified_count == 1

    async def reschedule(
        self, job_id: str, owner: str, next_run_at: datetime, last_error_code: str
    ) -> bool:
        res = await self.col.update_one(
            {"_id": _oid(job_id), "leaseOwner": owner, "status": "running"},
            {
                "$set": {
                    "status": "queued",
                    "nextRunAt": next_run_at,
                    "lastErrorCode": last_error_code,
                    "leaseOwner": None,
                    "leaseUntil": None,
                    "updatedAt": self._clock(),
                }
            },
        )
        return res.modified_count == 1

    async def requeue(
        self, session_id: str, now: datetime, max_attempts: int
    ) -> dict[str, Any] | None:
        """Failed -> queued with a fresh attempt budget (manual retry). None when not failed."""
        res = await self.col.find_one_and_update(
            {"sessionId": _oid(session_id), "status": "failed"},
            {
                "$set": {
                    "status": "queued",
                    "attempts": 0,
                    "maxAttempts": max_attempts,
                    "nextRunAt": now,
                    "finishedAt": None,
                    "updatedAt": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return _job_from_doc(res) if res else None

    async def cancel(self, session_id: str, at: datetime) -> None:
        await self.col.update_one(
            {"sessionId": _oid(session_id), "status": {"$in": ["queued", "running", "failed"]}},
            {
                "$set": {
                    "status": "cancelled",
                    "leaseOwner": None,
                    "leaseUntil": None,
                    "finishedAt": at,
                    "updatedAt": at,
                }
            },
        )

    async def delete_for_session(self, session_id: str) -> None:
        await self.col.delete_many({"sessionId": _oid(session_id)})


def _report_from_doc(d: dict[str, Any]) -> dict[str, Any]:
    r = dict(d)
    rid = _hex(r.pop("_id"))
    r["sessionId"] = _hex(r["sessionId"])
    return {"id": rid, **r}


class ReportStore:
    def __init__(self, mongo: Mongo):
        self.col = mongo.db["interview_reports"]

    async def insert(self, report: dict[str, Any]) -> dict[str, Any]:
        """Idempotent on (sessionId, version)."""
        d = dict(report)
        doc = {"_id": _oid(d.pop("id")), **d, "sessionId": _oid(report["sessionId"])}
        try:
            await self.col.insert_one(doc)
            return report
        except DuplicateKeyError:
            existing = await self.col.find_one(
                {"sessionId": _oid(report["sessionId"]), "version": report["version"]}
            )
            if existing is None:
                raise
            return _report_from_doc(existing)

    async def find_latest(self, session_id: str) -> dict[str, Any] | None:
        cursor = self.col.find({"sessionId": _oid(session_id)}).sort([("version", -1)]).limit(1)
        async for d in cursor:
            return _report_from_doc(d)
        return None

    async def delete_for_session(self, session_id: str) -> None:
        await self.col.delete_many({"sessionId": _oid(session_id)})


def _review_from_doc(d: dict[str, Any]) -> dict[str, Any]:
    r = dict(d)
    rid = _hex(r.pop("_id"))
    r["interviewId"] = _hex(r["interviewId"])
    r["founderUserId"] = _hex(r["founderUserId"])
    return {"id": rid, **r}


class ReviewStore:
    """Founder human reviews (``report_reviews``): one immutable document per revision, unique
    on (interviewId, revision), so the history is the set of previous revisions and two
    concurrent saves of the same revision cannot both win."""

    def __init__(self, mongo: Mongo):
        self.col = mongo.db["report_reviews"]

    async def insert(self, review: dict[str, Any]) -> bool:
        """False when that revision already exists (lost a concurrent save)."""
        d = dict(review)
        doc = {
            "_id": _oid(d.pop("id")),
            **d,
            "interviewId": _oid(review["interviewId"]),
            "founderUserId": _oid(review["founderUserId"]),
        }
        try:
            await self.col.insert_one(doc)
            return True
        except DuplicateKeyError:
            return False

    async def latest(self, interview_id: str) -> dict[str, Any] | None:
        cursor = (
            self.col.find({"interviewId": _oid(interview_id)}).sort([("revision", -1)]).limit(1)
        )
        async for d in cursor:
            return _review_from_doc(d)
        return None

    async def history(self, interview_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Every revision, newest first."""
        cursor = (
            self.col.find({"interviewId": _oid(interview_id)})
            .sort([("revision", -1)])
            .limit(limit)
        )
        return [_review_from_doc(d) async for d in cursor]

    async def delete_for_session(self, interview_id: str) -> None:
        await self.col.delete_many({"interviewId": _oid(interview_id)})
