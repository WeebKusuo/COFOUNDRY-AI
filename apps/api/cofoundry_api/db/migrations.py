"""Versioned, append-only migrations (port of apps/server/src/db/migrations.ts).

Versions 1-8 are byte-for-byte the Express server's (same collection, index names and
options), so a database migrated by either backend is recognised as up to date by the other.
Every ``up`` is idempotent. Never edit or reorder an applied migration; append a new one.
Run: ``python -m cofoundry_api.cli migrate``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pymongo import ASCENDING as A
from pymongo import DESCENDING as D

from ..core.logs import get_logger
from ..core.models import utcnow
from .mongo import CAPABILITY_COLLECTION, Mongo

MIGRATIONS_COLLECTION = "schema_migrations"
log = get_logger("migrations")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: Callable[[Mongo], Awaitable[None]]


async def ensure_collection(m: Mongo, name: str) -> None:
    if not await m.db.list_collection_names(filter={"name": name}):
        try:
            await m.db.create_collection(name)
        except Exception as exc:  # noqa: BLE001 — concurrent creation
            if "already exists" not in str(exc):
                raise


async def _m1(m: Mongo) -> None:
    await ensure_collection(m, MIGRATIONS_COLLECTION)
    await ensure_collection(m, CAPABILITY_COLLECTION)


async def _m2(m: Mongo) -> None:
    await ensure_collection(m, "users")
    await ensure_collection(m, "sessions")
    users = m.db["users"]
    await users.create_index([("emailLower", A)], unique=True, name="emailLower_unique")
    await users.create_index([("seedKey", A)], unique=True, sparse=True, name="seedKey_unique")
    s = m.db["sessions"]
    await s.create_index([("tokenHash", A)], unique=True, name="tokenHash_unique")
    await s.create_index([("expiresAt", A)], name="expiresAt")
    await s.create_index([("lastSeenAt", A)], name="lastSeenAt")
    await s.create_index([("userId", A)], name="userId")


async def _m3(m: Mongo) -> None:
    for name in ("candidate_profiles", "founder_profiles", "consent_records"):
        await ensure_collection(m, name)
    await m.db["candidate_profiles"].create_index([("userId", A)], unique=True, name="userId_unique")
    await m.db["founder_profiles"].create_index([("userId", A)], unique=True, name="userId_unique")
    c = m.db["consent_records"]
    await c.create_index([("activeKey", A)], unique=True, sparse=True, name="active_consent_unique")
    await c.create_index([("userId", A), ("purpose", A)], name="userId_purpose")


async def _m4(m: Mongo) -> None:
    for name in ("startup_briefs", "idempotency_records"):
        await ensure_collection(m, name)
    b = m.db["startup_briefs"]
    await b.create_index([("founderUserId", A), ("status", A)], name="founderUserId_status")
    await b.create_index(
        [("founderUserId", A), ("createdAt", D), ("_id", D)], name="founderUserId_createdAt"
    )
    await b.create_index([("status", A), ("createdAt", D), ("_id", D)], name="status_createdAt")
    await b.create_index([("seedKey", A)], unique=True, sparse=True, name="seedKey_unique")
    i = m.db["idempotency_records"]
    await i.create_index(
        [("actorUserId", A), ("route", A), ("key", A)], unique=True, name="actor_route_key_unique"
    )
    await i.create_index([("expiresAt", A)], name="expiresAt")


async def _m5(m: Mongo) -> None:
    await ensure_collection(m, "candidate_resumes")
    await m.db["candidate_resumes"].create_index([("userId", A)], unique=True, name="userId_unique")


async def _m6(m: Mongo) -> None:
    await ensure_collection(m, "recommendation_batches")
    r = m.db["recommendation_batches"]
    await r.create_index([("briefId", A), ("generatedAt", D), ("_id", D)], name="briefId_generatedAt")
    await r.create_index([("generatedAt", A)], name="generatedAt")


async def _m7(m: Mongo) -> None:
    for name in ("interview_sessions", "evaluation_jobs", "interview_reports"):
        await ensure_collection(m, name)
    s = m.db["interview_sessions"]
    await s.create_index(
        [("briefId", A), ("candidateUserId", A)], unique=True, name="brief_candidate_unique"
    )
    await s.create_index(
        [("founderUserId", A), ("invitedAt", D), ("_id", D)], name="founder_invitedAt"
    )
    await s.create_index(
        [("candidateUserId", A), ("invitedAt", D), ("_id", D)], name="candidate_invitedAt"
    )
    await s.create_index([("status", A), ("expiresAt", A)], name="status_expiresAt")
    await s.create_index([("status", A), ("globalDeadline", A)], name="status_globalDeadline")
    await s.create_index([("invitedAt", A)], name="invitedAt")
    await s.create_index(
        [("status", A), ("evaluationStatus", A), ("submittedAt", A)],
        name="status_evaluation_submittedAt",
    )
    j = m.db["evaluation_jobs"]
    await j.create_index([("sessionId", A)], unique=True, name="sessionId_unique")
    await j.create_index([("status", A), ("nextRunAt", A)], name="status_nextRunAt")
    await m.db["interview_reports"].create_index(
        [("sessionId", A), ("version", A)], unique=True, name="session_version_unique"
    )


async def _m8(m: Mongo) -> None:
    for name in (
        "match_requests", "matches", "trial_sprints", "blocks", "relationship_guards",
        "safety_cases", "audit_events",
    ):
        await ensure_collection(m, name)
    r = m.db["match_requests"]
    await r.create_index(
        [("briefId", A), ("candidateUserId", A)], unique=True, name="brief_candidate_unique"
    )
    await r.create_index(
        [("candidateUserId", A), ("status", A), ("createdAt", D), ("_id", D)],
        name="candidate_status",
    )
    await r.create_index([("founderUserId", A), ("createdAt", D), ("_id", D)], name="founder_createdAt")
    await r.create_index([("status", A), ("expiresAt", A)], name="status_expiresAt")
    mt = m.db["matches"]
    await mt.create_index([("requestId", A)], unique=True, name="requestId_unique")
    await mt.create_index(
        [("briefId", A), ("candidateUserId", A)], unique=True, name="brief_candidate_unique"
    )
    await mt.create_index([("founderUserId", A), ("createdAt", D), ("_id", D)], name="founder_createdAt")
    await mt.create_index(
        [("candidateUserId", A), ("createdAt", D), ("_id", D)], name="candidate_createdAt"
    )
    await mt.create_index([("status", A), ("startedAt", A)], name="status_startedAt")
    sp = m.db["trial_sprints"]
    await sp.create_index([("matchId", A)], unique=True, name="matchId_unique")
    await sp.create_index([("status", A), ("terms.deadline", A)], name="status_deadline")
    await sp.create_index([("founderUserId", A), ("status", A)], name="founder_status")
    bl = m.db["blocks"]
    await bl.create_index(
        [("blockerUserId", A), ("blockedUserId", A)], unique=True, name="directed_pair_unique"
    )
    await bl.create_index([("blockedUserId", A)], name="blockedUserId")
    await m.db["relationship_guards"].create_index(
        [("lowUserId", A), ("highUserId", A)], unique=True, name="pair_unique"
    )
    c = m.db["safety_cases"]
    await c.create_index([("status", A), ("createdAt", D), ("_id", D)], name="status_createdAt")
    await c.create_index(
        [("reporterUserId", A), ("createdAt", D), ("_id", D)], name="reporter_createdAt"
    )
    await c.create_index([("targetType", A), ("targetId", A)], name="target")
    au = m.db["audit_events"]
    await au.create_index([("time", A)], name="time")
    await au.create_index([("targetType", A), ("targetId", A), ("time", A)], name="target_time")


async def _m9(m: Mongo) -> None:
    """Accounts: single-use email tokens (verification, password reset), MFA sign-in state."""
    await ensure_collection(m, "email_tokens")
    t = m.db["email_tokens"]
    await t.create_index([("tokenHash", A)], unique=True, name="tokenHash_unique")
    await t.create_index([("userId", A), ("purpose", A)], name="userId_purpose")
    await t.create_index([("expiresAt", A)], name="expiresAt")
    await m.db["audit_events"].create_index([("actorId", A), ("time", D)], name="actor_time")


async def _m10(m: Mongo) -> None:
    """Berry ledger: accounts (``_id`` = account key), journal, escrows."""
    for name in ("berry_accounts", "berry_journal", "berry_escrows"):
        await ensure_collection(m, name)
    await m.db["berry_accounts"].create_index([("ownerUserId", A)], name="ownerUserId")
    j = m.db["berry_journal"]
    await j.create_index([("key", A)], unique=True, name="key_unique")
    await j.create_index([("accounts", A), ("createdAt", D), ("_id", D)], name="accounts_createdAt")
    await j.create_index([("reference.type", A), ("reference.id", A)], name="reference")
    e = m.db["berry_escrows"]
    await e.create_index([("payerUserId", A), ("status", A)], name="payer_status")
    await e.create_index([("payeeUserId", A), ("status", A)], name="payee_status")


async def _m11(m: Mongo) -> None:
    """Payments: orders, verified webhook events, payout accounts, withdrawals."""
    for name in ("payment_orders", "payment_webhook_events", "payout_accounts", "withdrawals"):
        await ensure_collection(m, name)
    o = m.db["payment_orders"]
    await o.create_index([("providerOrderId", A)], unique=True, sparse=True, name="providerOrderId_unique")
    # One Razorpay payment can fulfil at most one order (partial: unpaid orders hold null).
    await o.create_index([("providerPaymentId", A)], unique=True,
                         partialFilterExpression={"providerPaymentId": {"$type": "string"}},
                         name="providerPaymentId_unique")
    await o.create_index([("userId", A), ("createdAt", D), ("_id", D)], name="user_createdAt")
    await o.create_index([("status", A), ("createdAt", A)], name="status_createdAt")
    await o.create_index([("refund.providerRefundId", A)], sparse=True, name="providerRefundId")
    await m.db["payment_webhook_events"].create_index([("receivedAt", A)], name="receivedAt")
    p = m.db["payout_accounts"]
    await p.create_index([("userId", A), ("active", A)], name="user_active")
    await p.create_index([("fundAccountId", A)], name="fundAccountId")
    w = m.db["withdrawals"]
    await w.create_index([("userId", A), ("createdAt", D)], name="user_createdAt")
    await w.create_index([("payoutId", A)], sparse=True, name="payoutId")
    await w.create_index([("status", A)], name="status")


async def _m12(m: Mongo) -> None:
    """Founder plan: one plan document per founder, one usage row per interview request."""
    for name in ("founder_plans", "interview_quota_usage"):
        await ensure_collection(m, name)
    await m.db["interview_quota_usage"].create_index(
        [("founderUserId", A), ("at", D)], name="founder_at"
    )


async def _m13(m: Mongo) -> None:
    """Compensation offers and negotiated agreements."""
    await ensure_collection(m, "offers")
    o = m.db["offers"]
    await o.create_index([("founderUserId", A), ("updatedAt", D), ("_id", D)], name="founder_updatedAt")
    await o.create_index([("contributorUserId", A), ("updatedAt", D), ("_id", D)],
                         name="contributor_updatedAt")
    await o.create_index([("status", A), ("respondBy", A)], name="status_respondBy")
    await o.create_index([("status", A), ("agreement.autoReleaseAt", A)], name="status_autoRelease")


async def _m14(m: Mongo) -> None:
    """Founder human reviews of interview reports: one immutable document per revision."""
    await ensure_collection(m, "report_reviews")
    r = m.db["report_reviews"]
    await r.create_index(
        [("interviewId", A), ("revision", A)], unique=True, name="interview_revision_unique"
    )
    await r.create_index([("founderUserId", A), ("createdAt", D)], name="founder_createdAt")


#: Interview statuses that end an invitation before it ever started.
_ENDED_UNSTARTED = ("declined", "expired", "cancelled")


async def backfill_founder_plans(m: Mongo, *, free_quota: int, skip_unstarted: bool,
                                 cutoff=None) -> dict[str, int]:
    """Counts interviews created before the founder plan existed (the Express era had no
    allowance) against each founder's free requests: one ``interview_quota_usage`` row
    (``source: "backfill"``, ``_id`` = interview id) per interview without a usage row, and
    ``founder_plans.freeUsed`` raised to min(free quota, free+backfill rows) — never lowered.

    With ``skip_unstarted`` (REFUND_UNSTARTED_INTERVIEW_REQUESTS, the default) invitations that
    already ended without starting (declined / expired / cancelled, never started) are not
    counted, because the current rules give such requests back. Idempotent: a re-run finds
    the rows and changes nothing."""
    from bson import ObjectId
    from pymongo.errors import BulkWriteError

    cutoff = cutoff or utcnow()
    sessions, usage, plans = (m.db["interview_sessions"], m.db["interview_quota_usage"],
                              m.db["founder_plans"])
    q: dict = {"_id": {"$lt": ObjectId.from_datetime(cutoff)}}
    if skip_unstarted:
        q["$nor"] = [{"status": {"$in": list(_ENDED_UNSTARTED)}, "startedAt": None}]
    stats = {"founders": 0, "rows": 0}
    groups = await sessions.aggregate([
        {"$match": q},
        {"$group": {"_id": "$founderUserId",
                    "sessions": {"$push": {"id": "$_id", "at": {"$ifNull": ["$invitedAt", "$createdAt"]}}}}},
    ])
    async for g in groups:
        fid = g["_id"]
        if not isinstance(fid, ObjectId):
            continue
        ids = [str(s["id"]) for s in g["sessions"]]
        have = {d["_id"] async for d in usage.find({"_id": {"$in": ids}}, {"_id": 1})}
        rows = [{"_id": str(s["id"]), "founderUserId": fid, "source": "backfill",
                 "at": s.get("at") or s["id"].generation_time, "backfilledAt": cutoff}
                for s in g["sessions"] if str(s["id"]) not in have]
        if rows:
            try:
                await usage.insert_many(rows, ordered=False)
            except BulkWriteError as exc:  # a concurrent run inserted some: fine
                if any(e.get("code") != 11000 for e in exc.details.get("writeErrors", [])):
                    raise
            stats["rows"] += len(rows)
        charged = await usage.count_documents({"founderUserId": fid, "source": {"$in": ["free", "backfill"]}})
        target = min(free_quota, charged)
        await plans.update_one({"_id": fid}, {"$setOnInsert": {
            "freeUsed": 0, "periodUsed": 0, "subscription": None, "appliedOrderIds": [],
            "createdAt": cutoff, "updatedAt": cutoff}}, upsert=True)
        res = await plans.update_one({"_id": fid, "freeUsed": {"$lt": target}},
                                     {"$set": {"freeUsed": target, "updatedAt": cutoff, "backfilledAt": cutoff}})
        stats["founders"] += 1 if (rows or res.modified_count) else 0
    return stats


def _plan_settings_for_backfill() -> tuple[int, bool]:
    """FREE_INTERVIEW_QUOTA / REFUND_UNSTARTED_INTERVIEW_REQUESTS as the app reads them (env or
    the repository .env); the defaults when unreadable."""
    try:
        from pydantic import Field
        from pydantic_settings import BaseSettings, SettingsConfigDict

        from ..config import REPO_ROOT

        class _PlanEnv(BaseSettings):
            model_config = SettingsConfigDict(env_file=str(REPO_ROOT / ".env"), env_file_encoding="utf-8",
                                              extra="ignore", case_sensitive=True)
            FREE_INTERVIEW_QUOTA: int = Field(3, ge=0, le=1000)
            REFUND_UNSTARTED_INTERVIEW_REQUESTS: bool = True

        env = _PlanEnv()
        return env.FREE_INTERVIEW_QUOTA, env.REFUND_UNSTARTED_INTERVIEW_REQUESTS
    except Exception:  # noqa: BLE001 — e.g. a blank value: the app treats it as the default
        return 3, True


async def _m15(m: Mongo) -> None:
    """Founder plan backfill (see ``backfill_founder_plans``), plus the payment-order indexes for
    duplicate payments and the reconciliation rotation. ``create_index`` is idempotent."""
    o = m.db["payment_orders"]
    # Refund webhooks and the admin list look duplicate payments up by id / state; the 10-minute
    # duplicate-refund sweep matches {status, updatedAt} inside one array element.
    await o.create_index([("extraPayments.paymentId", A)], sparse=True, name="extraPayments_paymentId")
    await o.create_index([("extraPayments.status", A), ("extraPayments.updatedAt", A)], sparse=True,
                         name="extraPayments_status_updatedAt")
    # reconcile(): unpaid orders of one status, least recently checked first.
    await o.create_index([("status", A), ("reconciledAt", A), ("createdAt", A)],
                         name="status_reconciledAt")
    quota, skip_unstarted = _plan_settings_for_backfill()
    stats = await backfill_founder_plans(m, free_quota=quota, skip_unstarted=skip_unstarted)
    log.info("founder plan backfill", **stats, freeQuota=quota)


MIGRATIONS: list[Migration] = [
    Migration(1, "baseline", _m1),
    Migration(2, "identity-users-sessions", _m2),
    Migration(3, "profiles-and-consent", _m3),
    Migration(4, "startup-briefs-and-idempotency", _m4),
    Migration(5, "candidate-resumes", _m5),
    Migration(6, "recommendation-batches", _m6),
    Migration(7, "interviews-evaluation-reports", _m7),
    Migration(8, "collaboration-sprints-safety", _m8),
    Migration(9, "accounts-email-tokens", _m9),
    Migration(10, "berry-ledger", _m10),
    Migration(11, "payments-payouts", _m11),
    Migration(12, "founder-plans", _m12),
    Migration(13, "offers-agreements", _m13),
    Migration(14, "interview-report-reviews", _m14),
    Migration(15, "founder-plan-backfill", _m15),
]


def register_migration(migration: Migration) -> None:
    """Feature modules append their migrations at import time (versions must be unique)."""
    if any(m.version == migration.version for m in MIGRATIONS):
        existing = next(m for m in MIGRATIONS if m.version == migration.version)
        if existing.name != migration.name:
            raise RuntimeError(f"duplicate migration version {migration.version}")
        return
    MIGRATIONS.append(migration)
    MIGRATIONS.sort(key=lambda m: m.version)


def latest_version() -> int:
    return max(m.version for m in MIGRATIONS)


async def migration_status(m: Mongo) -> dict[str, object]:
    applied = {d["_id"] async for d in m.db[MIGRATIONS_COLLECTION].find({}, {"_id": 1})}
    pending = [x.version for x in MIGRATIONS if x.version not in applied]
    return {
        "current": max(applied, default=0),
        "expected": latest_version(),
        "pending": pending,
        "upToDate": not pending,
    }


async def run_migrations(m: Mongo) -> list[int]:
    records = m.db[MIGRATIONS_COLLECTION]
    applied_now: list[int] = []
    for migration in sorted(MIGRATIONS, key=lambda x: x.version):
        if await records.find_one({"_id": migration.version}):
            continue
        log.info("applying migration", version=migration.version, name=migration.name)
        await migration.up(m)
        await records.update_one(
            {"_id": migration.version},
            {"$setOnInsert": {"name": migration.name, "appliedAt": utcnow()}},
            upsert=True,
        )
        applied_now.append(migration.version)
    return applied_now
