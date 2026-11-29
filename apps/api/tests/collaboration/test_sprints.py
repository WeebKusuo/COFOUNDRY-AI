"""Port of apps/server/test/collaboration.sprints.test.ts (Phases 12-13 trial sprints).

Trial sprints are paid now (no unpaid trial work): every sprint that becomes active is funded
from the founder's wallet (``fx.active`` tops it up first), and the TS cases that used unpaid or
credit/reference sprint terms expect the 422 and have paid equivalents for their other
assertions."""

from __future__ import annotations

import asyncio
import re

from cofoundry_api.core.models import iso

from .fixture import DAY, SPRINT_BERRY

PAID_LOWER = {"type": "paid", "amountMinor": 100000, "currency": "INR", "payer": "founder",
              "paymentDueDays": 7, "methodNote": "UPI"}


async def matched_ctx(cf):
    fx = await cf()
    return fx, await fx.matched()


async def set_brief_terms(fx, match_id: str, compensation: dict) -> None:
    rec = await fx.c.match_store.find_by_id(match_id)
    snap = {**rec.terms_snapshot, "compensation": compensation}
    assert await fx.c.match_store.replace(rec.model_copy(update={"terms_snapshot": snap}), rec.rev)


# ------------------------------------------------------------------ Phase 12
async def test_founder_proposes_sends_candidate_approves_sprint_becomes_active(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    await fx.fund("founder", SPRINT_BERRY)
    s = await fx.propose(m["match"])
    assert s["status"] == "proposed" and s["version"] == 1 and s["proposerRole"] == "founder"
    assert s["approvals"] == [] and s["allowedActions"] == ["edit", "send", "cancel"]
    assert re.fullmatch(r"[a-f0-9]{64}", s["termsHash"])
    assert len(s["terms"]["criteria"]) == 2
    assert s["terms"]["ipPolicyVersion"] == "creator-owned-v3.0"
    assert s["payment"]["status"] == "not_funded" and s["payment"]["amountBerry"] == SPRINT_BERRY
    assert s["payment"]["fundsAvailable"] is True
    for_candidate = await fx.get_sprint(asha, s["id"])
    assert for_candidate["allowedActions"] == ["cancel"]
    assert for_candidate["payment"]["fundsAvailable"] is None  # never the founder's balance
    assert (await fx.approve(asha, s)).status_code == 409
    rej = await asha.post(f"/sprints/{s['id']}/reject", {"expectedVersion": 1, "reason": "No"},
                          idempotent=True)
    assert rej.status_code == 409

    sent = (await fx.send(fx.founder, s)).json()["data"]
    assert sent["status"] == "awaiting_approval"
    assert [(a["role"], a["version"]) for a in sent["approvals"]] == [("founder", 1)]
    assert (await fx.approve(fx.founder, sent)).status_code == 403
    active = (await fx.approve(asha, sent)).json()["data"]
    assert active["status"] == "active" and active["startedAt"] is not None
    assert [(a["role"], a["version"], a["termsHash"]) for a in active["approvals"]] == [
        ("founder", 1, s["termsHash"]), ("candidate", 1, s["termsHash"])]
    # Paid sprint: the founder's Berry is held as it starts.
    assert active["payment"]["status"] == "held" and active["payment"]["heldAt"] is not None
    assert await fx.funds("founder") == 0
    again = (await fx.approve(asha, sent)).json()["data"]
    assert len(again["approvals"]) == 2
    assert await fx.funds("founder") == 0
    events = await fx.audit_actions()
    for e in ("sprint.created", "sprint.sent", "sprint.approved", "berry.escrow_held"):
        assert e in events
    assert await fx.integrity_ok()


async def test_changing_terms_invalidates_earlier_approvals_spr01(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    await fx.fund("founder", SPRINT_BERRY)
    v1 = (await fx.send(fx.founder, await fx.propose(m["match"]))).json()["data"]
    patched = await fx.founder.patch(f"/sprints/{v1['id']}",
                                     {"expectedVersion": 1, "changes": {"expectedHours": 8}})
    assert patched.status_code == 200, patched.text
    v2 = patched.json()["data"]
    assert v2["version"] == 2 and v2["status"] == "proposed" and v2["approvals"] == []
    assert v2["termsHash"] != v1["termsHash"]
    assert [h["version"] for h in v2["history"]] == [1, 2]
    assert [c["id"] for c in v2["terms"]["criteria"]] == [c["id"] for c in v1["terms"]["criteria"]]
    assert (await fx.approve(asha, v1)).status_code == 409
    stale = await fx.founder.patch(f"/sprints/{v1['id']}",
                                   {"expectedVersion": 1, "changes": {"title": "x"}})
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
    v2sent = (await fx.send(fx.founder, v2)).json()["data"]
    wrong = await fx.approve(asha, {**v2sent, "termsHash": v1["termsHash"]})
    assert wrong.json()["error"]["code"] == "VERSION_CONFLICT"
    ok = (await fx.approve(asha, v2sent)).json()["data"]
    assert ok["status"] == "active" and ok["version"] == 2


async def test_rejects_out_of_policy_terms_spr02(cf):
    fx, m = await matched_ctx(cf)

    async def bad(**over):
        res = await fx.founder.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(**over),
                                    idempotent=True)
        assert res.status_code == 422, (over, res.text)
        return set(res.json()["error"]["fieldErrors"])

    assert "expectedHours" in await bad(expectedHours=11)
    assert "expectedHours" in await bad(expectedHours=0)
    assert "expectedHours" in await bad(expectedHours=5.5)
    past = iso(fx.clock().replace() - DAY / 86400)
    assert "deadline" in await bad(deadline=past)
    assert "deadline" in await bad(deadline=iso(fx.clock() + 15 * DAY))
    assert "body.deadline" in await bad(deadline="2026-13-01T00:00:00Z")
    assert "body.deadline" in await bad(deadline="2026-01-01T00:00")  # no offset
    assert "compensation.amountMinor" in await bad(compensation=PAID_LOWER)
    later = {**PAID_LOWER, "amountMinor": 200000, "paymentDueDays": 14}
    assert "compensation.paymentDueDays" in await bad(compensation=later)
    # Paid sprints only (was compensation.type in the service; now the route rejects it).
    assert "body.compensation.type" in await bad(compensation={"type": "unpaid"})
    assert "deliverables" in await bad(deliverables=[])
    assert "scope" in await bad(scope="too short")
    better = await fx.founder.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(
        compensation={**PAID_LOWER, "amountMinor": 300000,
                      "methodNote": "External bank/UPI transfer agreed directly."}),
        idempotent=True)
    assert better.status_code == 201


async def test_unpaid_and_credit_terms_are_rejected_paid_terms_need_no_acknowledgement(cf):
    """Was: non-monetary terms need an explicit acknowledgement. Trial sprints are paid now:
    even on an unpaid brief, unpaid or credit/reference sprint terms are 422, a paid sprint is
    an allowed improvement and ``acknowledgeUnpaid: true`` is refused."""
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    await set_brief_terms(fx, m["match"]["id"], {"type": "unpaid"})
    for comp in ({"type": "unpaid"},
                 {"type": "credit_reference",
                  "benefitDescription": "A public reference on LinkedIn."}):
        res = await fx.founder.post(f"/matches/{m['match']['id']}/sprints",
                                    fx.proposal(compensation=comp), idempotent=True)
        assert res.status_code == 422
        assert res.json()["error"]["fieldErrors"]["body.compensation.type"] == [
            "Trial sprints are paid: offer an amount in Berry."]
    s = await fx.propose(m["match"])
    ack = await fx.send(fx.founder, s, acknowledgeUnpaid=True)
    assert ack.status_code == 422 and "acknowledgeUnpaid" in ack.json()["error"]["fieldErrors"]
    sent = await fx.send(fx.founder, s, acknowledgeUnpaid=False)
    assert sent.status_code == 200, sent.text
    sent = sent.json()["data"]
    await fx.fund("founder", SPRINT_BERRY)
    assert (await fx.approve(asha, sent, acknowledgeUnpaid=True)).status_code == 422
    assert (await fx.approve(asha, sent)).json()["data"]["status"] == "active"


async def test_a_candidate_may_propose_founder_approves_one_sprint_terms_immutable(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    await fx.fund("founder", SPRINT_BERRY)
    s = await fx.propose(m["match"], by=asha)
    assert s["proposerRole"] == "candidate"
    assert (await fx.founder.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(),
                                  idempotent=True)).status_code == 409
    sent = (await fx.send(asha, s)).json()["data"]
    act = (await fx.approve(fx.founder, sent)).json()["data"]
    assert act["status"] == "active"
    edit = await asha.patch(f"/sprints/{s['id']}",
                            {"expectedVersion": act["version"], "changes": {"title": "New"}})
    assert edit.status_code == 409
    mv = (await fx.founder.get(f"/matches/{m['match']['id']}")).json()["data"]
    assert mv["sprint"]["status"] == "active"


async def test_rejection_is_terminal_and_ends_the_match_spr04(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    sent = (await fx.send(fx.founder, await fx.propose(m["match"]))).json()["data"]
    rej = await asha.post(f"/sprints/{sent['id']}/reject",
                          {"expectedVersion": 1, "reason": "Scope too big"}, idempotent=True)
    d = rej.json()["data"]
    assert d["status"] == "rejected" and d["terminalReason"] == "rejected"
    assert d["allowedActions"] == [] and d["payment"]["status"] == "not_funded"
    mv = (await asha.get(f"/matches/{m['match']['id']}")).json()["data"]
    assert mv["status"] == "ended" and mv["endReason"] == "sprint_rejected"
    assert (await fx.send(fx.founder, sent)).status_code == 409
    assert (await fx.founder.post(f"/sprints/{sent['id']}/cancel", {"reason": "x"},
                                  idempotent=True)).status_code == 409
    assert (await fx.founder.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(),
                                  idempotent=True)).status_code == 409


async def test_either_participant_cancels_the_match_ends_history_kept(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.active(m)
    res = await fx.founder.post(f"/sprints/{s['id']}/cancel", {"reason": "Priorities changed"},
                                idempotent=True)
    d = res.json()["data"]
    assert d["status"] == "cancelled" and d["terminalReason"] == "participant_cancelled"
    assert d["terminalNote"] == "Priorities changed"
    assert len(d["approvals"]) == 2  # the agreement record remains
    assert (await m["candidate"].get(f"/matches/{m['match']['id']}")).json()["data"][
        "endReason"] == "sprint_cancelled"
    # Cancelled by the FOUNDER after the work started (M7): the Berry is not returned at once;
    # it stays held for the contributor's claim window (tests/collaboration/
    # test_sprint_claim_window.py covers the claim and the return).
    assert d["payment"]["status"] == "held" and d["payment"]["claimState"] == "open"
    assert await fx.funds("founder") == 0 and await fx.earnings("asha") == 0
    assert await fx.integrity_ok()


async def test_a_proposal_whose_deadline_passes_before_activation_is_cancelled(cf):
    fx, m = await matched_ctx(cf)
    s = (await fx.send(fx.founder, await fx.propose(m["match"]))).json()["data"]
    await fx.later(8 * DAY)
    asha = m["candidate"]
    res = await fx.approve(asha, s)
    assert res.status_code == 409 and res.json()["error"]["code"] == "EXPIRED"
    d = await fx.get_sprint(asha, s["id"])
    assert d["status"] == "cancelled" and d["terminalReason"] == "proposal_expired"
    assert d["payment"]["status"] == "not_funded"
    assert (await asha.get(f"/matches/{m['match']['id']}")).json()["data"]["status"] == "ended"


async def test_only_participants_can_read_or_act_on_a_sprint(cf):
    fx, m = await matched_ctx(cf)
    s = await fx.propose(m["match"])
    dev = await fx.as_("dev")
    assert (await dev.get(f"/sprints/{s['id']}")).status_code == 404
    assert (await fx.approve(dev, s)).status_code == 404
    assert (await dev.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(),
                           idempotent=True)).status_code == 404


# ------------------------------------------------------------------ Phase 13
async def test_submit_review_acknowledge_completes_and_pays_the_contributor(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    sub = await asha.post(f"/sprints/{s['id']}/submit", {
        "url": "https://github.com/asha/payouts-webhook/pull/1", "note": "See README",
        "sharePermissionAcknowledged": True,
    }, idempotent=True)
    assert sub.status_code == 200, sub.text
    d = sub.json()["data"]
    assert d["status"] == "submitted"
    assert d["submission"]["url"] == "https://github.com/asha/payouts-webhook/pull/1"
    assert d["submission"]["note"] == "See README"
    c1, c2 = s["terms"]["criteria"]
    review = await fx.founder.post(f"/sprints/{s['id']}/review", {
        "criteriaResults": [
            {"criterionId": c1["id"], "outcome": "met", "reason": "Duplicate test passes"},
            {"criterionId": c2["id"], "outcome": "partially_met", "reason": "Retry case missing"},
        ],
        "summary": "Good work overall.",
    }, idempotent=True)
    assert review.status_code == 200, review.text
    rv = review.json()["data"]["review"]
    assert rv["version"] == 1 and rv["overallOutcome"] == "partially_met"
    ack1 = await asha.post(f"/sprints/{s['id']}/acknowledge", {
        "reviewVersion": 1, "disagreementNote": "The retry test is in tests/retry.test.ts"},
        idempotent=True)
    assert ack1.json()["data"]["status"] == "reviewed"
    dup = await asha.post(f"/sprints/{s['id']}/acknowledge", {"reviewVersion": 1}, idempotent=True)
    assert len(dup.json()["data"]["acknowledgements"]) == 1
    assert await fx.earnings("asha") == 0  # nothing paid before completion
    ack2 = await fx.founder.post(f"/sprints/{s['id']}/acknowledge", {"reviewVersion": 1},
                                 idempotent=True)
    d = ack2.json()["data"]
    assert d["status"] == "completed" and d["terminalReason"] == "completed"
    assert d["allowedActions"] == []
    # Completion releases the held Berry to the contributor's earnings.
    assert d["payment"]["status"] == "released" and d["payment"]["releasedBerry"] == SPRINT_BERRY
    assert d["payment"]["settledAt"] is not None
    assert await fx.earnings("asha") == SPRINT_BERRY and await fx.funds("founder") == 0
    assert (await asha.get(f"/matches/{m['match']['id']}")).json()["data"]["status"] == "completed"
    brief = (await asha.get(f"/startups/{fx.brief_id}")).json()["data"]
    assert brief["preview"]["founder"]["completedSprintCount"] == 1
    assert await fx.integrity_ok()


async def test_validates_the_deliverable_link_safely(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    for url in ("http://example.com/x", "https://user:pass@example.com/x", "https://localhost/x",
                "https://127.0.0.1/x", "https://example.com/x#frag", "https://example.com:8443/x",
                "javascript:alert(1)", "https://printer.local/x"):
        res = await asha.post(f"/sprints/{s['id']}/submit",
                              {"url": url, "sharePermissionAcknowledged": True}, idempotent=True)
        assert res.status_code == 422, url
    no_attest = await asha.post(f"/sprints/{s['id']}/submit", {"url": "https://example.com/a"},
                                idempotent=True)
    assert no_attest.status_code == 422


async def test_only_the_contributor_submits_once_founder_reviews_once_spr03(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    url = {"url": "https://example.com/work", "sharePermissionAcknowledged": True}
    assert (await fx.founder.post(f"/sprints/{s['id']}/submit", url,
                                  idempotent=True)).status_code == 403
    assert (await asha.post(f"/sprints/{s['id']}/submit", url, idempotent=True)).status_code == 200
    again = await asha.post(f"/sprints/{s['id']}/submit", url, idempotent=True)
    assert again.json()["data"]["status"] == "submitted"
    other = await asha.post(f"/sprints/{s['id']}/submit", {**url, "url": "https://example.com/v2"},
                            idempotent=True)
    assert other.status_code == 409
    c1, c2 = s["terms"]["criteria"]

    async def rev(results):
        return await fx.founder.post(f"/sprints/{s['id']}/review", {"criteriaResults": results},
                                     idempotent=True)

    by_candidate = await asha.post(f"/sprints/{s['id']}/review", {"criteriaResults": [
        {"criterionId": c1["id"], "outcome": "met", "reason": "x"}]}, idempotent=True)
    assert by_candidate.status_code == 403
    ok1 = {"criterionId": c1["id"], "outcome": "met", "reason": "ok"}
    assert (await rev([ok1])).status_code == 422
    assert (await rev([ok1, ok1])).status_code == 422
    assert (await rev([ok1, {"criterionId": "c_unknown", "outcome": "met",
                             "reason": "ok"}])).status_code == 422
    all_ = [ok1, {"criterionId": c2["id"], "outcome": "met", "reason": "ok"}]
    assert (await rev(all_)).json()["data"]["review"]["overallOutcome"] == "met"
    assert (await rev(all_)).status_code == 409  # one immutable review
    assert (await asha.post(f"/sprints/{s['id']}/acknowledge", {"reviewVersion": 2},
                            idempotent=True)).status_code == 409


async def test_a_missed_deadline_cancels_the_sprint_and_returns_the_berry_spr05(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    await fx.later(7 * DAY + DAY / 86_400_000)
    late = await fx.submit(asha, s)
    assert late.status_code == 409 and late.json()["error"]["code"] == "EXPIRED"
    d = await fx.get_sprint(asha, s["id"])
    assert d["status"] == "cancelled" and d["terminalReason"] == "deadline_missed"
    assert (await asha.get(f"/matches/{m['match']['id']}")).json()["data"]["status"] == "ended"
    # No submission before the deadline: the founder gets the Berry back.
    assert d["payment"]["status"] == "returned"
    assert await fx.funds("founder") == SPRINT_BERRY and await fx.earnings("asha") == 0
    assert await fx.integrity_ok()


async def test_the_review_window_times_out_durably_and_pays_the_contributor(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    assert (await fx.submit(asha, s)).status_code == 200
    await fx.later(7 * DAY)
    assert await fx.c.sprints.sweep() == 1
    d = await fx.get_sprint(asha, s["id"])
    assert d["status"] == "cancelled" and d["terminalReason"] == "review_timeout"
    assert d["submission"]["url"] == "https://example.com/w"
    # The work was delivered and never reviewed: released to the contributor.
    assert d["payment"]["status"] == "released"
    assert await fx.earnings("asha") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_the_acknowledgement_window_times_out_and_keeps_the_history(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    t = await fx.active(m)
    await fx.submit(asha, t)
    ids = [{"criterionId": x["id"], "outcome": "not_met", "reason": "Missing"}
           for x in t["terms"]["criteria"]]
    await fx.founder.post(f"/sprints/{t['id']}/review", {"criteriaResults": ids}, idempotent=True)
    await asha.post(f"/sprints/{t['id']}/acknowledge", {"reviewVersion": 1}, idempotent=True)
    await fx.later(7 * DAY)
    assert await fx.c.sprints.sweep() == 1
    d = await fx.get_sprint(fx.founder, t["id"])
    assert d["status"] == "cancelled" and d["terminalReason"] == "acknowledgement_timeout"
    assert d["review"]["overallOutcome"] == "not_met"
    assert len(d["acknowledgements"]) == 1
    # Criteria not met is a quality disagreement, not unpaid work: released to the contributor.
    assert d["payment"]["status"] == "released"
    assert await fx.earnings("asha") == SPRINT_BERRY
    assert await fx.integrity_ok()


async def test_concurrent_submit_and_cancel_resolve_to_one_consistent_state(cf):
    fx, m = await matched_ctx(cf)
    asha = m["candidate"]
    s = await fx.active(m)
    sub, can = await asyncio.gather(
        fx.submit(asha, s),
        fx.founder.post(f"/sprints/{s['id']}/cancel", {"reason": "Stop"}, idempotent=True),
    )
    final = await fx.get_sprint(fx.founder, s["id"])
    assert can.status_code == 200, can.text
    assert final["status"] == "cancelled"
    if sub.status_code == 200:
        assert final["submission"] is not None
        assert final["payment"]["status"] == "released"  # cancelled after the work arrived
    else:
        # The founder cancelled first: work had started, so the claim window keeps it held.
        assert final["submission"] is None
        assert final["payment"]["status"] == "held"
        assert final["payment"]["claimState"] == "open"
    assert await fx.integrity_ok()


# ------------------------------------------------------------------ review regressions
async def test_paid_terms_keep_the_brief_payment_method_credit_terms_rejected(cf):
    fx, m = await matched_ctx(cf)
    base = fx.proposal()["compensation"]
    res = await fx.founder.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(
        compensation={**base, "methodNote": "Paid at founder discretion."}), idempotent=True)
    assert res.status_code == 422
    assert res.json()["error"]["fieldErrors"]["compensation.methodNote"]
    await set_brief_terms(fx, m["match"]["id"], {"type": "unpaid"})
    credit = await fx.founder.post(f"/matches/{m['match']['id']}/sprints", fx.proposal(
        compensation={"type": "credit_reference",
                      "benefitDescription": "A public reference on LinkedIn."}), idempotent=True)
    assert credit.status_code == 422
    assert credit.json()["error"]["fieldErrors"]["body.compensation.type"]
