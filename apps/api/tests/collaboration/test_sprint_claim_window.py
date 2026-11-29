"""M7 (paid trial sprints): once the sprint is active (Berry held), the FOUNDER ending it before
submission — cancel, match end, block or the founder's suspension — no longer refunds the founder
at once. The Berry stays held for ``WORK_CANCEL_CLAIM_DAYS``: the contributor claims payment for
the work done by reporting the sprint (an administrator then splits it); without a claim (and
no open sprint case) the sweep returns it. The contributor ending it, or a missed deadline,
still returns the Berry straight away.

L66: Express-era sprints that started without escrow are flagged (``legacy_unpaid`` /
``legacy_unfunded``) with an accurate notice instead of "Trial sprints are paid"; they are not
cancelled automatically."""

from __future__ import annotations

from datetime import timedelta

from cofoundry_api.collaboration.payments import LEGACY_UNFUNDED_NOTICE, LEGACY_UNPAID_NOTICE
from cofoundry_api.core.models import iso

from .fixture import DAY, SPRINT_BERRY


async def active(cf):
    fx = await cf()
    m = await fx.matched()
    return fx, m, await fx.active(m)


async def report_sprint(client, sid: str, text: str = "I built most of the endpoint already."):
    r = await client.post("/reports", {"targetType": "sprint", "targetId": sid,
                                       "category": "sprint_dispute", "text": text},
                          idempotent=True)
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


async def test_a_founder_cancel_keeps_the_berry_held_for_the_claim_window(cf):
    fx, m, s = await active(cf)
    asha = m["candidate"]
    r = await fx.founder.post(f"/sprints/{s['id']}/cancel", {"reason": "Plans changed"},
                              idempotent=True)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["status"] == "cancelled" and d["terminalReason"] == "participant_cancelled"
    assert d["payment"]["status"] == "held" and d["payment"]["claimState"] == "open"
    assert d["payment"]["claimDeadline"] == iso(fx.clock() + timedelta(days=7))
    assert any("stays held for 7 days" in e["event"] for e in d["timeline"])
    assert "claim_payment" not in d["allowedActions"]  # the founder's view
    assert "claim_payment" in (await fx.get_sprint(asha, s["id"]))["allowedActions"]
    assert await fx.funds("founder") == 0 and await fx.earnings("asha") == 0
    await fx.later(6 * DAY)
    await fx.c.sprints.sweep()
    assert (await fx.get_sprint(asha, s["id"]))["payment"]["status"] == "held"
    await fx.later(DAY)
    out = await fx.c.sprints.sweep_claims()
    assert out == {"returned": 1, "adminReview": 0}
    d = await fx.get_sprint(asha, s["id"])
    assert d["payment"]["status"] == "returned" and d["payment"]["claimState"] == "returned"
    assert "claim_payment" not in d["allowedActions"]
    assert await fx.funds("founder") == SPRINT_BERRY and await fx.earnings("asha") == 0
    assert "sprint.claim_window_closed" in await fx.audit_actions()
    assert await fx.integrity_ok()


async def test_the_contributors_report_is_a_claim_an_administrator_settles(cf, create_user):
    fx, m, s = await active(cf)
    asha = m["candidate"]
    end = await fx.founder.post(f"/matches/{m['match']['id']}/end", {"reason": "Moving on"},
                                idempotent=True)
    assert end.status_code == 200
    d = await fx.get_sprint(asha, s["id"])
    assert d["terminalReason"] == "match_ended" and d["payment"]["claimState"] == "open"
    await report_sprint(asha, s["id"])
    d = await fx.get_sprint(asha, s["id"])
    assert d["payment"]["claimState"] == "claimed" and "claim_payment" not in d["allowedActions"]
    assert any("claimed payment" in e["event"] for e in d["timeline"])
    assert "sprint.payment_claimed" in await fx.audit_actions()
    # The window passing does not return claimed Berry.
    await fx.later(8 * DAY)
    await fx.c.sprints.sweep()
    assert (await fx.get_sprint(fx.founder, s["id"]))["payment"]["status"] == "held"
    root = await create_user("root@demo.test", ["admin"], cohort_id="demo-v3.0")
    out = await fx.c.sprints.admin_resolve(root, s["id"], release=1500,
                                           resolution="Most of the endpoint was built.")
    assert out["payment"]["status"] == "split" and out["payment"]["claimState"] == "settled"
    assert await fx.earnings("asha") == 1500 and await fx.funds("founder") == 500
    assert await fx.integrity_ok()


async def test_an_open_sprint_case_when_the_window_ends_keeps_the_berry_for_an_admin(cf):
    fx, m, s = await active(cf)
    await fx.founder.post(f"/sprints/{s['id']}/cancel", {"reason": "Plans changed"},
                          idempotent=True)
    # The founder's own report is not the contributor's claim, but it keeps the case open.
    await report_sprint(fx.founder, s["id"], "The contributor never started the work.")
    assert (await fx.get_sprint(fx.founder, s["id"]))["payment"]["claimState"] == "open"
    await fx.later(7 * DAY)
    assert await fx.c.sprints.sweep_claims() == {"returned": 0, "adminReview": 1}
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["payment"]["status"] == "held" and d["payment"]["claimState"] == "admin_review"
    assert await fx.funds("founder") == 0
    assert await fx.integrity_ok()


async def test_suspending_the_founder_before_submission_opens_the_claim_window(cf):
    fx, m, s = await active(cf)
    await fx.c.safety.suspend_user_cascade(fx.users["founder"].id, actor_id=None)
    d = await fx.get_sprint(m["candidate"], s["id"])
    assert d["terminalReason"] == "unavailable"
    assert d["payment"]["status"] == "held" and d["payment"]["claimState"] == "open"
    assert "claim_payment" in d["allowedActions"]


async def test_the_contributor_cancelling_returns_the_berry_at_once(cf):
    fx, m, s = await active(cf)
    r = await m["candidate"].post(f"/sprints/{s['id']}/cancel", {"reason": "No time"},
                                  idempotent=True)
    d = r.json()["data"]
    assert d["payment"]["status"] == "returned" and d["payment"]["claimState"] is None
    assert "claim_payment" not in d["allowedActions"]
    assert await fx.funds("founder") == SPRINT_BERRY


async def test_an_open_sprint_case_stops_the_refund_when_the_contributor_ends_it_early(cf):
    """The dispute check comes before the "not submitted -> return" shortcut."""
    fx, m, s = await active(cf)
    asha = m["candidate"]
    await report_sprint(asha, s["id"], "The founder never shared access to the repository.")
    r = await asha.post(f"/sprints/{s['id']}/cancel", {"reason": "Blocked by missing access"},
                        idempotent=True)
    d = r.json()["data"]
    assert d["payment"]["status"] == "held" and d["payment"]["claimState"] is None
    assert any("while CoFoundry reviews this sprint" in e["event"] for e in d["timeline"])
    assert await fx.funds("founder") == 0 and await fx.earnings("asha") == 0
    assert await fx.integrity_ok()


async def test_a_missed_deadline_returns_the_berry_at_once(cf):
    fx, m, s = await active(cf)
    await fx.later(8 * DAY)  # past the 7-day deadline without a submission
    await fx.c.sprints.sweep()
    d = await fx.get_sprint(fx.founder, s["id"])
    assert d["terminalReason"] == "deadline_missed" and d["payment"]["status"] == "returned"
    assert d["payment"]["claimState"] is None


async def test_the_claim_window_length_follows_the_setting(cf, settings_factory):
    fx = await cf(settings=settings_factory(WORK_CANCEL_CLAIM_DAYS="2"))
    m = await fx.matched()
    s = await fx.active(m)
    d = (await fx.founder.post(f"/sprints/{s['id']}/cancel", {"reason": "Plans changed"},
                               idempotent=True)).json()["data"]
    assert d["payment"]["claimDeadline"] == iso(fx.clock() + timedelta(days=2))
    assert any("stays held for 2 days" in e["event"] for e in d["timeline"])


# ------------------------------------------------------------------ L66 legacy sprints
async def legacy_active(fx, m, compensation):
    """An Express-era sprint: active with the given terms and no escrow."""
    s = await fx.propose(m["match"])
    rec = await fx.c.sprint_store.find_by_id(s["id"])
    terms = {**rec.terms, "compensation": compensation}
    saved = await fx.c.sprint_store.replace(rec.model_copy(update={
        "terms": terms, "status": "active", "started_at": fx.clock()}), rec.rev)
    assert saved is not None
    return s["id"]


async def test_an_active_legacy_unpaid_sprint_is_flagged_and_keeps_running(cf):
    fx = await cf()
    m = await fx.matched()
    sid = await legacy_active(fx, m, {"type": "unpaid"})
    for client in (fx.founder, m["candidate"]):
        d = await fx.get_sprint(client, sid)
        assert d["status"] == "active"
        assert d["payment"]["status"] == "legacy_unpaid" and d["payment"]["amountBerry"] == 0
        assert d["payment"]["notice"] == LEGACY_UNPAID_NOTICE
        assert "Trial sprints are paid" not in d["payment"]["notice"]
        assert d["payment"]["fundsAvailable"] is None
    assert await fx.c.sprints.sweep() == 0  # never auto-cancelled
    listed = await fx.c.sprints.legacy_running()
    assert [(x["id"], x["paymentStatus"], x["compensationType"]) for x in listed] == [
        (sid, "legacy_unpaid", "unpaid")]
    # Not cancelled: the contributor can still submit; the flag stays accurate.
    sub = await fx.submit(m["candidate"], {"id": sid})
    assert sub.status_code == 200, sub.text
    assert sub.json()["data"]["payment"]["status"] == "legacy_unpaid"
    assert await fx.db["berry_escrows"].count_documents({}) == 0


async def test_an_active_legacy_sprint_with_money_terms_is_flagged_unfunded(cf):
    fx = await cf()
    m = await fx.matched()
    paid = fx.proposal()["compensation"]
    sid = await legacy_active(fx, m, paid)
    d = await fx.get_sprint(fx.founder, sid)
    assert d["payment"]["status"] == "legacy_unfunded"
    assert d["payment"]["amountBerry"] == SPRINT_BERRY
    assert d["payment"]["notice"] == LEGACY_UNFUNDED_NOTICE
    assert [x["paymentStatus"] for x in await fx.c.sprints.legacy_running()] == ["legacy_unfunded"]
