"""Review round on the device-cookie work (gaps M17, L12) and demo accounts (gap M3).

Exploits before the fix (all probed against the previous version):
* new-sign-in notices had no throttle: 12 cookie-less sign-ins mailed the owner 12 times;
* device entries survived a password reset: after the owner reset the password, the attacker's
  browser still counted as known (no notice, still exempt from the per-address sign-in cap);
* device cookies signed with a DATA_ENCRYPTION_KEYS_PREVIOUS key were accepted, so a leaked
  previous key minted unlimited "trusted" browsers: 100 wrong passwords, 0 lockouts;
* a demo account whose TOTP was enrolled before demo changes were refused stayed captured.
"""

from __future__ import annotations

import base64
import secrets
import struct

import pyotp
from bson import ObjectId

from cofoundry_api.auth.device import DeviceCookies
from cofoundry_api.core.crypto import MacSigner, SecretBox
from cofoundry_api.core.models import utcnow
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from tests.auth.test_accounts import NEW_PASSWORD, WallClock, _enable_totp, last_link, pilot
from tests.auth.test_device_cookie import CHROME_WINDOWS, EMAIL, WRONG, net
from tests.conftest import TEST_PASSWORD

K1, K2 = secrets.token_bytes(32), secrets.token_bytes(32)


def _b64(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).rstrip(b"=").decode()


def _notices(c) -> list:
    return [m for m in c.email.sent if m.kind == "new_sign_in"]


async def _audit(c, action: str) -> list[dict]:
    return [e async for e in c.mongo.db["audit_events"].find({"action": action})]


def _tiny_global_cap(n: int = 2):
    limits = default_rate_limits()
    limits.login_account_global = RateLimiter("login_account_global", 900, n,
                                              count_failures_only=True)
    return limits


# ---------------------------------------------------------------- L12: notice throttle
async def test_repeated_cookieless_sign_ins_send_one_notice(make_app, api_client_factory,
                                                            create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    assert (await api_client_factory(app, ip="203.0.113.50").login(EMAIL)).status_code == 200
    for _ in range(12):  # a script or private windows: never keeps the device cookie
        bot = api_client_factory(app, ip="198.51.100.23")
        bot.http.headers["User-Agent"] = CHROME_WINDOWS
        assert (await bot.login(EMAIL)).status_code == 200
    assert len(_notices(c)) == 1
    rows = await _audit(c, "auth.new_device")
    assert len(rows) == 12  # every one is still audited
    assert [r["metadata"]["emailed"] for r in rows].count(True) == 1

    # other networks: a few more notices, then the per-account hourly cap (3)
    for n in range(1, 5):
        assert (await api_client_factory(app, ip=net(n)).login(EMAIL)).status_code == 200
    assert len(_notices(c)) == 3
    assert len(await _audit(c, "auth.new_device")) == 16
    assert c.metrics.events["auth.new_device_notice_throttled"] == 13


# ---------------------------------------------------------------- L12: device epochs
async def test_password_reset_forgets_the_attackers_browser(make_app, api_client_factory,
                                                            create_user):
    app, c = make_app(limits=_tiny_global_cap())
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    assert (await owner.login(EMAIL)).status_code == 200  # baseline
    attacker = api_client_factory(app, ip="198.51.100.66")
    assert (await attacker.login(EMAIL)).status_code == 200
    assert len(_notices(c)) == 1  # "If this was not you, reset your password now"

    # the owner reacts: forgot-password and reset from their own browser
    await owner.post("/auth/logout", {})
    assert (await owner.post("/auth/password/forgot", {"email": EMAIL})).status_code == 202
    r = await owner.post("/auth/password/reset", {"token": last_link(c, "reset_password"),
                                                  "newPassword": NEW_PASSWORD})
    assert r.status_code == 204

    # strangers trip the (tiny) per-address cap; the attacker's old cookie no longer exempts
    for n in range(1, 4):
        await api_client_factory(app, ip=net(n)).login(EMAIL, WRONG)
    r = await attacker.login(EMAIL, NEW_PASSWORD)
    assert r.status_code == 429, r.text
    # the owner's resetting browser was re-issued a current entry and still gets in, silently
    r = await owner.login(EMAIL, NEW_PASSWORD)
    assert r.status_code == 200, r.text
    assert len(_notices(c)) == 1


async def test_sign_in_after_reset_from_the_old_browser_is_reported(make_app,
                                                                    api_client_factory,
                                                                    create_user):
    app, c = make_app()
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    attacker = api_client_factory(app, ip="198.51.100.66")
    await attacker.login(EMAIL)
    assert len(_notices(c)) == 1
    await api_client_factory(app, ip="192.0.2.5").post("/auth/password/forgot", {"email": EMAIL})
    r = await owner.post("/auth/password/reset", {"token": last_link(c, "reset_password"),
                                                  "newPassword": NEW_PASSWORD})
    assert r.status_code == 204
    assert (await c.identity.find_user_by_id(user.id)).device_epoch == 1
    # the attacker phishes the new password: same browser, same network -> reported again
    assert (await attacker.login(EMAIL, NEW_PASSWORD)).status_code == 200
    assert len(_notices(c)) == 2
    last = [e for e in await _audit(c, "auth.login")][-1]
    assert last["metadata"]["knownDevice"] is False


async def test_sign_out_other_devices_forgets_them_but_keeps_this_browser(make_app,
                                                                         api_client_factory,
                                                                         create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    other = api_client_factory(app, ip="198.51.100.66")
    await other.login(EMAIL)
    assert len(_notices(c)) == 1
    assert (await owner.post("/auth/sessions/revoke-others", {})).status_code == 204
    assert (await other.get("/me")).status_code == 401
    await other.login(EMAIL)
    assert len(_notices(c)) == 2  # forgotten: new again
    await owner.post("/auth/logout", {})
    await owner.login(EMAIL)
    assert len(_notices(c)) == 2  # the browser that asked stays recognised


async def test_mfa_resets_forget_devices(make_app, api_client_factory, create_user):
    """Turning two-step verification off (by the user, an administrator or ``cli reset-mfa``,
    all through IdentityStore.disable_totp) bumps the device epoch; the user's own
    re-authenticated browser is re-issued a current entry."""
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    laptop = api_client_factory(app, ip="203.0.113.50")
    await laptop.login(EMAIL)
    secret, _ = await _enable_totp(laptop, c, clock)
    clock.step()
    r = await laptop.post("/auth/mfa/totp/disable", {"password": TEST_PASSWORD,
                                                     "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 204
    assert (await c.identity.find_user_by_id(user.id)).device_epoch == 1
    assert (await laptop.login(EMAIL)).status_code == 200
    assert _notices(c) == []  # the laptop is still the owner's
    assert (await c.identity.disable_totp(user.id)).device_epoch == 2  # admin / CLI reset
    assert (await laptop.login(EMAIL)).status_code == 200
    assert len(_notices(c)) == 1


async def test_password_change_keeps_only_the_changing_browser(make_app, api_client_factory,
                                                               create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    other = api_client_factory(app, ip="198.51.100.66")
    await other.login(EMAIL)
    assert len(_notices(c)) == 1
    r = await owner.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert r.status_code == 200, r.text
    await owner.post("/auth/logout", {})
    await owner.login(EMAIL, NEW_PASSWORD)
    assert len(_notices(c)) == 1
    await other.login(EMAIL, NEW_PASSWORD)
    assert len(_notices(c)) == 2


# ---------------------------------------------------------------- M17: previous keys
async def test_previous_key_device_cookies_are_refused(make_app, api_client_factory,
                                                       create_user, settings_factory):
    settings = settings_factory(DATA_ENCRYPTION_KEY=_b64(K2),
                                DATA_ENCRYPTION_KEYS_PREVIOUS=_b64(K1))
    app, c = make_app(settings=settings, limits=_tiny_global_cap(3))
    victim = await create_user(EMAIL, ["admin"], container_override=c, **pilot())
    for n in range(1, 5):  # strangers trip the per-address cap
        await api_client_factory(app, ip=net(n)).login(EMAIL, WRONG)
    assert (await api_client_factory(app, ip="192.0.2.77").login(EMAIL)).status_code == 429

    # someone holding the leaked previous key mints "trusted" cookies for the victim
    statuses = []
    for n in range(10, 30):
        forged = DeviceCookies(K1, secure=False)
        value = forged.encode(forged.new().with_account(victim.id, int(utcnow().timestamp())))
        assert c.auth.devices.decode(value, utcnow()) is None
        guesser = api_client_factory(app, ip=net(n))
        guesser.http.cookies.set("cofoundry-device", value)
        statuses.append((await guesser.login(EMAIL, WRONG)).status_code)
    assert set(statuses) == {429}

    # a cookie under the current primary key is still accepted
    current = c.auth.devices
    value = current.encode(current.new().with_account(victim.id, int(utcnow().timestamp())))
    assert current.decode(value, utcnow()).knows(victim.id, 0)


def test_version_1_cookies_still_read_as_epoch_zero():
    """Cookies issued before device epochs existed keep working (no burst of notices after the
    deploy) as long as the account has never bumped its epoch."""
    key = secrets.token_bytes(32)
    uid = str(ObjectId())
    now = int(utcnow().timestamp())
    body = bytes([1]) + secrets.token_bytes(8) + struct.pack(">12sI", ObjectId(uid).binary, now)
    tag = MacSigner("device-cookie/v1", key, tag_bytes=16).sign(body)
    value = base64.urlsafe_b64encode(body + tag).rstrip(b"=").decode()
    cookie = DeviceCookies(key, secure=False).decode(value, utcnow())
    assert cookie is not None and cookie.knows(uid, 0) and not cookie.knows(uid, 1)
    assert cookie.lists(uid)


# ---------------------------------------------------------------- M3: captured demo accounts
async def _set(c, user_id: str, **fields) -> None:
    await c.mongo.db["users"].update_one({"_id": ObjectId(user_id)}, {"$set": fields})


async def test_demo_account_with_an_old_second_factor_signs_in_with_the_password(
        make_app, api_client_factory, create_user):
    app, c = make_app()
    box = SecretBox(c.settings.data_encryption_key)
    user = await create_user("founder@demo.cofoundry.test", ["founder"], container_override=c,
                             account_mode="demo", seed_key="demo:founder:paypilot")
    await _set(c, user.id, totpSecretEnc=box.seal(pyotp.random_base32(), f"totp:{user.id}"),
               totpEnabledAt=utcnow(), recoveryCodeHashes=["x" * 64])
    assert (await c.identity.find_user_by_id(user.id)).mfa_enabled  # captured before the fix
    r = await api_client_factory(app).login("founder@demo.cofoundry.test")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["mfaRequired"] is False and data["user"]["mfaEnabled"] is False
    stored = await c.identity.find_user_by_id(user.id)
    assert stored.totp_secret_enc is None and stored.recovery_code_hashes == []
    (row,) = await _audit(c, "auth.demo_mfa_cleared")
    assert row["targetId"] == user.id and row["actorId"] is None
    # a second participant signs in normally and nothing is cleared again
    assert (await api_client_factory(app).login("founder@demo.cofoundry.test")).status_code == 200
    assert len(await _audit(c, "auth.demo_mfa_cleared")) == 1


async def test_demo_account_with_a_pending_setup_is_cleared_too(make_app, api_client_factory,
                                                                create_user):
    app, c = make_app()
    box = SecretBox(c.settings.data_encryption_key)
    user = await create_user("asha@demo.cofoundry.test", ["candidate"], container_override=c)
    await _set(c, user.id, totpPendingSecretEnc=box.seal("JBSWY3DPEHPK3PXP",
                                                         f"totp-pending:{user.id}"))
    assert (await api_client_factory(app).login("asha@demo.cofoundry.test")).status_code == 200
    assert (await c.identity.find_user_by_id(user.id)).totp_pending_secret_enc is None


async def test_pilot_accounts_keep_their_second_factor(make_app, api_client_factory,
                                                       create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login(EMAIL)
    await _enable_totp(client, c, clock)
    r = await api_client_factory(app).login(EMAIL)
    assert r.json()["data"]["mfaRequired"] is True
    assert await _audit(c, "auth.demo_mfa_cleared") == []
