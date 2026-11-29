"""Device cookies, lockout visibility and new-device notices (audit gaps M17 and L12).

Exploits before the fix:
* M17 probe A: 21 IPv6 networks x 5 wrong passwords tripped the per-address cap, and the OWNER
  then got 429 with the correct password (repeatable every 15 minutes, admins included).
* M17 probe B: 4 networks x 3 forgot-password requests used up the per-address mail cap; the
  owner's own request answered 202 but no reset email was sent.
* L12: lockouts produced only INFO "request completed" lines (no audit row, no metric), sign-in
  audits carried no network or browser, and sign-ins from new devices were never reported.
"""

from __future__ import annotations

import re

import pyotp
import pytest

from cofoundry_api.auth.device import DeviceCookies, describe_user_agent
from cofoundry_api.core.http import ip_key
from cofoundry_api.core.models import utcnow
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from tests.auth.test_accounts import WallClock, _enable_totp, last_link, pilot
from tests.conftest import TEST_PASSWORD

EMAIL = "ada@example.test"
WRONG = "wrong-password-123"
CHROME_WINDOWS = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Safari/537.36")


def net(n: int) -> str:
    """A client in its own IPv6 /56 (so also its own /64): distinct rate-limit buckets whether
    the limiter keys IPv6 by /64 or by /56."""
    return f"2001:db8:{n:x}00::1"


async def _audit(c, action: str) -> list[dict]:
    return [e async for e in c.mongo.db["audit_events"].find({"action": action})]


def _device_cookie(client) -> str | None:
    return client.http.cookies.get("cofoundry-device")


# ---------------------------------------------------------------- M17: sign-in lockout
async def test_distributed_guessing_locks_strangers_out_but_not_the_owner(make_app,
                                                                         api_client_factory,
                                                                         create_user,
                                                                         monkeypatch):
    # Production limits (5 per network, 100 per address); only the ~100 Argon2 checks are
    # replaced by a cheap comparison to keep the test fast — the limiters are what is tested.
    import cofoundry_api.auth.service as auth_service

    async def quick_verify(password_hash: str, password: str) -> bool:
        return password == TEST_PASSWORD

    monkeypatch.setattr(auth_service, "verify_password", quick_verify)
    app, c = make_app()
    await create_user(EMAIL, ["admin"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    assert (await owner.login(EMAIL)).status_code == 200  # earlier sign-in: device cookie set
    assert _device_cookie(owner)
    assert (await owner.post("/auth/logout", {})).status_code == 204

    # 21 networks x 5 wrong passwords = 105 failures > the per-address cap of 100
    statuses = []
    for n in range(1, 22):
        bot = api_client_factory(app, ip=net(n))
        for _ in range(5):
            statuses.append((await bot.login(EMAIL, WRONG)).status_code)
    assert statuses.count(401) == 100 and statuses[-1] == 429
    stranger = api_client_factory(app, ip="192.0.2.77")
    r = await stranger.login(EMAIL)  # right password, browser never used by the owner
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
    r = await owner.login(EMAIL)  # the owner's browser still gets in
    assert r.status_code == 200, r.text
    assert r.json()["data"]["user"]["email"] == EMAIL

    # the lockout is visible: counted on every refusal, audited once per window, critical
    assert c.metrics.events["security.rate_limited.login_account_global"] == 6
    rows = [e for e in await _audit(c, "auth.login_locked")
            if e["metadata"]["limiter"] == "login_account_global"]
    assert len(rows) == 1 and rows[0]["targetType"] == "account"
    assert EMAIL not in str(rows)


async def test_a_stolen_device_cookie_has_its_own_failure_budget(make_app, api_client_factory,
                                                                 create_user):
    limits = default_rate_limits()
    limits.login_account_global = RateLimiter("login_account_global", 900, 2,
                                              count_failures_only=True)
    app, c = make_app(limits=limits)
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    cookie = _device_cookie(owner)
    for n in range(1, 4):  # strangers trip the (tiny) per-address cap
        await api_client_factory(app, ip=net(n)).login(EMAIL, WRONG)
    statuses = []
    for n in range(10, 16):  # the copied cookie is exempt for 5 failures, then it is not
        thief = api_client_factory(app, ip=net(n))
        thief.http.cookies.set("cofoundry-device", cookie)
        statuses.append((await thief.login(EMAIL, WRONG)).status_code)
    assert statuses == [401, 401, 401, 401, 401, 429]


async def test_forged_or_foreign_device_cookies_do_not_exempt(make_app, api_client_factory,
                                                              create_user):
    limits = default_rate_limits()
    limits.login_account_global = RateLimiter("login_account_global", 900, 1,
                                              count_failures_only=True)
    app, c = make_app(limits=limits)
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    await create_user("eve@example.test", ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    valid = _device_cookie(owner)
    eve = api_client_factory(app, ip="198.51.100.66")
    await eve.login("eve@example.test")  # a valid device cookie, but for her own account
    assert (await api_client_factory(app, ip=net(1)).login(EMAIL, WRONG)).status_code == 401
    assert (await eve.login(EMAIL)).status_code == 429
    forged = valid[:-4] + ("AAAA" if not valid.endswith("AAAA") else "BBBB")
    assert c.auth.devices.decode(forged, utcnow()) is None
    forger = api_client_factory(app, ip=net(2))
    forger.http.cookies.set("cofoundry-device", forged)
    assert (await forger.login(EMAIL)).status_code == 429
    assert (await owner.login(EMAIL)).status_code == 200  # control: the genuine cookie works


# ---------------------------------------------------------------- M17: reset mail
async def test_flood_cannot_suppress_the_owners_reset_link(make_app, api_client_factory,
                                                           create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip="203.0.113.50")
    await owner.login(EMAIL)
    await owner.post("/auth/logout", {})

    def sent() -> int:
        return sum(1 for m in c.email.sent if m.kind == "reset_password")

    for n in range(1, 5):  # 4 networks x 3 requests: the per-address cap (10/hour) is used up
        bot = api_client_factory(app, ip=net(n))
        for _ in range(3):
            assert (await bot.post("/auth/password/forgot", {"email": EMAIL})).status_code == 202
    assert sent() == 10
    stranger = api_client_factory(app, ip="192.0.2.77")
    assert (await stranger.post("/auth/password/forgot", {"email": EMAIL})).status_code == 202
    assert sent() == 10  # still capped for everyone else
    r = await owner.post("/auth/password/forgot", {"email": EMAIL})
    assert r.status_code == 202
    assert sent() == 11  # the owner's browser gets its link
    assert re.fullmatch(r"[A-Za-z0-9_-]+", last_link(c, "reset_password"))
    for _ in range(3):  # its own budget is 3 per hour; then the (exhausted) address caps apply
        assert (await owner.post("/auth/password/forgot", {"email": EMAIL})).status_code == 202
    assert sent() == 13


@pytest.mark.parametrize("owner_ip,neighbour_ip", [
    ("100.64.0.10", "100.64.0.10"),  # CGNAT: the same IPv4 address
    ("2001:db8:0:1::10", "2001:db8:0:2::99"),  # another /64 of the owner's /56
])
async def test_owner_on_a_shared_network_still_gets_a_reset_link(make_app, api_client_factory,
                                                                 create_user, owner_ip,
                                                                 neighbour_ip):
    """A stranger behind the owner's own IP bucket exhausting the per-(address, IP) mail cap AND
    the per-IP request budget (signup_ip, 10 per hour) does not silence the owner's browser.
    Review round: the per-IP budget used to be charged before the device cookie was read, so
    the owner got 429 after 10 neighbour requests."""
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app, ip=owner_ip)
    await owner.login(EMAIL)
    neighbour = api_client_factory(app, ip=neighbour_ip)
    statuses = []
    for i in range(12):  # for the owner's address and for any other address
        email = EMAIL if i % 2 == 0 else f"someone{i}@example.test"
        statuses.append((await neighbour.post("/auth/password/forgot",
                                              {"email": email})).status_code)
    assert statuses.count(202) == 10 and statuses[-1] == 429  # the per-IP budget is used up
    before = sum(1 for m in c.email.sent if m.kind == "reset_password")
    assert before == 3
    r = await owner.post("/auth/password/forgot", {"email": EMAIL})
    assert r.status_code == 202, r.text
    assert sum(1 for m in c.email.sent if m.kind == "reset_password") == before + 1
    # the owner's browser is bounded by its own device budget (3 per hour), then the per-IP one
    for _ in range(2):
        assert (await owner.post("/auth/password/forgot", {"email": EMAIL})).status_code == 202
    assert (await owner.post("/auth/password/forgot", {"email": EMAIL})).status_code == 429
    # the device budget is not a bypass for anyone else's address
    r = await owner.post("/auth/password/forgot", {"email": "someone@example.test"})
    assert r.status_code == 429


# ---------------------------------------------------------------- L12: lockouts are visible
async def test_sign_in_lockout_is_audited_once_and_counted(make_app, api_client_factory,
                                                          create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    client = api_client_factory(app, ip="198.51.100.9")
    statuses = [(await client.login(EMAIL, WRONG)).status_code for _ in range(7)]
    assert statuses == [401, 401, 401, 401, 401, 429, 429]
    rows = await _audit(c, "auth.login_locked")
    assert len(rows) == 1
    meta = rows[0]["metadata"]
    assert meta["limiter"] == "login_account" and meta["ipKey"] == ip_key("198.51.100.9")
    assert c.metrics.events["security.rate_limited.login_account"] == 2


async def test_second_factor_limiter_lockout_is_audited(make_app, api_client_factory,
                                                        create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    owner = api_client_factory(app)
    await owner.login(EMAIL)
    await _enable_totp(owner, c, clock)  # one wrong code
    statuses = []
    for _ in range(3):
        d = api_client_factory(app)
        await d.login(EMAIL)
        for _ in range(2):
            statuses.append((await d.post("/auth/login/mfa", {"code": "123456"})).status_code)
    assert 429 in statuses
    rows = [e for e in await _audit(c, "auth.mfa_locked") if e["metadata"].get("limiter") == "mfa"]
    assert len(rows) == 1 and rows[0]["targetId"] == user.id
    assert c.metrics.events["security.rate_limited.mfa"] >= 1


async def test_sign_in_audit_records_network_and_browser_family(make_app, api_client_factory,
                                                                create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    client = api_client_factory(app, ip="203.0.113.50")
    client.http.headers["User-Agent"] = CHROME_WINDOWS
    await client.login(EMAIL)
    (row,) = await _audit(c, "auth.login")
    assert row["metadata"]["ipKey"] == ip_key("203.0.113.50")
    assert row["metadata"]["userAgent"] == "Chrome on Windows"
    assert row["metadata"]["knownDevice"] is False


# ---------------------------------------------------------------- L12: new-device notices
async def test_sign_in_from_a_new_device_emails_the_owner(make_app, api_client_factory,
                                                          create_user):
    app, c = make_app()
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())

    def notices():
        return [m for m in c.email.sent if m.kind == "new_sign_in"]

    laptop = api_client_factory(app, ip="203.0.113.50")
    await laptop.login(EMAIL)
    assert notices() == []  # first sign-in: becomes the baseline
    await laptop.login(EMAIL)
    assert notices() == []  # same browser
    phone = api_client_factory(app, ip="198.51.100.23")
    # attacker-controlled header text must never reach the owner's inbox
    phone.http.headers["User-Agent"] = (
        "Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile URGENT visit https://evil.example")
    assert (await phone.login(EMAIL)).status_code == 200
    (mail,) = notices()
    assert mail.to == EMAIL and mail.subject == "New sign-in to your CoFoundry AI account"
    assert "Chrome on Android" in mail.text and "198.51.100.23" in mail.text
    assert "evil.example" not in mail.text and "URGENT" not in mail.text
    assert len(await _audit(c, "auth.new_device")) == 1
    await phone.login(EMAIL)
    assert len(notices()) == 1  # the phone is known now
    assert c.metrics.events["auth.new_device"] == 1


async def test_no_new_device_notice_for_the_first_sign_in_after_sign_up(make_app,
                                                                        api_client_factory):
    app, c = make_app()
    client = api_client_factory(app)
    await client.post("/auth/register", {"email": EMAIL, "password": "correct-horse-battery",
                                         "displayName": "Ada", "role": "founder",
                                         "acceptTerms": True})
    assert (await client.post("/auth/email/verify",
                              {"token": last_link(c, "verify_email")})).status_code == 200
    other = api_client_factory(app, ip="198.51.100.23")  # not even the sign-up browser
    assert (await other.login(EMAIL)).status_code == 200
    assert not [m for m in c.email.sent if m.kind == "new_sign_in"]


async def test_demo_accounts_get_no_new_device_notices(make_app, api_client_factory,
                                                       create_user):
    app, c = make_app()
    await create_user("asha@demo.cofoundry.test", ["candidate"], container_override=c)
    for n in range(3):
        assert (await api_client_factory(app, ip=net(n + 1)).login(
            "asha@demo.cofoundry.test")).status_code == 200
    assert not [m for m in c.email.sent if m.kind == "new_sign_in"]


async def test_two_step_sign_in_sets_the_device_cookie_only_when_complete(make_app,
                                                                          api_client_factory,
                                                                          create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    laptop = api_client_factory(app)
    await laptop.login(EMAIL)
    secret, _ = await _enable_totp(laptop, c, clock)
    phone = api_client_factory(app, ip="198.51.100.23")
    r = await phone.login(EMAIL)
    assert r.json()["data"]["mfaRequired"] is True
    assert _device_cookie(phone) is None  # the password alone is not a sign-in
    assert not [m for m in c.email.sent if m.kind == "new_sign_in"]
    clock.step()
    r = await phone.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200
    assert _device_cookie(phone)
    assert len([m for m in c.email.sent if m.kind == "new_sign_in"]) == 1
    (row,) = [e for e in await _audit(c, "auth.login") if e["metadata"]["mfa"]]
    assert row["metadata"]["recoveryCode"] is False and row["metadata"]["knownDevice"] is False


# ---------------------------------------------------------------- cookie format (unit)
def test_device_cookie_attributes_and_round_trip():
    key = b"k" * 32
    dev = DeviceCookies(key, secure=False)
    prod = DeviceCookies(b"n" * 32, secure=True)
    cookie = dev.new().with_account("a" * 24, int(utcnow().timestamp()))
    header = dev.set_cookie_header(cookie)
    assert header.startswith("cofoundry-device=")
    assert "HttpOnly" in header and "SameSite=Strict" in header and "Path=/" in header
    assert "Secure" not in header and "Domain" not in header
    value = header.split(";")[0].split("=", 1)[1]
    assert dev.decode(value, utcnow()).knows("a" * 24, 0)
    assert prod.decode(value, utcnow()) is None  # another key (e.g. a previous one): refused
    assert DeviceCookies(b"x" * 32, secure=False).decode(value, utcnow()) is None
    p = prod.set_cookie_header(cookie)
    assert p.startswith("__Host-cofoundry-device=") and "Secure" in p and "Path=/" in p
    # at most five accounts, most recent first
    for i in range(7):
        cookie = cookie.with_account(f"{i:024x}", 1)
    assert list(cookie.accounts)[0] == f"{6:024x}" and len(cookie.accounts) == 5


def test_user_agent_family_uses_fixed_names_only():
    assert describe_user_agent(CHROME_WINDOWS) == "Chrome on Windows"
    assert describe_user_agent(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1") == "Safari on iOS"
    assert describe_user_agent("Mozilla/5.0 (Windows NT 10.0) Chrome/131 Edg/131") == "Edge on Windows"
    assert describe_user_agent("python-httpx/0.28") == "an unrecognised browser"
    assert describe_user_agent(None) == "an unrecognised browser"
