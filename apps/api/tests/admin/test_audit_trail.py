"""Every administrator route leaves exactly one ``admin.*`` audit event, at warning level so it
reaches the central log: lookups and views (audit log, payment orders, offers, sprints) as well
as reconciliation runs, refunds, adjustments, role changes, suspensions, two-step resets and
dispute resolutions. Events carry ids and counts, never the free-text reasons."""

from __future__ import annotations

from bson import ObjectId

from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting, funds_account

from ._schema import documented, route_for

REASON = "Support ticket 4821 after an identity check"

#: Admin routes whose audit event is asserted in other tests of this package.
COVERED_ELSEWHERE = {
    "POST /admin/users/{user_id}/mfa/reset": "test_mfa_reset.py",
    "GET /admin/sprints/{sprint_id}": "test_sprint_settlement.py",
    "POST /admin/sprints/{sprint_id}/resolve": "test_sprint_settlement.py (service-side event)",
}


async def _paid_topup(c, client, amount: int) -> str:
    r = await client.post("/wallet/topups", {"amountBerry": amount}, idempotent=True)
    assert r.status_code == 201, r.text
    checkout = r.json()["data"]
    payload = c.payment_gateway.simulate_payment(checkout["providerOrderId"])
    r = await client.post(f"/payments/orders/{checkout['orderId']}/confirm", payload)
    assert r.status_code == 200, r.text
    return checkout["orderId"]


async def _disputed_offer(c, founder, contributor, f, k) -> str:
    # A relationship (an interview) lets the founder make an offer.
    await c.mongo.db["interview_sessions"].insert_one(
        {"founderUserId": ObjectId(f.id), "candidateUserId": ObjectId(k.id), "briefId": ObjectId()})
    r = await founder.post("/offers", {"contributorUserId": k.id, "title": "Build it",
                                       "description": "Build the thing well.",
                                       "deliverables": ["The thing"], "amountBerry": 300},
                           idempotent=True)
    assert r.status_code == 201, r.text
    oid = r.json()["data"]["id"]
    r = await contributor.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    assert r.status_code == 200, r.text
    assert (await contributor.post(f"/offers/{oid}/submit", {"note": "done"})).status_code == 200
    r = await founder.post(f"/offers/{oid}/dispute", {"reason": "incomplete"})
    assert r.status_code == 200, r.text
    return oid


async def test_every_admin_route_is_audited_at_warning_level(make_app, create_user,
                                                            api_client_factory, admin_of,
                                                            audit_levels):
    app, c = make_app()
    admin, root = await admin_of(app, c)
    f = await create_user("f@example.test", ["founder"], container_override=c)
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    x = await create_user("x@example.test", ["founder"], container_override=c)
    fc, kc = api_client_factory(app), api_client_factory(app)
    await fc.login("f@example.test")
    await kc.login("k@example.test")
    order_id = await _paid_topup(c, fc, 500)
    await c.ledger.post(Posting(key="audit-test-funds", kind="topup",
                                lines=((SYSTEM_GATEWAY, -300), (funds_account(f.id), 300)),
                                reference_type="test", reference_id="1"))
    offer_id = await _disputed_offer(c, fc, kc, f, k)

    exercised: set[str] = set()

    async def call(expected: str, method: str, path: str, body=None, **kw):
        before = len(audit_levels)
        if method == "GET":
            r = await root.get(path, **kw)
        else:
            r = await root.send(method, path, body, **kw)
        assert r.status_code in (200, 201), f"{method} {path}: {r.text}"
        documented(app, r)
        route = route_for(method, r.request.url.path)
        exercised.add(f"{method} {route.path}")
        events = [e for e in audit_levels[before:] if e[0].startswith("admin.")]
        assert events == [(expected, "warning")], f"{method} {path}: {events}"
        return r.json()["data"]

    await call("admin.user_lookup", "GET", "/admin/users", params={"q": "x@example.test"})
    await call("admin.roles_changed", "PUT", f"/admin/users/{x.id}/roles",
               {"roles": ["founder", "moderator"]})
    await call("admin.user_suspended", "POST", f"/admin/users/{x.id}/suspend", {"reason": REASON})
    await call("admin.user_reactivated", "POST", f"/admin/users/{x.id}/reactivate",
               {"reason": REASON})
    await call("admin.wallet_viewed", "GET", f"/admin/users/{f.id}/wallet")
    await call("admin.audit_viewed", "GET", "/admin/audit", params={"action": "admin."})
    await call("admin.audit_viewed", "GET", "/admin/audit",
               params={"targetType": "user", "targetId": x.id})
    await call("admin.reconciliation_viewed", "GET", "/admin/payments/reconciliation")
    run = await call("admin.reconcile_run", "POST", "/admin/payments/reconcile-now", {})
    assert {"checked", "paid", "expired", "refundsSettled"} <= set(run)
    order = await call("admin.payment_order_viewed", "GET", f"/admin/payments/orders/{order_id}")
    assert order["userId"] == f.id
    await call("admin.refund_requested", "POST", f"/admin/payments/orders/{order_id}/refund",
               {"reason": REASON})
    await call("admin.wallet_adjusted", "POST", "/admin/wallet/adjustments",
               {"userId": k.id, "amountBerry": 25, "reason": "Goodwill credit"}, idempotent=True)
    listed = await call("admin.offers_listed", "GET", "/admin/offers")
    assert [o["id"] for o in listed] == [offer_id]
    await call("admin.offer_viewed", "GET", f"/admin/offers/{offer_id}")
    await call("admin.offer_resolved", "POST", f"/admin/offers/{offer_id}/resolve",
               {"releaseBerry": 100, "resolution": "Partly delivered."})
    await call("admin.sprints_listed", "GET", "/admin/sprints")

    # The audit trail names the administrator and the target, never the reasons.
    rows = await c.audit.list_recent(limit=200, action_prefix="admin.")
    assert rows and all(r.actor_id == admin.id for r in rows)
    assert all(REASON not in str(r.metadata) for r in rows)
    viewed = [r for r in rows if r.action == "admin.payment_order_viewed"]
    assert [(r.target_type, r.target_id) for r in viewed] == [("payment_order", order_id)]

    # Every admin route is exercised here or in the named test.
    admin_routes = {f"{m} {r.path}" for r in _admin_routes() for m in r.methods}
    assert admin_routes - exercised == set(COVERED_ELSEWHERE), sorted(admin_routes - exercised)


def _admin_routes():
    from ._schema import api_routes

    return [r for r in api_routes() if r.endpoint.__module__ == "cofoundry_api.admin.module"]


async def test_denied_attempts_record_no_admin_event(make_app, create_user, api_client_factory,
                                                     audit_levels):
    app, c = make_app()
    await create_user("f@example.test", ["founder"], container_override=c)
    fc = api_client_factory(app)
    await fc.login("f@example.test")
    assert (await fc.get("/admin/payments/reconciliation")).status_code == 403
    assert (await fc.get("/admin/audit")).status_code == 403
    assert not [a for a, _ in audit_levels if a.startswith("admin.")]
    # ...but every refusal is counted (alerting on probing of the admin area).
    assert c.metrics.events["security.forbidden"] == 2
    assert 'cofoundry_events_total{event="security.forbidden"} 2' in c.metrics.render()


async def test_second_factor_refusals_are_counted(make_app, create_user, api_client_factory,
                                                  settings_factory):
    app, c = make_app(settings=settings_factory(MFA_REQUIRED_FOR_PRIVILEGED="true"))
    await create_user("root@example.test", ["admin"], container_override=c)
    root = api_client_factory(app)
    await root.login("root@example.test")
    r = await root.get("/admin/audit")
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"
    assert c.metrics.events["security.mfa_required"] == 1
    assert c.metrics.events["security.forbidden"] == 0


def _billing_routes():
    from ._schema import api_routes

    return [r for r in api_routes() if r.endpoint.__module__ == "cofoundry_api.admin.billing"]


def test_every_billing_admin_route_writes_a_warning_audit_event():
    """Static half (the routes that need a duplicate payment or a stuck payout to run): every
    route of admin/billing.py goes through its ``_audit`` helper, which always writes at
    warning level."""
    import inspect

    from cofoundry_api.admin import billing

    assert 'level="warning"' in inspect.getsource(billing._audit)
    routes = _billing_routes()
    assert len(routes) == 11
    unaudited = [r.path for r in routes if "await _audit(" not in inspect.getsource(r.endpoint)]
    # The extension is audited by BillingService.grant_days, at warning, in the grant's own
    # transaction (so a replay or a lost race writes nothing).
    assert unaudited == ["/admin/billing/founders/{user_id}/subscription/extend"]
    assert "c.audit.record(" not in inspect.getsource(billing).replace(
        inspect.getsource(billing._audit), "")


async def test_billing_admin_reads_and_actions_are_audited(make_app, create_user,
                                                           api_client_factory, admin_of,
                                                           audit_levels, settings_factory):
    """Dynamic half: plan, duplicate payments, withdrawals and payout details — views and
    listings included — each leave exactly one admin.* event at warning level."""
    from bson import ObjectId as Oid

    from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY as GATEWAY
    from cofoundry_api.wallet.ledger import Posting as P
    from tests.conftest import TEST_PASSWORD

    app, c = make_app(settings=settings_factory(BERRY_WITHDRAWALS_ENABLED="true"))
    admin, root = await admin_of(app, c)
    f = await create_user("f@example.test", ["founder"], container_override=c)
    k = await create_user("k@example.test", ["candidate"], container_override=c)
    kc = api_client_factory(app)
    await kc.login("k@example.test")
    iid = str(Oid())
    await c.billing.consume_interview_request(f.id, iid)
    c.payment_gateway.validation_status = "created"
    r = await kc.put("/payouts/account", {"type": "vpa", "holderName": "Kabir",
                                          "vpa": "kabir@okbank", "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text
    exercised: set[str] = set()

    async def call(expected: str, method: str, path: str, body=None, **kw):
        before = len(audit_levels)
        r = await (root.get(path, **kw) if method == "GET" else root.send(method, path, body, **kw))
        assert r.status_code in (200, 201), f"{method} {path}: {r.text}"
        documented(app, r)
        exercised.add(f"{method} {route_for(method, r.request.url.path).path}")
        events = [e for e in audit_levels[before:] if e[0].startswith("admin.")]
        assert events == [(expected, "warning")], f"{method} {path}: {events}"
        return r.json()["data"]

    reason = {"reason": "Support ticket 1234"}
    await call("admin.plan_viewed", "GET", f"/admin/billing/founders/{f.id}/plan")
    await call("admin.subscription_extended", "POST",
               f"/admin/billing/founders/{f.id}/subscription/extend", {"days": 3, **reason},
               idempotent=True)
    await call("admin.interview_request_returned", "POST",
               f"/admin/billing/founders/{f.id}/interview-requests/{iid}/return", reason)
    await call("admin.duplicate_payments_listed", "GET", "/admin/payments/duplicates",
               params={"status": "refund_failed"})
    pending = await call("admin.payout_accounts_listed", "GET", "/admin/payouts/accounts",
                         params={"status": "pending_verification"})
    c.payment_gateway.validations[pending[0]["validationId"]].update(
        status="completed", results={"account_status": "active", "registered_name": "KABIR"})
    await call("admin.payout_account_rechecked", "POST", f"/admin/payouts/accounts/{k.id}/recheck",
               reason)
    await call("admin.payout_accounts_viewed", "GET", f"/admin/payouts/accounts/{k.id}")
    await c.ledger.post(P(key="seed", kind="adjustment",
                          lines=((GATEWAY, -800), (f"user:{k.id}:earnings", 800)),
                          reference_type="t", reference_id="1"))
    r = await kc.post("/wallet/withdrawals", {"amountBerry": 600, "password": TEST_PASSWORD},
                      idempotent=True)
    assert r.status_code == 201, r.text
    wid = r.json()["data"]["id"]
    await call("admin.withdrawals_listed", "GET", "/admin/payouts/withdrawals",
               params={"status": "processing"})
    await call("admin.withdrawal_rechecked", "POST", f"/admin/payouts/withdrawals/{wid}/recheck",
               reason)
    rows = await c.audit.list_recent(limit=100, action_prefix="admin.")
    assert rows and all(r.actor_id == admin.id for r in rows)
    assert all("Support ticket" not in str(r.metadata) for r in rows)
    untested = {f"{m} {r.path}" for r in _billing_routes() for m in r.methods} - exercised
    assert untested == {  # the static test above covers these two
        "POST /admin/payments/orders/{order_id}/extra-payments/{payment_id}/refund",
        "POST /admin/payouts/withdrawals/{withdrawal_id}/fail",
    }
