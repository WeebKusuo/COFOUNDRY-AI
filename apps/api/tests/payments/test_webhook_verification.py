"""Defence in depth for webhooks: in test/live mode every signed event that moves Berry —
``payment.captured`` / ``order.paid``, ``refund.*``, ``payment.dispute.*``, ``payout.*`` (and
``fund_account.validation.*``) — is re-fetched from Razorpay and only Razorpay's answer is
applied, so a leaked or guessable webhook secret alone cannot mint Berry. (Mock mode trusts the
signed payload: see test_berry.)"""

from __future__ import annotations

from bson import ObjectId

from cofoundry_api.payments.razorpay import MockGateway
from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting
from tests.conftest import TEST_PASSWORD
from tests.payments.test_berry import balance, pay, post_webhook, topup


async def founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory):
    settings = settings_factory(RAZORPAY_MODE="test")
    app, c = make_app(settings=settings, overrides={"payment_gateway": MockGateway(settings.payments)})
    assert c.payments.verify_webhook_payments is True
    await create_user("f@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    assert (await client.login("f@example.test")).status_code == 200
    return client, c


async def test_forged_capture_with_a_valid_signature_is_not_credited(make_app, api_client_factory,
                                                                     create_user, settings_factory):
    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout = await topup(client, c, 500)
    assert checkout["mock"] is False
    forged = {"event": "payment.captured", "payload": {"payment": {"entity": {
        "id": "pay_FORGED00000001", "order_id": checkout["providerOrderId"], "amount": 50000,
        "currency": "INR", "status": "captured"}}}}
    r = await post_webhook(client, forged, event_id="evt_forged")
    assert r.status_code == 200  # acknowledged (no retry storm) but nothing credited
    assert (await balance(client))["available"] == 0
    assert c.metrics.events["security.webhook_payment_unverified"] == 1
    doc = await c.mongo.db["payment_webhook_events"].find_one({"_id": "evt_forged"})
    assert doc["outcome"] == "unverified"
    # order.paid with a real but UNPAID payment of the order: Razorpay's state wins.
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"], status="failed")
    entity = {**c.payment_gateway.payments[payload["razorpayPaymentId"]], "status": "captured"}
    r = await post_webhook(client, {"event": "order.paid", "payload": {"payment": {"entity": entity}}},
                           event_id="evt_lie")
    assert r.status_code == 200
    assert (await balance(client))["available"] == 0


async def test_genuine_capture_is_verified_then_credited_once(make_app, api_client_factory,
                                                              create_user, settings_factory):
    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout = await topup(client, c, 500)
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])  # browser closed
    entity = c.payment_gateway.payments[payload["razorpayPaymentId"]]
    calls = []
    real_fetch = c.payment_gateway.fetch_payment

    async def counting_fetch(pid):
        calls.append(pid)
        return await real_fetch(pid)

    c.payment_gateway.fetch_payment = counting_fetch
    event = {"event": "payment.captured", "payload": {"payment": {"entity": entity}}}
    r = await post_webhook(client, event, event_id="evt_ok")
    assert r.status_code == 200
    assert calls == [payload["razorpayPaymentId"]]  # re-fetched before crediting
    assert (await balance(client))["funds"] == 500
    await post_webhook(client, event, event_id="evt_ok_2")
    assert (await balance(client))["funds"] == 500


async def test_verification_outage_lets_razorpay_retry(make_app, api_client_factory, create_user,
                                                       settings_factory):
    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout = await topup(client, c, 300)
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    event = {"event": "payment.captured", "payload": {"payment": {
        "entity": c.payment_gateway.payments[payload["razorpayPaymentId"]]}}}
    c.payment_gateway.fail_next = "fetch_payment"  # Razorpay unreachable for the re-fetch
    r = await post_webhook(client, event, event_id="evt_retry")
    assert r.status_code == 502  # non-2xx: Razorpay redelivers
    assert (await balance(client))["available"] == 0
    assert await c.mongo.db["payment_webhook_events"].find_one({"_id": "evt_retry"}) is None
    r = await post_webhook(client, event, event_id="evt_retry")  # the redelivery
    assert r.status_code == 200
    assert (await balance(client))["funds"] == 300


async def test_refused_lookup_is_not_taken_as_an_unknown_payment(make_app, api_client_factory,
                                                                 create_user, settings_factory):
    """401/403 (a rotated key secret) says nothing about the payment: the event is not stored
    as 'unverified' and dropped, it fails so Razorpay redelivers it once the keys work."""
    from cofoundry_api.payments.razorpay import GatewayError

    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout = await topup(client, c, 300)
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    event = {"event": "payment.captured", "payload": {"payment": {
        "entity": c.payment_gateway.payments[payload["razorpayPaymentId"]]}}}
    real_fetch = c.payment_gateway.fetch_payment
    for status in (401, 403):
        async def refused(pid, status=status):
            raise GatewayError("Authentication failed", status=status, code="BAD_REQUEST_ERROR")

        c.payment_gateway.fetch_payment = refused
        r = await post_webhook(client, event, event_id="evt_keys")
        assert r.status_code == 502, r.text
        assert await c.mongo.db["payment_webhook_events"].find_one({"_id": "evt_keys"}) is None
    assert "security.webhook_payment_unverified" not in c.metrics.events
    assert c.metrics.events["payments.lookup_refused"] == 2
    assert (await balance(client))["available"] == 0
    c.payment_gateway.fetch_payment = real_fetch  # keys fixed: the redelivery credits it
    r = await post_webhook(client, event, event_id="evt_keys")
    assert r.status_code == 200
    assert (await balance(client))["funds"] == 300


# ---------------------------------------------------------------- refunds, disputes and payouts
async def outcome_of(c, event_id: str) -> str:
    return (await c.mongo.db["payment_webhook_events"].find_one({"_id": event_id}))["outcome"]


async def pending_refund_in_test_mode(client, c, amount=500):
    checkout = await topup(client, c, amount)
    r, _ = await pay(client, c, checkout)
    assert r.json()["data"]["status"] == "paid"
    c.payment_gateway.refund_status = "pending"
    r = await client.post(f"/payments/orders/{checkout['orderId']}/refund", {})
    assert r.json()["data"]["status"] == "refund_pending"
    assert (await balance(client))["funds"] == 0
    rf = next(iter(c.payment_gateway.refunds.values()))
    return checkout, rf


def refund_failed(entity: dict) -> dict:
    return {"event": "refund.failed", "payload": {"refund": {"entity": {**entity, "status": "failed"}}}}


async def test_forged_refund_failed_cannot_restore_refunded_berry(make_app, api_client_factory,
                                                                  create_user, settings_factory):
    """A signed refund.failed while Razorpay was processing (or had processed) the refund used
    to give the Berry back AND let the money reach the card."""
    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout, rf = await pending_refund_in_test_mode(client, c)
    r = await post_webhook(client, refund_failed(rf), event_id="evt_rf_1")
    assert r.status_code == 200 and await outcome_of(c, "evt_rf_1") == "refund_pending"
    assert (await balance(client))["funds"] == 0  # Razorpay says pending: nothing changes
    c.payment_gateway.refunds[rf["id"]]["status"] = "processed"  # Razorpay pays it out
    r = await post_webhook(client, refund_failed(rf), event_id="evt_rf_2")
    assert r.status_code == 200
    order = (await client.get(f"/payments/orders/{checkout['orderId']}")).json()["data"]
    assert order["status"] == "refunded"  # Razorpay's answer wins over the event name
    assert (await balance(client))["funds"] == 0
    assert "payments.refund_reversed" not in c.metrics.events
    # A refund Razorpay does not know: nothing changes, counted as a security event.
    r = await post_webhook(client, refund_failed({**rf, "id": "rfnd_FORGED0000001"}), event_id="evt_rf_3")
    assert r.status_code == 200 and await outcome_of(c, "evt_rf_3") == "unverified"
    assert c.metrics.events["security.webhook_refund_unverified"] == 1
    assert (await c.ledger.verify_integrity())["ok"]


async def test_genuine_refund_failure_is_verified_then_restores_the_berry(
        make_app, api_client_factory, create_user, settings_factory):
    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout, rf = await pending_refund_in_test_mode(client, c, 300)
    c.payment_gateway.refunds[rf["id"]]["status"] = "failed"
    c.payment_gateway.fail_next = "fetch_refunds"  # Razorpay unreachable: redelivered later
    r = await post_webhook(client, refund_failed(rf), event_id="evt_rf_ok")
    assert r.status_code == 502
    assert (await balance(client))["funds"] == 0
    r = await post_webhook(client, refund_failed(rf), event_id="evt_rf_ok")
    assert r.status_code == 200 and await outcome_of(c, "evt_rf_ok") == "refund_reversed"
    assert (await balance(client))["funds"] == 300


async def test_forged_dispute_events_are_checked_with_razorpay(make_app, api_client_factory,
                                                               create_user, settings_factory):
    client, c = await founder_in_test_mode(make_app, api_client_factory, create_user, settings_factory)
    checkout = await topup(client, c, 400)
    _, payload = await pay(client, c, checkout)
    pid = payload["razorpayPaymentId"]
    payment = c.payment_gateway.payments[pid]

    def event(name: str, dispute: dict) -> dict:
        return {"event": name, "payload": {"payment": {"entity": payment}, "dispute": {"entity": dispute}}}

    fake = {"id": "disp_FORGED000001", "payment_id": pid, "amount": 40000, "status": "lost"}
    r = await post_webhook(client, event("payment.dispute.lost", fake), event_id="evt_fd")
    assert r.status_code == 200 and await outcome_of(c, "evt_fd") == "unverified"
    assert (await balance(client))["funds"] == 400
    # A real dispute, still open at Razorpay, announced as "lost": the wallet is only held.
    real = c.payment_gateway.simulate_dispute(pid)
    r = await post_webhook(client, event("payment.dispute.lost", {**real, "status": "lost"}),
                           event_id="evt_rd")
    assert r.status_code == 200 and await outcome_of(c, "evt_rd") == "dispute_open"
    assert (await balance(client))["funds"] == 400


def payouts_test_settings(settings_factory):
    return settings_factory(RAZORPAY_MODE="test", BERRY_WITHDRAWALS_ENABLED="true",
                            RAZORPAYX_ACCOUNT_NUMBER="7878780080316316")


async def contributor_in_test_mode(make_app, api_client_factory, create_user, settings_factory,
                                   gateway=None):
    settings = payouts_test_settings(settings_factory)
    gw = gateway(settings) if gateway else MockGateway(settings.payments)
    app, c = make_app(settings=settings, overrides={"payment_gateway": gw})
    assert c.payouts.verify_webhooks is True
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    client = api_client_factory(app)
    assert (await client.login("k@example.test")).status_code == 200
    r = await client.put("/payouts/account", {"type": "vpa", "holderName": "Kabir", "vpa": "kabir@okbank",
                                              "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    await c.ledger.post(Posting(key="seed", kind="adjustment",
                                lines=((SYSTEM_GATEWAY, -800), (f"user:{k.id}:earnings", 800)),
                                reference_type="t", reference_id="1"))
    return client, c, k


def payout_event(name: str, entity: dict) -> dict:
    return {"event": name, "payload": {"payout": {"entity": dict(entity)}}}


async def test_forged_payout_reversal_cannot_return_paid_out_berry(make_app, api_client_factory,
                                                                   create_user, settings_factory):
    client, c, k = await contributor_in_test_mode(make_app, api_client_factory, create_user,
                                                  settings_factory)
    r = await client.post("/wallet/withdrawals", {"amountBerry": 600, "password": TEST_PASSWORD},
                          idempotent=True)
    assert r.status_code == 201, r.text
    wid = r.json()["data"]["id"]
    payout = next(iter(c.payment_gateway.payouts.values()))
    payout["status"] = "processed"  # RazorpayX paid it out
    assert (await post_webhook(client, payout_event("payout.processed", payout),
                               event_id="evt_po_1")).status_code == 200
    assert (await balance(client))["earnings"] == 200
    forged = ({**payout, "status": "reversed"},
              {"id": "pout_FORGED00001", "reference_id": f"cfw_{wid}", "status": "reversed"})
    for i, entity in enumerate(forged):
        r = await post_webhook(client, payout_event("payout.reversed", entity), event_id=f"evt_po_f{i}")
        assert r.status_code == 200
    assert (await balance(client))["earnings"] == 200  # still paid out at RazorpayX
    d = await c.mongo.db["withdrawals"].find_one({"_id": ObjectId(wid)})
    assert d["status"] == "processed" and d["payoutId"] == payout["id"]
    # The genuine bank return (RazorpayX reports it) still gives the Berry back.
    payout["status"] = "reversed"
    await post_webhook(client, payout_event("payout.reversed", payout), event_id="evt_po_real")
    assert (await balance(client))["earnings"] == 800
    assert (await c.ledger.verify_integrity())["ok"]


async def test_forged_validation_cannot_verify_payout_details(make_app, api_client_factory, create_user,
                                                              settings_factory):
    def pending_gateway(settings):
        gw = MockGateway(settings.payments)
        gw.validation_status = "created"  # still running at RazorpayX
        return gw

    client, c, _ = await contributor_in_test_mode(make_app, api_client_factory, create_user,
                                                  settings_factory, gateway=pending_gateway)
    acct = await c.mongo.db["payout_accounts"].find_one({})
    assert acct["status"] == "pending_verification"
    forged = {"event": "fund_account.validation.completed", "payload": {"fund_account.validation": {
        "entity": {"id": acct["validationId"], "status": "completed",
                   "fund_account": {"id": acct["fundAccountId"]},
                   "results": {"account_status": "active", "registered_name": "ANYONE"}}}}}
    r = await post_webhook(client, forged, event_id="evt_val")
    assert r.status_code == 200
    assert (await c.mongo.db["payout_accounts"].find_one({}))["status"] == "pending_verification"
    c.payment_gateway.validations[acct["validationId"]].update(status="completed", results={
        "account_status": "active", "registered_name": "KABIR K"})
    await post_webhook(client, forged, event_id="evt_val_2")
    doc = await c.mongo.db["payout_accounts"].find_one({})
    assert doc["status"] == "verified" and doc["registeredName"] == "KABIR K"  # RazorpayX's answer
