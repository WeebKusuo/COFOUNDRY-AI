"""M8: blocks and suspensions apply to offers exactly like trial sprints.

A block (either direction) or a suspension settles every open offer between the pair in the
block's transaction; accept, counter, fund, submit and complete re-check blocks and account
status, so nobody moves Berry for or to a blocked or suspended person."""

from __future__ import annotations

import json

from cofoundry_api.core.models import new_id
from cofoundry_api.safety.blocks import BlockRecord
from cofoundry_api.shared import UNAVAILABLE_NOTICE

from .support import offer_pair


async def statuses(p, *oids: str) -> list[str]:
    return [(await p.doc(o))["status"] for o in oids]


async def test_a_founder_block_settles_every_open_offer_between_the_pair(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=2000)
    negotiating = await p.create(100)
    agreed = await p.create(5000)  # more than the wallet: accepted but not funded
    await p.kc.post(f"/offers/{agreed}/respond", {"action": "accept", "expectedRound": 1})
    funded = await p.funded(300)
    submitted = await p.submitted(400)
    assert await p.held() == 700
    p.c.email.sent.clear()
    r = await p.fc.post("/blocks", {"targetUserId": p.k.id}, idempotent=True)
    assert r.status_code == 201, r.text
    assert await statuses(p, negotiating, agreed, funded, submitted) == [
        "cancelled", "cancelled", "cancellation_pending", "completed"]
    # Delivered work is paid; started work stays held for the contributor's claim.
    assert await p.earnings() == 400 and await p.held() == 300
    k = await p.view(p.kc, funded)
    assert k["allowedActions"] == ["accept_cancellation", "dispute"] and k["claimDeadline"]
    assert k["closedReason"] == "unavailable" and k["cancelledBy"] is None
    for oid in (negotiating, agreed, funded, submitted):
        for client in (p.fc, p.kc):
            v = await p.view(client, oid)
            assert "blocked" not in json.dumps(v).lower()
    # The blocked contributor is told about the claim window and the payment, never the block.
    mails = p.emails_to(p.k)
    assert {m.kind for m in mails} == {"offer_cancellation_pending", "offer_paid"}
    assert not any("block" in (m.subject + m.text).lower() for m in mails)
    # The contributor's claim is still possible after the block.
    claim = await p.kc.post(f"/offers/{funded}/dispute", {"reason": "Most of it was done."})
    assert claim.status_code == 200 and claim.json()["data"]["status"] == "disputed"
    # No new offers across the block.
    assert (await p.fc.post("/offers", {"contributorUserId": p.k.id, "title": "Again",
                                        "description": "Another piece of paid work.",
                                        "deliverables": ["One"], "amountBerry": 50},
                            idempotent=True)).status_code == 404
    assert await p.integrity_ok()


async def test_a_contributor_block_returns_started_work_and_holds_delivered_work(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=2000)
    negotiating = await p.create(100)
    funded = await p.funded(300)
    submitted = await p.submitted(400)
    r = await p.kc.post("/blocks", {"targetUserId": p.f.id}, idempotent=True)
    assert r.status_code == 201, r.text
    assert await statuses(p, negotiating, funded, submitted) == [
        "cancelled", "cancelled", "disputed"]
    # Started work goes back to the founder; delivered work waits for an administrator.
    assert await p.funds() == 2000 - 400 and await p.held() == 400 and await p.earnings() == 0
    held = await p.view(p.fc, submitted)
    assert held["disputedBy"] == "system" and held["allowedActions"] == []
    assert (await p.doc(submitted))["agreement"]["holdCause"] == "blocked"
    admin = await create_user("root@example.test", ["admin"], container_override=p.c)
    await p.c.offers.resolve(admin, submitted, release=400, resolution="The work was delivered.")
    assert await p.earnings() == 400
    assert await p.integrity_ok()


async def test_forward_actions_re_check_blocks(make_app, api_client_factory, create_user):
    """A block that exists without its cascade (older data) still stops every forward step."""
    p = await offer_pair(make_app, api_client_factory, create_user, berry=2000)
    open_offer = await p.create(100)
    agreed = await p.create(5000)
    await p.kc.post(f"/offers/{agreed}/respond", {"action": "accept", "expectedRound": 1})
    funded = await p.funded(300)
    submitted = await p.submitted(400)
    await p.c.block_store.insert(BlockRecord(id=new_id(), blocker_user_id=p.f.id,
                                             blocked_user_id=p.k.id, created_at=p.clock()))
    for client, path, body in (
        (p.kc, f"/offers/{open_offer}/respond", {"action": "accept", "expectedRound": 1}),
        (p.kc, f"/offers/{open_offer}/respond",
         {"action": "counter", "expectedRound": 1, "amountBerry": 150}),
        (p.fc, f"/offers/{agreed}/fund", {}),
        (p.kc, f"/offers/{funded}/submit", {"note": "done"}),
        (p.fc, f"/offers/{submitted}/complete", {}),
    ):
        r = await client.post(path, body)
        assert r.status_code == 409, (path, r.text)
        assert r.json()["error"]["message"] == UNAVAILABLE_NOTICE
    # Views no longer offer the forward steps; leaving is still possible.
    assert (await p.view(p.kc, open_offer))["allowedActions"] == ["reject"]
    assert (await p.view(p.kc, open_offer))["canCounter"] is False
    assert (await p.view(p.fc, agreed))["allowedActions"] == ["cancel"]
    assert (await p.view(p.kc, funded))["allowedActions"] == ["cancel", "dispute"]
    declined = await p.kc.post(f"/offers/{open_offer}/respond", {"action": "reject",
                                                                 "expectedRound": 1})
    assert declined.status_code == 200
    assert await p.held() == 700 and await p.earnings() == 0
    assert await p.integrity_ok()


async def test_suspending_the_founder_settles_their_offers(make_app, api_client_factory,
                                                          create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=2000)
    negotiating = await p.create(100)
    funded = await p.funded(300)
    submitted = await p.submitted(400)
    await p.c.safety.suspend_user_cascade(p.f.id, actor_id=None)
    assert await statuses(p, negotiating, funded, submitted) == [
        "cancelled", "cancellation_pending", "completed"]
    assert await p.earnings() == 400 and await p.held() == 300
    assert (await p.view(p.kc, negotiating))["closedReason"] == "unavailable"
    assert "offer.cancelled" in await p.audit_actions()
    assert await p.integrity_ok()


async def test_nobody_accepts_or_is_paid_by_a_suspended_founder(make_app, api_client_factory,
                                                                create_user):
    """The audit probe: the contributor accepted a suspended founder's offer (200 funded)."""
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.create(300)
    await p.c.identity.suspend_user(p.f.id)  # suspension without the cascade (older data)
    r = await p.kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
    assert r.status_code == 409 and r.json()["error"]["message"] == UNAVAILABLE_NOTICE
    assert (await p.doc(oid))["status"] == "awaiting_contributor"
    assert await p.held() == 0 and await p.funds() == 1000


async def test_suspending_the_contributor_returns_started_work_and_holds_delivered_work(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=2000)
    negotiating = await p.create(100)
    funded = await p.funded(300)
    pending = await p.funded(200)
    await p.fc.post(f"/offers/{pending}/cancel", {})  # claim window running
    submitted = await p.submitted(400)
    await p.c.safety.suspend_user_cascade(p.k.id, actor_id=None)
    assert await statuses(p, negotiating, funded, pending, submitted) == [
        "cancelled", "cancelled", "cancelled", "disputed"]
    # Nobody can claim any more: started work goes back; delivered work waits for an admin.
    assert await p.funds() == 2000 - 400 and await p.held() == 400 and await p.earnings() == 0
    assert (await p.doc(submitted))["agreement"]["disputedBy"] == "system"
    assert await p.integrity_ok()


async def test_auto_release_never_pays_a_suspended_contributor(make_app, api_client_factory,
                                                               create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.submitted(300)
    await p.c.identity.suspend_user(p.k.id)  # without the cascade
    p.clock.advance(days=15)
    out = await p.c.offers.sweep()
    assert out.get("heldForReview") == 1 and "autoReleased" not in out
    d = await p.doc(oid)
    assert d["status"] == "disputed" and d["agreement"]["holdCause"] == "account_suspended"
    assert await p.earnings() == 0 and await p.held() == 300
    assert await p.integrity_ok()


async def test_a_contributor_known_only_from_an_offer_can_block_the_founder(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, relationship="match")
    oid = await p.create(100)
    # The relationship the offer was based on is gone (e.g. a recommendation expired).
    await p.c.mongo.db["matches"].delete_many({})
    r = await p.kc.post("/blocks", {"targetUserId": p.f.id}, idempotent=True)
    assert r.status_code == 201, r.text
    assert (await p.doc(oid))["status"] == "cancelled"
