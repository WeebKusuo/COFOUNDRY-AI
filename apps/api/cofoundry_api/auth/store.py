"""Identity persistence (port of apps/server/src/auth/store.ts, extended).

Every write is a single-document atomic operation; MFA step and recovery-code consumption
are compare-and-set updates so two concurrent requests can never both use one code.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.models import is_object_id, utcnow
from ..db.mongo import Mongo
from ..db.records import RecordCollection
from .models import SessionRecord, UserRecord


class EmailTaken(Exception):
    pass


_MFA_FAILURES_CLEARED: dict[str, Any] = {"mfaFailures": 0, "mfaAlertedAt": None,
                                         "mfaLockedAt": None}
#: Forgets every browser's device-cookie entry for the account (see ``auth/device.py``).
_FORGET_DEVICES: dict[str, int] = {"deviceEpoch": 1}


class IdentityStore:
    def __init__(self, mongo: Mongo):
        self.users = RecordCollection(mongo, "users", UserRecord, omit_if_none=("seedKey",))
        self.sessions = RecordCollection(mongo, "sessions", SessionRecord, ("userId", "mfaPendingUserId"))

    # ---------------------------------------------------------------- users
    async def find_user_by_email(self, email_lower: str) -> UserRecord | None:
        return await self.users.find_one({"emailLower": email_lower})

    async def find_user_by_id(self, user_id: str | None) -> UserRecord | None:
        if not is_object_id(user_id):
            return None
        return await self.users.find_by_id(user_id)  # type: ignore[arg-type]

    async def find_users_by_ids(self, ids: list[str]) -> list[UserRecord]:
        valid = [ObjectId(i) for i in ids if is_object_id(i)]
        if not valid:
            return []
        return await self.users.find({"_id": {"$in": valid}})

    async def list_active_user_ids_in_cohort(self, cohort_id: str, role: str) -> list[str]:
        cursor = self.users.col.find(
            {"cohortId": cohort_id, "roles": role, "status": "active"}, {"_id": 1}
        )
        return [str(d["_id"]) async for d in cursor]

    async def create_user(self, user: UserRecord) -> UserRecord:
        try:
            await self.users.col.insert_one(self.users.to_doc(user))
        except DuplicateKeyError as exc:
            if "emailLower" in (exc.details or {}).get("keyPattern", {}):
                raise EmailTaken() from exc
            raise
        return user

    async def _update_user(self, user_id: str, update: dict[str, Any],
                           extra_filter: dict[str, Any] | None = None) -> UserRecord | None:
        if not is_object_id(user_id):
            return None
        update.setdefault("$set", {})["updatedAt"] = utcnow()
        doc = await self.users.col.find_one_and_update(
            {"_id": ObjectId(user_id), **(extra_filter or {})},
            update,
            return_document=ReturnDocument.AFTER,
        )
        return self.users.from_doc(doc) if doc else None

    async def set_password(self, user_id: str, password_hash: str, *, bump_auth_version: bool):
        """With ``bump_auth_version`` (reset, change) every session ends and every browser's
        device-cookie entry for the account stops counting as the owner's."""
        update: dict[str, Any] = {
            "$set": {"passwordHash": password_hash, "passwordChangedAt": utcnow()}
        }
        if bump_auth_version:
            update["$inc"] = {"authVersion": 1, **_FORGET_DEVICES}
        return await self._update_user(user_id, update)

    async def rehash_password(self, user_id: str, old_hash: str, new_hash: str) -> None:
        await self._update_user(user_id, {"$set": {"passwordHash": new_hash}},
                                {"passwordHash": old_hash})

    async def mark_email_verified(self, user_id: str, at: datetime) -> UserRecord | None:
        return await self._update_user(
            user_id, {"$set": {"emailVerifiedAt": at}}, {"emailVerifiedAt": None}
        ) or await self.find_user_by_id(user_id)

    async def record_login(self, user_id: str, at: datetime) -> None:
        await self._update_user(user_id, {"$set": {"lastLoginAt": at}})

    async def bump_auth_version(self, user_id: str) -> UserRecord | None:
        return await self._update_user(user_id, {"$inc": {"authVersion": 1}})

    async def forget_devices(self, user_id: str) -> UserRecord | None:
        """Bumps ``deviceEpoch``: no browser's device cookie counts as the owner's any more
        ("sign out other devices", "sign out everywhere")."""
        return await self._update_user(user_id, {"$inc": dict(_FORGET_DEVICES)})

    async def set_roles(self, user_id: str, roles: list[str]) -> UserRecord | None:
        # Role changes invalidate sessions so a demoted user loses access immediately.
        return await self._update_user(user_id, {"$set": {"roles": roles}, "$inc": {"authVersion": 1}})

    async def suspend_user(self, user_id: str) -> bool:
        """status -> suspended and authVersion + 1: every session is rejected at once."""
        u = await self._update_user(user_id, {"$set": {"status": "suspended"}, "$inc": {"authVersion": 1}})
        return u is not None

    async def reactivate_user(self, user_id: str) -> UserRecord | None:
        return await self._update_user(user_id, {"$set": {"status": "active"}}, {"status": "suspended"})

    # --- MFA ---------------------------------------------------------------
    async def set_pending_totp(self, user_id: str, sealed: str) -> UserRecord | None:
        return await self._update_user(user_id, {"$set": {"totpPendingSecretEnc": sealed}})

    async def enable_totp(self, user_id: str, expected_pending: str, sealed: str, step: int,
                          recovery_hashes: list[str]) -> UserRecord | None:
        """CAS on the pending ciphertext: a restarted setup cannot enable a stale seed. Bumps
        authVersion: sessions from before enrolment never proved the second factor and end."""
        return await self._update_user(
            user_id,
            {"$set": {
                "totpSecretEnc": sealed, "totpPendingSecretEnc": None,
                "totpEnabledAt": utcnow(), "totpLastStep": step,
                "recoveryCodeHashes": recovery_hashes, **_MFA_FAILURES_CLEARED,
            }, "$inc": {"authVersion": 1}},
            {"totpPendingSecretEnc": expected_pending},
        )

    async def disable_totp(self, user_id: str) -> UserRecord | None:
        """Turns two-step verification off, clears the second-factor failure streak and lock,
        and bumps authVersion so every session ends. Also the building block of the operator
        and administrator MFA resets (``cli reset-mfa``, ``POST /admin/users/{id}/mfa/reset``),
        which delete the user's sessions as well. Also bumps ``deviceEpoch``: browsers that
        signed in before the reset are no longer recognised as the owner's."""
        return await self._update_user(
            user_id,
            {"$set": {"totpSecretEnc": None, "totpPendingSecretEnc": None, "totpEnabledAt": None,
                      "totpLastStep": 0, "recoveryCodeHashes": [], **_MFA_FAILURES_CLEARED},
             "$inc": {"authVersion": 1, **_FORGET_DEVICES}},
        )

    async def replace_recovery_codes(self, user_id: str, hashes: list[str]) -> UserRecord | None:
        return await self._update_user(user_id, {"$set": {"recoveryCodeHashes": hashes}})

    async def reseal_totp_secret(self, user_id: str, expected: str, sealed: str, *,
                                 pending: bool = False) -> bool:
        """Re-encrypts a TOTP seed with the primary data key (CAS on the old ciphertext)."""
        field = "totpPendingSecretEnc" if pending else "totpSecretEnc"
        if not is_object_id(user_id):
            return False
        res = await self.users.col.update_one(
            {"_id": ObjectId(user_id), field: expected},
            {"$set": {field: sealed, "updatedAt": utcnow()}},
        )
        return res.modified_count == 1

    def users_with_sealed_secrets(self):
        """Every user holding an encrypted TOTP seed (active or pending), for key rotation."""
        return self.users.col.find(
            {"$or": [{"totpSecretEnc": {"$type": "string"}},
                     {"totpPendingSecretEnc": {"$type": "string"}}]},
            {"_id": 1, "totpSecretEnc": 1, "totpPendingSecretEnc": 1, "recoveryCodeHashes": 1},
        )

    # --- consecutive second-factor failures at sign-in (persistent, unlike the limiter) -----
    async def record_mfa_failure(self, user_id: str) -> int:
        """Counts one wrong second-factor code; returns the consecutive count."""
        doc = await self.users.col.find_one_and_update(
            {"_id": ObjectId(user_id)},
            {"$inc": {"mfaFailures": 1}, "$set": {"updatedAt": utcnow()}},
            projection={"mfaFailures": 1},
            return_document=ReturnDocument.AFTER,
        )
        return int(doc.get("mfaFailures", 0)) if doc else 0

    async def mark_mfa_alerted(self, user_id: str, at: datetime) -> bool:
        """True for the one caller that flips the alert flag for the current streak."""
        res = await self.users.col.update_one(
            {"_id": ObjectId(user_id), "mfaAlertedAt": None},
            {"$set": {"mfaAlertedAt": at, "updatedAt": at}},
        )
        return res.modified_count == 1

    async def lock_mfa_codes(self, user_id: str, at: datetime) -> bool:
        """Stops authenticator codes at sign-in (recovery codes and a password reset unlock)."""
        res = await self.users.col.update_one(
            {"_id": ObjectId(user_id), "mfaLockedAt": None},
            {"$set": {"mfaLockedAt": at, "updatedAt": at}},
        )
        return res.modified_count == 1

    async def clear_mfa_failures(self, user_id: str) -> None:
        """Ends the streak (successful second factor, password reset). No write when clean."""
        if not is_object_id(user_id):
            return
        await self.users.col.update_one(
            {"_id": ObjectId(user_id),
             "$or": [{"mfaFailures": {"$gt": 0}}, {"mfaAlertedAt": {"$ne": None}},
                     {"mfaLockedAt": {"$ne": None}}]},
            {"$set": {**_MFA_FAILURES_CLEARED, "updatedAt": utcnow()}},
        )

    async def start_device_tracking(self, user_id: str, at: datetime) -> None:
        await self.users.col.update_one(
            {"_id": ObjectId(user_id), "deviceTrackingSince": None},
            {"$set": {"deviceTrackingSince": at}},
        )

    async def consume_totp_step(self, user_id: str, step: int) -> bool:
        """Accepts a TOTP time step only if it is newer than the last one used (no replay)."""
        res = await self.users.col.update_one(
            {"_id": ObjectId(user_id), "$or": [{"totpLastStep": {"$lt": step}},
                                                {"totpLastStep": {"$exists": False}}]},
            {"$set": {"totpLastStep": step, "updatedAt": utcnow()}},
        )
        return res.modified_count == 1

    async def consume_recovery_code(self, user_id: str, code_hashes: str | list[str]) -> bool:
        """Atomically removes the stored digest of one code. ``code_hashes`` are the possible
        digests of the SAME code (current key, previous keys, legacy SHA-256): at most one is
        stored, and the CAS means two concurrent requests cannot both use it."""
        candidates = [code_hashes] if isinstance(code_hashes, str) else list(code_hashes)
        res = await self.users.col.update_one(
            {"_id": ObjectId(user_id), "recoveryCodeHashes": {"$in": candidates}},
            {"$pull": {"recoveryCodeHashes": {"$in": candidates}},
             "$set": {"updatedAt": utcnow()}},
        )
        return res.modified_count == 1

    # ---------------------------------------------------------------- sessions
    async def create_session(self, s: SessionRecord) -> SessionRecord:
        await self.sessions.col.insert_one(self.sessions.to_doc(s))
        return s

    async def find_session_by_token_hash(self, token_hash: str) -> SessionRecord | None:
        return await self.sessions.find_one({"tokenHash": token_hash})

    async def touch_session(self, session_id: str, at: datetime) -> None:
        await self.sessions.col.update_one(
            {"_id": ObjectId(session_id)}, {"$set": {"lastSeenAt": at, "updatedAt": at}}
        )

    async def set_session_csrf(self, session_id: str, csrf_hash: str) -> bool:
        res = await self.sessions.col.update_one(
            {"_id": ObjectId(session_id)}, {"$set": {"csrfTokenHash": csrf_hash}}
        )
        return res.matched_count == 1

    async def increment_mfa_attempts(self, session_id: str) -> int:
        doc = await self.sessions.col.find_one_and_update(
            {"_id": ObjectId(session_id)},
            {"$inc": {"mfaAttempts": 1}},
            return_document=ReturnDocument.AFTER,
        )
        return int(doc.get("mfaAttempts", 0)) if doc else 10**6

    async def mark_session_mfa_verified(self, session_id: str) -> None:
        await self.sessions.col.update_one(
            {"_id": ObjectId(session_id)}, {"$set": {"mfaVerified": True}}
        )

    async def delete_session(self, session_id: str) -> None:
        await self.sessions.col.delete_one({"_id": ObjectId(session_id)})

    async def delete_user_session(self, user_id: str, session_id: str) -> bool:
        if not is_object_id(session_id):
            return False
        res = await self.sessions.col.delete_one(
            {"_id": ObjectId(session_id), "userId": ObjectId(user_id)}
        )
        return res.deleted_count == 1

    async def list_user_sessions(self, user_id: str) -> list[SessionRecord]:
        return await self.sessions.find(
            {"userId": ObjectId(user_id)}, sort=[("lastSeenAt", -1)], limit=50
        )

    async def delete_sessions_for_user(self, user_id: str, *, except_id: str | None = None) -> int:
        if not is_object_id(user_id):
            return 0
        q: dict[str, Any] = {"userId": ObjectId(user_id)}
        if except_id:
            q["_id"] = {"$ne": ObjectId(except_id)}
        res = await self.sessions.col.delete_many(q)
        return res.deleted_count

    async def delete_expired_sessions(self, now: datetime, idle_before: datetime) -> int:
        a = await self.sessions.col.delete_many({"expiresAt": {"$lte": now}})
        b = await self.sessions.col.delete_many(
            {"userId": {"$ne": None}, "lastSeenAt": {"$lt": idle_before}}
        )
        return a.deleted_count + b.deleted_count
