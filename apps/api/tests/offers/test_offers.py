"""Compensation negotiation and funded agreements."""

from __future__ import annotations

from bson import ObjectId

from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting, funds_account
from tests.conftest import FakeClock


async def setup_pair(make_app, api_client_factory, create_user, *, berry=1000, related=True, **kw):
    app, c = make_app(**kw)
    f = await create_user("f@example.test", ["founder"], container_override=c)
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    if related:  # the founder interviewed this contributor
        await c.mongo.db["interview_sessions"].insert_one(
            {"founderUserId": ObjectId(f.id), "candidateUserId": ObjectId(k.id), "briefId": ObjectId()})
    if berry:
        await c.ledger.post(Posting(key=f"seed:{f.id}", kind="topup",
                                    lines=((SYSTEM_GATEWAY, -berry), (funds_account(f.id), berry)),
                                    reference_type="t", reference_id="seed"))
    fc, kc = api_client_factory(app), api_client_factory(app)
    await fc.login("f@example.test")
    await kc.login("k@example.test")
    return app, c, f, k, fc, kc


def offer_body(k, amount=400, **extra):
    return {"contributorUserId": k.id, "title": "Build the payments webhook",
            "description": "Implement and test the Razorpay webhook handler.",
            "deliverables": ["Handler with tests", "Short README"], "amountBerry": amount, **extra}


async def wallet(client):
    return (await client.get("/wallet")).json()["data"]


async def test_negotiate_counter_accept_fund_submit_complete(make_app, api_client_factory, create_user):
    _, c, f, k, fc, kc = await setup_pair(make_app, api_client_factory, create_user)
    r = await fc.post("/offers", offer_body(k), idempotent=True)
    assert r.status_code == 201, r.text
    o = r.json()["data"]
    assert o["status"] == "awaiting_contributor" and o["myRole"] == "founder" and not o["yourTurn"]
    oid = o["id"]

    # founder cannot answer their own offer; contributor counters
    r = await fc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    assert r.status_code == 409
    r = await kc.post(f"/offers/{oid}/respond", {"action": "counter", "expectedRound": 1,
                                                  "amountBerry": 600, "message": "Needs tests too"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "awaiting_founder"
    # stale round is refused (cannot accept an amount that changed underneath)
    r = await fc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    assert r.status_code == 409 and r.json()["error"]["code"] == "VERSION_CONFLICT"
    r = await fc.post(f"/offers/{oid}/respond", {"action": "counter", "expectedRound": 2, "amountBerry": 500})
    assert r.json()["data"]["status"] == "awaiting_contributor"
    r = await kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 3})
    o = r.json()["data"]
    # funded automatically: the founder had enough Berry
    assert o["status"] == "funded" and o["agreedAmountBerry"] == 500 and len(o["termsHash"]) == 64
    assert [x["action"] for x in o["rounds"]] == ["offer", "counter", "counter", "accept"]
    assert (await wallet(fc))["funds"] == 500 and (await wallet(fc))["held"] == 500
    assert (await wallet(kc))["incoming"] == 500

    r = await fc.post(f"/offers/{oid}/submit", {"note": "done"})
    assert r.status_code == 403
    r = await kc.post(f"/offers/{oid}/submit", {"note": "PR merged", "link": "http://x.example"})
    assert r.status_code == 422
    r = await kc.post(f"/offers/{oid}/submit", {"note": "PR merged", "link": "https://github.com/x/y/pull/1"})
    assert r.json()["data"]["status"] == "submitted" and r.json()["data"]["autoReleaseAt"]
    r = await fc.post(f"/offers/{oid}/complete", {})
    assert r.json()["data"]["status"] == "completed"
    assert (await wallet(kc))["earnings"] == 500
    assert (await wallet(fc))["held"] == 0
    assert (await c.ledger.verify_integrity())["ok"]


async def test_insufficient_balance_waits_for_funding(make_app, api_client_factory, create_user):
    _, c, f, k, fc, kc = await setup_pair(make_app, api_client_factory, create_user, berry=100)
    oid = (await fc.post("/offers", offer_body(k, 400), idempotent=True)).json()["data"]["id"]
    o = (await kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})).json()["data"]
    assert o["status"] == "agreed"
    r = await kc.post(f"/offers/{oid}/submit", {"note": "x"})
    assert r.status_code == 409  # no work before funding
    r = await fc.post(f"/offers/{oid}/fund", {})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    await c.ledger.post(Posting(key="more", kind="topup", lines=((SYSTEM_GATEWAY, -300),
                                (funds_account(f.id), 300)), reference_type="t", reference_id="2"))
    assert (await fc.post(f"/offers/{oid}/fund", {})).json()["data"]["status"] == "funded"


async def test_cancel_before_submission_returns_berry(make_app, api_client_factory, create_user):
    _, c, f, k, fc, kc = await setup_pair(make_app, api_client_factory, create_user)
    oid = (await fc.post("/offers", offer_body(k, 300), idempotent=True)).json()["data"]["id"]
    await kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    r = await kc.post(f"/offers/{oid}/cancel", {"reason": "cannot make it"})
    assert r.json()["data"]["status"] == "cancelled"
    assert (await wallet(fc))["funds"] == 1000


async def test_auto_release_protects_contributor_and_dispute_pauses_it(make_app, api_client_factory,
                                                                       create_user):
    clock = FakeClock()
    _, c, f, k, fc, kc = await setup_pair(make_app, api_client_factory, create_user, now=clock)
    ids = []
    for _ in range(2):
        oid = (await fc.post("/offers", offer_body(k, 200), idempotent=True)).json()["data"]["id"]
        await kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
        await kc.post(f"/offers/{oid}/submit", {"note": "done"})
        ids.append(oid)
    assert (await fc.post(f"/offers/{ids[1]}/dispute", {"reason": "incomplete"})).status_code == 200
    # submitted work cannot be cancelled to claw back the Berry
    assert (await fc.post(f"/offers/{ids[0]}/cancel", {})).status_code == 409
    clock.advance(days=15)
    await c.offers.sweep()
    docs = {str(d["_id"]): d async for d in c.mongo.db["offers"].find({})}
    assert docs[ids[0]]["status"] == "completed" and docs[ids[0]]["agreement"]["completedBy"] == "auto_release"
    assert docs[ids[1]]["status"] == "disputed"
    # A party can never resolve its own dispute; a separate administrator does.
    import pytest

    from cofoundry_api.core.errors import AppError
    with pytest.raises(AppError) as err:
        await c.offers.resolve(f, ids[1], release=200, resolution="I am the founder")
    assert err.value.code == "FORBIDDEN"
    admin = await create_user("root@example.test", ["admin"], container_override=c)
    await c.offers.resolve(admin, ids[1], release=50, resolution="Half delivered")
    b = await c.ledger.balances([f"user:{k.id}:earnings", funds_account(f.id)])
    assert b[f"user:{k.id}:earnings"] == 250 and b[funds_account(f.id)] == 600 + 150
    assert (await c.ledger.verify_integrity())["ok"]


async def test_only_related_unblocked_contributors_and_parties_see_offers(make_app, api_client_factory,
                                                                          create_user):
    app, c, f, k, fc, kc = await setup_pair(make_app, api_client_factory, create_user, related=False)
    r = await fc.post("/offers", offer_body(k), idempotent=True)
    assert r.status_code == 404  # no relationship: no cold offers
    await c.mongo.db["matches"].insert_one({"founderUserId": ObjectId(f.id), "candidateUserId": ObjectId(k.id)})
    oid = (await fc.post("/offers", offer_body(k), idempotent=True)).json()["data"]["id"]
    await create_user("eve@example.test", ["founder"], container_override=c)
    eve = api_client_factory(app)
    await eve.login("eve@example.test")
    assert (await eve.get(f"/offers/{oid}")).status_code == 404
    assert (await eve.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})).status_code == 404
    assert (await kc.post("/offers", offer_body(k), idempotent=True)).status_code == 403
    r = await fc.post("/offers", offer_body(k, 0), idempotent=True)
    assert r.status_code == 422
    listed = (await kc.get("/offers", params={"role": "contributor"})).json()["data"]
    assert [o["id"] for o in listed] == [oid]


async def test_offer_expires_without_response(make_app, api_client_factory, create_user):
    clock = FakeClock()
    _, c, f, k, fc, kc = await setup_pair(make_app, api_client_factory, create_user, now=clock)
    oid = (await fc.post("/offers", offer_body(k), idempotent=True)).json()["data"]["id"]
    clock.advance(days=8)
    await c.offers.sweep()
    await kc.login("k@example.test")
    r = await kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    assert r.status_code == 409
    assert (await kc.get(f"/offers/{oid}")).json()["data"]["status"] == "expired"
