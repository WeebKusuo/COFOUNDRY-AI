"""Sign-up, email verification, password reset/change and TOTP (all new with the migration)."""

from __future__ import annotations

import re
import time

import pyotp

from cofoundry_api.core.crypto import SecretBox, sha256
from cofoundry_api.core.models import utcnow
from tests.conftest import TEST_PASSWORD

NEW_PASSWORD = "an-even-better-passphrase"


def pilot(**extra):
    """A real (pilot, verified) account. ``create_user`` defaults to shared demo accounts, which
    refuse password, reset and two-step verification changes."""
    return {"account_mode": "pilot", "email_verified_at": utcnow(), **extra}


def last_link(container, kind: str) -> str:
    mails = [m for m in container.email.sent if m.kind == kind]
    assert mails, f"no {kind} email sent"
    return re.search(r"#token=([A-Za-z0-9_-]+)", mails[-1].text).group(1)


async def register(client, email="new@example.test", role="founder", **extra):
    body = {"email": email, "password": TEST_PASSWORD, "displayName": "New Person", "role": role,
            "acceptTerms": True, **extra}
    return await client.post("/auth/register", body)


async def test_signup_verify_then_sign_in(make_app, api_client_factory):
    from tests.conftest import FakeClock

    clock = FakeClock()
    app, c = make_app(now=clock)
    client = api_client_factory(app)
    r = await register(client)
    assert r.status_code == 202 and r.json()["data"]["status"] == "accepted"
    user = await c.identity.find_user_by_email("new@example.test")
    assert user.roles == ["founder"] and user.account_mode == "pilot"
    assert user.email_verified_at is None and user.cohort_id == "pilot"

    # Unverified: the same generic answer as a wrong password (no enumeration). A fresh link is
    # mailed only when none went out in the last 15 minutes (no mail bombing through sign-in).
    r = await client.login("new@example.test")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    assert sum(1 for m in c.email.sent if m.kind == "verify_email") == 1
    clock.advance(minutes=16)
    r = await client.login("new@example.test")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    assert sum(1 for m in c.email.sent if m.kind == "verify_email") == 2

    token = last_link(c, "verify_email")
    assert token not in str([d async for d in c.mongo.db["email_tokens"].find({})])
    assert (await client.post("/auth/email/verify", {"token": token})).status_code == 200
    r = await client.post("/auth/email/verify", {"token": token})
    assert r.status_code == 409 and r.json()["error"]["code"] == "EXPIRED"  # single use
    r = await client.login("new@example.test")
    assert r.status_code == 200
    assert r.json()["data"]["user"]["emailVerifiedAt"] is not None


async def test_signup_cannot_choose_privileged_roles_or_skip_terms(client):
    r = await register(client, role="admin")
    assert r.status_code == 422 and "body.role" in r.json()["error"]["fieldErrors"]
    r = await register(client, role="moderator")
    assert r.status_code == 422
    r = await register(client, acceptTerms=False)
    assert r.status_code == 422
    r = await client.post("/auth/register", {"email": "x@example.test", "password": "short",
                                             "displayName": "X", "role": "founder",
                                             "acceptTerms": True})
    assert r.status_code == 422 and "body.password" in r.json()["error"]["fieldErrors"]


async def test_signup_does_not_reveal_existing_accounts(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("taken@example.test", ["candidate"])
    r1 = await register(client, email="taken@example.test")
    r2 = await register(client, email="fresh@example.test")
    assert r1.status_code == r2.status_code == 202
    assert r1.json()["data"] == r2.json()["data"]
    assert [m.kind for m in c.email.sent] == ["signup_existing", "verify_email"]
    taken = await c.identity.find_user_by_email("taken@example.test")
    assert taken.roles == ["candidate"]  # unchanged


async def test_signup_closed(make_app, api_client_factory, settings_factory):
    app, _ = make_app(settings=settings_factory(SIGNUP_ENABLED="false"))
    client = api_client_factory(app)
    r = await register(client)
    assert r.status_code == 403


async def test_resend_verification_is_uniform_and_capped(client, app_ctx):
    _, c = app_ctx
    await register(client)
    for _ in range(4):
        r = await client.post("/auth/email/resend", {"email": "new@example.test"})
        assert r.status_code == 202
    r = await client.post("/auth/email/resend", {"email": "ghost@example.test"})
    assert r.status_code == 202
    # 1 at sign-up + 2 resends; the 4th and later are silently capped (3 per address per hour)
    assert sum(1 for m in c.email.sent if m.kind == "verify_email") == 3


async def test_password_reset_flow_revokes_sessions(make_app, api_client_factory, create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    other_device = api_client_factory(app)
    await other_device.login("ada@example.test")
    client = api_client_factory(app)
    assert (await client.post("/auth/password/forgot", {"email": "ada@example.test"})).status_code == 202
    assert (await client.post("/auth/password/forgot", {"email": "nobody@example.test"})).status_code == 202
    token = last_link(c, "reset_password")
    r = await client.post("/auth/password/reset", {"token": token, "newPassword": "short"})
    assert r.status_code == 422
    r = await client.post("/auth/password/reset", {"token": token, "newPassword": NEW_PASSWORD})
    assert r.status_code == 204
    assert (await other_device.get("/me")).status_code == 401
    assert (await client.login("ada@example.test")).status_code == 401
    assert (await client.login("ada@example.test", NEW_PASSWORD)).status_code == 200
    r = await client.post("/auth/password/reset", {"token": token, "newPassword": NEW_PASSWORD})
    assert r.status_code == 409  # used
    assert any(m.kind == "security_notice" for m in c.email.sent)


async def test_redeeming_a_reset_link_retires_the_others(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("ada@example.test", ["founder"], **pilot())
    await client.post("/auth/password/forgot", {"email": "ada@example.test"})
    first = last_link(c, "reset_password")
    await client.post("/auth/password/forgot", {"email": "ada@example.test"})
    second = last_link(c, "reset_password")
    assert (await client.post("/auth/password/reset",
                              {"token": second, "newPassword": NEW_PASSWORD})).status_code == 204
    r = await client.post("/auth/password/reset", {"token": first, "newPassword": NEW_PASSWORD})
    assert r.status_code == 409


async def test_change_password_rotates_and_ends_other_sessions(make_app, api_client_factory,
                                                               create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    a, b = api_client_factory(app), api_client_factory(app)
    await a.login("ada@example.test")
    await b.login("ada@example.test")
    r = await a.post("/auth/password/change", {"currentPassword": "wrong-one-entirely",
                                               "newPassword": NEW_PASSWORD})
    assert r.status_code == 422 and "body.currentPassword" in r.json()["error"]["fieldErrors"]
    r = await a.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                               "newPassword": NEW_PASSWORD})
    assert r.status_code == 200
    a.csrf = None
    assert (await a.get("/me")).status_code == 200
    assert (await b.get("/me")).status_code == 401


class WallClock:
    def __init__(self):
        self.t = time.time()

    def __call__(self):
        return self.t

    def step(self, n=1):
        self.t += 30 * n


async def _enable_totp(client, c, clock: WallClock) -> tuple[str, list[str]]:
    r = await client.post("/auth/mfa/totp/setup", {})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["otpauthUri"].startswith("otpauth://totp/CoFoundry%20AI:")
    assert data["qrSvgDataUri"].startswith("data:image/svg+xml")
    secret = data["secret"]
    r = await client.post("/auth/mfa/totp/enable", {"code": "000000", "password": TEST_PASSWORD})
    assert r.status_code == 422
    r = await client.post("/auth/mfa/totp/enable", {"code": pyotp.TOTP(secret).at(clock()),
                                                    "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    return secret, r.json()["data"]["recoveryCodes"]


async def test_totp_enrolment_and_second_factor_sign_in(make_app, api_client_factory, create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    secret, codes = await _enable_totp(client, c, clock)
    assert len(codes) == 10 and len(set(codes)) == 10

    stored = await c.identity.find_user_by_id(user.id)
    assert secret not in str(stored.model_dump())  # encrypted at rest
    assert SecretBox(c.settings.data_encryption_key).open(stored.totp_secret_enc, f"totp:{user.id}") == secret
    assert all(codes[0] != h for h in stored.recovery_code_hashes)

    fresh = api_client_factory(app)
    r = await fresh.login("ada@example.test")
    assert r.status_code == 200
    assert r.json()["data"] == {"user": None, "mfaRequired": True}
    assert (await fresh.get("/me")).status_code == 401  # pending is not signed in

    # the code used to enable is spent (same time step): replay is refused
    r = await fresh.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 422
    clock.step()
    r = await fresh.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200, r.text
    fresh.csrf = None
    me = await fresh.get("/me")
    assert me.json()["data"]["user"]["mfaEnabled"] is True
    sessions = (await fresh.get("/auth/sessions")).json()["data"]
    assert any(s["current"] and s["mfaVerified"] for s in sessions)


async def test_recovery_code_works_once(make_app, api_client_factory, create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    _, codes = await _enable_totp(client, c, clock)
    for attempt in range(2):
        d = api_client_factory(app)
        await d.login("ada@example.test")
        r = await d.post("/auth/login/mfa", {"recoveryCode": codes[0].upper()})
        assert r.status_code == (200 if attempt == 0 else 422)


async def test_mfa_rate_limit_per_account(make_app, api_client_factory, create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    await _enable_totp(client, c, clock)  # includes one wrong code
    statuses = []
    for _ in range(3):  # new pending sign-ins do not reset the per-account OTP budget
        d = api_client_factory(app)
        await d.login("ada@example.test")
        for _ in range(2):
            statuses.append((await d.post("/auth/login/mfa", {"code": "123456"})).status_code)
    assert statuses[:4] == [422, 422, 422, 422]
    assert 429 in statuses[4:]


async def test_mfa_brute_force_ends_pending_sign_in(make_app, api_client_factory, create_user):
    from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits

    clock = WallClock()
    limits = default_rate_limits()
    limits.mfa = RateLimiter("mfa", 900, 100, count_failures_only=True)
    app, c = make_app(limits=limits, overrides={"auth_options": {"wall_clock": clock}})
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    secret, _ = await _enable_totp(client, c, clock)
    attacker = api_client_factory(app)
    await attacker.login("ada@example.test")
    for _ in range(4):
        assert (await attacker.post("/auth/login/mfa", {"code": "123456"})).status_code == 422
    r = await attacker.post("/auth/login/mfa", {"code": "123456"})
    assert r.status_code == 401  # 5th wrong code kills the pending session
    clock.step()
    r = await attacker.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code in (401, 429)
    actions = [e["action"] async for e in c.mongo.db["audit_events"].find({})]
    assert "auth.mfa_locked" in actions


async def test_mfa_pending_session_expires(make_app, api_client_factory, create_user):
    from tests.conftest import FakeClock

    clock = WallClock()
    now = FakeClock()
    app, c = make_app(now=now, overrides={"auth_options": {"wall_clock": clock}})
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    secret, _ = await _enable_totp(client, c, clock)
    d = api_client_factory(app)
    await d.login("ada@example.test")
    now.advance(minutes=6)
    clock.step()
    r = await d.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())},
                     headers={"X-CSRF-Token": d.csrf or ""}, csrf=False)
    assert r.status_code in (401, 403)


async def test_disable_totp_requires_password_and_code(make_app, api_client_factory, create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    secret, _ = await _enable_totp(client, c, clock)
    clock.step()
    r = await client.post("/auth/mfa/totp/disable", {"password": "wrong-password-x",
                                                     "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 422
    r = await client.post("/auth/mfa/totp/disable", {"password": TEST_PASSWORD,
                                                     "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 204
    assert not (await c.identity.find_user_by_id(user.id)).mfa_enabled
    assert (await client.get("/me")).status_code == 401  # every session ended


async def test_no_tokens_or_codes_in_logs(make_app, api_client_factory, create_user):
    # The JSON lines as written (field values included; caplog.text shows only the message).
    # capture_logs restores the logger's level and propagation afterwards.
    from tests.core.logcapture import capture_logs

    with capture_logs() as logs:
        app, c = make_app()
        client = api_client_factory(app)
        await register(client)
        token = last_link(c, "verify_email")
        await client.post("/auth/email/verify", {"token": token})
    text = logs.text
    assert logs.lines  # the flow logs (access lines at least), so the check means something
    assert token not in text and TEST_PASSWORD not in text
    assert sha256(token) not in text
