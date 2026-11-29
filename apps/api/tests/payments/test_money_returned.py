"""Money that goes back to the payer OUTSIDE a CoFoundry refund — a refund made in the Razorpay
dashboard, a refund whose webhook was lost, a lost chargeback — takes the Berry back (as much as
is left; the rest becomes ``berryDebt``), raises a critical alert and puts the payer's wallet on
hold until it is settled. An open dispute holds the wallet too; winning it lifts the hold."""

from __future__ import annotations

import pytest
from bson import ObjectId

from cofoundry_api.core.errors import AppError
from tests.conftest import FakeClock
from tests.payments.test_berry import balance, founder_client, pay, post_webhook, topup


async def order_doc(c, order_id: str) -> dict:
    return await c.mongo.db["payment_orders"].find_one({"_id": ObjectId(order_id)})


async def outcome(c, event_id: str) -> str:
    return (await c.mongo.db["payment_webhook_events"].find_one({"_id": event_id}))["outcome"]


async def actions(c, order_id: str) -> list[str]:
    return [e.action for e in await c.audit.list_for_target("payment_order", order_id)]


async def hold(c, user_id: str, amount: int, ref_id: str | None = None):
    ref_id = ref_id or str(ObjectId())
    await c.tx.run(lambda tx: c.escrow.hold_in(tx, ref_type="agreement", ref_id=ref_id, payer=user_id,
                                               payee=str(ObjectId()), amount=amount, actor=user_id))
    return ref_id


async def paid_topup(client, c, amount=500):
    checkout = await topup(client, c, amount)
    r, payload = await pay(client, c, checkout)
    assert r.json()["data"]["status"] == "paid"
    return checkout, payload["razorpayPaymentId"]


def refund_event(refund: dict) -> dict:
    return {"event": "refund.processed", "payload": {"refund": {"entity": refund}}}


def dispute_event(name: str, c, dispute: dict) -> dict:
    payment = c.payment_gateway.payments[dispute["payment_id"]]
    return {"event": f"payment.dispute.{name}", "payload": {
        "payment": {"entity": payment}, "dispute": {"entity": dispute}}}


async def test_dashboard_refund_takes_the_berry_back_and_holds_the_wallet(
        make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    checkout, pid = await paid_topup(client, c, 500)
    escrow_ref = await hold(c, user.id, 200)  # 200 Berry already committed to agreed work
    assert (await balance(client))["funds"] == 300
    # Support refunds the payment from the Razorpay dashboard (or the bank returns it).
    rf = c.payment_gateway.simulate_refund(pid)
    r = await post_webhook(client, refund_event(rf), event_id="evt_ext")
    assert r.status_code == 200
    assert await outcome(c, "evt_ext") == "external_refund"
    doc = await order_doc(c, checkout["orderId"])
    assert doc["status"] == "refunded" and doc["refundedAt"] is not None
    assert [(e["refundId"], e["berryTaken"], e["berryShortfall"]) for e in doc["externalRefunds"]] == [
        (rf["id"], 300, 200)]
    assert doc["berryDebt"] == 200
    assert (await balance(client))["funds"] == 0  # what was left is taken back
    events = [e for e in await c.audit.list_for_target("payment_order", checkout["orderId"])
              if e.action == "payment.external_refund"]
    assert len(events) == 1 and events[0].metadata["berryShortfall"] == 200
    assert c.metrics.events["payments.external_refund"] == 1
    assert (await c.payments.summary())["berryDebt"] == 200
    # A replay (new event id) takes nothing twice.
    await post_webhook(client, refund_event(rf), event_id="evt_ext_2")
    assert (await order_doc(c, checkout["orderId"]))["berryDebt"] == 200
    assert c.metrics.events["payments.external_refund"] == 1
    # Wallet on hold while Berry is owed: no new escrow holds and no top-up refunds.
    other, _ = await paid_topup(client, c, 100)
    with pytest.raises(AppError) as err:
        await hold(c, user.id, 50)
    assert err.value.code == "INVALID_STATE"
    r = await client.post(f"/payments/orders/{other['orderId']}/refund", {})
    assert r.status_code == 409
    assert (await order_doc(c, other["orderId"]))["status"] == "paid"
    # Reconciliation collects the debt from the Berry that comes back (the escrow is returned).
    await c.tx.run(lambda tx: c.escrow.return_in(tx, "agreement", escrow_ref, user.id))
    assert (await balance(client))["funds"] == 300
    await c.payments.reconcile()
    assert (await order_doc(c, checkout["orderId"]))["berryDebt"] == 0
    assert (await balance(client))["funds"] == 100
    assert "payment.debt_collected" in await actions(c, checkout["orderId"])
    await hold(c, user.id, 50)  # hold lifted
    report = await c.ledger.verify_integrity()
    assert report["ok"] and report["sumOfBalances"] == 0


async def test_refund_without_a_webhook_is_found_by_reconciliation(make_app, api_client_factory,
                                                                   create_user):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout, pid = await paid_topup(client, c, 400)
    c.payment_gateway.simulate_refund(pid, amount_paise=15000)  # partial, webhook never arrives
    out = await c.payments.reconcile()
    assert out["externalRefunds"] == 1
    doc = await order_doc(c, checkout["orderId"])
    assert doc["status"] == "paid" and doc["externalRefunds"][0]["berryTaken"] == 150
    assert (await balance(client))["funds"] == 250
    assert not doc.get("berryDebt")
    # Money already went back: the founder cannot refund the rest a second way.
    r = await client.post(f"/payments/orders/{checkout['orderId']}/refund", {})
    assert r.status_code == 409
    # Re-checked once a day, and never taken twice.
    clock.advance(hours=25)
    await c.payments.reconcile()
    assert await c.ledger.balance(f"user:{user.id}:funds") == 250
    assert len((await order_doc(c, checkout["orderId"]))["externalRefunds"]) == 1
    assert (await c.ledger.verify_integrity())["ok"]


async def test_late_refund_of_a_reversed_attempt_is_taken_back(make_app, api_client_factory,
                                                               create_user):
    """The refund call's answer was lost and Razorpay showed nothing for an hour, so the Berry
    was given back; the refund then went through after all."""
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout, pid = await paid_topup(client, c, 500)
    c.payment_gateway.fail_next = "refund"  # outcome unknown, nothing recorded at Razorpay
    await client.post(f"/payments/orders/{checkout['orderId']}/refund", {})
    clock.advance(hours=1, minutes=5)
    assert await c.payments.reconcile_refunds() == 1
    assert (await order_doc(c, checkout["orderId"]))["status"] == "paid"
    assert await c.ledger.balance(f"user:{user.id}:funds") == 500
    receipt = (await order_doc(c, checkout["orderId"]))["refund"]["receipt"]
    rf = c.payment_gateway.simulate_refund(pid)
    rf = c.payment_gateway.refunds[rf["id"]]
    rf["receipt"] = receipt  # the reversed attempt's own refund, processed after all
    r = await post_webhook(client, refund_event(rf), event_id="evt_late")
    assert r.status_code == 200 and await outcome(c, "evt_late") == "external_refund"
    assert await c.ledger.balance(f"user:{user.id}:funds") == 0
    assert (await order_doc(c, checkout["orderId"]))["status"] == "refunded"


async def test_chargeback_holds_the_wallet_and_a_lost_one_takes_the_berry_back(
        make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    checkout, pid = await paid_topup(client, c, 500)
    dispute = c.payment_gateway.simulate_dispute(pid)
    r = await post_webhook(client, dispute_event("created", c, dispute), event_id="evt_d1")
    assert r.status_code == 200 and await outcome(c, "evt_d1") == "dispute_open"
    assert "payment.dispute_open" in await actions(c, checkout["orderId"])
    assert (await c.payments.summary())["openDisputes"] == 1
    with pytest.raises(AppError) as err:
        await hold(c, user.id, 100)
    assert err.value.code == "INVALID_STATE"
    r = await client.post(f"/payments/orders/{checkout['orderId']}/refund", {})
    assert r.status_code == 409  # never refunded while the bank may return it as well
    assert (await balance(client))["funds"] == 500
    lost = {**dispute, "status": "lost", "amount_deducted": dispute["amount"]}
    r = await post_webhook(client, dispute_event("lost", c, lost), event_id="evt_d2")
    assert r.status_code == 200 and await outcome(c, "evt_d2") == "dispute_lost"
    doc = await order_doc(c, checkout["orderId"])
    assert doc["status"] == "refunded" and doc["disputes"][0]["status"] == "lost"
    assert (await balance(client))["funds"] == 0
    assert c.metrics.events["payments.dispute_lost"] == 1
    # Lost is final: a late "won"/"closed" gives nothing back.
    await post_webhook(client, dispute_event("won", c, {**dispute, "status": "won"}), event_id="evt_d3")
    assert (await balance(client))["funds"] == 0
    assert (await c.payments.summary())["openDisputes"] == 0
    assert (await c.ledger.verify_integrity())["ok"]


async def test_won_dispute_lifts_the_hold(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    checkout, pid = await paid_topup(client, c, 300)
    dispute = c.payment_gateway.simulate_dispute(pid)
    await post_webhook(client, dispute_event("created", c, dispute), event_id="evt_w1")
    await post_webhook(client, dispute_event("won", c, {**dispute, "status": "won"}), event_id="evt_w2")
    assert await outcome(c, "evt_w2") == "dispute_won"
    await hold(c, user.id, 100)
    assert (await balance(client))["funds"] == 200


async def test_plan_payment_refunded_in_the_dashboard_ends_its_period(make_app, api_client_factory,
                                                                      create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    r = await client.post("/billing/subscription/checkout", {}, idempotent=True)
    checkout = r.json()["data"]
    r, payload = await pay(client, c, checkout)
    assert (await client.get("/billing/plan")).json()["data"]["plan"] == "subscribed"
    rf = c.payment_gateway.simulate_refund(payload["razorpayPaymentId"])
    await post_webhook(client, refund_event(rf), event_id="evt_plan")
    assert await outcome(c, "evt_plan") == "external_refund"
    assert (await order_doc(c, checkout["orderId"]))["status"] == "refunded"
    assert (await client.get("/billing/plan")).json()["data"]["plan"] == "free"
