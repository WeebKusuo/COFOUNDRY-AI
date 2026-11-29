"""Withdrawals and payout details: bank returns after "processed", lost webhooks, the payout-call
lease, refusals after an unknown attempt, payments switched off, and fund-account validations
that are re-checked instead of staying "being verified" forever."""

from __future__ import annotations

import asyncio
import dataclasses

from bson import ObjectId

from cofoundry_api.core.errors import AppError
from cofoundry_api.payments.razorpay import GatewayError
from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting
from tests.conftest import TEST_PASSWORD, FakeClock
from tests.payments.test_berry import balance, post_webhook


async def contributor(make_app, api_client_factory, create_user, settings_factory, *, clock=None,
                      earnings=800, verify=True):
    kw = {"now": clock} if clock else {}
    app, c = make_app(settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"), **kw)
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    client = api_client_factory(app)
    assert (await client.login("k@example.test")).status_code == 200
    if not verify:
        c.payment_gateway.validation_status = "created"
    r = await client.put("/payouts/account", {"type": "vpa", "holderName": "Kabir", "vpa": "kabir@okbank",
                                              "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    if earnings:
        await c.ledger.post(Posting(key="seed", kind="adjustment",
                                    lines=((SYSTEM_GATEWAY, -earnings), (f"user:{k.id}:earnings", earnings)),
                                    reference_type="t", reference_id="1"))
    return client, c, k, app


async def withdraw(client, amount=600):
    r = await client.post("/wallet/withdrawals", {"amountBerry": amount, "password": TEST_PASSWORD},
                          idempotent=True)
    return r


async def wdoc(c, wid: str) -> dict:
    return await c.mongo.db["withdrawals"].find_one({"_id": ObjectId(wid)})


def payout_event(name: str, payout: dict) -> dict:
    return {"event": name, "payload": {"payout": {"entity": payout}}}


async def test_bank_return_after_processed_gives_the_berry_back(make_app, api_client_factory,
                                                                create_user, settings_factory):
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory)
    r = await withdraw(client)
    assert r.status_code == 201
    wid = r.json()["data"]["id"]
    payout = next(iter(c.payment_gateway.payouts.values()))
    assert (await post_webhook(client, payout_event("payout.processed", payout), event_id="p1")).status_code == 200
    assert (await balance(client))["earnings"] == 200
    assert (await wdoc(c, wid))["status"] == "processed"
    # Days later the beneficiary bank returns it: RazorpayX gets the money back.
    assert (await post_webhook(client, payout_event("payout.reversed", payout), event_id="p2")).status_code == 200
    assert (await balance(client))["earnings"] == 800
    d = await wdoc(c, wid)
    assert d["status"] == "reversed" and d["failureReason"]
    entry = await c.mongo.db["berry_journal"].find_one({"key": f"withdrawal_returned:{wid}"})
    assert entry and {ln["account"]: ln["amount"] for ln in entry["lines"]} == {
        "system:payouts": -600, f"user:{k.id}:earnings": 600}
    assert await c.ledger.balance("system:payouts") == 0
    report = await c.ledger.verify_integrity()
    assert report["ok"] and report["sumOfBalances"] == 0
    assert any(m.kind == "payout_notice" for m in c.email.sent)
    # Replays change nothing.
    await post_webhook(client, payout_event("payout.reversed", payout), event_id="p3")
    await post_webhook(client, payout_event("payout.processed", payout), event_id="p4")
    assert (await balance(client))["earnings"] == 800
    assert (await wdoc(c, wid))["status"] == "reversed"


async def test_failed_and_cancelled_payouts_return_the_berry(make_app, api_client_factory, create_user,
                                                             settings_factory):
    client, c, *_ = await contributor(make_app, api_client_factory, create_user, settings_factory)
    wid = (await withdraw(client)).json()["data"]["id"]
    payout = next(iter(c.payment_gateway.payouts.values()))
    await post_webhook(client, payout_event("payout.cancelled", payout), event_id="c1")
    assert (await wdoc(c, wid))["status"] == "failed"
    assert (await balance(client))["earnings"] == 800
    # A late "processed" for a settled withdrawal moves nothing.
    await post_webhook(client, payout_event("payout.processed", payout), event_id="c2")
    assert (await balance(client))["earnings"] == 800
    assert (await c.ledger.verify_integrity())["ok"]


async def test_lost_payout_webhooks_are_recovered_by_the_sweep(make_app, api_client_factory, create_user,
                                                               settings_factory):
    clock = FakeClock()
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory, clock=clock)
    wid = (await withdraw(client)).json()["data"]["id"]
    payout = next(iter(c.payment_gateway.payouts.values()))
    payout["status"] = "processed"  # RazorpayX paid it; the webhook never arrived
    assert await c.payouts.settle_in_flight() == 0  # polled at most every 30 minutes
    clock.advance(minutes=31)
    assert (await c.payouts.sweep())["settled"] == 1
    assert (await wdoc(c, wid))["status"] == "processed"
    assert await c.ledger.balance(f"user:{k.id}:earnings") == 200
    # Two days later the bank returns it; that webhook is lost too.
    payout["status"] = "reversed"
    clock.advance(days=2)
    assert await c.payouts.settle_in_flight() == 1
    assert (await wdoc(c, wid))["status"] == "reversed"
    assert await c.ledger.balance(f"user:{k.id}:earnings") == 800
    assert (await c.ledger.verify_integrity())["ok"]


async def test_payout_errors_while_polling_are_counted(make_app, api_client_factory, create_user,
                                                       settings_factory):
    clock = FakeClock()
    client, c, *_ = await contributor(make_app, api_client_factory, create_user, settings_factory, clock=clock)
    await withdraw(client)
    clock.advance(minutes=31)
    c.payment_gateway.fail_next = "fetch_payout"
    assert await c.payouts.settle_in_flight() == 0
    assert c.metrics.events["payouts.reconcile_errors"] == 1


async def test_withdrawal_is_refused_before_reserving_when_payouts_cannot_be_sent(
        make_app, api_client_factory, create_user, settings_factory):
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory)
    base = c.payouts.config
    for config in (dataclasses.replace(base, mode="disabled"),
                   dataclasses.replace(base, mode="test", payout_account_number=None)):
        c.payouts.config = config
        r = await withdraw(client)
        assert r.status_code == 503 and r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert await c.ledger.balance(f"user:{k.id}:earnings") == 800
    assert await c.mongo.db["withdrawals"].count_documents({}) == 0


async def test_gateway_switched_off_after_reserving_is_retried_not_stuck(
        make_app, api_client_factory, create_user, settings_factory):
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory)
    real = c.payment_gateway.create_payout

    async def disabled(**kw):
        raise AppError("SERVICE_UNAVAILABLE", "Payments are not available right now.")

    c.payment_gateway.create_payout = disabled
    r = await withdraw(client)
    assert r.status_code == 201 and r.json()["data"]["status"] == "processing"
    d = await wdoc(c, r.json()["data"]["id"])
    assert d["payoutId"] is None and d["claimedUntil"] is None  # lease released for the retry
    c.payment_gateway.create_payout = real
    assert await c.payouts.retry_pending() == 1
    assert (await wdoc(c, str(d["_id"])))["payoutId"]
    assert len(c.payment_gateway.payouts) == 1


async def test_lease_prevents_concurrent_payout_calls(make_app, api_client_factory, create_user,
                                                      settings_factory):
    client, c, *_ = await contributor(make_app, api_client_factory, create_user, settings_factory)
    calls = []
    real = c.payment_gateway.create_payout
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(**kw):
        calls.append(kw["idempotency_key"])
        started.set()
        await release.wait()
        return await real(**kw)

    c.payment_gateway.create_payout = slow
    request = asyncio.create_task(withdraw(client))
    await asyncio.wait_for(started.wait(), timeout=10)
    # The sweep runs while the request's payout call is still in flight.
    assert await c.payouts.retry_pending() == 1  # it saw the withdrawal, but the lease held
    release.set()
    r = await request
    assert r.status_code == 201
    assert len(calls) == 1 and len(c.payment_gateway.payouts) == 1


async def test_refusal_after_an_unknown_attempt_needs_review_and_keeps_the_berry(
        make_app, api_client_factory, create_user, settings_factory):
    client, c, k, app = await contributor(make_app, api_client_factory, create_user, settings_factory)
    c.payment_gateway.fail_next = "payout_timeout"  # RazorpayX created it; the answer was lost
    r = await withdraw(client)
    wid = r.json()["data"]["id"]
    assert (await wdoc(c, wid))["payoutId"] is None
    real = c.payment_gateway.create_payout

    async def refused(**kw):
        raise GatewayError("razorpay POST payouts failed: 400", status=400)

    c.payment_gateway.create_payout = refused
    assert await c.payouts.retry_pending() == 1
    d = await wdoc(c, wid)
    assert d["status"] == "processing" and d["needsReview"] is True
    assert await c.ledger.balance(f"user:{k.id}:earnings") == 200  # NOT returned on a guess
    assert await c.payouts.retry_pending() == 0  # the sweep leaves it to an administrator
    assert c.metrics.events["payouts.needs_review"] == 1
    # The administrator re-sends with the same idempotency key: RazorpayX returns the payout.
    c.payment_gateway.create_payout = real
    await create_user("root@example.test", ["admin"], container_override=c)
    admin = api_client_factory(app)
    await admin.login("root@example.test")
    queue = (await admin.get("/admin/payouts/withdrawals", params={"needsReview": "true"})).json()["data"]
    assert [w["id"] for w in queue] == [wid] and queue[0]["referenceId"] == f"cfw_{wid}"
    r = await admin.post(f"/admin/payouts/withdrawals/{wid}/recheck", {"reason": "checked RazorpayX"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["payoutId"] and r.json()["data"]["needsReview"] is False
    assert len(c.payment_gateway.payouts) == 1


async def test_first_refusal_is_a_definite_failure(make_app, api_client_factory, create_user,
                                                   settings_factory):
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory)
    c.payment_gateway.fail_next = "payout_rejected"
    r = await withdraw(client)
    assert r.json()["data"]["status"] == "failed"
    assert await c.ledger.balance(f"user:{k.id}:earnings") == 800


async def test_pending_validation_is_rechecked(make_app, api_client_factory, create_user, settings_factory):
    clock = FakeClock()
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory,
                                        clock=clock, verify=False)
    acct = (await client.get("/payouts/account")).json()["data"]
    assert acct["status"] == "pending_verification" and acct["canRecheck"] is True
    doc = await c.mongo.db["payout_accounts"].find_one({"userId": ObjectId(k.id)})
    assert doc["validationId"]  # stored so it can be fetched later
    c.payment_gateway.validations[doc["validationId"]].update(
        status="completed", results={"account_status": "active", "registered_name": "KABIR K"})
    assert await c.payouts.recheck_pending_validations() == 0  # too early
    clock.advance(minutes=16)
    assert (await c.payouts.sweep())["validations"] == 1
    await client.login("k@example.test")
    acct = (await client.get("/payouts/account")).json()["data"]
    assert acct["status"] == "verified" and acct["registeredName"] == "KABIR K"
    assert acct["canRecheck"] is False and acct["verificationCheckedAt"]


async def test_validation_that_could_not_start_can_be_rechecked_by_the_contributor(
        make_app, api_client_factory, create_user, settings_factory):
    app, c = make_app(settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"))
    await create_user("k@example.test", ["candidate"], container_override=c)
    client = api_client_factory(app)
    await client.login("k@example.test")
    c.payment_gateway.fail_next = "validate"  # e.g. RazorpayX test mode: no account validation
    r = await client.put("/payouts/account", {"type": "bank_account", "holderName": "Kabir K",
                                              "accountNumber": "123456789012", "ifsc": "HDFC0001234",
                                              "password": TEST_PASSWORD})
    assert r.json()["data"]["status"] == "pending_verification"
    doc = await c.mongo.db["payout_accounts"].find_one({})
    assert doc["validationError"] == "could_not_start"
    r = await client.post("/payouts/account/recheck", {})
    assert r.status_code == 200 and r.json()["data"]["status"] == "verified"
    r = await client.post("/payouts/account/recheck", {})  # settled: unchanged
    assert r.json()["data"]["status"] == "verified"


async def test_validation_results_under_either_name(make_app, api_client_factory, create_user,
                                                    settings_factory):
    client, c, k, _ = await contributor(make_app, api_client_factory, create_user, settings_factory,
                                        verify=False, earnings=0)
    doc = await c.mongo.db["payout_accounts"].find_one({"userId": ObjectId(k.id)})
    # Razorpay's current docs name the object validation_results (older ones: results).
    await c.payouts._apply_validation(doc["fundAccountId"], {
        "id": "fav_x", "status": "completed",
        "validation_results": {"account_status": "invalid", "registered_name": None}})
    doc = await c.mongo.db["payout_accounts"].find_one({"_id": doc["_id"]})
    assert doc["status"] == "failed"
