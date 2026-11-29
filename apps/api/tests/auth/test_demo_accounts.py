"""Shared demo accounts cannot be taken over (audit gap M3).

Exploit before the fix: on a seeded demo account (shared password, README "Demo accounts") one
participant changed the password or enrolled their own authenticator, which signed every other
participant out and locked them out for good; forgot-password mailed a reset link for it.
"""

from __future__ import annotations

import re

import pyotp

from cofoundry_api.auth.service import DEMO_LOCKED_MESSAGE
from tests.auth.test_accounts import NEW_PASSWORD, last_link
from tests.conftest import TEST_PASSWORD

DEMO_EMAIL = "founder@demo.cofoundry.test"


async def _demo(create_user, c, roles=("founder",), **extra):
    return await create_user(DEMO_EMAIL, list(roles), container_override=c, account_mode="demo",
                             seed_key="demo:founder:paypilot", **extra)


def _refused(r) -> bool:
    body = r.json()
    return (r.status_code == 403 and body["error"]["code"] == "FORBIDDEN"
            and body["error"]["message"] == DEMO_LOCKED_MESSAGE)


async def test_demo_password_and_totp_changes_are_refused(make_app, api_client_factory,
                                                          create_user):
    app, c = make_app()
    user = await _demo(create_user, c)
    alice, bob = api_client_factory(app), api_client_factory(app)
    assert (await alice.login(DEMO_EMAIL)).status_code == 200
    assert (await bob.login(DEMO_EMAIL)).status_code == 200

    r = await alice.post("/auth/password/change", {"currentPassword": TEST_PASSWORD,
                                                   "newPassword": NEW_PASSWORD})
    assert _refused(r)
    r = await alice.post("/auth/mfa/totp/setup", {})
    assert _refused(r)
    r = await alice.post("/auth/mfa/totp/enable", {"code": "123456", "password": TEST_PASSWORD})
    assert _refused(r)
    r = await alice.post("/auth/mfa/totp/disable", {"code": "123456", "password": TEST_PASSWORD})
    assert _refused(r)
    r = await alice.post("/auth/mfa/recovery-codes", {"code": "123456"})
    assert _refused(r)

    stored = await c.identity.find_user_by_id(user.id)
    assert stored.password_hash == user.password_hash and stored.auth_version == user.auth_version
    assert stored.totp_pending_secret_enc is None and not stored.mfa_enabled
    # nobody was signed out, and the shared password still works for everyone
    assert (await bob.get("/me")).status_code == 200
    assert (await alice.get("/me")).status_code == 200
    assert (await api_client_factory(app).login(DEMO_EMAIL)).status_code == 200
    assert not [m for m in c.email.sent if m.to == DEMO_EMAIL]


async def test_demo_password_reset_is_silently_ignored(make_app, api_client_factory,
                                                       create_user):
    app, c = make_app()
    await _demo(create_user, c)
    client = api_client_factory(app)
    r_demo = await client.post("/auth/password/forgot", {"email": DEMO_EMAIL})
    r_ghost = await client.post("/auth/password/forgot", {"email": "ghost@example.test"})
    assert r_demo.status_code == r_ghost.status_code == 202
    assert r_demo.json()["data"] == r_ghost.json()["data"]  # uniform answer
    assert not [m for m in c.email.sent if m.kind == "reset_password"]
    assert await c.mongo.db["email_tokens"].count_documents({}) == 0


async def test_reset_link_issued_before_the_fix_does_not_work_for_demo(make_app,
                                                                       api_client_factory,
                                                                       create_user):
    app, c = make_app()
    user = await _demo(create_user, c)
    token = await c.email_tokens.issue(user.id, "reset_password")  # legacy, pre-fix link
    client = api_client_factory(app)
    r = await client.post("/auth/password/reset", {"token": token, "newPassword": NEW_PASSWORD})
    assert r.status_code == 409 and r.json()["error"]["code"] == "EXPIRED"
    assert (await client.login(DEMO_EMAIL)).status_code == 200  # shared password unchanged


async def test_demo_sessions_of_others_may_still_be_revoked(make_app, api_client_factory,
                                                            create_user):
    """Revoking OTHER sessions is allowed (it does not change the shared credentials)."""
    app, c = make_app()
    await _demo(create_user, c)
    a, b = api_client_factory(app), api_client_factory(app)
    await a.login(DEMO_EMAIL)
    await b.login(DEMO_EMAIL)
    assert (await a.post("/auth/sessions/revoke-others", {})).status_code == 204
    assert (await b.get("/me")).status_code == 401
    assert (await b.login(DEMO_EMAIL)).status_code == 200  # but can sign straight back in


async def test_pilot_accounts_keep_every_credential_action(make_app, api_client_factory,
                                                           create_user):
    """Control: the refusal is about demo accounts only."""
    from tests.auth.test_accounts import pilot

    app, c = make_app()
    await create_user("ada@example.test", ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login("ada@example.test")
    r = await client.post("/auth/mfa/totp/setup", {})
    assert r.status_code == 200
    secret = r.json()["data"]["secret"]
    r = await client.post("/auth/mfa/totp/enable", {"code": pyotp.TOTP(secret).now(),
                                                    "password": TEST_PASSWORD})
    assert r.status_code == 200
    assert (await client.post("/auth/password/forgot",
                              {"email": "ada@example.test"})).status_code == 202
    assert re.fullmatch(r"[A-Za-z0-9_-]+", last_link(c, "reset_password"))
