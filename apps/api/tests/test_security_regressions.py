"""Regression tests for the issues found by the security review (each asserts the FIXED,
secure behaviour; the original exploit is described in the test name/docstring)."""

from __future__ import annotations

import asyncio
import tempfile
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pyotp
from bson import ObjectId

from cofoundry_api.core.email import EmailSender
from cofoundry_api.core.http import ip_key
from tests.auth.test_accounts import NEW_PASSWORD, last_link, pilot
from tests.conftest import TEST_PASSWORD, FakeClock
from tests.payments.test_berry import balance, founder_client, pay, post_webhook, topup

ATTACKER_PASSWORD = "attacker-chosen-pass-123"


# ---------------------------------------------------------------- refunds (was HIGH)
async def test_refund_retry_after_rejection_debits_berry_again(make_app, api_client_factory,
                                                               create_user):
    """Exploit: refund fails once → spend the Berry → refund again → money back, Berry kept."""
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    c.payment_gateway.fail_next = "refund_rejected"  # definite 4xx refusal
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 502
    assert (await balance(client))["funds"] == 400  # restored on a DEFINITE failure only
    await c.tx.run(lambda tx: c.escrow.hold_in(tx, ref_type="agreement", ref_id=str(ObjectId()),
                                               payer=user.id, payee=str(ObjectId()), amount=400,
                                               actor=user.id))
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    assert not c.payment_gateway.refunds  # no money left
    assert (await c.ledger.verify_integrity())["ok"]


async def test_refund_failed_webhook_then_retry_debits_again(make_app, api_client_factory,
                                                             create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    orig = c.payment_gateway.refund_payment

    async def pending_refund(*args, **kw):
        out = await orig(*args, **kw)
        c.payment_gateway.refunds[out["id"]]["status"] = "pending"
        return {**out, "status": "pending"}

    c.payment_gateway.refund_payment = pending_refund
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.json()["data"]["status"] == "refund_pending"
    rf = next(iter(c.payment_gateway.refunds.values()))
    r = await post_webhook(client, {"event": "refund.failed", "payload": {"refund": {"entity": {
        **rf, "status": "failed"}}}}, event_id="evt_rf1")
    assert r.status_code == 200
    assert (await balance(client))["funds"] == 400
    c.payment_gateway.refund_payment = orig
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.json()["data"]["status"] == "refunded"
    assert (await balance(client))["funds"] == 0  # the retry DID take the Berry back
    assert (await c.ledger.verify_integrity())["ok"]
    # a replay of the old failure event for attempt 1 cannot reverse attempt 2
    r = await post_webhook(client, {"event": "refund.failed", "payload": {"refund": {"entity": {
        **rf, "status": "failed"}}}}, event_id="evt_rf_replayed_new_id")
    assert (await balance(client))["funds"] == 0


async def test_refund_timeout_keeps_berry_debited_until_reconciled(make_app, api_client_factory,
                                                                   create_user):
    """A timeout where Razorpay DID refund must not give the Berry back."""
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    c.payment_gateway.fail_next = "refund_timeout"  # refund created, response lost
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 200 and r.json()["data"]["status"] == "refund_pending"
    assert (await balance(client))["funds"] == 0
    clock.advance(minutes=10)
    assert await c.payments.reconcile_refunds() == 1
    await client.login("f@example.test")
    o = (await client.get(f"/payments/orders/{a['orderId']}")).json()["data"]
    assert o["status"] == "refunded"
    assert (await c.ledger.verify_integrity())["ok"]


async def test_refund_that_never_started_is_reversed_after_an_hour(make_app, api_client_factory,
                                                                   create_user):
    clock = FakeClock()
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    a = await topup(client, c, 400)
    await pay(client, c, a)
    c.payment_gateway.fail_next = "refund"  # 502: outcome unknown, nothing created
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.json()["data"]["status"] == "refund_pending"
    clock.advance(minutes=10)
    assert await c.payments.reconcile_refunds() == 0  # not yet: Razorpay might still show it
    clock.advance(hours=1)
    assert await c.payments.reconcile_refunds() == 1
    assert await c.ledger.balance(f"user:{(await c.identity.find_user_by_email('f@example.test')).id}:funds") == 400


# ---------------------------------------------------------------- enumeration (was MEDIUM)
async def test_register_then_login_does_not_reveal_existing_accounts(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("victim@example.test", ["founder"])
    for email in ("victim@example.test", "nobody@example.test"):
        r = await client.post("/auth/register", {"email": email, "password": ATTACKER_PASSWORD,
                                                 "displayName": "X", "role": "founder",
                                                 "acceptTerms": True})
        assert r.status_code == 202
    existing = await client.login("victim@example.test", ATTACKER_PASSWORD)
    fresh = await client.login("nobody@example.test", ATTACKER_PASSWORD)
    assert existing.status_code == fresh.status_code == 401
    assert existing.json()["error"] == fresh.json()["error"]


class SlowSmtp(EmailSender):
    async def send(self, mail):
        await asyncio.sleep(0.4)
        return True


async def test_forgot_password_timing_does_not_depend_on_account(make_app, api_client_factory,
                                                                 create_user, settings_factory):
    s = settings_factory(EMAIL_PROVIDER="console")
    sender = SlowSmtp(s.email)
    app, c = make_app(settings=s, email=sender)
    await create_user("victim@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.fetch_csrf()

    async def timed(email):
        t = time.perf_counter()
        assert (await client.post("/auth/password/forgot", {"email": email})).status_code == 202
        return time.perf_counter() - t

    t_existing = await timed("victim@example.test")
    t_unknown = await timed("ghost@example.test")
    assert t_existing < t_unknown + 0.2  # the 0.4 s send happens in the background
    await sender.drain()


async def test_pre_verification_emails_do_not_echo_display_name(client, app_ctx):
    _, c = app_ctx
    await client.post("/auth/register", {"email": "target@example.test", "password": TEST_PASSWORD,
                                         "displayName": "URGENT: call +1-555 to claim prize",
                                         "role": "founder", "acceptTerms": True})
    mail = next(m for m in c.email.sent if m.kind == "verify_email")
    assert "URGENT" not in mail.text


# ---------------------------------------------------------------- targeted lockout (was MEDIUM)
async def test_stranger_cannot_lock_owner_out_of_sign_in(make_app, api_client_factory, create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c)
    attacker = api_client_factory(app, ip="198.51.100.9")
    for _ in range(6):
        await attacker.login("ada@example.test", "wrong-password-123")
    assert (await attacker.login("ada@example.test")).status_code == 429  # attacker IS blocked
    owner = api_client_factory(app, ip="203.0.113.50")
    assert (await owner.login("ada@example.test")).status_code == 200


async def test_distributed_guessing_still_hits_per_account_cap(make_app, api_client_factory,
                                                               create_user):
    from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits

    limits = default_rate_limits()
    limits.login_account_global = RateLimiter("g", 900, 4, count_failures_only=True)
    app, c = make_app(limits=limits)
    await create_user("ada@example.test", ["founder"], container_override=c)
    for i in range(4):
        bot = api_client_factory(app, ip=f"198.51.100.{i + 1}")
        assert (await bot.login("ada@example.test", "wrong-password-123")).status_code == 401
    bot = api_client_factory(app, ip="198.51.100.99")
    assert (await bot.login("ada@example.test", "wrong-password-123")).status_code == 429


async def test_stranger_cannot_kill_or_suppress_owner_reset_links(make_app, api_client_factory,
                                                                  create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.post("/auth/password/forgot", {"email": "ada@example.test"})
    owner_token = last_link(c, "reset_password")
    attacker = api_client_factory(app, ip="198.51.100.9")
    for _ in range(5):
        await attacker.post("/auth/password/forgot", {"email": "ada@example.test"})
    sent = sum(1 for m in c.email.sent if m.kind == "reset_password")
    assert (await owner.post("/auth/password/forgot", {"email": "ada@example.test"})).status_code == 202
    assert sum(1 for m in c.email.sent if m.kind == "reset_password") == sent + 1  # not suppressed
    # the owner's FIRST link may have been retired by the cap of 3 live links, but the newest works
    newest = last_link(c, "reset_password")
    r = await owner.post("/auth/password/reset", {"token": newest, "newPassword": NEW_PASSWORD})
    assert r.status_code == 204
    # and redeeming one retires every other outstanding link
    r = await owner.post("/auth/password/reset", {"token": owner_token, "newPassword": NEW_PASSWORD})
    assert r.status_code == 409


async def test_earlier_reset_link_stays_valid_after_another_request(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("ada@example.test", ["founder"], **pilot())
    await client.post("/auth/password/forgot", {"email": "ada@example.test"})
    first = last_link(c, "reset_password")
    await client.post("/auth/password/forgot", {"email": "ada@example.test"})
    r = await client.post("/auth/password/reset", {"token": first, "newPassword": NEW_PASSWORD})
    assert r.status_code == 204


# ---------------------------------------------------------------- MFA enrolment (was LOW-MEDIUM)
async def test_stolen_session_cannot_enrol_totp_without_password(make_app, api_client_factory,
                                                                 create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    thief = api_client_factory(app)
    await thief.login("ada@example.test")
    secret = (await thief.post("/auth/mfa/totp/setup", {})).json()["data"]["secret"]
    code = pyotp.TOTP(secret).now()
    r = await thief.post("/auth/mfa/totp/enable", {"code": code})
    assert r.status_code == 422  # password is required
    r = await thief.post("/auth/mfa/totp/enable", {"code": code, "password": "guess-guess-guess"})
    assert r.status_code == 422
    assert not (await c.identity.find_user_by_email("ada@example.test")).mfa_enabled


# ---------------------------------------------------------------- path traversal (was LOW)
async def test_dotdot_cannot_reach_prefix_sibling_directory(make_app, settings_factory):
    root = Path(tempfile.mkdtemp())
    (root / "dist").mkdir()
    (root / "dist" / "index.html").write_text("<html><head></head></html>")
    (root / "dist-old").mkdir()
    (root / "dist-old" / "secret.txt").write_text("TOP-SECRET")
    app, _ = make_app(settings=settings_factory(SERVE_WEB="true", WEB_DIST_DIR=str(root / "dist")))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://testserver") as http:
        for raw in (b"/%2e%2e/dist-old/secret.txt", b"/assets/%2e%2e/%2e%2e/dist-old/secret.txt"):
            req = http.build_request("GET", "http://testserver/x")
            req.url = req.url.copy_with(raw_path=raw)
            r = await http.send(req)
            assert "TOP-SECRET" not in r.text


# ---------------------------------------------------------------- IPv6 keys (was LOW)
def test_ipv6_rate_limit_key_is_per_slash56():
    """Review #7 keyed IPv6 per /64; the audit (M17) showed one subscriber's /56 holds 256 of
    those keys, so the key now covers the whole /56."""
    assert ip_key("2001:db8::1:0:0:1") == ip_key("2001:db8::2:0:0:1") == ip_key("2001:db8:0:0:ffff::9")
    assert ip_key("2001:db8:0:1::1") == ip_key("2001:db8::1")  # another /64 of the same /56
    assert ip_key("2001:db8:0:100::1") != ip_key("2001:db8::1")  # another /56
    assert ip_key("::ffff:203.0.113.7") == ip_key("203.0.113.7")
    assert ip_key("not-an-ip") == "ip:not-an-ip"


async def test_many_slash64s_of_one_slash56_cannot_lock_the_owner_out(make_app, api_client_factory,
                                                                       create_user):
    """Audit M17, probe A: 21 /64s inside one /56, 5 wrong passwords each, used to trip the
    100-per-address cap and lock the owner (signing in from elsewhere, correct password) out."""
    from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits

    limits = default_rate_limits()
    # each attempt bootstraps a CSRF token; that limiter (30/min per /56) is not under test
    limits.csrf = RateLimiter("csrf", 60, 10_000)
    app, c = make_app(limits=limits)
    await create_user("ada@example.test", ["founder"], container_override=c)
    for n in range(21):
        bot = api_client_factory(app, ip=f"2001:db8:0:{n:x}::1")
        for _ in range(5):
            await bot.login("ada@example.test", "wrong-password-123")
    # all 21 /64s shared one per-IP budget (20 failures), so the per-address cap never tripped
    assert c.limits.login_account_global.peek("acct:ada@example.test") <= 20
    owner = api_client_factory(app, ip="203.0.113.50")
    assert (await owner.login("ada@example.test")).status_code == 200


async def test_many_slash64s_of_one_slash56_cannot_silence_the_owners_reset_mail(
        make_app, api_client_factory, create_user):
    """Audit M17, probe B: 4 /64s x 3 forgot-password requests used to exhaust the per-address
    mail cap (10/hour) so the owner's own request was answered 202 but sent nothing."""
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    for n in range(4):
        bot = api_client_factory(app, ip=f"2001:db8:0:{n:x}::1")
        for _ in range(3):
            await bot.post("/auth/password/forgot", {"email": "ada@example.test"})
    sent = sum(1 for m in c.email.sent if m.kind == "reset_password")
    assert sent <= 3  # one /56 = one (address, IP) budget of 3
    owner = api_client_factory(app, ip="203.0.113.50")
    assert (await owner.post("/auth/password/forgot", {"email": "ada@example.test"})).status_code == 202
    assert sum(1 for m in c.email.sent if m.kind == "reset_password") == sent + 1


# ---------------------------------------------------------------- webhook spam (was LOW)
async def test_bad_webhook_signatures_do_not_write_audit_rows(make_app, api_client_factory,
                                                              create_user):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    before = await c.mongo.db["audit_events"].count_documents({})
    for _ in range(5):
        r = await client.http.post("/api/webhooks/razorpay", json={"event": "x"},
                                   headers={"X-Razorpay-Signature": "0" * 64})
        assert r.status_code == 400
    assert await c.mongo.db["audit_events"].count_documents({}) == before
    assert c.metrics.events["security.webhook_signature_invalid"] == 5


_ = timedelta
