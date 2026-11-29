"""Second-factor guessing over time is detected and stopped (audit gap M18).

Exploit before the fix: someone who knew the password could sign in again and again and try
5 codes per 15 minutes forever (about 480 guesses a day, roughly 41% success in a year), the
pending sign-in being the only counter, and the owner was never told.
"""

from __future__ import annotations

import pyotp

from cofoundry_api.auth.service import MFA_CODES_LOCKED_MESSAGE
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from tests.auth.test_accounts import NEW_PASSWORD, WallClock, _enable_totp, last_link, pilot

EMAIL = "ada@example.test"
ALERT_SUBJECT = "Someone may know your CoFoundry AI password"
LOCK_SUBJECT = "Sign-in with authenticator codes is paused"


async def _world(make_app, api_client_factory, create_user, settings_factory, **env):
    clock = WallClock()
    limits = default_rate_limits()
    limits.mfa = RateLimiter("mfa", 900, 1000, count_failures_only=True)  # isolate the streak
    env.setdefault("MFA_FAILURE_ALERT_THRESHOLD", "3")
    env.setdefault("MFA_FAILURE_LOCK_THRESHOLD", "6")
    app, c = make_app(settings=settings_factory(**env), limits=limits,
                      overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app)
    await owner.login(EMAIL)
    secret, codes = await _enable_totp(owner, c, clock)  # one wrong code here: not a sign-in
    return app, c, user, clock, secret, codes


class Guesser:
    """Someone who knows the password: re-signs in whenever the pending sign-in dies."""

    def __init__(self, app, api_client_factory):
        self.app, self.factory, self.client = app, api_client_factory, None

    async def guess(self, code: str = "123456"):
        if self.client is None:
            self.client = self.factory(self.app, ip="198.51.100.20")
            r = await self.client.login(EMAIL)
            assert r.json()["data"]["mfaRequired"] is True
        r = await self.client.post("/auth/login/mfa", {"code": code})
        if r.status_code == 401:  # 5th wrong code ended the pending sign-in
            self.client = None
        return r


def _subjects(c) -> list[str]:
    return [m.subject for m in c.email.sent if m.to == EMAIL]


async def _actions(c) -> list[str]:
    return [e["action"] async for e in c.mongo.db["audit_events"].find({}).sort("time", 1)]


async def test_streak_across_sign_ins_alerts_then_pauses_codes(make_app, api_client_factory,
                                                               create_user, settings_factory):
    app, c, user, clock, secret, codes = await _world(make_app, api_client_factory, create_user,
                                                      settings_factory)
    g = Guesser(app, api_client_factory)
    for _ in range(2):
        await g.guess()
    assert ALERT_SUBJECT not in _subjects(c)
    await g.guess()  # 3rd consecutive failure: the owner is told once
    assert _subjects(c).count(ALERT_SUBJECT) == 1
    for _ in range(2):  # the pending sign-in dies after 5; the streak continues on the next one
        await g.guess()
    assert g.client is None
    assert (await c.identity.find_user_by_id(user.id)).mfa_failures == 5
    assert _subjects(c).count(ALERT_SUBJECT) == 1  # not re-sent for the same streak
    assert LOCK_SUBJECT not in _subjects(c)
    await g.guess()  # 6th: authenticator codes are paused for sign-in
    stored = await c.identity.find_user_by_id(user.id)
    assert stored.mfa_locked_at is not None and stored.mfa_failures == 6
    assert _subjects(c).count(LOCK_SUBJECT) == 1
    actions = await _actions(c)
    assert actions.count("auth.mfa_failure_alert") == 1 and actions.count("auth.mfa_codes_locked") == 1

    # Even the RIGHT code is no longer checked at sign-in (guessing cannot continue) ...
    clock.step()
    r = await g.guess(pyotp.TOTP(secret).at(clock()))
    assert r.status_code == 422
    assert r.json()["error"]["fieldErrors"]["body.code"] == [MFA_CODES_LOCKED_MESSAGE]
    assert (await c.identity.find_user_by_id(user.id)).mfa_failures == 6  # not extended

    # ... but a recovery code signs the owner in and lifts the pause.
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    r = await owner.post("/auth/login/mfa", {"recoveryCode": codes[0]})
    assert r.status_code == 200, r.text
    stored = await c.identity.find_user_by_id(user.id)
    assert stored.mfa_locked_at is None and stored.mfa_failures == 0 and stored.mfa_alerted_at is None
    assert "auth.mfa_codes_unlocked" in await _actions(c)
    clock.step()
    fresh = api_client_factory(app, ip="203.0.113.50")
    await fresh.login(EMAIL)
    r = await fresh.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200, r.text  # codes work again


async def test_a_correct_code_ends_the_streak(make_app, api_client_factory, create_user,
                                              settings_factory):
    app, c, user, clock, secret, _ = await _world(make_app, api_client_factory, create_user,
                                                  settings_factory)
    g = Guesser(app, api_client_factory)
    for _ in range(2):
        await g.guess()
    clock.step()
    r = await g.guess(pyotp.TOTP(secret).at(clock()))
    assert r.status_code == 200
    assert (await c.identity.find_user_by_id(user.id)).mfa_failures == 0
    for _ in range(2):
        g.client = None
        await g.guess()
    assert ALERT_SUBJECT not in _subjects(c)  # 2 + 2 is not 3 in a row


async def test_password_reset_turns_paused_codes_back_on(make_app, api_client_factory,
                                                         create_user, settings_factory):
    app, c, user, clock, secret, _ = await _world(make_app, api_client_factory, create_user,
                                                  settings_factory)
    g = Guesser(app, api_client_factory)
    for _ in range(6):
        await g.guess()
    assert (await c.identity.find_user_by_id(user.id)).mfa_locked_at is not None
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.post("/auth/password/forgot", {"email": EMAIL})
    r = await owner.post("/auth/password/reset", {"token": last_link(c, "reset_password"),
                                                 "newPassword": NEW_PASSWORD})
    assert r.status_code == 204
    stored = await c.identity.find_user_by_id(user.id)
    assert stored.mfa_locked_at is None and stored.mfa_failures == 0
    assert stored.mfa_enabled  # the reset does not turn two-step verification off
    await owner.login(EMAIL, NEW_PASSWORD)
    clock.step()
    r = await owner.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200, r.text


async def test_default_thresholds_come_from_settings(make_app, settings_factory):
    _, c = make_app(settings=settings_factory(MFA_FAILURE_ALERT_THRESHOLD="7",
                                              MFA_FAILURE_LOCK_THRESHOLD="70"))
    assert (c.auth.mfa_alert_threshold, c.auth.mfa_lock_threshold) == (7, 70)
    _, d = make_app()
    assert (d.auth.mfa_alert_threshold, d.auth.mfa_lock_threshold) == (10, 50)


async def test_store_disable_totp_clears_the_failure_streak_and_lock(app_ctx, create_user):
    """Contract C2: the operator/admin MFA reset uses IdentityStore.disable_totp."""
    _, c = app_ctx
    user = await create_user(EMAIL, ["admin"], **pilot(totp_secret_enc="x", recovery_code_hashes=["y"]))
    from cofoundry_api.core.models import utcnow

    await c.identity.users.col.update_one({"emailLower": EMAIL}, {"$set": {
        "totpEnabledAt": utcnow(), "mfaFailures": 60, "mfaAlertedAt": utcnow(),
        "mfaLockedAt": utcnow()}})
    assert (await c.identity.find_user_by_id(user.id)).mfa_enabled
    after = await c.identity.disable_totp(user.id)
    assert not after.mfa_enabled and after.recovery_code_hashes == []
    assert (after.mfa_failures, after.mfa_alerted_at, after.mfa_locked_at) == (0, None, None)
    assert after.auth_version == user.auth_version + 1
