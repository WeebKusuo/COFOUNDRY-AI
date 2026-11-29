"""Admin tools for founder plans, withdrawals and payout details (admin/billing.py): admin-only,
MFA when configured, audited, reasons required, no self-service, founders emailed."""

from __future__ import annotations

import time
import uuid

import pyotp
from bson import ObjectId

from cofoundry_api.core.models import utcnow
from cofoundry_api.payments.razorpay import GatewayError
from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting
from tests.conftest import TEST_PASSWORD, FakeClock
from tests.payments.test_berry import post_webhook

REASON = {"reason": "Support ticket 1234"}


async def setup_admin(make_app, api_client_factory, create_user, settings=None, **kw):
    app, c = make_app(settings=settings, **kw)
    # A real (pilot) account: shared demo identities cannot enrol a second factor.
    admin = await create_user("root@example.test", ["admin"], container_override=c, account_mode="pilot",
                              email_verified_at=utcnow())
    founder = await create_user("f@example.test", ["founder"], container_override=c)
    a = api_client_factory(app)
    assert (await a.login("root@example.test")).status_code == 200
    return app, c, a, admin, founder


async def test_billing_admin_routes_are_admin_only(make_app, api_client_factory, create_user):
    app, c, a, admin, founder = await setup_admin(make_app, api_client_factory, create_user)
    fc = api_client_factory(app)
    await fc.login("f@example.test")
    iid = str(ObjectId())
    gets = [f"/admin/billing/founders/{founder.id}/plan", "/admin/payments/duplicates",
            "/admin/payouts/withdrawals", "/admin/payouts/accounts", f"/admin/payouts/accounts/{founder.id}"]
    posts = [f"/admin/billing/founders/{founder.id}/subscription/extend",
             f"/admin/billing/founders/{founder.id}/interview-requests/{iid}/return",
             f"/admin/payouts/withdrawals/{iid}/recheck", f"/admin/payouts/withdrawals/{iid}/fail",
             f"/admin/payouts/accounts/{founder.id}/recheck"]
    for path in gets:
        assert (await fc.get(path)).status_code == 403, path
    for path in posts:
        assert (await fc.post(path, {"days": 5, **REASON}, idempotent=True)).status_code in (403, 422), path
        r = await fc.post(path, REASON, idempotent=True)
        assert r.status_code in (403, 422) and r.status_code != 200


async def test_billing_admin_routes_need_mfa_when_configured(make_app, api_client_factory, create_user,
                                                             settings_factory):
    clock_t = [time.time()]
    app, c, a, admin, founder = await setup_admin(
        make_app, api_client_factory, create_user, settings=settings_factory(MFA_REQUIRED_FOR_PRIVILEGED="true"),
        overrides={"auth_options": {"wall_clock": lambda: clock_t[0]}})
    r = await a.get(f"/admin/billing/founders/{founder.id}/plan")
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"
    setup = await a.post("/auth/mfa/totp/setup", {})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["data"]["secret"]
    await a.post("/auth/mfa/totp/enable", {"code": pyotp.TOTP(secret).at(clock_t[0]), "password": TEST_PASSWORD})
    assert (await a.get(f"/admin/billing/founders/{founder.id}/plan")).status_code == 200


async def test_admin_views_a_plan_and_extends_it(make_app, api_client_factory, create_user):
    clock = FakeClock()
    app, c, a, admin, founder = await setup_admin(make_app, api_client_factory, create_user, now=clock)
    for _ in range(3):
        await c.billing.consume_interview_request(founder.id, str(ObjectId()))
    r = await a.get(f"/admin/billing/founders/{founder.id}/plan")
    assert r.status_code == 200
    view = r.json()["data"]
    assert view["plan"]["freeRemaining"] == 0 and len(view["usage"]) == 3
    assert view["email"] == "f@example.test" and view["usage"][0]["source"] == "free"
    assert (await a.get(f"/admin/billing/founders/{admin.id}/plan")).status_code == 404  # not a founder

    path = f"/admin/billing/founders/{founder.id}/subscription/extend"
    assert (await a.post(path, {"days": 10, **REASON})).status_code == 400  # Idempotency-Key required
    assert (await a.post(path, {"days": 0, **REASON}, idempotent=True)).status_code == 422
    assert (await a.post(path, {"days": 10, "reason": "x"}, idempotent=True)).status_code == 422
    key = str(uuid.uuid4())
    r = await a.post(path, {"days": 10, **REASON}, idempotent=key)
    assert r.status_code == 200, r.text
    plan = r.json()["data"]["plan"]
    assert plan["plan"] == "subscribed" and plan["subscription"]["daysLeft"] == 10
    assert plan["canRequestInterview"] is True
    again = await a.post(path, {"days": 10, **REASON}, idempotent=key)  # replay: not twice
    assert again.json()["data"]["plan"]["subscription"]["daysLeft"] == 10
    r = await a.post(path, {"days": 5, **REASON}, idempotent=True)  # a second grant extends
    assert r.json()["data"]["plan"]["subscription"]["daysLeft"] == 15
    assert len(r.json()["data"]["grants"]) == 2
    mails = [m for m in c.email.sent if m.kind == "billing_notice" and m.to == "f@example.test"]
    assert len(mails) == 2 and "Support ticket" not in mails[0].text
    events = [e.action for e in await c.audit.list_for_target("user", founder.id)]
    assert events.count("admin.subscription_extended") == 2 and "admin.plan_viewed" in events


async def test_admins_cannot_extend_their_own_plan(make_app, api_client_factory, create_user):
    app, c = make_app()
    both = await create_user("both@example.test", ["admin", "founder"], container_override=c)
    a = api_client_factory(app)
    await a.login("both@example.test")
    r = await a.post(f"/admin/billing/founders/{both.id}/subscription/extend", {"days": 30, **REASON},
                     idempotent=True)
    assert r.status_code == 403
    assert (await c.billing.plan(both.id)).plan == "free"


async def test_admin_returns_an_interview_request_charged_in_error(make_app, api_client_factory,
                                                                   create_user):
    app, c, a, admin, founder = await setup_admin(make_app, api_client_factory, create_user)
    other = await create_user("g@example.test", ["founder"], container_override=c)
    iid, others = str(ObjectId()), str(ObjectId())
    await c.billing.consume_interview_request(founder.id, iid)
    await c.billing.consume_interview_request(other.id, others)
    base = f"/admin/billing/founders/{founder.id}/interview-requests"
    assert (await a.post(f"{base}/{others}/return", REASON)).status_code == 404  # not this founder's
    assert (await a.post(f"{base}/{ObjectId()}/return", REASON)).status_code == 404
    r = await a.post(f"{base}/{iid}/return", REASON)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["plan"]["freeRemaining"] == 3
    assert (await a.post(f"{base}/{iid}/return", REASON)).status_code == 404  # already returned
    assert any(m.kind == "billing_notice" for m in c.email.sent)
    assert "admin.interview_request_returned" in [e.action for e in await c.audit.list_for_target("user", founder.id)]


async def contributor_with_withdrawal(c, api_client_factory, app, create_user):
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    kc = api_client_factory(app)
    await kc.login("k@example.test")
    r = await kc.put("/payouts/account", {"type": "vpa", "holderName": "Kabir", "vpa": "kabir@okbank",
                                          "password": TEST_PASSWORD})
    assert r.status_code == 200
    await c.ledger.post(Posting(key="seed", kind="adjustment",
                                lines=((SYSTEM_GATEWAY, -800), (f"user:{k.id}:earnings", 800)),
                                reference_type="t", reference_id="1"))
    return k, kc


async def test_admin_withdrawal_queue_recheck_and_fail(make_app, api_client_factory, create_user,
                                                       settings_factory):
    app, c, a, admin, founder = await setup_admin(
        make_app, api_client_factory, create_user, settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"))
    k, kc = await contributor_with_withdrawal(c, api_client_factory, app, create_user)
    c.payment_gateway.fail_next = "payout_timeout"
    wid = (await kc.post("/wallet/withdrawals", {"amountBerry": 600, "password": TEST_PASSWORD},
                         idempotent=True)).json()["data"]["id"]
    real = c.payment_gateway.create_payout

    async def refused(**kw):
        raise GatewayError("razorpay POST payouts failed: 400", status=400)

    c.payment_gateway.create_payout = refused
    await c.payouts.retry_pending()  # → needsReview
    rows = (await a.get("/admin/payouts/withdrawals", params={"status": "processing"})).json()["data"]
    assert [w["id"] for w in rows] == [wid] and rows[0]["needsReview"] and rows[0]["userId"] == k.id
    assert rows[0]["payoutAttempts"] == 2 and rows[0]["payoutId"] is None
    assert (await a.get("/admin/payouts/withdrawals", params={"status": "processed"})).json()["data"] == []
    # Administrator confirmed in RazorpayX that no payout exists for cfw_<id>: return the Berry.
    r = await a.post(f"/admin/payouts/withdrawals/{wid}/fail", REASON)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "failed"
    assert (await kc.get("/wallet")).json()["data"]["earnings"] == 800
    assert (await a.post(f"/admin/payouts/withdrawals/{wid}/fail", REASON)).status_code == 409
    assert (await a.post(f"/admin/payouts/withdrawals/{wid}/recheck", REASON)).status_code == 409
    assert (await c.ledger.verify_integrity())["ok"]
    # Had RazorpayX paid it after all, the contradiction is raised loudly (never silently).
    stray = next(p for p in c.payment_gateway.payouts.values() if p["idempotency_key"] == wid)
    r = await post_webhook(kc, {"event": "payout.processed", "payload": {"payout": {"entity": stray}}},
                           event_id="stray")
    assert r.status_code == 200 and c.metrics.events["payouts.processed_after_failure"] == 1
    assert (await kc.get("/wallet")).json()["data"]["earnings"] == 800  # nothing moved twice
    c.payment_gateway.create_payout = real

    # A healthy withdrawal cannot be failed by hand; its payout can be re-polled.
    wid2 = (await kc.post("/wallet/withdrawals", {"amountBerry": 500, "password": TEST_PASSWORD},
                          idempotent=True)).json()["data"]["id"]
    assert (await a.post(f"/admin/payouts/withdrawals/{wid2}/fail", REASON)).status_code == 409
    payout = next(p for p in c.payment_gateway.payouts.values() if p["idempotency_key"] == wid2)
    payout["status"] = "processed"
    r = await a.post(f"/admin/payouts/withdrawals/{wid2}/recheck", REASON)
    assert r.status_code == 200 and r.json()["data"]["status"] == "processed"
    actions = [e.action for e in await c.audit.list_recent(limit=50, action_prefix="admin.withdrawal")]
    assert {"admin.withdrawal_failed", "admin.withdrawal_rechecked"} <= set(actions)


async def test_admin_payout_account_views_and_recheck(make_app, api_client_factory, create_user,
                                                      settings_factory):
    app, c, a, admin, founder = await setup_admin(
        make_app, api_client_factory, create_user, settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"))
    c.payment_gateway.validation_status = "created"
    k, kc = await contributor_with_withdrawal(c, api_client_factory, app, create_user)
    pending = (await a.get("/admin/payouts/accounts", params={"status": "pending_verification"})).json()["data"]
    assert [x["userId"] for x in pending] == [k.id]
    assert pending[0]["display"].startswith("UPI ") and "kabir@okbank" not in str(pending)
    assert pending[0]["validationId"]
    c.payment_gateway.validations[pending[0]["validationId"]].update(
        status="completed", results={"account_status": "active", "registered_name": "KABIR"})
    r = await a.post(f"/admin/payouts/accounts/{k.id}/recheck", REASON)
    assert r.status_code == 200 and r.json()["data"]["status"] == "verified"
    assert (await a.post(f"/admin/payouts/accounts/{k.id}/recheck", REASON)).status_code == 409
    history = (await a.get(f"/admin/payouts/accounts/{k.id}")).json()["data"]
    assert len(history) == 1 and history[0]["active"] is True
    assert (await a.get(f"/admin/payouts/accounts/{ObjectId()}")).status_code == 404
    assert (await a.post(f"/admin/payouts/accounts/{founder.id}/recheck", REASON)).status_code == 404
