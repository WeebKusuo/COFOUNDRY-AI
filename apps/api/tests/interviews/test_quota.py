"""Interview request quota (new with the FastAPI migration): FREE_INTERVIEW_QUOTA free interview
requests per founder, then an active subscription. The charge happens when the invitation is
created, after every validation and gate, atomically with the insert and idempotently per
interview id."""

from __future__ import annotations

import uuid

from bson import ObjectId

from cofoundry_api.briefs.models import BriefDraftFields
from cofoundry_api.briefs.store import NewDraft
from cofoundry_api.core.models import new_id
from tests.payments.test_berry import pay
from tests.recommendations.fixtures import PAYPILOT_FIELDS

from .fixture import InterviewFixture


async def second_brief(f: InterviewFixture) -> str:
    founder = f.users["founder"]
    record, _ = await f.c.brief_store.insert_draft(NewDraft(
        id=new_id(), founder_user_id=founder.id,
        fields=BriefDraftFields.model_validate({**PAYPILOT_FIELDS, "title": "PayPilot ledger exports"}),
        cloned_from_id=None,
    ))
    published = await f.c.brief_store.publish(record.id, founder.id, 0, record.compensation, f.clock())
    assert published is not None
    return record.id


async def search(client, brief_id: str) -> str:
    r = await client.post(f"/startups/{brief_id}/recommendations", {}, idempotent=True)
    assert r.status_code == 201, r.text
    return r.json()["data"]["batchId"]


def body(f: InterviewFixture, brief_id: str, local: str, batch_id: str) -> dict:
    return {"briefId": brief_id, "candidateUserId": f.users[local].id, "batchId": batch_id}


async def plan(client) -> dict:
    r = await client.get("/billing/plan")
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def sessions_of(f: InterviewFixture) -> int:
    return await f.db["interview_sessions"].count_documents(
        {"founderUserId": ObjectId(f.users["founder"].id)}
    )


async def three_used(f: InterviewFixture, founder):
    other = await second_brief(f)
    b1 = await search(founder, f.brief_id)
    b2 = await search(founder, other)
    for brief_id, local, batch in ((f.brief_id, "asha", b1), (f.brief_id, "dev", b1), (other, "asha", b2)):
        r = await founder.post("/interviews", body(f, brief_id, local, batch), idempotent=True)
        assert r.status_code == 201, r.text
    return other, b2


async def test_three_free_requests_then_402_and_no_session(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    assert (await plan(founder))["freeRemaining"] == 3
    other, b2 = await three_used(f, founder)
    p = await plan(founder)
    assert p["freeRemaining"] == 0 and p["canRequestInterview"] is False
    fourth = await founder.post("/interviews", body(f, other, "dev", b2), idempotent=True)
    assert fourth.status_code == 402
    assert fourth.json()["error"]["code"] == "SUBSCRIPTION_REQUIRED"
    assert await sessions_of(f) == 3
    assert await f.c.interview_store.find_by_pair(other, f.users["dev"].id) is None
    usage = await f.db["interview_quota_usage"].count_documents({"founderUserId": ObjectId(f.users["founder"].id)})
    assert usage == 3


async def test_after_paying_a_subscription_the_fourth_request_succeeds(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    other, b2 = await three_used(f, founder)
    assert (await founder.post("/interviews", body(f, other, "dev", b2), idempotent=True)).status_code == 402
    r = await founder.post("/billing/subscription/checkout", {}, idempotent=True)
    assert r.status_code == 201, r.text
    paid, _ = await pay(founder, f.c, r.json()["data"])
    assert paid.json()["data"]["status"] == "paid"
    fourth = await founder.post("/interviews", body(f, other, "dev", b2), idempotent=True)
    assert fourth.status_code == 201, fourth.text
    assert await sessions_of(f) == 4
    p = await plan(founder)
    assert p["plan"] == "subscribed" and p["freeUsed"] == 3


async def test_idempotent_retries_and_rejected_requests_are_not_charged(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    batch = await search(founder, f.brief_id)
    key = str(uuid.uuid4())
    first = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=key)
    again = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=key)
    assert first.status_code == 201 and again.status_code == 201
    assert again.json()["data"]["id"] == first.json()["data"]["id"]
    assert (await plan(founder))["freeUsed"] == 1
    # The same invitation id executed again (a retry after a lost response) is never charged twice.
    iid = first.json()["data"]["id"]
    assert await f.c.billing.consume_interview_request(f.users["founder"].id, iid) == "already"
    me = await f.c.identity.find_user_by_id(f.users["founder"].id)
    await f.c.interviews.create(me, body(f, f.brief_id, "asha", batch), iid)
    assert (await plan(founder))["freeUsed"] == 1
    # Validation and gate errors come before the quota: nothing is charged for them.
    dup = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=True)
    assert dup.json()["error"]["code"] == "DUPLICATE_PAIR"
    stale = await founder.post("/interviews", body(f, f.brief_id, "kabir", batch), idempotent=True)
    assert stale.json()["error"]["code"] == "STALE_RECOMMENDATION"
    bad = await founder.post("/interviews", {"briefId": "x"}, idempotent=True)
    assert bad.status_code == 422
    assert (await plan(founder))["freeUsed"] == 1


async def test_quota_check_comes_after_gates_even_when_exhausted(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    other, b2 = await three_used(f, founder)
    # Exhausted, but a request that would be rejected anyway reports its own error.
    dup = await founder.post("/interviews", body(f, other, "asha", b2), idempotent=True)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "DUPLICATE_PAIR"
    stale = await founder.post("/interviews", body(f, other, "kabir", b2), idempotent=True)
    assert stale.json()["error"]["code"] == "STALE_RECOMMENDATION"


async def _failing_insert_gives_the_request_back(f: InterviewFixture) -> None:
    founder = await f.as_("founder")
    batch = await search(founder, f.brief_id)
    store = f.c.interview_store
    real = store.insert

    async def broken(record, tx=None):
        raise RuntimeError("disk full")

    store.insert = broken
    try:
        r = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=True)
        assert r.status_code == 500
    finally:
        store.insert = real
    assert (await plan(founder))["freeUsed"] == 0
    assert await sessions_of(f) == 0
    assert await f.db["interview_quota_usage"].count_documents({}) == 0
    # The founder can still use the request.
    ok = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=True)
    assert ok.status_code == 201
    assert (await plan(founder))["freeUsed"] == 1


async def test_a_failure_after_charging_gives_the_request_back_transactional(build_iv):
    f = await build_iv()
    await _failing_insert_gives_the_request_back(f)


async def test_a_failure_after_charging_gives_the_request_back_without_transactions(build_iv):
    f = await build_iv()
    f.c.tx.atomic = False  # development mode: no rollback, the request is released explicitly
    await _failing_insert_gives_the_request_back(f)


async def test_a_lost_pair_race_is_released(build_iv):
    """The pair check passed but a concurrent invitation for the same pair won the insert."""
    f = await build_iv()
    f.c.tx.atomic = False
    founder = await f.as_("founder")
    batch = await search(founder, f.brief_id)
    store = f.c.interview_store
    real_find = store.find_by_pair

    async def no_pair(*_a, **_k):
        return None

    winner = await f.invite(founder, "asha", {"batchId": batch})
    assert (await plan(founder))["freeUsed"] == 1
    store.find_by_pair = no_pair
    try:
        r = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=True)
    finally:
        store.find_by_pair = real_find
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_PAIR"
    assert (await plan(founder))["freeUsed"] == 1
    assert await sessions_of(f) == 1 and winner["id"]
