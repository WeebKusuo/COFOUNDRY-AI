"""Rate limiting: refusals are named, logged once per window and counted (audit L12), and the
general budget is not multiplied by opening more sessions (audit L45)."""

from __future__ import annotations

import pytest

from cofoundry_api.core.errors import AppError
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits, key_hash
from tests.conftest import TEST_PASSWORD
from tests.core.logcapture import capture_logs


def test_refusals_name_their_limiter_and_are_logged_once_per_window_with_a_hashed_key():
    now = [100.0]
    limiter = RateLimiter("login_account", 60, 2, clock=lambda: now[0])
    key = "acct:ada@example.test|ip:203.0.113.9"
    with capture_logs("cofoundry.ratelimit") as logs:
        limiter.hit(key)
        limiter.hit(key)
        for _ in range(3):
            with pytest.raises(AppError) as err:
                limiter.hit(key)
            assert err.value.code == "RATE_LIMITED" and err.value.limiter == "login_account"
            assert int(err.value.headers["Retry-After"]) >= 1
        now[0] += 61  # next window: one more line for the next refusal
        limiter.hit(key)
        limiter.hit(key)
        with pytest.raises(AppError):
            limiter.hit(key)
    assert len(logs.records) == 2
    line = logs.records[0]
    assert line["level"] == "warning" and line["event"] == "security.rate_limited"
    assert line["limiter"] == "login_account" and line["keyHash"] == key_hash(key)
    assert "ada@example.test" not in logs.text and "203.0.113.9" not in logs.text


async def test_route_level_429s_are_counted_per_limiter(make_app, api_client_factory, create_user):
    limits = default_rate_limits()
    limits.login_account = RateLimiter("login_account", 900, 2, count_failures_only=True)
    app, c = make_app(limits=limits)
    await create_user("ada@example.test", ["founder"], container_override=c)
    attacker = api_client_factory(app, ip="198.51.100.9")
    codes = [(await attacker.login("ada@example.test", "wrong-password-123")).status_code
             for _ in range(4)]
    assert codes == [401, 401, 429, 429]
    assert c.metrics.events["security.rate_limited"] == 2
    assert c.metrics.limiter_refusals["login_account"] == 2
    assert 'cofoundry_rate_limited_total{limiter="login_account"} 2' in c.metrics.render()


async def test_general_limit_refusals_are_counted_per_limiter(make_app, api_client_factory):
    limits = default_rate_limits()
    limits.general = RateLimiter("general", 60, 2)
    app, c = make_app(limits=limits)
    client = api_client_factory(app)
    with capture_logs("cofoundry.http") as logs:
        codes = [(await client.get("/me")).status_code for _ in range(3)]
    assert codes == [401, 401, 429]
    assert c.metrics.limiter_refusals["general"] == 1
    assert c.metrics.events["security.rate_limited"] == 1
    access = [r for r in logs.records if r["msg"] == "request completed"]
    # the access line carries the error code, at WARNING for a security refusal
    assert [(r["level"], r.get("errorCode")) for r in access] == [
        ("info", "UNAUTHENTICATED"), ("info", "UNAUTHENTICATED"), ("warning", "RATE_LIMITED")]


async def test_new_anonymous_sessions_do_not_reset_the_per_ip_budget(make_app, api_client_factory):
    """Before: every CSRF bootstrap minted a session with its own 120/min window, so one IP got
    (sessions x budget) requests."""
    limits = default_rate_limits()
    limits.general_ip = RateLimiter("general_ip", 60, 5)
    app, _ = make_app(limits=limits)
    accepted = 0
    for _ in range(4):  # four fresh "browsers" behind one address
        browser = api_client_factory(app, ip="198.51.100.20")
        for _ in range(3):
            r = await browser.http.get("/api/v1/auth/csrf")
            accepted += r.status_code == 200
    assert accepted == 5
    # another address has its own budget
    other = api_client_factory(app, ip="198.51.100.21")
    assert (await other.http.get("/api/v1/auth/csrf")).status_code == 200


async def test_more_sessions_do_not_multiply_an_accounts_budget(make_app, api_client_factory,
                                                                create_user):
    limits = default_rate_limits()
    limits.general_user = RateLimiter("general_user", 60, 6)
    app, c = make_app(limits=limits)
    await create_user("ada@example.test", ["founder"], container_override=c)
    await create_user("bob@example.test", ["founder"], container_override=c)
    laptop, phone, bob = (api_client_factory(app, ip=ip)
                          for ip in ("203.0.113.1", "198.51.100.2", "203.0.113.1"))
    for client, email in ((laptop, "ada@example.test"), (phone, "ada@example.test"),
                          (bob, "bob@example.test")):
        assert (await client.login(email, TEST_PASSWORD)).status_code == 200
    limits.general_user.reset()
    accepted = 0
    for _ in range(5):
        for device in (laptop, phone):
            accepted += (await device.get("/me")).status_code == 200
    assert accepted == 6
    assert (await bob.get("/me")).status_code == 200  # another account is unaffected
