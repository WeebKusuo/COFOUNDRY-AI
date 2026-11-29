"""Every wallet history row says what it belongs to (receipt number, offer title, sprint scope,
payout destination) and links to the viewer's own page for it."""

from __future__ import annotations

from bson import ObjectId

from cofoundry_api.wallet.ledger import SYSTEM_ADJUSTMENTS, SYSTEM_PAYOUTS_PENDING, Posting, earnings_account, \
    escrow_account, funds_account
from tests.payments.test_berry import founder_client, pay, topup


async def history(client) -> dict[str, dict]:
    r = await client.get("/wallet/transactions")
    assert r.status_code == 200
    return {t["kind"] + ":" + t["referenceType"]: t for t in r.json()["data"]}


async def test_history_rows_carry_a_reference_and_a_link(make_app, api_client_factory, create_user):
    fc, c, founder, app = await founder_client(make_app, api_client_factory, create_user)
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    kc = api_client_factory(app)
    await kc.login("k@example.test")
    checkout = await topup(fc, c, 1000)
    await pay(fc, c, checkout)
    db = c.mongo.db
    offer_id, sprint_id, match_id, wid = ObjectId(), ObjectId(), ObjectId(), ObjectId()
    await db["offers"].insert_one({"_id": offer_id, "founderUserId": ObjectId(founder.id),
                                   "contributorUserId": ObjectId(k.id), "title": "Build the landing page"})
    await db["trial_sprints"].insert_one({"_id": sprint_id, "matchId": match_id,
                                          "founderUserId": ObjectId(founder.id),
                                          "candidateUserId": ObjectId(k.id),
                                          "terms": {"scope": "Prototype the onboarding flow " * 6}})
    await db["withdrawals"].insert_one({"_id": wid, "userId": ObjectId(k.id), "fundAccountId": "fa_k"})
    await db["payout_accounts"].insert_one({"_id": ObjectId(), "userId": ObjectId(k.id), "fundAccountId": "fa_k",
                                            "display": "UPI ka••@okbank", "active": True})
    for ref_type, ref_id in (("agreement", str(offer_id)), ("sprint", str(sprint_id))):
        await c.ledger.post(Posting(key=f"escrow_hold:{ref_type}:{ref_id}", kind="escrow_hold",
                                    lines=((funds_account(founder.id), -200), (escrow_account(ref_type, ref_id), 200)),
                                    reference_type=ref_type, reference_id=ref_id))
        await c.ledger.post(Posting(key=f"escrow_release:{ref_type}:{ref_id}", kind="escrow_release",
                                    lines=((escrow_account(ref_type, ref_id), -200), (earnings_account(k.id), 200)),
                                    reference_type=ref_type, reference_id=ref_id))
    await c.ledger.post(Posting(key=f"withdrawal:{wid}", kind="withdrawal",
                                lines=((earnings_account(k.id), -100), (SYSTEM_PAYOUTS_PENDING, 100)),
                                reference_type="withdrawal", reference_id=str(wid)))
    await c.ledger.post(Posting(key="adjustment:x", kind="adjustment",
                                lines=((SYSTEM_ADJUSTMENTS, -5), (funds_account(founder.id), 5)),
                                reference_type="adjustment", reference_id=str(ObjectId()), memo="internal note"))
    # A row pointing at an offer the viewer is not a party to is never described.
    stranger_offer = ObjectId()
    await db["offers"].insert_one({"_id": stranger_offer, "founderUserId": ObjectId(), "contributorUserId": ObjectId(),
                                   "title": "Somebody else's secret project"})
    await c.ledger.post(Posting(key="adjustment:y", kind="adjustment",
                                lines=((SYSTEM_ADJUSTMENTS, -1), (funds_account(founder.id), 1)),
                                reference_type="agreement", reference_id=str(stranger_offer)))

    f = await history(fc)
    order = (await fc.get(f"/payments/orders/{checkout['orderId']}")).json()["data"]
    assert f["topup:payment_order"]["referenceLabel"] == f"Receipt {order['receiptNumber']}"
    assert f["topup:payment_order"]["referencePath"] == f"/founder/wallet/receipts/{checkout['orderId']}"
    assert f["escrow_hold:agreement"]["referenceLabel"] == "Build the landing page"
    assert f["escrow_hold:agreement"]["referencePath"] == f"/founder/offers/{offer_id}"
    sprint = f["escrow_hold:sprint"]
    assert sprint["referenceLabel"].startswith("Trial sprint: Prototype the onboarding flow")
    assert len(sprint["referenceLabel"]) <= 85 and sprint["referenceLabel"].endswith("…")
    assert sprint["referencePath"] == f"/founder/matches/{match_id}"
    assert f["adjustment:adjustment"]["referenceLabel"] is None  # the admin's memo is not shown
    assert f["adjustment:adjustment"]["referencePath"] is None
    assert f["adjustment:agreement"]["referenceLabel"] is None
    assert "secret" not in str(f)

    k_rows = await history(kc)
    assert k_rows["escrow_release:agreement"]["referencePath"] == f"/candidate/offers/{offer_id}"
    assert k_rows["escrow_release:sprint"]["referencePath"] == f"/candidate/matches/{match_id}"
    assert k_rows["withdrawal:withdrawal"]["referenceLabel"] == "To UPI ka••@okbank"
    assert k_rows["withdrawal:withdrawal"]["referencePath"] is None
    assert "topup:payment_order" not in k_rows
