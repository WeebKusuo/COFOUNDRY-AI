"""Administration: privilege boundaries, MFA requirement, audited actions."""

from __future__ import annotations

import time

import pyotp

from cofoundry_api.core.models import utcnow
from cofoundry_api.wallet.ledger import funds_account


async def test_non_admins_cannot_reach_admin_routes(make_app, api_client_factory, create_user):
    app, c = make_app()
    for role in ("founder", "candidate", "moderator"):
        await create_user(f"{role}@example.test", [role], container_override=c)
        client = api_client_factory(app)
        await client.login(f"{role}@example.test")
        assert (await client.get("/admin/audit")).status_code == 403
        r = await client.put(f"/admin/users/{'a' * 24}/roles", {"roles": ["admin"]})
        assert r.status_code == 403


async def test_admin_requires_mfa_when_configured(make_app, api_client_factory, create_user,
                                                  settings_factory):
    clock_t = [time.time()]
    app, c = make_app(settings=settings_factory(MFA_REQUIRED_FOR_PRIVILEGED="true"),
                      overrides={"auth_options": {"wall_clock": lambda: clock_t[0]}})
    # A verified pilot account: shared demo identities cannot enrol a second factor.
    await create_user("root@example.test", ["admin"], container_override=c, account_mode="pilot",
                      email_verified_at=utcnow())
    client = api_client_factory(app)
    await client.login("root@example.test")
    r = await client.get("/admin/audit")
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"
    secret = (await client.post("/auth/mfa/totp/setup", {})).json()["data"]["secret"]
    await client.post("/auth/mfa/totp/enable", {"code": pyotp.TOTP(secret).at(clock_t[0]),
                                                "password": "correct-horse-battery"})
    assert (await client.get("/admin/audit")).status_code == 200  # this session proved TOTP


async def test_role_changes_adjustments_and_audit(make_app, api_client_factory, create_user):
    app, c = make_app()
    admin = await create_user("root@example.test", ["admin"], container_override=c)
    target = await create_user("f@example.test", ["founder"], container_override=c)
    a, t = api_client_factory(app), api_client_factory(app)
    await a.login("root@example.test")
    await t.login("f@example.test")
    assert (await a.put(f"/admin/users/{admin.id}/roles", {"roles": ["founder"]})).status_code == 403
    r = await a.put(f"/admin/users/{target.id}/roles", {"roles": ["founder", "moderator"]})
    assert r.status_code == 200 and r.json()["data"]["roles"] == ["founder", "moderator"]
    assert (await t.get("/me")).status_code == 401  # role change ends sessions

    r = await a.post("/admin/wallet/adjustments", {"userId": target.id, "amountBerry": 50,
                                                   "reason": "Goodwill credit"}, idempotent=True)
    assert r.status_code == 201
    assert await c.ledger.balance(funds_account(target.id)) == 50
    r = await a.post("/admin/wallet/adjustments", {"userId": target.id, "amountBerry": -80,
                                                   "reason": "Too much"}, idempotent=True)
    assert r.status_code == 409  # cannot push a user balance negative
    rec = (await a.get("/admin/payments/reconciliation")).json()["data"]
    assert rec["ledger"]["ok"] is True

    found = (await a.get("/admin/users", params={"q": "F@Example.test"})).json()["data"]
    assert found[0]["id"] == target.id and "passwordHash" not in found[0]
    events = (await a.get("/admin/audit", params={"action": "admin."})).json()["data"]
    assert {"admin.roles_changed", "admin.wallet_adjusted", "admin.user_lookup"} <= {e["action"] for e in events}

    r = await a.post(f"/admin/users/{target.id}/suspend", {"reason": "fraud review"})
    assert r.json()["data"]["status"] == "suspended"
    assert (await t.login("f@example.test")).status_code == 401


async def test_admin_reads_disputes_orders_and_wallets(make_app, api_client_factory, create_user):
    from bson import ObjectId

    from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting

    app, c = make_app()
    await create_user("root@example.test", ["admin"], container_override=c)
    f = await create_user("f@example.test", ["founder"], container_override=c)
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    await c.mongo.db["interview_sessions"].insert_one(
        {"founderUserId": ObjectId(f.id), "candidateUserId": ObjectId(k.id), "briefId": ObjectId()})
    await c.ledger.post(Posting(key="s", kind="topup", lines=((SYSTEM_GATEWAY, -500),
                                (funds_account(f.id), 500)), reference_type="t", reference_id="1"))
    fc, kc, a = api_client_factory(app), api_client_factory(app), api_client_factory(app)
    await fc.login("f@example.test")
    await kc.login("k@example.test")
    await a.login("root@example.test")
    oid = (await fc.post("/offers", {"contributorUserId": k.id, "title": "Build it",
                                     "description": "Build the thing well.", "deliverables": ["The thing"],
                                     "amountBerry": 300}, idempotent=True)).json()["data"]["id"]
    await kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    await kc.post(f"/offers/{oid}/submit", {"note": "done"})
    await fc.post(f"/offers/{oid}/dispute", {"reason": "incomplete"})
    disputes = (await a.get("/admin/offers")).json()["data"]
    assert [d["id"] for d in disputes] == [oid]
    assert disputes[0]["heldBerry"] == 300 and disputes[0]["disputeReason"] == "incomplete"
    assert disputes[0]["myRole"] == "admin" and disputes[0]["submissionNote"] == "done"
    w = (await a.get(f"/admin/users/{f.id}/wallet")).json()["data"]
    assert w["funds"] == 200 and w["held"] == 300
    assert (await fc.get("/admin/offers")).status_code == 403
