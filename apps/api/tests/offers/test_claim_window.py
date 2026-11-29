"""M7: once funded work has started, the founder cannot take the Berry back at will.

A founder cancel keeps the Berry held in a claim window (``cancellation_pending``): the
contributor accepts the cancellation (Berry returned), claims payment for the work done
(``dispute`` -> an administrator splits it), or does nothing and the sweep returns the Berry at
``claimDeadline``. A contributor cancel before submission still returns the Berry at once."""

from __future__ import annotations

from datetime import timedelta

from cofoundry_api.core.models import iso
from tests.admin._schema import documented

from .support import offer_pair


async def test_founder_cancel_of_funded_work_keeps_the_berry_for_a_claim_window(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    r = await p.fc.post(f"/offers/{oid}/cancel", {"reason": "changed my mind"})
    assert r.status_code == 200, r.text
    o = r.json()["data"]
    assert o["status"] == "cancellation_pending" and o["cancelledBy"] == "founder"
    assert o["closedReason"] == "cancelled_by_founder"
    assert o["cancelRequestedAt"] == iso(p.clock())
    assert o["claimDeadline"] == iso(p.clock() + timedelta(days=7))
    assert o["allowedActions"] == []  # the founder now waits for the contributor
    # The Berry did not go back: it is still held for the contributor.
    assert await p.funds() == 700 and await p.held() == 300
    k = await p.view(p.kc, oid)
    assert k["allowedActions"] == ["accept_cancellation", "dispute"]
    assert k["cancelReason"] == "changed my mind" and k["claimDeadline"] == o["claimDeadline"]
    # Repeating the cancel is harmless; the contributor answers with the two actions only.
    again = await p.fc.post(f"/offers/{oid}/cancel", {})
    assert again.status_code == 200 and again.json()["data"]["status"] == "cancellation_pending"
    assert (await p.kc.post(f"/offers/{oid}/cancel", {})).status_code == 409
    assert (await p.fc.post(f"/offers/{oid}/accept-cancellation", {})).status_code == 403
    assert (await p.fc.post(f"/offers/{oid}/dispute", {"reason": "mine"})).status_code == 409
    assert (await p.kc.post(f"/offers/{oid}/submit", {"note": "late"})).status_code == 409
    assert "offer.cancellation_pending" in await p.audit_actions()
    assert await p.integrity_ok()


async def test_the_contributor_accepts_the_cancellation_and_the_berry_returns(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    await p.fc.post(f"/offers/{oid}/cancel", {})
    r = await p.kc.post(f"/offers/{oid}/accept-cancellation", {})
    assert r.status_code == 200, r.text
    o = r.json()["data"]
    assert o["status"] == "cancelled" and o["allowedActions"] == []
    assert await p.funds() == 1000 and await p.held() == 0 and await p.earnings() == 0
    repeat = await p.kc.post(f"/offers/{oid}/accept-cancellation", {})
    assert repeat.status_code == 200 and repeat.json()["data"]["status"] == "cancelled"
    assert await p.funds() == 1000
    # Nothing to accept on an offer that was never cancelled by the founder.
    other = await p.funded(100)
    assert (await p.kc.post(f"/offers/{other}/accept-cancellation", {})).status_code == 409
    assert await p.integrity_ok()


async def test_the_contributor_claims_payment_for_work_done_and_an_admin_splits_it(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    await p.fc.post(f"/offers/{oid}/cancel", {"reason": "no longer needed"})
    r = await p.kc.post(f"/offers/{oid}/dispute", {"reason": "Half of the handler is merged."})
    assert r.status_code == 200, r.text
    o = r.json()["data"]
    assert o["status"] == "disputed" and o["disputedBy"] == "contributor"
    assert o["disputedAt"] == iso(p.clock())
    assert (await p.doc(oid))["agreement"]["disputeStage"] == "cancellation_pending"
    # The claim stops the clock: the window passing no longer returns the Berry.
    await p.later(days=30)
    await p.c.offers.sweep()
    assert (await p.doc(oid))["status"] == "disputed" and await p.held() == 300
    admin = await create_user("root@example.test", ["admin"], container_override=p.c)
    await p.c.offers.resolve(admin, oid, release=120, resolution="Half of the work was delivered.")
    assert await p.earnings() == 120 and await p.funds() == 700 + 180
    done = await p.view(p.kc, oid)
    assert done["status"] == "resolved" and done["releasedBerry"] == 120
    assert await p.integrity_ok()


async def test_without_a_claim_the_berry_returns_when_the_window_ends(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    await p.fc.post(f"/offers/{oid}/cancel", {})
    await p.later(days=6, hours=23)
    await p.c.offers.sweep()
    assert (await p.doc(oid))["status"] == "cancellation_pending" and await p.held() == 300
    await p.later(hours=1)
    # The window has closed: a late claim is refused even before the sweep ran.
    late = await p.kc.post(f"/offers/{oid}/dispute", {"reason": "too late"})
    assert late.status_code == 409 and late.json()["error"]["code"] == "EXPIRED"
    assert (await p.view(p.kc, oid))["allowedActions"] == []
    out = await p.c.offers.sweep()
    assert out.get("claimWindowsClosed") == 1
    d = await p.doc(oid)
    assert d["status"] == "cancelled" and d["agreement"]["cancelOutcome"] == "claim_window_elapsed"
    assert await p.funds() == 1000 and await p.held() == 0 and await p.earnings() == 0
    assert await p.integrity_ok()


async def test_the_contributor_may_dispute_funded_work_before_submitting(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    assert "dispute" in (await p.view(p.kc, oid))["allowedActions"]
    assert "dispute" not in (await p.view(p.fc, oid))["allowedActions"]
    founder = await p.fc.post(f"/offers/{oid}/dispute", {"reason": "not mine to dispute"})
    assert founder.status_code == 409
    r = await p.kc.post(f"/offers/{oid}/dispute", {"reason": "The scope changed after funding."})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "disputed"
    # A dispute freezes the Berry: the founder cannot cancel it away any more.
    assert (await p.fc.post(f"/offers/{oid}/cancel", {})).status_code == 409
    assert await p.held() == 300
    assert await p.integrity_ok()


async def test_a_contributor_cancel_before_submission_still_returns_the_berry(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    r = await p.kc.post(f"/offers/{oid}/cancel", {"reason": "cannot make it"})
    o = r.json()["data"]
    assert o["status"] == "cancelled" and o["cancelledBy"] == "contributor"
    assert o["claimDeadline"] is None
    assert await p.funds() == 1000 and await p.held() == 0


async def test_the_claim_window_length_comes_from_the_settings(
        make_app, api_client_factory, create_user, settings_factory):
    p = await offer_pair(make_app, api_client_factory, create_user,
                         settings=settings_factory(WORK_CANCEL_CLAIM_DAYS="3"))
    oid = await p.funded(300)
    o = (await p.fc.post(f"/offers/{oid}/cancel", {})).json()["data"]
    assert o["claimDeadline"] == iso(p.clock() + timedelta(days=3))


async def test_administrators_list_the_claim_windows_that_still_hold_berry(
        make_app, api_client_factory, create_user):
    """GET /admin/offers?status=cancellation_pending: founder-cancelled funded work whose Berry
    is still held for the contributor's claim window, with ``heldBerry`` and ``claimDeadline``."""
    p = await offer_pair(make_app, api_client_factory, create_user)
    pending = await p.funded(300)
    funded = await p.funded(200)
    await p.fc.post(f"/offers/{pending}/cancel", {"reason": "changed my mind"})
    await create_user("root@example.test", ["admin"], container_override=p.c)
    root = api_client_factory(p.app)
    assert (await root.login("root@example.test")).status_code == 200

    async def listed(status: str) -> list[dict]:
        r = await root.get("/admin/offers", params={"status": status})
        assert r.status_code == 200, r.text
        return documented(p.app, r)

    rows = await listed("cancellation_pending")
    assert [(o["id"], o["status"], o["heldBerry"]) for o in rows] == [
        (pending, "cancellation_pending", 300)]
    assert rows[0]["claimDeadline"] == iso(p.clock() + timedelta(days=7))
    assert rows[0]["cancelledBy"] == "founder" and rows[0]["cancelReason"] == "changed my mind"
    assert rows[0]["myRole"] == "admin" and rows[0]["allowedActions"] == []
    assert [o["id"] for o in await listed("funded")] == [funded]
    audit = await p.c.audit.list_recent(limit=20, action_prefix="admin.offers_listed")
    assert {(r.metadata["status"], r.metadata["results"]) for r in audit} == {
        ("cancellation_pending", 1), ("funded", 1)}
    # Accepting the cancellation returns the Berry: the offer leaves the list.
    assert (await p.kc.post(f"/offers/{pending}/accept-cancellation", {})).status_code == 200
    assert await listed("cancellation_pending") == []
    assert (await root.get("/admin/offers", params={"status": "cancelled"})).status_code == 422
    assert (await p.fc.get("/admin/offers",
                           params={"status": "cancellation_pending"})).status_code == 403
