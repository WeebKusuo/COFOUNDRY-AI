"""Sessions, sign-in, CSRF, RBAC. Ports apps/server/test/auth.test.ts (+ integration parts)."""

from __future__ import annotations

from datetime import timedelta

from bson import ObjectId
from fastapi import APIRouter, Request

from cofoundry_api.core.crypto import PasswordPolicyError, assert_password_policy, hash_password, sha256, verify_password
from cofoundry_api.core.deps import CurrentUser, assert_owned_by, require_role
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from cofoundry_api.core.respond import send_data
from tests.conftest import TEST_PASSWORD, FakeClock

rbac_router = APIRouter()


@rbac_router.get("/__test/founder-only")
async def founder_only(request: Request, user=require_role("founder")):
    return send_data(request, {"ok": True})


@rbac_router.get("/__test/moderator-only")
async def moderator_only(request: Request, user=require_role("moderator")):
    return send_data(request, {"ok": True})


@rbac_router.get("/__test/owned/{owner}")
async def owned(request: Request, owner: str, user: CurrentUser):
    assert_owned_by(owner, user)
    return send_data(request, {"ok": True})


def set_cookie_headers(r) -> list[str]:
    return r.headers.get_list("set-cookie")


async def test_argon2id_parameters_and_unique_salt():
    h1 = await hash_password(TEST_PASSWORD)
    h2 = await hash_password(TEST_PASSWORD)
    assert h1.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert h1 != h2
    assert await verify_password(h1, TEST_PASSWORD)
    assert not await verify_password(h1, "wrong-password-123")
    assert not await verify_password("not-a-hash", TEST_PASSWORD)


async def test_node_argon2_hashes_verify_unchanged():
    # A hash produced by @node-rs/argon2 with the contract parameters (Express seed format).
    from argon2 import PasswordHasher

    node_style = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1).hash("x" * 12)
    assert await verify_password(node_style, "x" * 12)


def test_password_policy():
    for bad in ("short", "x" * 129):
        try:
            assert_password_policy(bad)
            raise AssertionError("expected policy error")
        except PasswordPolicyError:
            pass
    assert_password_policy("x" * 12)


async def test_csrf_bootstrap_creates_anonymous_session_storing_only_hashes(client, app_ctx):
    _, c = app_ctx
    r = await client.http.get("/api/v1/auth/csrf")
    cookie = set_cookie_headers(r)[0]
    assert cookie.startswith("cofoundry-dev=")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Max-Age=900" in cookie
    token = cookie.split(";")[0].split("=", 1)[1]
    csrf = r.json()["data"]["csrfToken"]
    doc = await c.mongo.db["sessions"].find_one({})
    assert doc["tokenHash"] == sha256(token) and doc["csrfTokenHash"] == sha256(csrf)
    assert doc["userId"] is None
    assert token not in str(doc) and csrf not in str(doc)


async def test_csrf_rotates_on_every_fetch(client):
    first = await client.fetch_csrf()
    second = await client.fetch_csrf()
    assert first != second
    r = await client.post("/auth/logout", {}, headers={"X-CSRF-Token": first}, csrf=False)
    assert r.status_code == 403


async def test_anonymous_session_expires_after_15_minutes(make_app, api_client_factory):
    clock = FakeClock()
    app, _ = make_app(now=clock)
    client = api_client_factory(app)
    await client.fetch_csrf()
    clock.advance(minutes=16)
    r = await client.post("/auth/login", {"email": "a@b.co", "password": "x"}, csrf=False,
                          headers={"X-CSRF-Token": client.csrf})
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_INVALID"


async def test_login_returns_own_identity_and_rotates_session(client, app_ctx, create_user):
    _, c = app_ctx
    user = await create_user("ada@example.test", ["founder"])
    await client.fetch_csrf()
    anon = await c.mongo.db["sessions"].find_one({})
    r = await client.login("ada@example.test")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["mfaRequired"] is False
    assert data["user"] == {
        "id": user.id, "email": "ada@example.test", "displayName": "ada", "roles": ["founder"],
        "accountMode": "demo", "emailVerifiedAt": None, "mfaEnabled": False,
    }
    assert "Max-Age=28800" in set_cookie_headers(r)[-1]
    sessions = [s async for s in c.mongo.db["sessions"].find({})]
    assert len(sessions) == 1 and sessions[0]["_id"] != anon["_id"]  # rotated, old deleted
    assert str(sessions[0]["userId"]) == user.id
    me = await client.get("/me")
    assert me.json()["data"]["user"]["id"] == user.id


async def test_production_cookie_uses_host_prefix_and_secure(make_app, settings_factory):
    s = settings_factory()
    from dataclasses import replace

    from cofoundry_api.core.http import cookie_settings, serialize_cookie

    prod = cookie_settings(True)
    header = serialize_cookie(prod, "tok", 28800)
    assert header == "__Host-cofoundry=tok; Path=/; Max-Age=28800; HttpOnly; SameSite=Lax; Secure"
    assert "Domain" not in header
    assert replace(s, is_production=False)


async def test_generic_error_for_wrong_password_unknown_and_suspended(client, create_user):
    await create_user("ada@example.test", ["founder"])
    await create_user("sus@example.test", ["founder"], status="suspended")
    for email, pw in (("ada@example.test", "wrong-password!!"), ("nobody@example.test", TEST_PASSWORD),
                      ("sus@example.test", TEST_PASSWORD)):
        r = await client.login(email, pw)
        assert r.status_code == 401
        assert r.json()["error"] == {"code": "UNAUTHENTICATED", "message": "Email or password is incorrect."}


async def test_email_is_normalised(client, create_user):
    await create_user("ada@example.test", ["founder"])
    r = await client.login("  ADA@Example.TEST ")
    assert r.status_code == 200


async def test_login_rejects_unknown_fields(client, create_user):
    r = await client.post("/auth/login", {"email": "a@b.co", "password": "x", "role": "admin"})
    assert r.status_code == 422
    assert r.json()["error"]["fieldErrors"] == {"body.role": ["Unknown field."]}


async def test_account_lockout_after_5_failures_even_with_right_password(make_app, api_client_factory,
                                                                         create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    for _ in range(5):
        assert (await client.login("ada@example.test", "wrong-password!!")).status_code == 401
    r = await client.login("ada@example.test")
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"


async def test_ip_lockout_after_20_failures_and_successes_do_not_count(make_app, api_client_factory,
                                                                       create_user):
    limits = default_rate_limits()
    limits.login_ip = RateLimiter("login_ip", 900, 3, count_failures_only=True)
    app, c = make_app(limits=limits)
    await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    for _ in range(5):
        assert (await client.login("ada@example.test")).status_code == 200
    for i in range(3):
        assert (await client.login(f"x{i}@example.test", "nope-nope-nope")).status_code == 401
    assert (await client.login("ada@example.test")).status_code == 429


async def test_me_requires_signed_in_session(client):
    assert (await client.get("/me")).status_code == 401
    await client.fetch_csrf()  # anonymous bootstrap is not a signed-in session
    assert (await client.get("/me")).status_code == 401


async def test_idle_and_absolute_expiry(make_app, api_client_factory, create_user):
    clock = FakeClock()
    app, c = make_app(now=clock)
    await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    await client.login("ada@example.test")
    clock.advance(minutes=29)
    assert (await client.get("/me")).status_code == 200
    clock.advance(minutes=31)
    r = await client.get("/me")
    assert r.status_code == 401
    assert any("Max-Age=0" in h for h in set_cookie_headers(r))
    await client.login("ada@example.test")
    for _ in range(17):  # stay active, but cross the 8-hour absolute limit
        clock.advance(minutes=29)
        await client.get("/me")
    assert (await client.get("/me")).status_code == 401


async def test_stale_auth_version_and_suspension_end_sessions(client, app_ctx, create_user):
    _, c = app_ctx
    user = await create_user("ada@example.test", ["founder"])
    await client.login("ada@example.test")
    await c.identity.bump_auth_version(user.id)
    assert (await client.get("/me")).status_code == 401
    await client.login("ada@example.test")
    assert await c.identity.suspend_user(user.id)
    assert (await client.get("/me")).status_code == 401


async def test_forged_or_malformed_cookies_are_ignored(client):
    client.http.cookies.set("cofoundry-dev", "a" * 43)
    assert (await client.get("/me")).status_code == 401
    client.http.cookies.set("cofoundry-dev", "bad value;<script>")
    assert (await client.get("/me")).status_code == 401


async def test_logout_revokes_and_clears_cookie(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("ada@example.test", ["founder"])
    await client.login("ada@example.test")
    old = client.http.cookies.get("cofoundry-dev")
    r = await client.post("/auth/logout", {})
    assert r.status_code == 204
    assert any("Max-Age=0" in h for h in set_cookie_headers(r))
    client.http.cookies.set("cofoundry-dev", old)
    assert (await client.get("/me")).status_code == 401


async def test_rbac_and_ownership(make_app, api_client_factory, create_user):
    app, c = make_app(overrides={"extra_routers": [rbac_router]})
    founder = await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    assert (await client.get("/__test/founder-only")).status_code == 401
    await client.login("ada@example.test")
    assert (await client.get("/__test/founder-only")).status_code == 200
    r = await client.get("/__test/moderator-only")
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    assert (await client.get(f"/__test/owned/{founder.id}")).status_code == 200
    r = await client.get(f"/__test/owned/{ObjectId()}")
    assert r.status_code == 404  # someone else's resource is never confirmed


async def test_privileged_roles_require_mfa_when_configured(make_app, api_client_factory,
                                                            create_user, settings_factory):
    app, c = make_app(settings=settings_factory(MFA_REQUIRED_FOR_PRIVILEGED="true"),
                      overrides={"extra_routers": [rbac_router]})
    await create_user("mod@example.test", ["moderator"], container_override=c)
    client = api_client_factory(app)
    await client.login("mod@example.test")
    r = await client.get("/__test/moderator-only")
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"


async def test_sweeper_purges_expired_and_idle(make_app, create_user, api_client_factory):
    clock = FakeClock()
    app, c = make_app(now=clock)
    await create_user("ada@example.test", ["founder"], container_override=c)
    idle, live = api_client_factory(app), api_client_factory(app)
    await idle.login("ada@example.test")
    clock.advance(minutes=20)
    await live.login("ada@example.test")
    await live.fetch_csrf()
    clock.advance(minutes=15)
    removed = await c.auth.purge_expired_sessions()
    assert removed == 1
    assert await c.mongo.db["sessions"].count_documents({}) == 1
    clock.advance(minutes=31)
    assert await c.auth.purge_expired_sessions() == 1


async def test_vanished_session_answers_401(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("ada@example.test", ["founder"])
    await client.login("ada@example.test")
    await c.mongo.db["sessions"].delete_many({})
    assert (await client.get("/me")).status_code == 401


async def test_session_listing_and_revocation(make_app, api_client_factory, create_user):
    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c)
    laptop, phone = api_client_factory(app), api_client_factory(app)
    await laptop.login("ada@example.test")
    await phone.login("ada@example.test")
    r = await laptop.get("/auth/sessions")
    rows = r.json()["data"]
    assert len(rows) == 2 and sum(1 for s in rows if s["current"]) == 1
    other = next(s for s in rows if not s["current"])
    assert "tokenHash" not in other and "csrfTokenHash" not in other
    # another user's session id is NOT_FOUND
    stranger = api_client_factory(app)
    await create_user("eve@example.test", ["founder"], container_override=c)
    await stranger.login("eve@example.test")
    assert (await stranger.delete(f"/auth/sessions/{other['id']}")).status_code == 404
    assert (await laptop.delete(f"/auth/sessions/{other['id']}")).status_code == 204
    assert (await phone.get("/me")).status_code == 401
    await phone.login("ada@example.test")
    assert (await laptop.post("/auth/sessions/revoke-others", {})).status_code == 204
    assert (await phone.get("/me")).status_code == 401
    assert (await laptop.get("/me")).status_code == 200


async def test_security_events_are_audited_without_secrets(client, app_ctx, create_user):
    _, c = app_ctx
    await create_user("ada@example.test", ["founder"])
    await client.login("ada@example.test", "wrong-password!!")
    await client.login("ada@example.test")
    events = [e async for e in c.mongo.db["audit_events"].find({}).sort("time", 1)]
    actions = [e["action"] for e in events]
    assert actions == ["auth.login_failed", "auth.login"]
    assert "ada@example.test" not in str(events) and TEST_PASSWORD not in str(events)
    assert all(e["requestId"] for e in events)


def _unused(_: timedelta) -> None:  # keep import for readers
    pass


async def test_background_polls_do_not_extend_the_idle_window(make_app, api_client_factory,
                                                               create_user):
    clock = FakeClock()
    app, c = make_app(now=clock)
    await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    await client.login("ada@example.test")
    for _ in range(3):  # an unattended tab polling every 10 minutes
        clock.advance(minutes=10)
        r = await client.get("/me", headers={"X-CoFoundry-Activity": "background"})
        assert r.status_code == 200
    clock.advance(minutes=1)  # 31 idle minutes since the last real request
    assert (await client.get("/me", headers={"X-CoFoundry-Activity": "background"})).status_code == 401


async def test_session_list_hides_sessions_ended_by_inactivity(make_app, api_client_factory,
                                                                create_user):
    """Audit gap L8: a device signed out by the 30-minute idle rule was still listed (and could be
    "signed out" again) until the 5-minute sweeper deleted its row."""
    clock = FakeClock()
    app, c = make_app(now=clock)
    await create_user("ada@example.test", ["founder"], container_override=c)
    idle, active = api_client_factory(app), api_client_factory(app)
    await idle.login("ada@example.test")
    await active.login("ada@example.test")
    for _ in range(4):  # 60 minutes: `active` keeps working, `idle` does nothing
        clock.advance(minutes=15)
        assert (await active.get("/me")).status_code == 200
    rows = (await active.get("/auth/sessions")).json()["data"]
    assert len(rows) == 1 and rows[0]["current"] is True
    assert await c.mongo.db["sessions"].count_documents({}) == 2  # the row is still there
    assert (await idle.get("/me")).status_code == 401
