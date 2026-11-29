"""Port of apps/server/test/safety.test.ts (Phase 14 blocks, reports, corrections, moderation).

Active sprints are paid now: ``fx.active`` funds the founder before the candidate approves."""

from __future__ import annotations

import asyncio
import json
import re

from cofoundry_api.safety.blocks import BlockRecord
from cofoundry_api.safety.records import SafetyCaseRecord
from tests.collaboration.fixture import DAY


def ids(r: dict) -> list[str]:
    return [e["candidateUserId"] for e in [*r["recommendations"], *r["provisional"],
                                           *r["nearMatches"]]]


async def active_sprint(fx):
    m = await fx.matched()
    s = await fx.active(m)
    assert s["status"] == "active"
    return {**m, "asha": m["candidate"], "sprint": s}


async def search(fx) -> dict:
    r = await fx.founder.post(f"/startups/{fx.brief_id}/recommendations", {}, idempotent=True)
    assert r.status_code == 201, r.text
    return r.json()["data"]


# ------------------------------------------------------------------ blocking
async def test_a_block_ends_match_and_sprint_cuts_report_access_prevents_interaction(cf):
    fx = await cf()
    a = await active_sprint(fx)
    asha, match, sprint, iid = a["asha"], a["match"], a["sprint"], a["interviewId"]
    res = await asha.post("/blocks", {"targetUserId": fx.users["founder"].id}, idempotent=True)
    assert res.status_code == 201, res.text
    assert res.json()["data"]["targetUserId"] == fx.users["founder"].id
    assert res.json()["data"]["displayName"] == fx.users["founder"].display_name

    m = (await fx.founder.get(f"/matches/{match['id']}")).json()["data"]
    assert m["status"] == "ended" and m["endReason"] == "unavailable"
    assert m["unavailable"] is True and m["allowedActions"] == []
    s = await fx.get_sprint(fx.founder, sprint["id"])
    assert s["status"] == "cancelled" and s["terminalReason"] == "unavailable"
    assert s["allowedActions"] == []
    assert len(s["approvals"]) == 2
    assert not re.search("blocked", json.dumps(m), re.I)
    assert not re.search("blocked", json.dumps(s), re.I)
    rep = await fx.founder.get(f"/interviews/{iid}/report")
    assert rep.status_code == 403
    assert rep.json()["error"]["message"] == "This collaboration is no longer available."
    assert (await fx.founder.get(f"/interviews/{iid}")).json()["data"]["turns"] == []
    assert (await asha.get(f"/interviews/{iid}/report")).status_code == 200
    assert (await fx.founder.post(f"/matches/{match['id']}/sprints", fx.proposal(),
                                  idempotent=True)).status_code == 409
    assert fx.users["asha"].id not in ids(await search(fx))
    assert "block.created" in await fx.audit_actions()


async def test_pending_requests_withdrawn_and_pre_submit_interviews_cancelled(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    req = (await fx.send_request(iid, "asha")).json()["data"]
    pending = (await fx.f.invite(fx.founder, "dev"))["id"]
    assert (await fx.founder.post("/blocks", {"targetUserId": fx.users["asha"].id},
                                  idempotent=True)).status_code == 201
    assert (await fx.founder.post("/blocks", {"targetUserId": fx.users["dev"].id},
                                  idempotent=True)).status_code == 201
    asha = await fx.as_("asha")
    view = (await asha.get(f"/match-requests/{req['id']}")).json()["data"]
    assert view["status"] == "withdrawn" and view["withdrawReason"] == "unavailable"
    assert view["unavailable"] is True and view["allowedActions"] == []
    assert (await asha.post(f"/match-requests/{req['id']}/accept", {},
                            idempotent=True)).status_code == 409
    dev = await fx.as_("dev")
    iv = (await dev.get(f"/interviews/{pending}")).json()["data"]
    assert iv["status"] == "cancelled" and iv["cancellationReason"] == "unavailable"
    assert fx.users["dev"].id not in ids(await search(fx))


async def test_blocks_need_legitimate_visibility_no_self_block_own_list_only(cf):
    fx = await cf()
    asha = await fx.as_("asha")
    assert (await asha.post("/blocks", {"targetUserId": fx.users["mira"].id},
                            idempotent=True)).status_code == 404
    assert (await asha.post("/blocks", {"targetUserId": "a" * 24},
                            idempotent=True)).status_code == 404
    assert (await asha.post("/blocks", {"targetUserId": fx.users["asha"].id},
                            idempotent=True)).status_code == 400
    await search(fx)
    assert (await fx.founder.post("/blocks", {"targetUserId": fx.users["isha"].id},
                                  idempotent=True)).status_code == 201
    assert [b["targetUserId"] for b in (await fx.founder.get("/blocks")).json()["data"]] == [
        fx.users["isha"].id]
    isha = await fx.as_("isha")
    assert (await isha.get("/blocks")).json()["data"] == []


async def test_unblocking_removes_only_own_block_and_never_revives(cf):
    fx = await cf()
    a = await active_sprint(fx)
    asha, match = a["asha"], a["match"]
    await asha.post("/blocks", {"targetUserId": fx.users["founder"].id}, idempotent=True)
    assert (await fx.founder.delete(f"/blocks/{fx.users['asha'].id}")).status_code == 404
    assert (await asha.delete(f"/blocks/{fx.users['founder'].id}")).status_code == 204
    assert (await asha.get("/blocks")).json()["data"] == []
    mv = (await asha.get(f"/matches/{match['id']}")).json()["data"]
    assert mv["status"] == "ended" and mv["endReason"] == "unavailable"
    assert "block.removed" in await fx.audit_actions()


async def test_a_block_replay_returns_the_block_and_unknown_routes_404(cf):
    fx = await cf()
    await search(fx)
    key = "6f1d7c8e-2b3a-4c5d-8e9f-0a1b2c3d4e5f"
    body = {"targetUserId": fx.users["isha"].id}
    first = await fx.founder.post("/blocks", body, idempotent=key)
    replay = await fx.founder.post("/blocks", body, idempotent=key)
    assert first.status_code == replay.status_code == 201
    assert replay.json()["data"] == first.json()["data"]
    assert (await fx.founder.delete("/blocks/not-an-id")).status_code == 404


async def test_a_concurrent_block_and_accept_never_leave_an_active_post_block_match(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    req = (await fx.send_request(iid, "asha")).json()["data"]
    asha = await fx.as_("asha")
    acc, blk = await asyncio.gather(
        asha.post(f"/match-requests/{req['id']}/accept", {}, idempotent=True),
        fx.founder.post("/blocks", {"targetUserId": fx.users["asha"].id}, idempotent=True),
    )
    assert blk.status_code == 201, blk.text
    assert await fx.db["matches"].count_documents({"status": "active"}) == 0
    if acc.status_code == 200:
        m = await fx.c.match_store.find_by_id(acc.json()["data"]["match"]["id"])
        assert m.end_reason == "blocked"
    else:
        assert acc.status_code == 409


# ------------------------------------------------------------------ reports and corrections
async def test_a_participant_reports_duplicates_link_only_reporter_sees_case(cf):
    fx = await cf()
    a = await active_sprint(fx)
    asha, sprint = a["asha"], a["sprint"]
    body = {"targetType": "sprint", "targetId": sprint["id"], "category": "sprint_dispute",
            "text": "The founder asked for work outside the agreed scope."}
    first = await asha.post("/reports", body, idempotent=True)
    assert first.status_code == 201, first.text
    c = first.json()["data"]
    assert c["kind"] == "report" and c["status"] == "open" and c["verified"] is False
    assert c["category"] == "sprint_dispute"
    dup = await asha.post("/reports", {**body, "text": "Same problem again, still happening."},
                          idempotent=True)
    assert dup.status_code == 200
    assert dup.json()["data"]["id"] == c["id"] and dup.json()["data"]["linked"] is True
    assert [x["id"] for x in (await asha.get("/cases")).json()["data"]] == [c["id"]]
    assert (await fx.founder.get("/cases")).json()["data"] == []
    assert (await fx.founder.get(f"/cases/{c['id']}")).status_code == 404
    mira = await fx.as_("mira")
    assert (await mira.post("/reports", body, idempotent=True)).status_code == 404
    assert (await asha.post("/reports", {**body, "text": "short"}, idempotent=True)).status_code == 422


async def test_at_most_10_cases_per_user_per_day(cf):
    fx = await cf()
    a = await active_sprint(fx)
    now = fx.clock()
    for i in range(10):
        await fx.c.safety_cases.insert(SafetyCaseRecord(
            id=f"{'e' * 22}{i:02d}", rev=0, kind="report", category="other",
            reporter_user_id=fx.users["asha"].id, target_user_id=None, target_type="user",
            target_id=f"{'d' * 22}{i:02d}", text="x" * 20, status="resolved", opened_at=now,
            resolved_at=now, created_at=now, updated_at=now,
        ))
    res = await a["asha"].post("/reports", {
        "targetType": "sprint", "targetId": a["sprint"]["id"], "category": "other",
        "text": "Something else went wrong.",
    }, idempotent=True)
    assert res.status_code == 429


async def test_corrections_own_report_or_profile_only_open_corrections_shown(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    asha = await fx.as_("asha")
    text = 'The transcript of question 2 misheard "idempotency" as "identity".'
    assert (await fx.founder.post("/corrections", {"targetType": "report", "targetId": iid,
                                                   "text": text}, idempotent=True)).status_code == 404
    assert (await asha.post("/corrections", {"targetType": "profile",
                                             "targetId": fx.users["dev"].id, "text": text},
                            idempotent=True)).status_code == 404
    res = await asha.post("/corrections", {"targetType": "report", "targetId": iid, "text": text},
                          idempotent=True)
    assert res.status_code == 201
    d = res.json()["data"]
    assert d["kind"] == "correction" and d["category"] == "assessment_error"
    assert d["status"] == "open"
    own = await asha.post("/corrections", {"targetType": "profile",
                                           "targetId": fx.users["asha"].id, "text": text},
                          idempotent=True)
    assert own.status_code == 201
    for client in (asha, fx.founder):
        r = (await client.get(f"/interviews/{iid}/report")).json()["data"]["report"]
        assert r["openCorrections"] == 1
    req = (await fx.send_request(iid, "asha")).json()["data"]
    assert req["report"]["openCorrections"] == 1


# ------------------------------------------------------------------ moderation
async def case_on_report(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    asha = await fx.as_("asha")
    opened = await asha.post("/corrections", {
        "targetType": "report", "targetId": iid,
        "text": "The AI said I never mentioned retries, but I did in Q2.",
    }, idempotent=True)
    assert opened.status_code == 201, opened.text
    mod = await fx.as_("moderator")
    return fx, iid, asha, mod, opened.json()["data"]["id"]


async def test_moderation_routes_are_moderator_only_evidence_needs_claim_audited(cf, create_user):
    fx, iid, asha, mod, case_id = await case_on_report(cf)
    assert (await asha.get("/admin/cases")).status_code == 403
    assert (await fx.founder.get(f"/admin/cases/{case_id}/context")).status_code == 403
    lst = await mod.get("/admin/cases?status=open")
    assert lst.status_code == 200
    summary = lst.json()["data"][0]
    assert summary["id"] == case_id and summary["status"] == "open"
    assert summary["assigned"] is False
    assert "retries" not in json.dumps(lst.json()["data"])
    assert (await mod.get(f"/admin/cases/{case_id}/context")).status_code == 403
    claim = await mod.post(f"/admin/cases/{case_id}/claim", {})
    assert claim.json()["data"]["status"] == "in_review"
    assert claim.json()["data"]["assignedToMe"] is True
    fx.users["mod2"] = await create_user("mod2@demo.test", ["moderator"], cohort_id="demo-v3.0")
    mod2 = await fx.as_("mod2")
    assert (await mod2.post(f"/admin/cases/{case_id}/claim", {})).status_code == 409
    assert (await mod2.get(f"/admin/cases/{case_id}/context")).status_code == 403
    ctx = (await mod.get(f"/admin/cases/{case_id}/context")).json()["data"]
    assert "retries" in ctx["case"]["text"]
    assert any(e["label"].startswith("Q1") for e in ctx["evidence"])
    pids = {p["userId"] for p in ctx["participants"]}
    assert {fx.users["asha"].id, fx.users["founder"].id} <= pids
    actions = await fx.audit_actions()
    for a in ("case.opened", "case.claimed", "case.context_read"):
        assert a in actions
    assert (await mod.get(f"/interviews/{ctx['case']['targetId']}")).status_code == 403
    assert (await mod.get("/admin/cases?status=nope")).status_code == 422


async def test_a_display_correction_overlays_the_report_scores_unchanged_safe02(cf):
    fx, iid, asha, mod, case_id = await case_on_report(cf)
    before = (await asha.get(f"/interviews/{iid}/report")).json()["data"]["report"]
    await mod.post(f"/admin/cases/{case_id}/claim", {})
    await mod.post(f"/admin/cases/{case_id}/notes", {"text": "Checked the transcript."})
    resolved = await mod.post(f"/admin/cases/{case_id}/resolve", {
        "decision": "resolved", "resolutionText": "The answer to Q2 does mention retries.",
        "displayCorrection": "Q2: the candidate did describe retries with exponential backoff.",
        "quarantineReport": False, "suspendTarget": False,
    }, idempotent=True)
    assert resolved.status_code == 200, resolved.text
    assert len(resolved.json()["data"]["case"]["notes"]) == 1
    for client in (asha, fx.founder):
        r = (await client.get(f"/interviews/{iid}/report")).json()["data"]["report"]
        assert len(r["corrections"]) == 1
        corr = r["corrections"][0]
        assert corr["text"] == "Q2: the candidate did describe retries with exponential backoff."
        assert corr["by"] == "CoFoundry moderator"
        assert r["overall"] == before["overall"]
        assert [((q.get("answer") or {}).get("text"), q["score"]) for q in r["questions"]] == [
            ((q.get("answer") or {}).get("text"), q["score"]) for q in before["questions"]]
    mine = (await asha.get(f"/cases/{case_id}")).json()["data"]
    assert mine["status"] == "resolved"
    assert mine["resolutionText"] == "The answer to Q2 does mention retries."
    assert "Checked the transcript" not in json.dumps(mine)


async def test_quarantine_blocks_new_requests_hides_ai_narrative_dismissed_cannot_sanction(cf):
    fx, iid, asha, mod, case_id = await case_on_report(cf)
    await mod.post(f"/admin/cases/{case_id}/claim", {})
    bad = await mod.post(f"/admin/cases/{case_id}/resolve", {
        "decision": "dismissed", "resolutionText": "No", "quarantineReport": True,
        "suspendTarget": False,
    }, idempotent=True)
    assert bad.status_code == 422
    await mod.post(f"/admin/cases/{case_id}/resolve", {
        "decision": "resolved", "resolutionText": "Disputed narrative.", "quarantineReport": True,
        "suspendTarget": False,
    }, idempotent=True)
    r = (await asha.get(f"/interviews/{iid}/report")).json()["data"]["report"]
    assert r["quarantine"] is not None
    assert r["strengths"] == []
    assert all(len(q["strengths"]) == 0 for q in r["questions"])
    assert r["questions"][0]["answer"]["text"]
    req = await fx.send_request(iid, "asha")
    assert req.status_code == 409
    assert "case.resolved" in await fx.audit_actions()


async def test_suspending_a_report_target_revokes_sessions_and_ends_relationships(cf):
    fx = await cf()
    a = await active_sprint(fx)
    asha, match, sprint = a["asha"], a["match"], a["sprint"]
    opened = await asha.post("/reports", {
        "targetType": "user", "targetId": fx.users["founder"].id,
        "category": "harassment_or_abuse", "text": "Abusive messages after the review.",
    }, idempotent=True)
    mod = await fx.as_("moderator")
    cid = opened.json()["data"]["id"]
    await mod.post(f"/admin/cases/{cid}/claim", {})
    res = await mod.post(f"/admin/cases/{cid}/resolve", {
        "decision": "resolved", "resolutionText": "Confirmed by evidence.",
        "quarantineReport": False, "suspendTarget": True,
    }, idempotent=True)
    assert res.status_code == 200, res.text
    assert (await fx.c.identity.find_user_by_id(fx.users["founder"].id)).status == "suspended"
    assert (await fx.founder.get("/matches?role=founder")).status_code == 401
    mv = (await asha.get(f"/matches/{match['id']}")).json()["data"]
    assert mv["status"] == "ended" and mv["endReason"] == "unavailable"
    assert (await fx.get_sprint(asha, sprint["id"]))["terminalReason"] == "unavailable"
    assert "user.suspended" in await fx.audit_actions()


async def test_an_assigned_case_holds_the_related_interview_from_retention(cf):
    fx, iid, asha, mod, case_id = await case_on_report(cf)
    claimed = await mod.post(f"/admin/cases/{case_id}/claim", {})
    assert claimed.status_code == 200
    mine = (await asha.get(f"/cases/{case_id}")).json()["data"]
    assert mine["hold"]["scope"] == "report"
    await fx.later(19 * 30 * DAY)
    await fx.c.interviews.purge_retention()
    assert await fx.c.interview_store.find_by_id(iid) is not None
    await mod.post(f"/admin/cases/{case_id}/resolve", {
        "decision": "dismissed", "resolutionText": "Not upheld.", "quarantineReport": False,
        "suspendTarget": False,
    }, idempotent=True)
    await fx.c.interviews.purge_retention()
    assert await fx.c.interview_store.find_by_id(iid) is None


# ------------------------------------------------------------------ review regressions
async def test_a_block_hides_the_current_public_profile_in_both_directions(cf):
    fx = await cf()
    a = await active_sprint(fx)
    asha = a["asha"]
    assert (await fx.founder.get(f"/profiles/{fx.users['asha'].id}")).status_code == 200
    await asha.post("/blocks", {"targetUserId": fx.users["founder"].id}, idempotent=True)
    assert (await fx.founder.get(f"/profiles/{fx.users['asha'].id}")).status_code == 404
    assert (await asha.get(f"/profiles/{fx.users['asha'].id}")).status_code == 200


async def test_withdrawn_consent_hides_assessment_facts_and_refuses_acceptance(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    req = (await fx.send_request(iid, "asha")).json()["data"]
    assert req["report"]["overallScore"] is not None
    asha = await fx.as_("asha")
    await asha.post(f"/interviews/{iid}/consent/withdraw", {})
    fv = (await fx.founder.get(f"/match-requests/{req['id']}")).json()["data"]
    assert fv["report"]["overallScore"] is None and fv["report"]["evidenceLevel"] is None
    assert fv["allowedActions"] == []
    acc = await asha.post(f"/match-requests/{req['id']}/accept", {}, idempotent=True)
    assert acc.status_code == 409
    assert await fx.db["matches"].count_documents({}) == 0


async def test_a_live_block_is_enforced_even_if_the_interview_hook_never_ran(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    dev_iid = (await fx.f.invite(fx.founder, "dev"))["id"]
    dev = await fx.as_("dev")
    await fx.f.acknowledge(dev, dev_iid)
    await fx.f.accept(dev, dev_iid)
    await fx.f.seed_resume("dev")
    view, client_id = await fx.f.start(dev, dev_iid)
    at = fx.clock()
    await fx.c.block_store.insert(BlockRecord(id="b" * 24, blocker_user_id=fx.users["asha"].id,
                                              blocked_user_id=fx.users["founder"].id, created_at=at))
    await fx.c.block_store.insert(BlockRecord(id="c" * 24, blocker_user_id=fx.users["dev"].id,
                                              blocked_user_id=fx.users["founder"].id, created_at=at))
    assert (await fx.founder.get(f"/interviews/{iid}/report")).status_code == 403
    assert (await fx.founder.get(f"/interviews/{iid}")).json()["data"]["turns"] == []
    answer = await dev.post(f"/interviews/{dev_iid}/turns/{view['currentTurnIndex']}/answer",
                            {"text": "An answer after the block was created.", "inputMode": "typed"},
                            headers={"X-Interview-Client": client_id})
    assert answer.status_code == 409


async def test_a_moderator_cannot_claim_or_decide_a_case_they_are_involved_in(cf):
    fx = await cf()
    a = await active_sprint(fx)
    opened = await a["asha"].post("/reports", {
        "targetType": "user", "targetId": fx.users["founder"].id, "category": "other",
        "text": "Something inappropriate happened.",
    }, idempotent=True)
    cid = opened.json()["data"]["id"]
    # The founder account also holds the moderator role.
    await fx.c.identity.set_roles(fx.users["founder"].id, ["founder", "moderator"])
    both = await fx.as_("founder")
    assert (await both.post(f"/admin/cases/{cid}/claim", {})).status_code == 403
    assert (await both.get(f"/admin/cases/{cid}/context")).status_code == 403
    mod = await fx.as_("moderator")
    assert (await mod.get(f"/admin/cases/{cid}")).json()["data"]["status"] == "open"
    assert (await mod.post(f"/admin/cases/{cid}/claim", {})).status_code == 200


async def test_admin_suspend_route_runs_the_full_cascade(cf, create_user):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    req = (await fx.send_request(iid, "asha")).json()["data"]
    pending = (await fx.f.invite(fx.founder, "dev"))["id"]
    fx.users["root"] = await create_user("root@demo.test", ["admin"], cohort_id="demo-v3.0")
    root = await fx.as_("root")
    res = await root.post(f"/admin/users/{fx.users['founder'].id}/suspend",
                          {"reason": "Repeated abuse reports"})
    assert res.status_code == 200 and res.json()["data"]["status"] == "suspended"
    asha = await fx.as_("asha")
    view = (await asha.get(f"/match-requests/{req['id']}")).json()["data"]
    assert view["status"] == "withdrawn" and view["withdrawReason"] == "unavailable"
    dev = await fx.as_("dev")
    assert (await dev.get(f"/interviews/{pending}")).json()["data"]["status"] == "cancelled"
    actions = await fx.audit_actions()
    assert "user.suspended" in actions and "admin.user_suspended" in actions
