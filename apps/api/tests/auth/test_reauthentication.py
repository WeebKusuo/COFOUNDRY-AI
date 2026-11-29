"""Re-securing an account really re-secures it (final security review, authentication).

* Turning TOTP on ends every earlier session (none of them proved a second factor) and rotates
  this browser's token; a password change can neither skip the second factor nor renew a
  session past its absolute lifetime.
* Every password re-check inside a session (withdrawals, payout details, password change,
  two-step verification) draws from one failures-only budget per account, and a withdrawal no
  longer tells a right password from a wrong one through a later precondition.
* Outstanding reset links die when the owner changes the password, signs other devices out or
  turns two-step verification off, and when an administrator resets it.
* Regenerating recovery codes needs a second-factor session and always emails the owner.
"""

from __future__ import annotations

from datetime import timedelta

import pyotp

from tests.auth.test_accounts import NEW_PASSWORD, WallClock, _enable_totp, last_link, pilot
from tests.conftest import TEST_PASSWORD, FakeClock

EMAIL = "ada@example.test"
COOKIE = "cofoundry-dev"


async def _owner(make_app, api_client_factory, create_user, **kw):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}}, **kw)
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    assert (await owner.login(EMAIL)).status_code == 200
    return app, c, user, owner, clock


async def _session_doc(c, user_id: str) -> dict:
    from bson import ObjectId

    rows = [d async for d in c.mongo.db["sessions"].find({"userId": ObjectId(user_id)})]
    assert len(rows) == 1, rows
    return rows[0]


# ---------------------------------------------------------------- TOTP enrolment and sessions
async def test_enabling_totp_ends_earlier_sessions_and_rotates_the_token(
        make_app, api_client_factory, create_user):
    app, c, user, owner, clock = await _owner(make_app, api_client_factory, create_user)
    thief = api_client_factory(app, ip="198.51.100.9")  # knows the password, signed in first
    assert (await thief.login(EMAIL)).status_code == 200
    before = owner.http.cookies.get(COOKIE)
    expires_before = (await _session_doc_for_token(c, before))["expiresAt"]

    secret, _ = await _enable_totp(owner, c, clock)

    # The pre-enrolment session is over: no /me, and no password change to renew it.
    assert (await thief.get("/me")).status_code == 401
    r = await thief.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert r.status_code in (401, 403)
    # The enrolling browser continues on a NEW token whose session proved the second factor;
    # the token known before the change does not carry the new privilege.
    after = owner.http.cookies.get(COOKIE)
    assert after and after != before
    assert (await owner.get("/me")).status_code == 200
    rows = (await owner.get("/auth/sessions")).json()["data"]
    assert len(rows) == 1 and rows[0]["current"] and rows[0]["mfaVerified"] is True
    doc = await _session_doc(c, user.id)
    assert doc["expiresAt"] <= expires_before  # rotation never extends the lifetime
    stale = api_client_factory(app)
    stale.http.cookies.set(COOKIE, before)
    assert (await stale.get("/me")).status_code == 401
    # A fresh sign-in needs the code, as before.
    fresh = api_client_factory(app)
    assert (await fresh.login(EMAIL)).json()["data"]["mfaRequired"] is True
    events = [e.action for e in await c.audit.list_for_target("user", user.id)]
    assert "auth.mfa_enabled" in events
    assert secret


async def _session_doc_for_token(c, token: str) -> dict:
    from cofoundry_api.core.crypto import sha256

    doc = await c.mongo.db["sessions"].find_one({"tokenHash": sha256(token)})
    assert doc is not None
    return doc


async def test_a_password_change_cannot_renew_a_session_past_its_lifetime(
        make_app, api_client_factory, create_user):
    now = FakeClock()
    app, c = make_app(now=now)
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    assert (await client.login(EMAIL)).status_code == 200
    first = await _session_doc(c, user.id)
    deadline = first["expiresAt"]
    password = TEST_PASSWORD
    # The finding's loop: stay active and change the password every ~7 hours. Each change
    # rotates the token, but the 8-hour absolute lifetime of the sign-in still ends it.
    for step in range(2):
        for _ in range(16):
            now.advance(minutes=25)
            if (await client.get("/me")).status_code != 200:
                break
        new_password = f"{NEW_PASSWORD}-{step}"
        r = await client.post("/auth/password/change", {"currentPassword": password,
                                                        "newPassword": new_password})
        if r.status_code != 200:
            break
        password = new_password
        cookie = r.headers.get_list("set-cookie")[-1]
        max_age = int(cookie.split("Max-Age=")[1].split(";")[0])
        assert max_age < 28_800  # the new cookie lives only as long as the old session
        client.csrf = None
        assert (await _session_doc(c, user.id))["expiresAt"] == deadline
    now.value = deadline.replace(tzinfo=now.value.tzinfo) + timedelta(seconds=1)
    assert (await client.get("/me")).status_code == 401


async def test_with_totp_on_a_password_change_needs_a_second_factor_session(
        make_app, api_client_factory, create_user):
    app, c, user, owner, clock = await _owner(make_app, api_client_factory, create_user)
    await _enable_totp(owner, c, clock)
    # A session that never proved the second factor (one opened before this rule existed).
    await c.mongo.db["sessions"].update_many({}, {"$set": {"mfaVerified": False}})
    r = await owner.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"
    assert (await c.identity.find_user_by_id(user.id)).auth_version == user.auth_version + 1
    await c.mongo.db["sessions"].update_many({}, {"$set": {"mfaVerified": True}})
    r = await owner.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- one re-authentication budget
async def test_withdrawals_are_not_a_password_oracle(make_app, api_client_factory, create_user,
                                                     settings_factory):
    app, c = make_app(settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"))
    k = await create_user("k@example.test", ["candidate"], container_override=c, **pilot())
    thief = api_client_factory(app)
    await thief.login("k@example.test")
    # No payout details: a wrong and a right password get the same 409.
    for guess in ("wrong-guess-0001", TEST_PASSWORD):
        r = await thief.post("/wallet/withdrawals", {"amountBerry": 500, "password": guess},
                             idempotent=True)
        assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE", r.text
    assert c.limits.login_account.peek(f"acct:{k.email_lower}") == 0  # not guesses

    # Verified details: wrong passwords are counted against the account's one budget.
    r = await thief.put("/payouts/account", {"type": "vpa", "holderName": "Kabir",
                                             "vpa": "kabir@okbank", "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    assert c.limits.login_account.peek(f"acct:{k.email_lower}") == 0  # success refunded
    from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting

    await c.ledger.post(Posting(key="seed", kind="adjustment",
                                lines=((SYSTEM_GATEWAY, -800), (f"user:{k.id}:earnings", 800)),
                                reference_type="t", reference_id="1"))
    statuses = []
    for i in range(5):
        c.limits.payments._windows.clear()  # the per-minute payments limit is not the point
        r = await thief.post("/wallet/withdrawals", {"amountBerry": 500,
                                                     "password": f"wrong-guess-{i:04}"},
                             idempotent=True)
        statuses.append(r.status_code)
    assert statuses == [422] * 5
    c.limits.payments._windows.clear()
    r = await thief.post("/wallet/withdrawals", {"amountBerry": 500, "password": TEST_PASSWORD},
                         idempotent=True)
    assert r.status_code == 429  # even the right password: the budget is spent
    # ...and it is the same budget as every other re-authentication of the account.
    r = await thief.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert r.status_code == 429
    r = await thief.put("/payouts/account", {"type": "vpa", "holderName": "Kabir",
                                             "vpa": "kabir@okbank", "password": TEST_PASSWORD})
    assert r.status_code == 429
    assert c.metrics.events["security.rate_limited.login_account"] >= 3
    assert "auth.login_locked" in [e.action for e in await c.audit.list_for_target("user", k.id)]


# ---------------------------------------------------------------- reset links
async def test_reset_links_die_when_the_owner_re_secures_the_account(
        make_app, api_client_factory, create_user):
    app, c, user, owner, clock = await _owner(make_app, api_client_factory, create_user)
    attacker = api_client_factory(app, ip="198.51.100.9")
    sent = {"n": 0}

    async def leaked_link() -> str:
        # Each from another network: the per-(address, IP) mail cap is not what is tested.
        sent["n"] += 1
        requester = api_client_factory(app, ip=f"192.0.2.{sent['n']}")
        assert (await requester.post("/auth/password/forgot", {"email": EMAIL})).status_code == 202
        return last_link(c, "reset_password")

    async def redeem(token: str) -> int:
        r = await attacker.post("/auth/password/reset",
                                {"token": token, "newPassword": "attacker-chosen-pass"})
        return r.status_code

    # 1. The owner signs every other device out.
    token = await leaked_link()
    assert (await owner.post("/auth/sessions/revoke-others", {})).status_code == 204
    assert await redeem(token) == 409
    # 2. The owner turns two-step verification on and then off again (which signs out).
    secret, _ = await _enable_totp(owner, c, clock)
    token = await leaked_link()
    clock.step()
    r = await owner.post("/auth/mfa/totp/disable", {"password": TEST_PASSWORD,
                                                    "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 204
    assert await redeem(token) == 409
    assert (await owner.login(EMAIL)).status_code == 200
    # 3. The owner changes the password.
    token = await leaked_link()
    r = await owner.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert r.status_code == 200
    assert await redeem(token) == 409
    # The attacker's password never worked; the owner's does.
    assert (await attacker.login(EMAIL, "attacker-chosen-pass")).status_code == 401
    assert (await owner.login(EMAIL, NEW_PASSWORD)).status_code == 200
    # A link asked for after all that still works (the owner's own recovery is unaffected).
    token = await leaked_link()
    assert await redeem(token) == 204


async def test_admin_and_operator_mfa_resets_retire_reset_links(make_app, api_client_factory,
                                                                create_user):
    app, c, user, owner, clock = await _owner(make_app, api_client_factory, create_user)
    await _enable_totp(owner, c, clock)
    await c.auth.request_password_reset(EMAIL)
    token = last_link(c, "reset_password")
    root = await create_user("root@example.test", ["admin"], container_override=c)
    admin = api_client_factory(app)
    await admin.login("root@example.test")
    r = await admin.post(f"/admin/users/{user.id}/mfa/reset",
                         {"reason": "Identity checked on a video call", "supportReference": "T-1"})
    assert r.status_code == 200, r.text
    r = await api_client_factory(app).post("/auth/password/reset",
                                           {"token": token, "newPassword": NEW_PASSWORD})
    assert r.status_code == 409
    assert root.id != user.id


# ---------------------------------------------------------------- recovery codes
async def test_regenerating_recovery_codes_emails_the_owner(make_app, api_client_factory,
                                                            create_user):
    app, c, user, owner, clock = await _owner(make_app, api_client_factory, create_user)
    secret, old_codes = await _enable_totp(owner, c, clock)
    notices = [m.subject for m in c.email.sent if m.kind == "security_notice"]
    clock.step()
    r = await owner.post("/auth/mfa/recovery-codes", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200, r.text
    after = [m.subject for m in c.email.sent if m.kind == "security_notice"]
    assert after[len(notices):] == ["Your CoFoundry AI recovery codes were replaced"]
    mail = next(m for m in c.email.sent if m.subject.endswith("recovery codes were replaced"))
    assert old_codes[0] not in mail.text and r.json()["data"]["recoveryCodes"][0] not in mail.text
    # A session that never proved the second factor cannot replace them.
    await c.mongo.db["sessions"].update_many({}, {"$set": {"mfaVerified": False}})
    clock.step()
    r = await owner.post("/auth/mfa/recovery-codes", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"
