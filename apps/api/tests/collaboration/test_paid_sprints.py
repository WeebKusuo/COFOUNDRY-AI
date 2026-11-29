"""Paid trial sprints (product rule: no unpaid trial work): terms validation, escrow funding at
activation in both approval orders, settlement on every way a sprint ends, dispute holds and
the administrator split. ``ledger.verify_integrity()`` must stay ok after every scenario."""

from __future__ import annotations

import asyncio

from cofoundry_api.collaboration.payments import PAID_ONLY_MESSAGE

from .fixture import DAY, SPRINT_BERRY


async def matched_ctx(cf):
    fx = await cf()
    return fx, await fx.matched()


async def admin_client(fx, create_user):
    fx.users["root"] = await create_user("root@demo.test", ["admin"], cohort_id="demo-v3.0")
    return await fx.as_("root")


async def escrow_holds(fx) -> int:
    return await fx.db["berry_journal"].count_documents({"kind": "escrow_hold"})


# ------------------------------------------------------------------ terms
async def test_sprint_terms_must_be_paid_in_whole_berry(cf):
    fx, m = await matched_ctx(cf)
    url = f"/matches/{m['match']['id']}/sprints"
    paid = fx.proposal()["compensation"]
    for comp, field in (
        ({"type": "unpaid"}, "body.compensation.type"),
        ({"type": "credit_reference", "benefitDescription": "A public reference on LinkedIn."},
         "body.compensation.type"),
        ({"type": "equity"}, "body.compensation.type"),
        ({**paid, "amountMinor": 200050}, "body.compensation.amountMinor"),
        ({**paid, "amountMinor": 0}, "body.compensation.amountMinor"),
        ({**paid, "amountMinor": 2000.5}, "body.compensation.amountMinor"),
    ):
        res = await fx.founder.post(url, fx.proposal(compensation=comp), idempotent=True)
        assert res.status_code == 422, (comp, res.text)
        assert field in res.json()["error"]["fieldErrors"], (comp, res.text)
    unpaid = await fx.founder.post(url, fx.proposal(compensation={"type": "unpaid"}), idempotent=True)
    assert unpaid.json()["error"]["fieldErrors"]["body.compensation.type"] == [PAID_ONLY_MESSAGE]
    s = await fx.propose(m["match"])
    assert s["payment"]["amountBerry"] == SPRINT_BERRY
    assert "held in escrow" in s["payment"]["notice"]
    patch = await fx.founder.patch(f"/sprints/{s['id']}", {
        "expectedVersion": 1, "changes": {"compensation": {"type": "unpaid"}}})
    assert patch.status_code == 422
    assert "body.changes.compensation.type" in patch.json()["error"]["fieldErrors"]
    raised = await fx.founder.patch(f"/sprints/{s['id']}", {
        "expectedVersion": 1, "changes": {"compensation": {**paid, "amountMinor": 250000}}})
    assert raised.status_code == 200, raised.text
    assert raised.json()["data"]["payment"]["amountBerry"] == 2500


async def test_a_legacy_unpaid_sprint_can_no_longer_be_sent(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.propose(m["match"])
    rec = await fx.c.sprint_store.find_by_id(s["id"])
    legacy = {**rec.terms, "compensation": {"type": "unpaid"}}
    assert await fx.c.sprint_store.replace(rec.model_copy(update={"terms": legacy}), rec.rev)
    res = await fx.send(fx.founder, {**s, "version": 1})
    assert res.status_code == 422
    assert PAID_ONLY_MESSAGE in res.json()["error"]["fieldErrors"]["compensation.type"]
    view = await fx.get_sprint(fx.founder, s["id"])
    assert view["payment"] == {**view["payment"], "amountBerry": 0, "status": "not_funded"}


# ------------------------------------------------------------------ funding
async def test_contributor_approving_last_needs_the_founder_to_have_funded(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    sent = (await fx.send(fx.founder, await fx.propose(m["match"]))).json()["data"]
    assert sent["payment"]["fundsAvailable"] is False  # the founder sees they must top up
    res = await fx.approve(asha, sent)
    assert res.status_code == 409 and res.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    assert "founder" in res.json()["error"]["message"]
    view = await fx.get_sprint(asha, sent["id"])
    assert view["status"] == "awaiting_approval"
    assert [a["role"] for a in view["approvals"]] == ["founder"]  # nothing lost or recorded
    assert view["payment"]["status"] == "not_funded"
    assert "approve" in view["allowedActions"]
    await fx.fund("founder", SPRINT_BERRY - 1)
    assert (await fx.approve(asha, sent)).status_code == 409  # 1 Berry short is still short
    assert await fx.funds("founder") == SPRINT_BERRY - 1
    await fx.fund("founder", 1)
    ok = await fx.approve(asha, sent)
    assert ok.status_code == 200, ok.text
    d = ok.json()["data"]
    assert d["status"] == "active" and d["payment"]["status"] == "held"
    assert await fx.funds("founder") == 0
    assert await escrow_holds(fx) == 1
    assert await fx.integrity_ok()


async def test_founder_approving_last_cannot_approve_without_berry(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.propose(m["match"], by=asha)
    sent = (await fx.send(asha, s)).json()["data"]
    res = await fx.approve(fx.founder, sent)
    assert res.status_code == 409 and res.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    assert "Add Berry" in res.json()["error"]["message"]
    view = await fx.get_sprint(fx.founder, sent["id"])
    # The contributor's approval (recorded at send) is kept; the founder's was not recorded.
    assert view["status"] == "awaiting_approval"
    assert [a["role"] for a in view["approvals"]] == ["candidate"]
    assert "sprint.approved" not in await fx.audit_actions()
    await fx.fund("founder", 5000)
    ok = await fx.approve(fx.founder, sent)
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["status"] == "active"
    assert await fx.funds("founder") == 5000 - SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_two_racing_approvals_never_hold_twice(cf):
    fx, m = await matched_ctx(cf)
    await fx.fund("founder", 3 * SPRINT_BERRY)
    sent = (await fx.send(fx.founder, await fx.propose(m["match"]))).json()["data"]
    other = await fx.as_("asha")
    results = await asyncio.gather(*(fx.approve(cl, sent) for cl in (m["candidate"], other,
                                                                     m["candidate"])))
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    assert all(r.json()["data"]["status"] == "active" for r in results)
    assert await escrow_holds(fx) == 1
    assert await fx.db["berry_escrows"].count_documents({}) == 1
    assert await fx.funds("founder") == 2 * SPRINT_BERRY
    view = await fx.get_sprint(fx.founder, sent["id"])
    assert len(view["approvals"]) == 2
    assert await fx.integrity_ok()


# ------------------------------------------------------------------ settlement
async def test_ending_the_match_before_submission_returns_after_submission_releases(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    assert (await fx.submit(m["candidate"], s)).status_code == 200
    end = await fx.founder.post(f"/matches/{m['match']['id']}/end", {"reason": "Moving on"},
                                idempotent=True)
    assert end.status_code == 200
    d = await fx.get_sprint(m["candidate"], s["id"])
    assert d["status"] == "cancelled" and d["terminalReason"] == "match_ended"
    assert d["payment"]["status"] == "released"
    assert await fx.earnings("asha") == SPRINT_BERRY
    assert any("released to the contributor" in e["event"] for e in d["timeline"])
    assert await fx.integrity_ok()


async def test_ending_the_match_while_active_returns_the_berry(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    await m["candidate"].post(f"/matches/{m['match']['id']}/end", {"reason": "Not a fit"},
                              idempotent=True)
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["payment"]["status"] == "returned"
    assert await fx.funds("founder") == SPRINT_BERRY and await fx.earnings("asha") == 0
    assert await fx.integrity_ok()


async def test_a_founder_block_before_submission_keeps_the_berry_for_the_claim_window(cf):
    """M7: the founder's block of a started sprint no longer refunds the founder at once; the
    Berry stays held for the claim window and returns only when nobody claimed."""
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    blk = await fx.founder.post("/blocks", {"targetUserId": fx.users["asha"].id}, idempotent=True)
    assert blk.status_code == 201
    d = await fx.get_sprint(m["candidate"], s["id"])
    assert d["terminalReason"] == "unavailable" and d["payment"]["status"] == "held"
    assert d["payment"]["claimState"] == "open" and d["payment"]["claimDeadline"]
    assert "claim_payment" in d["allowedActions"]
    assert not any("block" in e["event"].lower() for e in d["timeline"])
    assert await fx.funds("founder") == 0
    await fx.later(7 * DAY)
    await fx.c.sprints.sweep()
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["payment"]["status"] == "returned" and d["payment"]["claimState"] == "returned"
    assert await fx.funds("founder") == SPRINT_BERRY and await fx.earnings("asha") == 0
    assert await fx.integrity_ok()


async def test_a_contributor_block_before_submission_returns_the_berry(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    blk = await m["candidate"].post("/blocks", {"targetUserId": fx.users["founder"].id},
                                    idempotent=True)
    assert blk.status_code == 201
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["terminalReason"] == "unavailable" and d["payment"]["status"] == "returned"
    assert d["payment"]["claimState"] is None
    assert await fx.funds("founder") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_a_block_after_submission_pays_the_contributor(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    await fx.submit(m["candidate"], s)
    await fx.founder.post("/blocks", {"targetUserId": fx.users["asha"].id}, idempotent=True)
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["payment"]["status"] == "released"
    assert "blocked" not in str(d).lower()
    assert await fx.earnings("asha") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_an_open_sprint_dispute_keeps_the_berry_held_until_an_admin_splits_it(cf, create_user):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    await fx.submit(asha, s)
    dispute = await fx.founder.post("/reports", {
        "targetType": "sprint", "targetId": s["id"], "category": "sprint_dispute",
        "text": "The submission does not contain the agreed endpoint.",
    }, idempotent=True)
    assert dispute.status_code == 201, dispute.text
    root = await admin_client(fx, create_user)
    # Still running: an administrator cannot settle yet.
    early = await root.post(f"/admin/sprints/{s['id']}/resolve",
                            {"releaseBerry": 1000, "resolution": "Too early to decide."})
    assert early.status_code == 409
    await fx.later(7 * DAY)
    assert await fx.c.sprints.sweep() == 1
    d = await fx.get_sprint(asha, s["id"])
    assert d["terminalReason"] == "review_timeout"
    assert d["payment"]["status"] == "held" and d["payment"]["settledAt"] is None
    assert await fx.earnings("asha") == 0 and await fx.funds("founder") == 0
    # The administrator can find the held sprint and inspect it before settling.
    held = (await root.get("/admin/sprints")).json()["data"]
    assert [h["id"] for h in held] == [s["id"]]
    assert held[0]["ended"] is True and held[0]["payment"]["status"] == "held"
    assert held[0]["payment"]["amountBerry"] == SPRINT_BERRY
    assert held[0]["payment"]["fundsAvailable"] is None  # never a balance for non-founders
    detail = (await root.get(f"/admin/sprints/{s['id']}")).json()["data"]
    assert detail["id"] == s["id"] and detail["payment"]["status"] == "held"
    assert detail["submittedAt"] is not None and detail["founder"]["id"] != detail["contributor"]["id"]
    # Participants and moderators cannot use the administrator routes.
    for client in (fx.founder, asha, await fx.as_("moderator")):
        assert (await client.get("/admin/sprints")).status_code == 403
        r = await client.post(f"/admin/sprints/{s['id']}/resolve",
                              {"releaseBerry": 1, "resolution": "Not allowed here."})
        assert r.status_code == 403
    too_much = await root.post(f"/admin/sprints/{s['id']}/resolve",
                               {"releaseBerry": SPRINT_BERRY + 1, "resolution": "Too much Berry."})
    assert too_much.status_code == 422
    res = await root.post(f"/admin/sprints/{s['id']}/resolve",
                          {"releaseBerry": 1200, "resolution": "Most criteria were delivered."})
    assert res.status_code == 200, res.text
    assert res.json()["data"]["payment"]["status"] == "split"
    assert await fx.earnings("asha") == 1200 and await fx.funds("founder") == 800
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["payment"]["status"] == "split"
    assert d["payment"]["releasedBerry"] == 1200 and d["payment"]["returnedBerry"] == 800
    assert d["payment"]["resolution"] == "Most criteria were delivered."
    again = await root.post(f"/admin/sprints/{s['id']}/resolve",
                            {"releaseBerry": 0, "resolution": "A second settlement."})
    assert again.status_code == 409
    actions = await fx.audit_actions()
    assert "admin.sprint_payment_resolved" in actions and "berry.escrow_split" in actions
    assert await fx.integrity_ok()


async def test_a_resolved_dispute_no_longer_holds_the_berry(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    await fx.submit(asha, s)
    dispute = (await asha.post("/reports", {
        "targetType": "sprint", "targetId": s["id"], "category": "sprint_dispute",
        "text": "The founder asked for work outside the agreed scope.",
    }, idempotent=True)).json()["data"]
    mod = await fx.as_("moderator")
    await mod.post(f"/admin/cases/{dispute['id']}/claim", {})
    ctx = (await mod.get(f"/admin/cases/{dispute['id']}/context")).json()["data"]
    assert {"label": "Payment", "value": f"{SPRINT_BERRY} Berry — held"} in ctx["evidence"]
    await mod.post(f"/admin/cases/{dispute['id']}/resolve", {
        "decision": "dismissed", "resolutionText": "Within scope.", "quarantineReport": False,
        "suspendTarget": False,
    }, idempotent=True)
    await fx.later(7 * DAY)
    await fx.c.sprints.sweep()
    assert (await fx.get_sprint(asha, s["id"]))["payment"]["status"] == "released"
    assert await fx.earnings("asha") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_suspending_the_founder_after_submission_pays_the_contributor(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    await fx.submit(asha, s)
    case = (await asha.post("/reports", {
        "targetType": "user", "targetId": fx.users["founder"].id,
        "category": "harassment_or_abuse", "text": "Abusive messages after the submission.",
    }, idempotent=True)).json()["data"]
    mod = await fx.as_("moderator")
    await mod.post(f"/admin/cases/{case['id']}/claim", {})
    res = await mod.post(f"/admin/cases/{case['id']}/resolve", {
        "decision": "resolved", "resolutionText": "Confirmed.", "quarantineReport": False,
        "suspendTarget": True,
    }, idempotent=True)
    assert res.status_code == 200, res.text
    d = await fx.get_sprint(asha, s["id"])
    assert d["terminalReason"] == "unavailable" and d["payment"]["status"] == "released"
    assert await fx.earnings("asha") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_suspending_the_contributor_keeps_delivered_work_berry_for_an_admin(cf, create_user):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    await fx.submit(asha, s)
    root = await admin_client(fx, create_user)
    res = await root.post(f"/admin/users/{fx.users['asha'].id}/suspend",
                          {"reason": "Fraudulent submission"})
    assert res.status_code == 200, res.text
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["status"] == "cancelled" and d["payment"]["status"] == "held"
    assert await fx.earnings("asha") == 0
    actions = await fx.audit_actions()
    assert "user.suspended" in actions and "admin.user_suspended" in actions
    out = await root.post(f"/admin/sprints/{s['id']}/resolve",
                          {"releaseBerry": 0, "resolution": "Submission was not genuine."})
    assert out.status_code == 200
    assert await fx.funds("founder") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_admin_suspension_of_the_contributor_before_submission_returns(cf, create_user):
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    root = await admin_client(fx, create_user)
    assert (await root.post(f"/admin/users/{fx.users['asha'].id}/suspend",
                            {"reason": "Policy violation"})).status_code == 200
    assert (await fx.c.identity.find_user_by_id(fx.users["asha"].id)).status == "suspended"
    mv = (await fx.founder.get(f"/matches/{m['match']['id']}")).json()["data"]
    assert mv["status"] == "ended" and mv["endReason"] == "unavailable"
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["payment"]["status"] == "returned"
    assert await fx.funds("founder") == SPRINT_BERRY
    assert await fx.integrity_ok()
