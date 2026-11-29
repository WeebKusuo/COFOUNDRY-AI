"""Staff never settle money they have a stake in (final security review, authorization/money).

* An administrator cannot refund their own payment order through the admin route (which skips
  the refund window and also refunds plan payments).
* An administrator cannot suspend someone they have open business with, and a moderator
  cannot handle a case about someone they have worked with: a suspension settles the pair's
  open offers and sprints (funded work back to the founder without the claim window, delivered
  work paid without the founder's review).
"""

from __future__ import annotations

from tests.conftest import FakeClock
from tests.offers.support import add_match, offer_pair

REASON = {"reason": "Support ticket 4821 after an identity check"}


async def _paid(c, client, checkout) -> str:
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    r = await client.post(f"/payments/orders/{checkout['orderId']}/confirm", payload)
    assert r.status_code == 200 and r.json()["data"]["status"] == "paid", r.text
    return checkout["orderId"]


async def test_admins_cannot_refund_their_own_payments(make_app, api_client_factory, create_user):
    clock = FakeClock()
    app, c = make_app(now=clock)
    both = await create_user("both@example.test", ["admin", "founder"], container_override=c)
    await create_user("other@example.test", ["admin"], container_override=c)
    me = api_client_factory(app)
    await me.login("both@example.test")
    r = await me.post("/wallet/topups", {"amountBerry": 500}, idempotent=True)
    assert r.status_code == 201, r.text
    topup = await _paid(c, me, r.json()["data"])
    for _ in range(3):  # the free interview requests, then the plan
        await c.billing.consume_interview_request(both.id, str(__import__("bson").ObjectId()))
    r = await me.post("/billing/subscription/checkout", {}, idempotent=True)
    assert r.status_code == 201, r.text
    plan = await _paid(c, me, r.json()["data"])

    clock.advance(days=29)  # the plan used up, the top-up past its refund window
    await me.login("both@example.test")
    r = await me.post(f"/payments/orders/{topup}/refund", REASON)
    assert r.status_code == 409  # the founder route: window passed
    for order_id in (topup, plan):
        r = await me.post(f"/admin/payments/orders/{order_id}/refund", REASON)
        assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN", r.text
        assert "another administrator" in r.json()["error"]["message"]
        assert (await c.payments.get_order(order_id))["status"] == "paid"
    assert not c.payment_gateway.refunds
    assert c.metrics.events["security.forbidden"] == 2
    # Another administrator can (support decides; the refund is audited under their id).
    other = api_client_factory(app)
    await other.login("other@example.test")
    r = await other.post(f"/admin/payments/orders/{plan}/refund", REASON)
    assert r.status_code == 200 and r.json()["data"]["status"] in ("refunded", "refund_pending")


async def _staff(p, user, roles: list[str]) -> None:
    """Gives one party of the pair a staff role too (roles combine) and signs both in again."""
    await p.c.identity.set_roles(user.id, roles)
    await p.relogin()


async def test_an_admin_cannot_suspend_their_own_counterparty(make_app, api_client_factory,
                                                              create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    funded = await p.funded(400)
    await _staff(p, p.f, ["admin", "founder"])
    # Founder-admin: suspending the contributor would return the funded Berry at once, with no
    # claim window (what a founder cancellation gives the contributor).
    r = await p.fc.post(f"/admin/users/{p.k.id}/suspend", {"reason": "Spam and abuse reports"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN", r.text
    assert (await p.c.identity.find_user_by_id(p.k.id)).status == "active"
    assert (await p.doc(funded))["status"] == "funded" and await p.held() == 400
    assert await p.funds() == 600
    # Contributor-admin, after submitting: suspending the founder would pay without review.
    await _staff(p, p.f, ["founder"])
    submitted = await p.submitted(200)
    await _staff(p, p.k, ["admin", "candidate"])
    r = await p.kc.post(f"/admin/users/{p.f.id}/suspend", {"reason": "Spam and abuse reports"})
    assert r.status_code == 403 and "another administrator" in r.json()["error"]["message"]
    assert (await p.doc(submitted))["status"] == "submitted" and await p.earnings() == 0
    # An administrator without a stake suspends as before (the cascade settles the offers).
    await create_user("root@example.test", ["admin"], container_override=p.c)
    root = api_client_factory(p.app)
    await root.login("root@example.test")
    r = await root.post(f"/admin/users/{p.k.id}/suspend", {"reason": "Spam and abuse reports"})
    assert r.status_code == 200, r.text
    assert (await p.doc(funded))["status"] == "cancelled"
    assert await p.integrity_ok()


async def test_a_moderator_cannot_decide_a_case_about_someone_they_work_with(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    funded = await p.funded(400)
    # A third person who knows the contributor (a match) reports them.
    x = await create_user("x@example.test", ["founder"], container_override=p.c)
    await add_match(p.c, x, p.k)
    xc = api_client_factory(p.app)
    await xc.login("x@example.test")
    r = await xc.post("/reports", {"targetType": "user", "targetId": p.k.id, "category": "other",
                                   "text": "Something inappropriate happened."}, idempotent=True)
    assert r.status_code == 201, r.text
    cid = r.json()["data"]["id"]
    # The founder with the funded offer also holds the moderator role.
    await _staff(p, p.f, ["founder", "moderator"])
    r = await p.fc.post(f"/admin/cases/{cid}/claim", {})
    assert r.status_code == 403 and "another moderator" in r.json()["error"]["message"], r.text
    assert (await p.doc(funded))["status"] == "funded" and await p.held() == 400
    # A moderator with no relationship to the contributor handles it.
    await create_user("mod@example.test", ["moderator"], container_override=p.c)
    mod = api_client_factory(p.app)
    await mod.login("mod@example.test")
    assert (await mod.post(f"/admin/cases/{cid}/claim", {})).status_code == 200


async def test_a_relationship_formed_after_the_claim_also_ends_the_moderators_access(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, relationship="none")
    x = await create_user("x@example.test", ["founder"], container_override=p.c)
    await add_match(p.c, x, p.k)
    xc = api_client_factory(p.app)
    await xc.login("x@example.test")
    r = await xc.post("/reports", {"targetType": "user", "targetId": p.k.id, "category": "other",
                                   "text": "Something inappropriate happened."}, idempotent=True)
    cid = r.json()["data"]["id"]
    await _staff(p, p.f, ["founder", "moderator"])
    assert (await p.fc.post(f"/admin/cases/{cid}/claim", {})).status_code == 200
    await add_match(p.c, p.f, p.k)  # the moderator now works with the target
    r = await p.fc.post(f"/admin/cases/{cid}/resolve", {
        "decision": "resolved", "resolutionText": "Suspended after review of the evidence.",
        "quarantineReport": False, "suspendTarget": True}, idempotent=True)
    assert r.status_code == 403 and "another moderator" in r.json()["error"]["message"], r.text
    assert (await p.c.identity.find_user_by_id(p.k.id)).status == "active"
