"""Migration 15 (founder-plan-backfill): interviews created before the founder plan existed count
against the free allowance, so pre-existing founders do not get a fresh one."""

from __future__ import annotations

import secrets
from datetime import timedelta

from bson import ObjectId

from cofoundry_api.core.models import utcnow
from cofoundry_api.db.migrations import MIGRATIONS, backfill_founder_plans
from tests.payments.test_berry import founder_client


def oid_at(when) -> ObjectId:
    return ObjectId(f"{int(when.timestamp()):08x}" + secrets.token_hex(8))


async def session(c, founder_id: str, status: str, *, started: bool, when=None):
    when = when or utcnow() - timedelta(days=30)
    doc = {"_id": oid_at(when), "founderUserId": ObjectId(founder_id), "candidateUserId": ObjectId(),
           "briefId": ObjectId(), "status": status, "invitedAt": when,
           "startedAt": when + timedelta(hours=1) if started else None}
    await c.mongo.db["interview_sessions"].insert_one(doc)
    return str(doc["_id"])


async def test_backfill_counts_existing_interviews_once(make_app, api_client_factory, create_user):
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user)
    other = await create_user("g@example.test", ["founder"], container_override=c)
    ids = [await session(c, user.id, s, started=st) for s, st in (
        ("submitted", True), ("submitted", True), ("expired", True),  # expired mid-interview
        ("invited", False),                                          # may still start
        ("declined", False), ("cancelled", False))]                  # ended without starting
    single = await session(c, other.id, "submitted", started=True)
    already = str(ObjectId())
    await c.billing.consume_interview_request(user.id, already)  # charged under the new rules
    cutoff = utcnow() + timedelta(seconds=2)
    later = await session(c, user.id, "submitted", started=True, when=cutoff + timedelta(minutes=1))

    stats = await backfill_founder_plans(c.mongo, free_quota=3, skip_unstarted=True, cutoff=cutoff)
    assert stats == {"founders": 2, "rows": 5}
    usage = c.mongo.db["interview_quota_usage"]
    rows = {d["_id"]: d async for d in usage.find({"founderUserId": ObjectId(user.id)})}
    assert set(rows) == {*ids[:4], already}  # declined/cancelled-unstarted and later ones skipped
    assert {rows[i]["source"] for i in ids[:4]} == {"backfill"} and rows[already]["source"] == "free"
    assert later not in rows
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["freeUsed"] == 3 and plan["freeRemaining"] == 0  # capped at the quota
    other_plan = await c.billing.plan(other.id)
    assert other_plan.free_used == 1 and other_plan.free_remaining == 2
    assert await usage.count_documents({"_id": single}) == 1

    # Idempotent: a second run changes nothing.
    again = await backfill_founder_plans(c.mongo, free_quota=3, skip_unstarted=True, cutoff=cutoff)
    assert again == {"founders": 0, "rows": 0}
    assert await usage.count_documents({"founderUserId": ObjectId(user.id)}) == 5
    assert (await c.billing.plan(user.id)).free_used == 3

    # The still-pending invitation later ends without starting: giving it back does not hand
    # out a free request while 4 other interviews remain charged.
    assert await c.billing.release_interview_request(ids[3]) is True
    assert (await c.billing.plan(user.id)).free_remaining == 0


async def test_backfill_without_refunding_unstarted_invitations_counts_them(make_app, api_client_factory,
                                                                            create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    await session(c, user.id, "declined", started=False)
    cutoff = utcnow() + timedelta(seconds=2)
    assert (await backfill_founder_plans(c.mongo, free_quota=3, skip_unstarted=False, cutoff=cutoff))["rows"] == 1
    assert (await c.billing.plan(user.id)).free_remaining == 2


async def test_backfill_never_lowers_usage(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    for _ in range(3):
        await c.billing.consume_interview_request(user.id, str(ObjectId()))
    await session(c, user.id, "submitted", started=True)
    cutoff = utcnow() + timedelta(seconds=2)
    await backfill_founder_plans(c.mongo, free_quota=2, skip_unstarted=True, cutoff=cutoff)
    doc = await c.mongo.db["founder_plans"].find_one({"_id": ObjectId(user.id)})
    assert doc["freeUsed"] == 3  # min(quota 2, 4 rows) never lowers the existing 3


def test_migration_is_registered():
    assert any(m.version == 15 and m.name == "founder-plan-backfill" for m in MIGRATIONS)
    assert max(m.version for m in MIGRATIONS) >= 15
