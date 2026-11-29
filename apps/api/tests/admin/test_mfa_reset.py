"""POST /admin/users/{id}/mfa/reset — recovery for a person who lost both the authenticator and
every recovery code (before this route, only a direct database edit could help them)."""

from __future__ import annotations

import time

import pyotp

from cofoundry_api.core.models import utcnow
from tests.conftest import TEST_PASSWORD

from ._schema import documented

REASON = "Identity verified on a video call against the ID on file."
TICKET = "SUP-2041"
BODY = {"reason": REASON, "supportReference": TICKET}


async def _app_with_wall_clock(make_app, settings_factory, **env):
    clock_t = [time.time()]
    app, c = make_app(settings=settings_factory(**env),
                      overrides={"auth_options": {"wall_clock": lambda: clock_t[0]}})
    return app, c, clock_t


async def _enrol(client, clock_t) -> None:
    """Turns two-step verification on through the API (this session proves it)."""
    r = await client.post("/auth/mfa/totp/setup", {})
    assert r.status_code == 200, r.text
    secret = r.json()["data"]["secret"]
    r = await client.post("/auth/mfa/totp/enable", {"code": pyotp.TOTP(secret).at(clock_t[0]),
                                                    "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text


async def _pilot(create_user, c, email: str, roles: list[str]):
    return await create_user(email, roles, container_override=c, account_mode="pilot",
                             email_verified_at=utcnow())


async def test_an_admin_resets_lost_two_step_verification(make_app, settings_factory, create_user,
                                                         api_client_factory, admin_of,
                                                         audit_levels):
    app, c, clock_t = await _app_with_wall_clock(make_app, settings_factory)
    target = await _pilot(create_user, c, "lost@example.test", ["founder"])
    old = api_client_factory(app)
    assert (await old.login("lost@example.test")).status_code == 200
    await _enrol(old, clock_t)
    # The phone is gone: a password alone no longer signs in.
    fresh = api_client_factory(app)
    login = (await fresh.login("lost@example.test")).json()["data"]
    assert login["user"] is None and login["mfaRequired"] is True

    admin, root = await admin_of(app, c)
    c.email.sent.clear()
    r = await root.post(f"/admin/users/{target.id}/mfa/reset", BODY)
    assert r.status_code == 200, r.text
    view = documented(app, r)
    assert view["id"] == target.id and view["mfaEnabled"] is False

    # Every session ended; the password signs in again and two-step can be turned back on.
    assert (await old.get("/me")).status_code == 401
    again = api_client_factory(app)
    login = (await again.login("lost@example.test")).json()["data"]
    assert login["mfaRequired"] is False and login["user"]["id"] == target.id
    stored = await c.identity.find_user_by_id(target.id)
    assert stored is not None and not stored.mfa_enabled and stored.recovery_code_hashes == []
    assert stored.auth_version > target.auth_version

    # The person is told, without the administrators' internal reason.
    [mail] = [m for m in c.email.sent if m.to == "lost@example.test"
              and "two-step verification was reset" in m.subject.lower()]
    assert mail.kind == "security_notice"
    assert "forgot-password" in mail.text and REASON not in mail.text
    assert all(REASON not in m.text for m in c.email.sent)

    events = [e for e in await c.audit.list_for_target("user", target.id)
              if e.action == "admin.mfa_reset"]
    assert len(events) == 1 and events[0].actor_id == admin.id
    assert events[0].metadata["sessionsEnded"] >= 1 and REASON not in str(events[0].metadata)
    # The audit row names the support ticket that holds the request and its identity check.
    assert events[0].metadata["supportReference"] == TICKET
    assert TICKET not in mail.text
    assert ("admin.mfa_reset", "warning") in audit_levels

    # Nothing left to reset.
    r = await root.post(f"/admin/users/{target.id}/mfa/reset", BODY)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


async def test_mfa_reset_guards(make_app, settings_factory, create_user, api_client_factory,
                                admin_of):
    app, c, clock_t = await _app_with_wall_clock(make_app, settings_factory)
    admin, root = await admin_of(app, c)
    other = await _pilot(create_user, c, "other@example.test", ["founder"])
    plain = await create_user("plain@example.test", ["candidate"], container_override=c)
    oc = api_client_factory(app)
    await oc.login("other@example.test")
    await _enrol(oc, clock_t)

    # Never your own account (no silent self-service downgrade of an admin's second factor).
    r = await root.post(f"/admin/users/{admin.id}/mfa/reset", BODY)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    unknown = await root.post(f"/admin/users/{'a' * 24}/mfa/reset", BODY)
    assert unknown.status_code == 404
    r = await root.post(f"/admin/users/{other.id}/mfa/reset", {"reason": "no", "supportReference": TICKET})
    assert r.status_code == 422 and "body.reason" in r.json()["error"]["fieldErrors"]
    r = await root.post(f"/admin/users/{other.id}/mfa/reset", {**BODY, "force": True})
    assert r.status_code == 422
    r = await root.post(f"/admin/users/{plain.id}/mfa/reset", BODY)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"

    # Only administrators: founders, contributors and moderators are refused.
    for role in ("founder", "candidate", "moderator"):
        await create_user(f"{role}-x@example.test", [role], container_override=c)
        client = api_client_factory(app)
        await client.login(f"{role}-x@example.test")
        r = await client.post(f"/admin/users/{other.id}/mfa/reset", BODY)
        assert r.status_code == 403
    assert (await c.identity.find_user_by_id(other.id)).mfa_enabled


async def test_mfa_reset_needs_a_verified_admin_session_when_configured(
        make_app, settings_factory, create_user, api_client_factory, admin_of):
    app, c, clock_t = await _app_with_wall_clock(make_app, settings_factory,
                                                 MFA_REQUIRED_FOR_PRIVILEGED="true")
    target = await _pilot(create_user, c, "lost@example.test", ["founder"])
    tc = api_client_factory(app)
    await tc.login("lost@example.test")
    await _enrol(tc, clock_t)
    _, root = await admin_of(app, c, account_mode="pilot", email_verified_at=utcnow())
    r = await root.post(f"/admin/users/{target.id}/mfa/reset", BODY)
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"
    assert (await c.identity.find_user_by_id(target.id)).mfa_enabled
    # Once this administrator's own session passed two-step verification, it works.
    await _enrol(root, clock_t)
    r = await root.post(f"/admin/users/{target.id}/mfa/reset", BODY)
    assert r.status_code == 200, r.text
    assert not (await c.identity.find_user_by_id(target.id)).mfa_enabled


async def test_mfa_reset_needs_a_real_reason_and_a_ticket_reference(
        make_app, settings_factory, create_user, api_client_factory, admin_of):
    """Before: ``"   "`` passed as a reason, and nothing recorded which request justified the
    reset. Now blank reasons are refused and the ticket reference is required and bounded to an
    id (no free text reaches the audit row or the central log)."""
    app, c, clock_t = await _app_with_wall_clock(make_app, settings_factory)
    _, root = await admin_of(app, c)
    target = await _pilot(create_user, c, "lost@example.test", ["founder"])
    tc = api_client_factory(app)
    await tc.login("lost@example.test")
    await _enrol(tc, clock_t)
    url = f"/admin/users/{target.id}/mfa/reset"

    for reason in ("   ", "\t\n  \n", "  a  "):
        r = await root.post(url, {"reason": reason, "supportReference": TICKET})
        assert r.status_code == 422, (reason, r.text)
        assert "body.reason" in r.json()["error"]["fieldErrors"]
    r = await root.post(url, {"reason": REASON})
    assert r.status_code == 422 and "body.supportReference" in r.json()["error"]["fieldErrors"]
    for ref in ("", "ticket 12", "x" * 41, "SUP-1; called +91 98765", "SUP/12"):
        r = await root.post(url, {"reason": REASON, "supportReference": ref})
        assert r.status_code == 422, (ref, r.text)
        assert "body.supportReference" in r.json()["error"]["fieldErrors"]
    assert (await c.identity.find_user_by_id(target.id)).mfa_enabled
    assert [e for e in await c.audit.list_for_target("user", target.id)
            if e.action == "admin.mfa_reset"] == []

    r = await root.post(url, {"reason": f"   {REASON}   ", "supportReference": "ZD_88412"})
    assert r.status_code == 200, r.text
    [event] = [e for e in await c.audit.list_for_target("user", target.id)
               if e.action == "admin.mfa_reset"]
    assert event.metadata["supportReference"] == "ZD_88412"


async def test_other_admin_reasons_refuse_blank_text(make_app, create_user, admin_of):
    """The same non-blank rule covers suspend/reactivate/refund reasons, adjustment reasons and
    dispute resolutions (each was satisfied by spaces before)."""
    app, c = make_app()
    _, root = await admin_of(app, c)
    other = await create_user("other@example.test", ["founder"], container_override=c)
    r = await root.post(f"/admin/users/{other.id}/suspend", {"reason": "     "})
    assert r.status_code == 422 and "body.reason" in r.json()["error"]["fieldErrors"]
    assert (await c.identity.find_user_by_id(other.id)).status != "suspended"
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": other.id, "amountBerry": 5, "reason": " " * 40},
                        idempotent=True)
    assert r.status_code == 422 and "body.reason" in r.json()["error"]["fieldErrors"]
    r = await root.post(f"/admin/offers/{'a' * 24}/resolve",
                        {"releaseBerry": 0, "resolution": " " * 30})
    assert r.status_code == 422 and "body.resolution" in r.json()["error"]["fieldErrors"]
