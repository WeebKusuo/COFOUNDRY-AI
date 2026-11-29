"""Idempotency for POST creates and transitions (port of apps/server/src/http/idempotency.ts).

The (actor, route, key) record is reserved BEFORE the mutation and stores the resource id the
mutation will use. A retry after a crash finds the reservation and repeats the mutation for the
same id — which operations make safe — instead of creating a duplicate. A completed key
replays the current resource with the original status after re-checking access. The same key
with a different body is 409 IDEMPOTENCY_CONFLICT. A failed attempt releases its reservation.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Generic, TypeVar

from bson import ObjectId
from fastapi import Request
from pymongo.errors import DuplicateKeyError

from ..db.mongo import Mongo
from .canonical import canonical_json, sha256_hex
from .errors import AppError
from .models import utcnow
from .validation import is_uuid

IDEMPOTENCY_HEADER = "Idempotency-Key"
RETENTION = timedelta(hours=24)
T = TypeVar("T")


@dataclass
class IdempotencyRecord:
    actor_user_id: str
    route: str
    key: str
    body_hash: str
    resource_id: str
    response_status: int | None
    expires_at: datetime


@dataclass
class Outcome(Generic[T]):
    status: int
    data: T


class IdempotencyStore:
    def __init__(self, mongo: Mongo):
        self.col = mongo.db["idempotency_records"]

    @staticmethod
    def _from(doc: dict[str, Any]) -> IdempotencyRecord:
        return IdempotencyRecord(
            actor_user_id=str(doc["actorUserId"]),
            route=doc["route"],
            key=doc["key"],
            body_hash=doc["bodyHash"],
            resource_id=doc["resourceId"],
            response_status=doc.get("responseStatus"),
            expires_at=doc["expiresAt"],
        )

    async def reserve(self, r: IdempotencyRecord) -> tuple[bool, IdempotencyRecord | None]:
        now = utcnow()
        try:
            await self.col.insert_one({
                "actorUserId": ObjectId(r.actor_user_id),
                "route": r.route,
                "key": r.key,
                "bodyHash": r.body_hash,
                "resourceId": r.resource_id,
                "responseStatus": r.response_status,
                "expiresAt": r.expires_at,
                "createdAt": now,
                "updatedAt": now,
            })
            return True, None
        except DuplicateKeyError:
            doc = await self.col.find_one(
                {"actorUserId": ObjectId(r.actor_user_id), "route": r.route, "key": r.key}
            )
            if not doc:
                raise
            return False, self._from(doc)

    async def complete(self, actor: str, route: str, key: str, status: int) -> None:
        await self.col.update_one(
            {"actorUserId": ObjectId(actor), "route": route, "key": key},
            {"$set": {"responseStatus": status, "updatedAt": utcnow()}},
        )

    async def release(self, actor: str, route: str, key: str) -> None:
        await self.col.delete_one({"actorUserId": ObjectId(actor), "route": route, "key": key})

    async def purge_expired(self, now: datetime) -> int:
        res = await self.col.delete_many({"expiresAt": {"$lte": now}})
        return res.deleted_count


def idempotency_key_of(request: Request) -> str:
    value = request.headers.get(IDEMPOTENCY_HEADER)
    if not is_uuid(value):
        raise AppError(
            "BAD_REQUEST", "Send an Idempotency-Key header (a UUID) with this request."
        )
    return value.lower()  # type: ignore[union-attr]


async def run_idempotent(
    *,
    store: IdempotencyStore,
    request: Request,
    actor_id: str,
    route: str,
    body: Any,
    resource_id: str,
    execute: Callable[[str], Awaitable[Outcome[T]]],
    replay: Callable[[str], Awaitable[T]],
    now: Callable[[], datetime] = utcnow,
) -> Outcome[T]:
    key = idempotency_key_of(request)
    body_hash = sha256_hex(canonical_json(body if body is not None else {}))
    record = IdempotencyRecord(
        actor_user_id=actor_id,
        route=route,
        key=key,
        body_hash=body_hash,
        resource_id=resource_id,
        response_status=None,
        expires_at=now() + RETENTION,
    )
    reserved, existing = await store.reserve(record)
    if not reserved and existing is not None and existing.expires_at <= now():
        await store.release(actor_id, route, key)
        reserved, existing = await store.reserve(record)

    rid = resource_id
    if not reserved and existing is not None:
        if existing.body_hash != body_hash:
            raise AppError(
                "IDEMPOTENCY_CONFLICT",
                "This Idempotency-Key was already used with a different request.",
            )
        if existing.response_status is not None:
            return Outcome(existing.response_status, await replay(existing.resource_id))
        rid = existing.resource_id  # first attempt in flight or crashed: repeat for the same id

    try:
        outcome = await execute(rid)
    except BaseException:
        if reserved:
            await store.release(actor_id, route, key)
        raise
    await store.complete(actor_id, route, key, outcome.status)
    return outcome
