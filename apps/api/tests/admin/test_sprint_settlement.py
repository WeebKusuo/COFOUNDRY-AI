"""GET /admin/sprints(/{id}): an administrator splitting held Berry sees the agreed terms, the
submission, the founder's per-criterion review, every acknowledgement (with the disagreement
note), and who ended the sprint and why — participants are only shown "unavailable" for blocks
and suspensions, administrators see the real reason."""

from __future__ import annotations

from cofoundry_api.collaboration.payments import LEGACY_UNPAID_NOTICE
from cofoundry_api.shared import overall_outcome
from tests.collaboration.fixture import SPRINT_BERRY
from tests.collaboration.test_sprint_claim_window import legacy_active

from ._schema import documented

URL = "https://example.com/pull/42"
NOTE = "The endpoint and the retry tests are in the pull request."
DISAGREE = "The retry test is in tests/retry.spec.ts; please look again."
CANCEL = "The founder ignored the retry test, so I am ending the sprint."


async def _submitted(fx):
    m = await fx.matched()
    asha = m["candidate"]
    s = await fx.active(m)
    r = await asha.post(f"/sprints/{s['id']}/submit", {
        "url": URL, "note": NOTE, "sharePermissionAcknowledged": True}, idempotent=True)
    assert r.status_code == 200, r.text
    return asha, r.json()["data"]


async def test_admin_sees_what_it_needs_to_settle_a_held_sprint(collab, admin_of, audit_levels):
    fx = await collab()
    asha, s = await _submitted(fx)
    sid = s["id"]
    crit = s["terms"]["criteria"]
    results = [
        {"criterionId": crit[0]["id"], "outcome": "met", "reason": "Duplicates are stored once."},
        {"criterionId": crit[1]["id"], "outcome": "not_met", "reason": "No retry test found."},
    ]
    r = await fx.founder.post(f"/sprints/{sid}/review", {
        "criteriaResults": results, "summary": "Good start; retries are untested."},
        idempotent=True)
    assert r.status_code == 200, r.text
    r = await asha.post(f"/sprints/{sid}/acknowledge",
                        {"reviewVersion": 1, "disagreementNote": DISAGREE}, idempotent=True)
    assert r.status_code == 200, r.text
    # The contributor ends the reviewed sprint: the Berry stays held for an administrator.
    r = await asha.post(f"/sprints/{sid}/cancel", {"reason": CANCEL}, idempotent=True)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["payment"]["status"] == "held"

    admin, root = await admin_of(fx.app, fx.c)
    listed = documented(fx.app, await root.get("/admin/sprints"))
    detail = documented(fx.app, await root.get(f"/admin/sprints/{sid}"))
    assert [x["id"] for x in listed] == [sid] and listed[0] == detail

    assert detail["terms"]["deliverables"] == fx.proposal()["deliverables"]
    assert [x["text"] for x in detail["terms"]["criteria"]] == fx.proposal()["criteria"]
    assert detail["title"] == fx.proposal()["title"] and detail["termsHash"] == s["termsHash"]
    assert detail["submission"]["url"] == URL and detail["submission"]["note"] == NOTE
    assert detail["submission"]["submittedAt"] == detail["submittedAt"]
    review = detail["review"]
    assert [(x["criterionId"], x["criterionText"], x["outcome"], x["reason"])
            for x in review["criteriaResults"]] == [
        (crit[0]["id"], crit[0]["text"], "met", "Duplicates are stored once."),
        (crit[1]["id"], crit[1]["text"], "not_met", "No retry test found."),
    ]
    assert review["overallOutcome"] == overall_outcome(results)
    assert review["summary"] == "Good start; retries are untested."
    assert [(a["role"], a["reviewVersion"], a["disagreementNote"])
            for a in detail["acknowledgements"]] == [("candidate", 1, DISAGREE)]
    assert detail["status"] == "cancelled" and detail["ended"] is True
    assert detail["terminalReason"] == "participant_cancelled"
    assert detail["terminalNote"] == CANCEL
    assert detail["endedBy"] == "candidate"
    assert detail["openCaseIds"] == []
    events = [(e["event"], e["actor"]) for e in detail["timeline"]]
    assert ("Work submitted", "candidate") in events
    assert any(e.startswith("Cancelled") and a == "candidate" for e, a in events)
    assert detail["payment"]["status"] == "held"
    assert detail["payment"]["amountBerry"] == SPRINT_BERRY

    actions = [a for a, _ in audit_levels]
    assert {"admin.sprints_listed", "admin.sprint_viewed"} <= set(actions)
    assert all(lv == "warning" for a, lv in audit_levels if a.startswith("admin."))

    r = await root.post(f"/admin/sprints/{sid}/resolve",
                        {"releaseBerry": 1500, "resolution": "Most criteria were delivered."})
    assert r.status_code == 200, r.text
    out = documented(fx.app, r)
    assert out["payment"]["status"] == "split" and out["payment"]["releasedBerry"] == 1500
    assert documented(fx.app, await root.get("/admin/sprints")) == []


async def test_admin_sees_the_real_reason_participants_do_not(collab, admin_of):
    fx = await collab()
    asha, s = await _submitted(fx)
    sid = s["id"]
    r = await fx.founder.post("/reports", {
        "targetType": "sprint", "targetId": sid, "category": "sprint_dispute",
        "text": "The submission does not contain the agreed endpoint.",
    }, idempotent=True)
    assert r.status_code == 201, r.text
    case_id = r.json()["data"]["id"]
    admin, root = await admin_of(fx.app, fx.c)
    r = await root.post(f"/admin/users/{fx.users['asha'].id}/suspend",
                        {"reason": "Fraud review of this account"})
    assert r.status_code == 200, r.text

    detail = documented(fx.app, await root.get(f"/admin/sprints/{sid}"))
    assert detail["terminalReason"] == "account_suspended"
    assert detail["endedBy"] is not None and detail["ended"] is True
    assert detail["openCaseIds"] == [case_id]
    assert detail["payment"]["status"] == "held"
    founder_view = await fx.get_sprint(fx.founder, sid)
    assert founder_view["terminalReason"] == "unavailable"


# ------------------------------------------------------------------ L66 legacy sprints
async def test_operators_list_running_legacy_sprints_that_hold_no_berry(collab, admin_of):
    """GET /admin/sprints?legacy=true: the running Express-era sprints that started without
    escrow (``SprintService.legacy_running``), as full administrator views, so an operator can
    contact the pair. Nothing is held for them, so the default (held) listing stays empty."""
    fx = await collab()
    m = await fx.matched()
    sid = await legacy_active(fx, m, {"type": "unpaid"})
    admin, root = await admin_of(fx.app, fx.c)

    assert documented(fx.app, await root.get("/admin/sprints")) == []
    rows = documented(fx.app, await root.get("/admin/sprints", params={"legacy": "true"}))
    assert [(x["id"], x["status"], x["ended"]) for x in rows] == [(sid, "active", False)]
    row = rows[0]
    assert row["payment"]["status"] == "legacy_unpaid"
    assert row["payment"]["notice"] == LEGACY_UNPAID_NOTICE
    assert row["terms"]["compensation"] == {"type": "unpaid"}
    assert row["contributor"]["id"] == fx.users["asha"].id
    assert row["founder"]["id"] == fx.users["founder"].id
    assert row == documented(fx.app, await root.get(f"/admin/sprints/{sid}"))

    listed = await fx.c.audit.list_recent(limit=50, action_prefix="admin.sprints_listed")
    assert sorted((r.target_id, r.metadata["results"]) for r in listed) == [
        ("held", 0), ("legacy", 1)]
    for client in (fx.founder, m["candidate"]):
        assert (await client.get("/admin/sprints", params={"legacy": "true"})).status_code == 403
    assert (await root.get("/admin/sprints", params={"legacy": "maybe"})).status_code == 422


async def test_an_escrowed_running_sprint_is_never_listed_as_legacy(collab, admin_of):
    fx = await collab()
    m = await fx.matched()
    s = await fx.active(m)
    admin, root = await admin_of(fx.app, fx.c)
    assert documented(fx.app, await root.get("/admin/sprints", params={"legacy": "true"})) == []
    held = documented(fx.app, await root.get("/admin/sprints", params={"legacy": "false"}))
    assert [(x["id"], x["payment"]["status"]) for x in held] == [(s["id"], "held")]
