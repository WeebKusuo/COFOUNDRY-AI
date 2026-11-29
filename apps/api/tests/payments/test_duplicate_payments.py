"""A second payment on an already-paid order is never credited and never kept: an authorised one
is not captured (Razorpay returns it), a captured one is refunded automatically with no ledger
movement, and an administrator can refund what the automatic path could not."""

from __future__ import annotations

import asyncio

from bson import ObjectId

from tests.conftest import FakeClock
from tests.payments.test_berry import balance, founder_client, pay, post_webhook, topup


async def admin_client(app, c, api_client_factory, create_user, email="root@example.test"):
    admin = await create_user(email, ["admin"], container_override=c)
    a = api_client_factory(app)
    assert (await a.login(email)).status_code == 200
    return a, admin


async def order_doc(c, order_id: str) -> dict:
    return await c.mongo.db["payment_orders"].find_one({"_id": ObjectId(order_id)})


async def journal_count(c) -> int:
    return await c.mongo.db["berry_journal"].count_documents({})


async def test_late_authorisation_on_a_paid_order_is_not_captured(make_app, api_client_factory,
                                                                  create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    # A retried UPI attempt is authorised late, after the order was already paid.
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"], status="authorized")
    r = await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    assert r.status_code == 200 and r.json()["data"]["status"] == "paid"
    assert c.payment_gateway.payments[second["razorpayPaymentId"]]["status"] == "authorized"
    dup = r.json()["data"]["duplicatePayments"]
    assert [(d["paymentId"], d["status"]) for d in dup] == [(second["razorpayPaymentId"], "not_captured")]
    assert (await balance(client))["funds"] == 500
    assert not c.payment_gateway.refunds  # nothing to refund: it was never captured
    # The payment.authorized webhook for it changes nothing either.
    entity = c.payment_gateway.payments[second["razorpayPaymentId"]]
    r = await post_webhook(client, {"event": "payment.authorized",
                                    "payload": {"payment": {"entity": entity}}}, event_id="evt_auth")
    assert r.status_code == 200
    assert c.payment_gateway.payments[second["razorpayPaymentId"]]["status"] == "authorized"
    assert c.metrics.events["payments.duplicate_authorization"] == 1


async def test_second_captured_payment_is_refunded_automatically(make_app, api_client_factory,
                                                                 create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    entries_before = await journal_count(c)
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])  # captured
    r = await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["status"] == "paid" and data["providerPaymentId"] != second["razorpayPaymentId"]
    assert data["duplicatePayments"][0]["status"] == "refunded"
    assert data["duplicatePayments"][0]["amountInr"] == 500
    refunds = list(c.payment_gateway.refunds.values())
    assert len(refunds) == 1 and refunds[0]["payment_id"] == second["razorpayPaymentId"]
    assert refunds[0]["amount"] == 50000 and refunds[0]["receipt"].startswith("cfx_")
    assert refunds[0]["idempotency_key"] == refunds[0]["receipt"]
    # Credited once, and the refund of the duplicate moved no Berry at all.
    assert (await balance(client))["funds"] == 500
    assert await journal_count(c) == entries_before
    assert (await c.ledger.verify_integrity())["ok"]
    # Replays (confirm again, webhook) neither refund twice nor credit.
    await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    entity = c.payment_gateway.payments[second["razorpayPaymentId"]]
    await post_webhook(client, {"event": "payment.captured", "payload": {"payment": {"entity": entity}}},
                       event_id="evt_dup")
    assert len(c.payment_gateway.refunds) == 1 and (await balance(client))["funds"] == 500
    actions = {e.action for e in await c.audit.list_for_target("payment_order", checkout["orderId"])}
    assert {"payment.duplicate_payment", "payment.extra_refund_requested", "payment.extra_refunded"} <= actions
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPaymentIds"] == [second["razorpayPaymentId"]]  # still listed for the admin page


async def test_duplicate_announced_only_by_webhook_is_refunded(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 300)
    await pay(client, c, checkout)
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    entity = c.payment_gateway.payments[second["razorpayPaymentId"]]
    r = await post_webhook(client, {"event": "payment.captured", "payload": {"payment": {"entity": entity}}},
                           event_id="evt_2nd")
    assert r.status_code == 200
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPayments"][0]["status"] == "refunded"
    assert (await balance(client))["funds"] == 300


async def test_two_payments_racing_for_one_order_credit_once_and_refund_the_other(
        make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 400)
    a = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    b = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    order = await order_doc(c, checkout["orderId"])
    pa = c.payment_gateway.payments[a["razorpayPaymentId"]]
    pb = c.payment_gateway.payments[b["razorpayPaymentId"]]
    # Both see the order unpaid; one wins the compare-and-set, the other must be refunded.
    await asyncio.gather(c.payments._fulfil(order, pa, "checkout"), c.payments._fulfil(order, pb, "webhook"))
    doc = await order_doc(c, checkout["orderId"])
    assert doc["status"] == "paid"
    loser = b["razorpayPaymentId"] if doc["providerPaymentId"] == a["razorpayPaymentId"] else a["razorpayPaymentId"]
    assert [(e["paymentId"], e["status"]) for e in doc["extraPayments"]] == [(loser, "refunded")]
    assert [r["payment_id"] for r in c.payment_gateway.refunds.values()] == [loser]
    assert (await balance(client))["funds"] == 400
    assert (await c.ledger.verify_integrity())["ok"]


async def test_refused_duplicate_refund_waits_for_an_admin(make_app, api_client_factory, create_user):
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    c.payment_gateway.fail_next = "refund_rejected"
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPayments"][0]["status"] == "refund_failed"
    assert c.metrics.events["payments.extra_refund_failed"] == 1
    # The automatic sweep never retries a definite refusal on its own.
    assert await c.payments.reconcile_extra_refunds() == 0

    admin, _ = await admin_client(app, c, api_client_factory, create_user)
    listed = (await admin.get("/admin/payments/duplicates", params={"status": "refund_failed"})).json()["data"]
    assert [o["id"] for o in listed] == [checkout["orderId"]]
    assert listed[0]["userId"] == user.id and listed[0]["extraPaymentIds"] == [second["razorpayPaymentId"]]
    path = f"/admin/payments/orders/{checkout['orderId']}/extra-payments/{second['razorpayPaymentId']}/refund"
    r = await admin.post(path, {"reason": "Charged twice for one top-up"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["duplicatePayments"][0]["status"] == "refunded"
    assert [x["payment_id"] for x in c.payment_gateway.refunds.values()] == [second["razorpayPaymentId"]]
    assert (await admin.post(path, {"reason": "Charged twice for one top-up"})).status_code == 409
    assert any(m.kind == "payment_notice" and m.to == user.email_lower for m in c.email.sent)
    events = (await admin.get("/admin/audit", params={"action": "admin.duplicate"})).json()["data"]
    assert events and events[0]["targetId"] == checkout["orderId"]
    assert (await balance(client))["funds"] == 500


async def test_admin_cannot_refund_the_primary_or_unknown_payments(make_app, api_client_factory,
                                                                   create_user):
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    _, first = await pay(client, c, checkout)
    admin, _ = await admin_client(app, c, api_client_factory, create_user)
    base = f"/admin/payments/orders/{checkout['orderId']}/extra-payments"
    r = await admin.post(f"{base}/{first['razorpayPaymentId']}/refund", {"reason": "not a duplicate"})
    assert r.status_code == 404
    r = await admin.post(f"{base}/pay_00000000000000/refund", {"reason": "not on this order"})
    assert r.status_code == 404
    assert (await client.post(f"{base}/{first['razorpayPaymentId']}/refund",
                              {"reason": "founders cannot"})).status_code == 403
    assert not c.payment_gateway.refunds


async def test_legacy_flagged_duplicate_is_verified_then_refunded(make_app, api_client_factory,
                                                                  create_user):
    """Orders flagged before duplicates were tracked carry only ``extraPaymentIds``."""
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    await c.mongo.db["payment_orders"].update_one({"_id": ObjectId(checkout["orderId"])},
                                                  {"$addToSet": {"extraPaymentIds": second["razorpayPaymentId"]}})
    view = (await client.get(f"/payments/orders/{checkout['orderId']}")).json()["data"]
    assert view["duplicatePayments"][0]["status"] == "flagged"
    admin, _ = await admin_client(app, c, api_client_factory, create_user)
    flagged = (await admin.get("/admin/payments/duplicates", params={"status": "flagged"})).json()["data"]
    assert [o["id"] for o in flagged] == [checkout["orderId"]]
    r = await admin.post(f"/admin/payments/orders/{checkout['orderId']}/extra-payments/"
                         f"{second['razorpayPaymentId']}/refund", {"reason": "legacy duplicate"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["duplicatePayments"][0]["status"] == "refunded"
    assert (await admin.get("/admin/payments/duplicates", params={"status": "flagged"})).json()["data"] == []


async def test_unknown_duplicate_refund_outcome_is_reconciled(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    c.payment_gateway.fail_next = "refund_timeout"  # the refund IS created, the answer is lost
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPayments"][0]["status"] == "refund_pending"
    assert doc["extraPayments"][0]["refund"]["outcomeUnknown"] is True
    assert await c.payments.reconcile_extra_refunds() == 0  # too early
    clock.advance(minutes=6)
    assert await c.payments.reconcile_extra_refunds() == 1
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPayments"][0]["status"] == "refunded"
    assert len(c.payment_gateway.refunds) == 1  # never refunded twice


async def test_pending_duplicate_refund_is_settled_by_the_refund_webhook(make_app, api_client_factory,
                                                                         create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    c.payment_gateway.refund_status = "pending"
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPayments"][0]["status"] == "refund_pending"
    rf = next(iter(c.payment_gateway.refunds.values()))
    r = await post_webhook(client, {"event": "refund.processed", "payload": {"refund": {"entity": {
        **rf, "status": "processed"}}}}, event_id="evt_xr")
    assert r.status_code == 200
    doc = await order_doc(c, checkout["orderId"])
    assert doc["extraPayments"][0]["status"] == "refunded"
    # The primary payment and the founder's Berry are untouched.
    assert doc["status"] == "paid" and (await balance(client))["funds"] == 500


async def test_duplicate_that_never_reached_razorpay_is_retried_then_escalated(
        make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    for _ in range(3):
        c.payment_gateway.fail_next = "refund"  # 502: unknown outcome, nothing created
        if _ == 0:
            await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
        else:
            clock.advance(minutes=6)
            await c.payments.reconcile_extra_refunds()  # retries the due refund
        clock.advance(minutes=61)
        await c.payments.reconcile_extra_refunds()  # nothing at Razorpay after an hour
    doc = await order_doc(c, checkout["orderId"])
    entry = doc["extraPayments"][0]
    assert entry["status"] == "refund_failed" and entry["refundAttempts"] == 3
    assert not c.payment_gateway.refunds


async def test_second_capture_found_only_by_reconciliation_is_refunded(make_app, api_client_factory,
                                                                       create_user):
    """Both captured payments of one order lost their confirm and webhook: reconciliation pays
    the order once and refunds the other (a paid order never comes back to this sweep)."""
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout = await topup(client, c, 400)
    a = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    b = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    clock.advance(minutes=11)
    out = await c.payments.reconcile()
    assert out["checked"] == 1 and out["paid"] == 1
    doc = await order_doc(c, checkout["orderId"])
    assert doc["status"] == "paid" and doc["providerPaymentId"] == a["razorpayPaymentId"]
    assert [(e["paymentId"], e["status"], e["source"]) for e in doc["extraPayments"]] == [
        (b["razorpayPaymentId"], "refunded", "reconciliation")]
    assert [r["payment_id"] for r in c.payment_gateway.refunds.values()] == [b["razorpayPaymentId"]]
    assert (await balance(client))["funds"] == 400
    clock.advance(minutes=11)
    await c.payments.reconcile()
    assert len(c.payment_gateway.refunds) == 1 and (await balance(client))["funds"] == 400
    assert (await c.ledger.verify_integrity())["ok"]


async def test_admin_retry_that_razorpay_refuses_is_an_error_and_tells_nobody(
        make_app, api_client_factory, create_user):
    client, c, user, app = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    await pay(client, c, checkout)
    c.payment_gateway.fail_next = "refund_rejected"
    second = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    await client.post(f"/payments/orders/{checkout['orderId']}/confirm", second)
    assert (await order_doc(c, checkout["orderId"]))["extraPayments"][0]["status"] == "refund_failed"
    admin, _ = await admin_client(app, c, api_client_factory, create_user)
    path = f"/admin/payments/orders/{checkout['orderId']}/extra-payments/{second['razorpayPaymentId']}/refund"
    c.payment_gateway.fail_next = "refund_rejected"  # Razorpay refuses the admin's retry too
    r = await admin.post(path, {"reason": "Charged twice for one top-up"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "UPSTREAM_FAILED"
    assert not [m for m in c.email.sent if m.kind == "payment_notice"]  # nobody told "being refunded"
    entry = (await order_doc(c, checkout["orderId"]))["extraPayments"][0]
    assert entry["status"] == "refund_failed" and entry["refundAttempts"] == 2
    assert not c.payment_gateway.refunds
    # A later retry that Razorpay accepts is a 200 and the founder is told.
    r = await admin.post(path, {"reason": "Charged twice for one top-up"})
    assert r.status_code == 200 and r.json()["data"]["duplicatePayments"][0]["status"] == "refunded"
    assert [m.to for m in c.email.sent if m.kind == "payment_notice"] == [user.email_lower]


async def test_duplicate_payment_lookups_are_indexed(app_ctx):
    _, c = app_ctx
    info = await c.mongo.db["payment_orders"].index_information()
    assert info["extraPayments_paymentId"]["key"] == [("extraPayments.paymentId", 1)]
    assert info["extraPayments_status_updatedAt"]["key"] == [("extraPayments.status", 1),
                                                             ("extraPayments.updatedAt", 1)]
    assert info["status_reconciledAt"]["key"] == [("status", 1), ("reconciledAt", 1), ("createdAt", 1)]
    plan = await c.mongo.db["payment_orders"].find({"extraPayments.paymentId": "pay_x"}).explain()
    assert "extraPayments_paymentId" in str(plan["queryPlanner"]["winningPlan"])
