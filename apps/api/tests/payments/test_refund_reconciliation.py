"""Refunds Razorpay reports as ``pending`` are re-checked (a lost webhook can no longer leave the
order — and the founder's Berry — in limbo), refund completion and order expiry are audited,
reconciliation failures are visible, late payments on expired orders are credited, and
administrators can refund a plan payment (which ends the period it bought)."""

from __future__ import annotations

from bson import ObjectId

from tests.conftest import FakeClock
from tests.payments.test_berry import balance, founder_client, pay, post_webhook, topup


def pending_refunds(c):
    c.payment_gateway.refund_status = "pending"


async def order_doc(c, order_id: str) -> dict:
    return await c.mongo.db["payment_orders"].find_one({"_id": ObjectId(order_id)})


async def actions(c, order_id: str) -> list[str]:
    return [e.action for e in await c.audit.list_for_target("payment_order", order_id)]


async def refund_pending(client, c, clock, amount=400):
    a = await topup(client, c, amount)
    await pay(client, c, a)
    pending_refunds(c)
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {"reason": "not needed"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "refund_pending"
    assert (await balance(client))["funds"] == 0
    rf = next(r for r in c.payment_gateway.refunds.values() if r["status"] == "pending")
    return a, rf


async def test_pending_refund_that_failed_without_a_webhook_restores_the_berry(
        make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    a, rf = await refund_pending(client, c, clock)
    c.payment_gateway.refunds[rf["id"]]["status"] = "failed"  # refund.failed webhook never arrives
    clock.advance(minutes=10)
    assert await c.payments.reconcile_refunds() == 0  # pending at Razorpay: give the webhook time
    clock.advance(minutes=10)
    assert await c.payments.reconcile_refunds() == 1
    doc = await order_doc(c, a["orderId"])
    assert doc["status"] == "paid" and doc["refund"]["failedReason"] == "refund_failed"
    assert await c.ledger.balance(f"user:{user.id}:funds") == 400  # the Berry is back
    assert "payment.refund_reversed" in await actions(c, a["orderId"])
    assert (await c.ledger.verify_integrity())["ok"]


async def test_pending_refund_processed_without_a_webhook_is_completed_and_audited(
        make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    a, rf = await refund_pending(client, c, clock)
    c.payment_gateway.refunds[rf["id"]]["status"] = "processed"
    clock.advance(minutes=20)
    assert await c.payments.reconcile_refunds() == 1
    doc = await order_doc(c, a["orderId"])
    assert doc["status"] == "refunded" and doc["refundedAt"] is not None
    events = await c.audit.list_for_target("payment_order", a["orderId"])
    done = [e for e in events if e.action == "payment.refunded"]
    assert len(done) == 1 and done[0].metadata["source"] == "reconciliation"
    assert done[0].metadata["attempt"] == 1
    assert c.metrics.events["payments.refunded"] == 1
    # Throttled: the next run does not ask Razorpay again for a settled refund.
    assert await c.payments.reconcile_refunds() == 0


async def test_refund_completion_is_audited_for_every_source(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    await client.post(f"/payments/orders/{a['orderId']}/refund", {})  # processed at once
    b, rf = await refund_pending(client, c, None, 300)
    r = await post_webhook(client, {"event": "refund.processed", "payload": {"refund": {"entity": {
        **rf, "status": "processed"}}}}, event_id="evt_done")
    assert r.status_code == 200
    sources = {}
    for oid in (a["orderId"], b["orderId"]):
        ev = [e for e in await c.audit.list_for_target("payment_order", oid) if e.action == "payment.refunded"]
        assert len(ev) == 1
        sources[oid] = ev[0].metadata["source"]
    assert sources == {a["orderId"]: "gateway", b["orderId"]: "webhook"}


async def test_stuck_pending_refund_raises_an_alert_once_a_day(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    a, rf = await refund_pending(client, c, clock)
    clock.advance(days=3, minutes=5)
    assert await c.payments.reconcile_refunds() == 0
    assert c.metrics.events["payments.refund_stuck"] == 1
    clock.advance(minutes=15)
    await c.payments.reconcile_refunds()
    assert c.metrics.events["payments.refund_stuck"] == 1  # not repeated every run
    clock.advance(hours=25)
    await c.payments.reconcile_refunds()
    assert c.metrics.events["payments.refund_stuck"] == 2
    assert (await order_doc(c, a["orderId"]))["status"] == "refund_pending"  # never guessed


async def test_expiry_is_audited_and_reconciliation_errors_are_visible(make_app, api_client_factory,
                                                                      create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    stale = await topup(client, c, 100)
    clock.advance(minutes=15)
    c.payment_gateway.fail_next = "fetch_order_payments"  # Razorpay unreachable
    out = await c.payments.reconcile()
    assert out["errors"] == 1 and out["paid"] == 0
    assert c.metrics.events["payments.reconcile_errors"] == 1
    clock.advance(hours=25)
    out = await c.payments.reconcile()
    assert out["expired"] == 1
    assert "payment.expired" in await actions(c, stale["orderId"])


async def test_late_payment_on_an_expired_order_is_credited_by_reconciliation(
        make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout = await topup(client, c, 250)
    clock.advance(hours=25)
    await c.payments.reconcile()
    assert (await order_doc(c, checkout["orderId"]))["status"] == "expired"
    # The founder resumes Checkout and pays; the webhook is lost and the tab closed.
    c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    clock.advance(minutes=15)
    out = await c.payments.reconcile()
    assert out["paid"] == 1
    assert (await order_doc(c, checkout["orderId"]))["status"] == "paid"
    assert await c.ledger.balance(f"user:{user.id}:funds") == 250


# ---------------------------------------------------------------- plan payments
async def admin(make_app_tuple, api_client_factory, create_user):
    app, c = make_app_tuple
    await create_user("root@example.test", ["admin"], container_override=c)
    a = api_client_factory(app)
    assert (await a.login("root@example.test")).status_code == 200
    return a


async def buy_plan(client, c):
    r = await client.post("/billing/subscription/checkout", {}, idempotent=True)
    assert r.status_code == 201
    checkout = r.json()["data"]
    r, _ = await pay(client, c, checkout)
    assert r.json()["data"]["status"] == "paid"
    return checkout


async def test_admin_refund_of_a_plan_payment_ends_its_period(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user, now=clock)
    first = await buy_plan(client, c)
    second = await buy_plan(client, c)  # renewal: 60 days in total
    plan = (await client.get("/billing/plan")).json()["data"]
    end_before = plan["subscription"]["currentPeriodEnd"]
    # Founders cannot refund plan payments themselves.
    r = await client.post(f"/payments/orders/{second['orderId']}/refund", {})
    assert r.status_code == 409
    a = await admin((app, c), api_client_factory, create_user)
    r = await a.post(f"/admin/payments/orders/{second['orderId']}/refund", {"reason": "charged in error"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "refunded"
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["subscription"]["status"] == "active"
    assert plan["subscription"]["currentPeriodEnd"] < end_before  # 30 days fewer
    assert plan["subscription"]["daysLeft"] == 30
    assert "billing.subscription_refunded" in await actions(c, second["orderId"])
    # Refunding the remaining period ends the plan now.
    r = await a.post(f"/admin/payments/orders/{first['orderId']}/refund", {"reason": "charged in error"})
    assert r.json()["data"]["status"] == "refunded"
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["plan"] == "free" and plan["subscription"]["status"] == "expired"
    assert (await balance(client))["available"] == 0  # no Berry involved anywhere
    assert (await c.ledger.verify_integrity())["ok"]


async def test_failed_plan_refund_gives_the_period_back(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout = await buy_plan(client, c)
    end_before = (await client.get("/billing/plan")).json()["data"]["subscription"]["currentPeriodEnd"]
    a = await admin((app, c), api_client_factory, create_user)
    c.payment_gateway.fail_next = "refund_rejected"
    r = await a.post(f"/admin/payments/orders/{checkout['orderId']}/refund", {"reason": "try refund"})
    assert r.status_code == 502
    await client.login("f@example.test")
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["plan"] == "subscribed" and plan["subscription"]["currentPeriodEnd"] == end_before
    assert (await order_doc(c, checkout["orderId"]))["status"] == "paid"
    assert "billing.subscription_refund_reversed" in await actions(c, checkout["orderId"])


async def test_abandoned_checkouts_never_crowd_out_a_recoverable_failed_order(
        make_app, api_client_factory, create_user):
    from datetime import timedelta

    from cofoundry_api.payments.service import RECONCILE_EXPIRED_BATCH, RECONCILE_UNPAID_BATCH

    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    now = c.now()
    n_expired = RECONCILE_UNPAID_BATCH + 60
    await c.mongo.db["payment_orders"].insert_many([{
        "_id": ObjectId(), "userId": ObjectId(user.id), "purpose": "berry_topup", "amountPaise": 10000,
        "berry": 100, "description": "", "status": "expired", "provider": "razorpay",
        "providerOrderId": f"order_abandoned{i:05d}", "metadata": {},
        "createdAt": now - timedelta(hours=30), "updatedAt": now, "paidAt": None,
        "refundedAt": None, "failureReason": None} for i in range(n_expired)])
    # A failed attempt, then a successful retry whose confirm and webhook were both lost.
    checkout = await topup(client, c, 250)
    r, _ = await pay(client, c, checkout, status="failed")
    assert (await order_doc(c, checkout["orderId"]))["status"] == "failed"
    c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    clock.advance(minutes=11)
    out = await c.payments.reconcile()
    assert out["paid"] == 1 and out["checked"] == 1 + RECONCILE_EXPIRED_BATCH
    assert (await order_doc(c, checkout["orderId"]))["status"] == "paid"
    assert (await balance(client))["funds"] == 250
    # Expired orders take turns: every one is looked at within a few runs.
    runs = -(-n_expired // RECONCILE_EXPIRED_BATCH)
    for _ in range(runs - 1):
        clock.advance(minutes=10)
        await c.payments.reconcile()
    unchecked = await c.mongo.db["payment_orders"].count_documents(
        {"status": "expired", "reconciledAt": {"$exists": False}})
    assert unchecked == 0
