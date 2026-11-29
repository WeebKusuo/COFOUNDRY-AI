"""Single-use email tokens: email verification (24 h) and password reset (30 min).

Only the SHA-256 of a token is stored. Up to three tokens per purpose may be live at once
(requesting a new link never kills the owner's earlier one); redeeming is an atomic
compare-and-set on ``usedAt`` so a token works exactly once, and it retires the siblings.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from bson import ObjectId
from pymongo import ReturnDocument

from ..core.crypto import random_token, sha256
from ..core.models import utcnow
from ..db.mongo import Mongo

TokenPurpose = Literal["verify_email", "reset_password"]
MAX_LIVE_TOKENS = 3
TOKEN_TTL: dict[str, timedelta] = {
    "verify_email": timedelta(hours=24),
    "reset_password": timedelta(minutes=30),
}


class EmailTokenStore:
    def __init__(self, mongo: Mongo, now=utcnow):
        self.col = mongo.db["email_tokens"]
        self._now = now

    async def issue(self, user_id: str, purpose: TokenPurpose) -> str:
        """Issues a new token WITHOUT invalidating earlier unexpired ones: otherwise anyone who
        knows an address could keep killing the owner's reset link. Redeeming any token
        invalidates its siblings, and at most MAX_LIVE_TOKENS stay live (oldest retired)."""
        now = self._now()
        live = self.col.find(
            {"userId": ObjectId(user_id), "purpose": purpose, "usedAt": None,
             "expiresAt": {"$gt": now}}, {"_id": 1},
        ).sort("createdAt", -1).skip(MAX_LIVE_TOKENS - 1)
        stale = [d["_id"] async for d in live]
        if stale:
            await self.col.update_many({"_id": {"$in": stale}},
                                       {"$set": {"usedAt": now, "supersededAt": now}})
        token = random_token()
        await self.col.insert_one({
            "userId": ObjectId(user_id),
            "purpose": purpose,
            "tokenHash": sha256(token),
            "createdAt": now,
            "expiresAt": now + TOKEN_TTL[purpose],
            "usedAt": None,
        })
        return token

    async def issued_since(self, user_id: str, purpose: TokenPurpose, since: datetime) -> bool:
        """Whether a token of ``purpose`` was issued for the user after ``since`` (throttles)."""
        doc = await self.col.find_one(
            {"userId": ObjectId(user_id), "purpose": purpose, "createdAt": {"$gt": since}},
            {"_id": 1},
        )
        return doc is not None

    async def redeem(self, token: str, purpose: TokenPurpose) -> str | None:
        """Returns the user id when the token is valid, unused and unexpired; marks it used."""
        if not token or len(token) > 128:
            return None
        now = self._now()
        doc = await self.col.find_one_and_update(
            {"tokenHash": sha256(token), "purpose": purpose, "usedAt": None,
             "expiresAt": {"$gt": now}},
            {"$set": {"usedAt": now}},
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None
        await self.col.update_many(
            {"userId": doc["userId"], "purpose": purpose, "usedAt": None},
            {"$set": {"usedAt": now, "supersededAt": now}},
        )
        return str(doc["userId"])

    async def retire(self, user_id: str, purpose: TokenPurpose) -> int:
        """Marks every live token of ``purpose`` for the user as used (the account was
        re-secured: password change, sessions revoked, two-step verification reset)."""
        if not ObjectId.is_valid(user_id):
            return 0
        now = self._now()
        res = await self.col.update_many(
            {"userId": ObjectId(user_id), "purpose": purpose, "usedAt": None},
            {"$set": {"usedAt": now, "retiredAt": now}},
        )
        return res.modified_count

    async def purge(self, now: datetime) -> int:
        res = await self.col.delete_many({"expiresAt": {"$lte": now - timedelta(days=7)}})
        return res.deleted_count
