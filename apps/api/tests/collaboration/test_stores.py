"""Port of apps/server/test/collaboration.integration.test.ts: migration 8 indexes, the lifetime
uniqueness rules, conditional replaces and the collaboration service over the MongoDB stores
(including concurrent accepts and a rolled-back acceptance — real transactions here)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId

from cofoundry_api.core.models import iso, new_id
from cofoundry_api.core.pagination import PageRequest
from cofoundry_api.collaboration.records import TrialSprintRecord
from cofoundry_api.safety.blocks import BlockRecord
from cofoundry_api.safety.records import SafetyCaseRecord
from cofoundry_api.safety.store import RelationshipGuardStore, SafetyCaseStore


async def graph(cf):
    """The PayPilot cohort with an interview-facts stub for one fake evaluated interview."""
    fx = await cf()
    founder, candidate = fx.users["founder"], fx.users["asha"]
    interview_id = new_id()
    facts = {
        "interviewId": interview_id, "founderUserId": founder.id, "candidateUserId": candidate.id,
        "briefId": fx.brief_id, "evaluated": True, "consentActive": True, "quarantined": False,
        "blocked": False, "reportVersion": 1, "overallScore": 80, "evidenceLevel": "strong",
    }

    async def collaboration_facts(iid: str):
        return facts if iid == interview_id else None

    fx.c.interviews.collaboration_facts = collaboration_facts
    return fx, founder, candidate, interview_id


async def create(fx, founder, candidate, interview_id, rid=None):
    return await fx.c.collaboration.create_request(founder, {
        "briefId": fx.brief_id, "interviewId": interview_id, "candidateUserId": candidate.id,
        "message": "hi",
    }, rid or new_id())


async def test_creates_the_phase_11_14_indexes(app_ctx):
    _, c = app_ctx

    async def names(col: str) -> set[str]:
        return {i["name"] async for i in await c.mongo.db[col].list_indexes()}

    assert {"brief_candidate_unique", "candidate_status", "status_expiresAt"} <= await names(
        "match_requests")
    assert {"requestId_unique", "brief_candidate_unique"} <= await names("matches")
    assert {"matchId_unique", "status_deadline"} <= await names("trial_sprints")
    assert {"directed_pair_unique"} <= await names("blocks")
    assert {"status_createdAt", "target"} <= await names("safety_cases")
    assert {"time"} <= await names("audit_events")


async def test_enforces_one_request_per_brief_candidate_pair_at_the_database(cf):
    fx, founder, candidate, iid = await graph(cf)
    first = await create(fx, founder, candidate, iid)
    store = fx.c.match_request_store
    rec = await store.find_by_id(first["id"])
    assert await store.insert(rec.model_copy(update={"id": new_id()})) == "duplicate"
    assert await store.insert(rec) == "exists"
    assert await store.replace(rec.model_copy(update={"message": "x"}), rec.rev + 5) is None
    saved = await store.replace(rec.model_copy(update={"message": "x"}), rec.rev)
    assert saved.message == "x" and saved.rev == rec.rev + 1


async def test_two_concurrent_accepts_over_the_stores_create_exactly_one_match(cf):
    fx, founder, candidate, iid = await graph(cf)
    req = await create(fx, founder, candidate, iid)
    results = await asyncio.gather(fx.c.collaboration.accept(candidate, req["id"]),
                                   fx.c.collaboration.accept(candidate, req["id"]),
                                   return_exceptions=True)
    ok = [r for r in results if not isinstance(r, BaseException)]
    assert len(ok) >= 1
    assert len({r["match"]["id"] for r in ok}) == 1
    assert await fx.db["matches"].count_documents({"requestId": ObjectId(req["id"])}) == 1
    m = await fx.c.match_store.find_by_request(req["id"])
    assert await fx.c.match_store.insert(
        m.model_copy(update={"id": new_id(), "request_id": new_id()})) == "duplicate"


async def test_rolls_the_acceptance_back_when_the_match_insert_fails(cf):
    fx, founder, candidate, iid = await graph(cf)
    req = await create(fx, founder, candidate, iid)
    store = fx.c.match_store
    original = store.insert

    async def failing(*_a, **_k):
        raise RuntimeError("simulated failure")

    store.insert = failing
    try:
        with pytest.raises(RuntimeError):
            await fx.c.collaboration.accept(candidate, req["id"])
    finally:
        store.insert = original
    assert (await fx.c.match_request_store.find_by_id(req["id"])).status == "pending"


async def test_blocks_are_directed_and_idempotent_either_direction_counts(app_ctx):
    _, c = app_ctx
    a, b = new_id(), new_id()
    at = datetime.now(UTC).replace(microsecond=0)
    blocks = c.block_store
    first = await blocks.insert(BlockRecord(id=new_id(), blocker_user_id=a, blocked_user_id=b,
                                            created_at=at))
    again = await blocks.insert(BlockRecord(id=new_id(), blocker_user_id=a, blocked_user_id=b,
                                            created_at=at))
    assert again.id == first.id
    assert await blocks.exists_either(b, a)
    assert await blocks.blocked_among(b, [a, new_id()]) == {a}
    assert await blocks.remove(b, a) is False  # only the blocker's own record
    assert await blocks.remove(a, b) is True
    assert not await blocks.exists_either(a, b)


async def test_the_relationship_guard_row_is_shared_by_both_orderings(app_ctx):
    _, c = app_ctx
    guards = RelationshipGuardStore(c.mongo)
    a, b = new_id(), new_id()
    r1 = await guards.touch(a, b)
    r2 = await guards.touch(b, a)
    assert r2 == r1 + 1

    async def in_tx(tx):
        return await guards.touch(a, b, tx)

    assert await c.tx.run(in_tx) == r2 + 1


async def test_finds_due_sprints_by_iso_deadline_review_and_ack_windows(cf):
    fx, founder, candidate, iid = await graph(cf)
    req = await create(fx, founder, candidate, iid)
    match = (await fx.c.collaboration.accept(candidate, req["id"]))["match"]
    now = fx.clock()
    base = dict(
        rev=0, match_id=match["id"], founder_user_id=founder.id, candidate_user_id=candidate.id,
        proposer_user_id=founder.id, contributor_user_id=candidate.id,
        reviewer_user_id=founder.id, version=1, terms_hash="h",
        terms={"title": "t", "scope": "s", "deliverables": ["d"],
               "criteria": [{"id": "c1", "text": "c"}], "expectedHours": 2,
               "deadline": iso(now - timedelta(seconds=1)),
               "compensation": {"type": "paid", "amountMinor": 100, "currency": "INR",
                                "payer": "founder", "paymentDueDays": 7, "methodNote": "UPI"},
               "ipPolicyVersion": "creator-owned-v3.0"},
        minimum_compensation={"type": "unpaid"}, status="active", started_at=now,
        created_at=now, updated_at=now,
    )
    sid = new_id()
    store = fx.c.sprint_store
    assert await store.insert(TrialSprintRecord(id=sid, **base)) == "created"
    assert await store.insert(TrialSprintRecord(id=new_id(), **base)) == "duplicate"  # one per match
    due = await store.find_due_ids(now, now - timedelta(days=7), now, 10)
    assert sid in due


async def test_safety_cases_list_newest_first_and_find_open_duplicates(app_ctx):
    _, c = app_ctx
    cases = SafetyCaseStore(c.mongo)
    reporter, target = new_id(), new_id()

    def mk(created_at, status):
        return SafetyCaseRecord(
            id=new_id(), rev=0, kind="report", category="other", reporter_user_id=reporter,
            target_user_id=target, target_type="user", target_id=target,
            text="Something happened here", status=status, opened_at=created_at,
            created_at=created_at, updated_at=created_at,
        )

    older = mk(datetime(2026, 10, 1, tzinfo=UTC), "resolved")
    newer = mk(datetime(2026, 10, 2, tzinfo=UTC), "open")
    await cases.insert(older)
    await cases.insert(newer)
    page = await cases.list(reporter_user_id=reporter, page=PageRequest(after=None, limit=10))
    assert [x.id for x in page] == [newer.id, older.id]
    assert (await cases.find_open_duplicate(reporter, "report", "user", target)).id == newer.id
    doc = await c.mongo.db["safety_cases"].find_one({"_id": ObjectId(newer.id)})
    assert isinstance(doc["reporterUserId"], ObjectId) and isinstance(doc["targetId"], str)
