"""Berry ledger, Razorpay top-ups, webhooks, refunds, escrow, payouts and the founder plan."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from bson import ObjectId

from cofoundry_api.core.crypto import hmac_sha256_hex
from cofoundry_api.core.errors import AppError
from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting, funds_account
from tests.conftest import TEST_PASSWORD, FakeClock

WEBHOOK_SECRET = "mock-webhook-secret-for-tests"


async def founder_client(make_app, api_client_factory, create_user, email="f@example.test", **kw):
    app, c = make_app(**kw)
    user = await create_user(email, ["founder"], container_override=c)
    client = api_client_factory(app)
    assert (await client.login(email)).status_code == 200
    return client, c, user, app


async def topup(client, c, amount=500):
    r = await client.post("/wallet/topups", {"amountBerry": amount}, idempotent=True)
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def pay(client, c, checkout, **sim):
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"], **sim)
    return await client.post(f"/payments/orders/{checkout['orderId']}/confirm", payload), payload


async def balance(client) -> dict:
    return (await client.get("/wallet")).json()["data"]


def signed(event: dict) -> tuple[bytes, str]:
    body = json.dumps(event).encode()
    return body, hmac_sha256_hex(WEBHOOK_SECRET, body)


async def post_webhook(client, event, *, signature=None, event_id=None):
    body, sig = signed(event)
    headers = {"Content-Type": "application/json", "X-Razorpay-Signature": signature or sig}
    if event_id:
        headers["X-Razorpay-Event-Id"] = event_id
    return await client.http.post("/api/webhooks/razorpay", content=body, headers=headers)


# ---------------------------------------------------------------- ledger
async def test_ledger_rejects_unbalanced_and_negative(app_ctx, create_user):
    _, c = app_ctx
    u = await create_user("u@example.test", ["founder"])
    with pytest.raises(ValueError):
        await c.ledger.post(Posting(key="x", kind="adjustment",
                                    lines=((funds_account(u.id), 5), (SYSTEM_GATEWAY, -4)),
                                    reference_type="t", reference_id="1"))
    with pytest.raises(AppError) as err:
        await c.escrow.runner.run(lambda tx: c.escrow.hold_in(
            tx, ref_type="agreement", ref_id=str(ObjectId()), payer=u.id, payee=str(ObjectId()),
            amount=10, actor=u.id))
    assert err.value.code == "INSUFFICIENT_BALANCE"
    assert (await c.ledger.verify_integrity())["ok"]


async def test_ledger_is_idempotent_and_race_safe(app_ctx, create_user):
    _, c = app_ctx
    u = await create_user("u@example.test", ["founder"])
    credit = Posting(key="topup:pay_1", kind="topup",
                     lines=((SYSTEM_GATEWAY, -100), (funds_account(u.id), 100)),
                     reference_type="payment_order", reference_id="o1")
    results = await asyncio.gather(*(c.ledger.post(credit) for _ in range(5)))
    assert sum(1 for _, created in results if created) == 1
    assert await c.ledger.balance(funds_account(u.id)) == 100

    # 10 concurrent holds of 30 against 100: at most 3 succeed, balance never negative
    async def hold(i):
        try:
            await c.tx.run(lambda tx: c.escrow.hold_in(
                tx, ref_type="agreement", ref_id=str(ObjectId()), payer=u.id,
                payee=str(ObjectId()), amount=30, actor=u.id))
            return True
        except AppError as e:
            assert e.code == "INSUFFICIENT_BALANCE"
            return False

    ok = await asyncio.gather(*(hold(i) for i in range(10)))
    assert sum(ok) == 3
    assert await c.ledger.balance(funds_account(u.id)) == 10
    report = await c.ledger.verify_integrity()
    assert report["ok"] and report["sumOfBalances"] == 0


# ---------------------------------------------------------------- top-ups
async def test_topup_flow_credits_once(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    assert (await balance(client))["available"] == 0
    checkout = await topup(client, c, 500)
    assert checkout["amountPaise"] == 50000 and checkout["currency"] == "INR"
    assert checkout["keyId"].startswith("rzp_test_")
    r, payload = await pay(client, c, checkout)
    assert r.status_code == 200 and r.json()["data"]["status"] == "paid"
    # replayed confirm + webhook for the same payment: still one credit
    await client.post(f"/payments/orders/{checkout['orderId']}/confirm", payload)
    pay_entity = c.payment_gateway.payments[payload["razorpayPaymentId"]]
    for i in range(2):
        r = await post_webhook(client, {"event": "payment.captured",
                                        "payload": {"payment": {"entity": pay_entity}}},
                               event_id=f"evt_{i}")
        assert r.status_code == 200
    w = await balance(client)
    assert w["funds"] == 500 and w["available"] == 500
    tx = (await client.get("/wallet/transactions")).json()["data"]
    assert len(tx) == 1 and tx[0]["amount"] == 500 and tx[0]["kind"] == "topup"
    order = (await client.get(f"/payments/orders/{checkout['orderId']}")).json()["data"]
    assert order["receiptNumber"].startswith("CF-") and order["providerPaymentId"]


async def test_topup_idempotency_key_reuses_order(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    key = str(uuid.uuid4())
    a = await client.post("/wallet/topups", {"amountBerry": 200}, idempotent=key)
    b = await client.post("/wallet/topups", {"amountBerry": 200}, idempotent=key)
    assert a.json()["data"]["orderId"] == b.json()["data"]["orderId"]
    r = await client.post("/wallet/topups", {"amountBerry": 300}, idempotent=key)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    r = await client.post("/wallet/topups", {"amountBerry": 200})
    assert r.status_code == 400  # Idempotency-Key required


async def test_topup_limits_and_roles(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    r = await client.post("/wallet/topups", {"amountBerry": 1}, idempotent=True)
    assert r.status_code == 422
    r = await client.post("/wallet/topups", {"amountBerry": 50.5}, idempotent=True)
    assert r.status_code == 422
    r = await client.post("/wallet/topups", {"amountBerry": 500, "berryBonus": 10_000}, idempotent=True)
    assert r.status_code == 422
    app = client.http._transport.app  # type: ignore[attr-defined]
    await create_user("cand@example.test", ["candidate"], container_override=c)
    cand = api_client_factory(app)
    await cand.login("cand@example.test")
    assert (await cand.post("/wallet/topups", {"amountBerry": 500}, idempotent=True)).status_code == 403


async def test_tampered_signature_and_wrong_order_are_refused(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c)
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    bad = {**payload, "razorpaySignature": "0" * 64}
    r = await client.post(f"/payments/orders/{checkout['orderId']}/confirm", bad)
    assert r.status_code == 400
    # a valid payment for ANOTHER order cannot pay this one
    other = await topup(client, c, 100)
    other_payload = c.payment_gateway.simulate_payment(other["providerOrderId"])
    r = await client.post(f"/payments/orders/{checkout['orderId']}/confirm", other_payload)
    assert r.status_code == 400
    assert (await balance(client))["available"] == 0
    assert c.metrics.events["security.payment_signature_invalid"] >= 1


async def test_underpaid_capture_is_not_credited(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 1000)
    r, _ = await pay(client, c, checkout, amount_paise=100)  # ₹1 paid for a ₹1000 order
    assert r.status_code == 400
    assert (await balance(client))["available"] == 0


async def test_failed_payment_then_retry_succeeds(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 300)
    r, _ = await pay(client, c, checkout, status="failed")
    assert r.json()["data"]["status"] == "failed"
    r, _ = await pay(client, c, checkout)
    assert r.json()["data"]["status"] == "paid"
    assert (await balance(client))["funds"] == 300


async def test_other_users_orders_are_not_found(make_app, api_client_factory, create_user):
    client, c, _, app = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c)
    await create_user("eve@example.test", ["founder"], container_override=c)
    eve = api_client_factory(app)
    await eve.login("eve@example.test")
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    assert (await eve.get(f"/payments/orders/{checkout['orderId']}")).status_code == 404
    r = await eve.post(f"/payments/orders/{checkout['orderId']}/confirm", payload)
    assert r.status_code == 404
    assert (await balance(eve))["available"] == 0


# ---------------------------------------------------------------- webhooks
async def test_spoofed_webhooks_change_nothing(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    checkout = await topup(client, c, 500)
    fake = {"event": "payment.captured", "payload": {"payment": {"entity": {
        "id": "pay_fake", "order_id": checkout["providerOrderId"], "amount": 50000,
        "currency": "INR", "status": "captured"}}}}
    r = await post_webhook(client, fake, signature="deadbeef" * 8)
    assert r.status_code == 400
    r = await client.http.post("/api/webhooks/razorpay", json=fake)  # unsigned
    assert r.status_code == 400
    assert (await balance(client))["available"] == 0
    # a validly signed webhook DOES credit (the lost-browser-tab case)
    r = await post_webhook(client, fake, event_id="evt_real")
    assert r.status_code == 200
    assert (await balance(client))["funds"] == 500


async def test_reconciliation_recovers_lost_confirmation(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    checkout = await topup(client, c, 250)
    c.payment_gateway.simulate_payment(checkout["providerOrderId"])  # paid, browser closed
    stale = await topup(client, c, 100)
    clock.advance(minutes=15)
    await c.payments.reconcile()
    assert (await balance(client))["funds"] == 250
    clock.advance(hours=25)
    await c.payments.reconcile()
    await client.login("f@example.test")  # the 8-hour session ended meanwhile
    o = (await client.get(f"/payments/orders/{stale['orderId']}")).json()["data"]
    assert o["status"] == "expired"


# ---------------------------------------------------------------- refunds
async def test_refund_unspent_topup_and_spent_berry_cannot_be_refunded(make_app, api_client_factory,
                                                                        create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {"reason": "changed mind"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "refunded"
    assert (await balance(client))["funds"] == 0
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 409

    b = await topup(client, c, 400)
    await pay(client, c, b)
    await c.tx.run(lambda tx: c.escrow.hold_in(tx, ref_type="agreement", ref_id=str(ObjectId()),
                                               payer=user.id, payee=str(ObjectId()), amount=300,
                                               actor=user.id))
    r = await client.post(f"/payments/orders/{b['orderId']}/refund", {})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    o = (await client.get(f"/payments/orders/{b['orderId']}")).json()["data"]
    assert o["status"] == "paid"  # rolled back atomically
    assert (await c.ledger.verify_integrity())["ok"]


async def test_refund_gateway_failure_restores_berry(make_app, api_client_factory, create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    c.payment_gateway.fail_next = "refund_rejected"  # a definite refusal (4xx)
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 502
    assert (await balance(client))["funds"] == 400
    o = (await client.get(f"/payments/orders/{a['orderId']}")).json()["data"]
    assert o["status"] == "paid"


async def test_refund_window(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    clock.advance(days=8)
    await client.login("f@example.test")
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 409


# ---------------------------------------------------------------- escrow
async def test_escrow_release_return_and_split(app_ctx, create_user):
    _, c = app_ctx
    f = await create_user("f@example.test", ["founder"])
    k = await create_user("k@example.test", ["candidate"])
    await c.ledger.post(Posting(key="seed", kind="topup",
                                lines=((SYSTEM_GATEWAY, -1000), (funds_account(f.id), 1000)),
                                reference_type="t", reference_id="1"))
    refs = [str(ObjectId()) for _ in range(3)]
    for r in refs:
        await c.tx.run(lambda tx, r=r: c.escrow.hold_in(tx, ref_type="agreement", ref_id=r,
                                                        payer=f.id, payee=k.id, amount=200, actor=f.id))
    assert await c.escrow.held_by_payer(f.id) == 600
    await c.tx.run(lambda tx: c.escrow.release_in(tx, "agreement", refs[0], f.id))
    await c.tx.run(lambda tx: c.escrow.release_in(tx, "agreement", refs[0], f.id))  # idempotent
    await c.tx.run(lambda tx: c.escrow.return_in(tx, "agreement", refs[1], f.id))
    await c.tx.run(lambda tx: c.escrow.split_in(tx, "agreement", refs[2], 50, f.id))
    b = await c.ledger.balances([funds_account(f.id), f"user:{k.id}:earnings"])
    assert b[funds_account(f.id)] == 400 + 200 + 150
    assert b[f"user:{k.id}:earnings"] == 250
    assert (await c.ledger.verify_integrity())["ok"]


# ---------------------------------------------------------------- payouts
async def test_payout_details_never_store_raw_numbers(make_app, api_client_factory, create_user):
    app, c = make_app()
    await create_user("k@example.test", ["candidate"], container_override=c)
    client = api_client_factory(app)
    await client.login("k@example.test")
    body = {"type": "bank_account", "holderName": "Kabir K", "accountNumber": "123456789012",
            "ifsc": "HDFC0001234", "password": "wrong-password-x"}
    assert (await client.put("/payouts/account", body)).status_code == 422
    r = await client.put("/payouts/account", {**body, "ifsc": "BAD", "password": TEST_PASSWORD})
    assert r.status_code == 422 and "body.ifsc" in r.json()["error"]["fieldErrors"]
    r = await client.put("/payouts/account", {**body, "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    v = r.json()["data"]
    assert v["display"] == "Bank account ••••9012" and v["status"] == "verified"
    docs = [d async for d in c.mongo.db["payout_accounts"].find({})]
    assert "123456789012" not in str(docs)
    assert any(m.kind == "security_notice" for m in c.email.sent)


async def test_withdrawals_disabled_by_default_and_earnings_only(make_app, api_client_factory,
                                                                  create_user, settings_factory):
    app, c = make_app()
    await create_user("k@example.test", ["candidate"], container_override=c)
    client = api_client_factory(app)
    await client.login("k@example.test")
    r = await client.post("/wallet/withdrawals", {"amountBerry": 600, "password": TEST_PASSWORD},
                          idempotent=True)
    assert r.status_code == 403

    app, c = make_app(settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"))
    k = await c.identity.find_user_by_email("k@example.test")
    client = api_client_factory(app)
    await client.login("k@example.test")
    await client.put("/payouts/account", {"type": "vpa", "holderName": "Kabir", "vpa": "kabir@okbank",
                                          "password": TEST_PASSWORD})
    # topped-up funds are not withdrawable; only earnings are
    await c.ledger.post(Posting(key="s1", kind="topup", lines=((SYSTEM_GATEWAY, -1000),
                                (funds_account(k.id), 1000)), reference_type="t", reference_id="1"))
    r = await client.post("/wallet/withdrawals", {"amountBerry": 600, "password": TEST_PASSWORD},
                          idempotent=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    await c.ledger.post(Posting(key="s2", kind="adjustment", lines=((SYSTEM_GATEWAY, -800),
                                (f"user:{k.id}:earnings", 800)), reference_type="t", reference_id="2"))
    r = await client.post("/wallet/withdrawals", {"amountBerry": 600, "password": TEST_PASSWORD},
                          idempotent=True)
    assert r.status_code == 201 and r.json()["data"]["status"] == "processing"
    wid = r.json()["data"]["id"]
    payout = next(iter(c.payment_gateway.payouts.values()))
    r = await post_webhook(client, {"event": "payout.reversed",
                                    "payload": {"payout": {"entity": payout}}}, event_id="po1")
    assert r.status_code == 200
    w = await balance(client)
    assert w["earnings"] == 800  # returned
    rows = (await client.get("/wallet/withdrawals")).json()["data"]
    assert rows[0]["id"] == wid and rows[0]["status"] == "reversed"
    assert (await c.ledger.verify_integrity())["ok"]


# ---------------------------------------------------------------- founder plan
async def test_free_quota_then_subscription(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["freeRemaining"] == 3 and plan["plan"] == "free" and plan["canRequestInterview"]
    ids = [str(ObjectId()) for _ in range(4)]
    for i in ids[:3]:
        assert await c.billing.consume_interview_request(user.id, i) == "free"
    assert await c.billing.consume_interview_request(user.id, ids[0]) == "already"
    with pytest.raises(AppError) as err:
        await c.billing.consume_interview_request(user.id, ids[3])
    assert err.value.code == "SUBSCRIPTION_REQUIRED" and err.value.status == 402
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["freeRemaining"] == 0 and not plan["canRequestInterview"]

    r = await client.post("/billing/subscription/checkout", {}, idempotent=True)
    assert r.status_code == 201
    checkout = r.json()["data"]
    assert checkout["amountPaise"] == 99900
    r, _ = await pay(client, c, checkout)
    assert r.json()["data"]["status"] == "paid"
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["plan"] == "subscribed" and plan["subscription"]["status"] == "active"
    assert plan["subscription"]["currentPeriodEnd"] and plan["remainingRequests"] is None
    assert await c.billing.consume_interview_request(user.id, ids[3]) == "subscription"
    assert (await balance(client))["available"] == 0  # a plan payment is not Berry


async def test_subscription_expiry_and_concurrent_quota(make_app, api_client_factory, create_user,
                                                        settings_factory):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    results = await asyncio.gather(*(c.billing.consume_interview_request(user.id, str(ObjectId()))
                                     for _ in range(6)), return_exceptions=True)
    assert sum(1 for r in results if r == "free") == 3
    assert sum(1 for r in results if isinstance(r, AppError)) == 3
    r = await client.post("/billing/subscription/checkout", {}, idempotent=True)
    await pay(client, c, r.json()["data"])
    clock.advance(days=31)
    await client.login("f@example.test")
    plan = (await client.get("/billing/plan")).json()["data"]
    assert plan["subscription"]["status"] == "expired" and not plan["canRequestInterview"]
    with pytest.raises(AppError):
        await c.billing.consume_interview_request(user.id, str(ObjectId()))
