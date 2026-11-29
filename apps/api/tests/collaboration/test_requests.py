"""Port of apps/server/test/collaboration.requests.test.ts (Phase 11 requests and matches)."""

from __future__ import annotations

import asyncio
import json
import re

from bson import ObjectId

from cofoundry_api.core.models import parse_iso

from .fixture import DAY


async def with_report(cf):
    fx = await cf()
    return fx, await fx.evaluated_interview("asha")


async def close_brief(fx) -> None:
    await fx.db["startup_briefs"].update_one(
        {"_id": ObjectId(fx.brief_id)}, {"$set": {"status": "closed", "closedAt": fx.clock()}}
    )


# ------------------------------------------------------------------ creation
async def test_founder_sends_request_candidate_accepts_exactly_one_match(cf):
    fx, iid = await with_report(cf)
    report = await fx.founder.get(f"/interviews/{iid}/report")
    assert report.json()["data"]["state"] == "ready"

    sent = await fx.send_request(iid, "asha", "Your reconciliation answers were great.")
    assert sent.status_code == 201, sent.text
    req = sent.json()["data"]
    assert req["status"] == "pending" and req["viewerRole"] == "founder"
    assert req["interviewId"] == iid and req["allowedActions"] == ["withdraw"]
    assert req["terms"]["briefId"] == fx.brief_id
    assert req["terms"]["compensation"]["type"] == "paid"
    assert req["terms"]["compensation"]["amountMinor"] == 200000
    assert req["terms"]["ipPolicyVersion"] == "creator-owned-v3.0"
    assert req["terms"]["trialCapHours"] == 10
    assert req["report"]["reportVersion"] == 1
    assert parse_iso(req["expiresAt"]) - parse_iso(req["createdAt"]) == 7 * DAY
    assert not re.search(r"@demo|email", json.dumps(req), re.I)  # no contact details

    asha = await fx.as_("asha")
    inbox = await asha.get("/match-requests?box=inbox")
    assert inbox.status_code == 200
    assert [r["id"] for r in inbox.json()["data"]] == [req["id"]]
    detail = (await asha.get(f"/match-requests/{req['id']}")).json()["data"]
    assert detail["viewerRole"] == "candidate"
    assert detail["allowedActions"] == ["accept", "decline"]
    assert detail["message"] == "Your reconciliation answers were great."

    accepted = await asha.post(f"/match-requests/{req['id']}/accept", {}, idempotent=True)
    assert accepted.status_code == 200, accepted.text
    request, match = accepted.json()["data"]["request"], accepted.json()["data"]["match"]
    assert request["status"] == "accepted" and request["matchId"] == match["id"]
    assert request["allowedActions"] == ["view_match"]
    assert match["status"] == "active" and match["requestId"] == req["id"]
    assert match["briefId"] == fx.brief_id
    assert match["allowedActions"] == ["end", "propose_sprint"]
    assert match["terms"] == req["terms"]
    assert await fx.db["matches"].count_documents({}) == 1

    for client, role in ((fx.founder, "founder"), (asha, "candidate")):
        m = await client.get(f"/matches/{match['id']}")
        assert m.status_code == 200 and m.json()["data"]["viewerRole"] == role
        lst = await client.get(f"/matches?role={role}")
        assert [x["id"] for x in lst.json()["data"]] == [match["id"]]
    actions = await fx.audit_actions()
    assert "match_request.created" in actions and "match_request.accepted" in actions
    events = [d async for d in fx.db["audit_events"].find({})]
    assert "reconciliation answers" not in json.dumps(events, default=str)


async def test_enforces_ownership_participation_and_role_on_every_route(cf, create_user):
    fx, iid = await with_report(cf)
    req = (await fx.send_request(iid, "asha")).json()["data"]
    fx.users["rival"] = await create_user("rival@demo.test", ["founder"], cohort_id="demo-v3.0")
    rival = await fx.as_("rival")
    probe = await rival.post("/match-requests", {
        "briefId": fx.brief_id, "interviewId": iid, "candidateUserId": fx.users["asha"].id,
        "message": "",
    }, idempotent=True)
    assert probe.status_code == 404
    assert (await rival.get(f"/match-requests/{req['id']}")).status_code == 404
    assert (await rival.post(f"/match-requests/{req['id']}/withdraw", {},
                             idempotent=True)).status_code == 404
    dev = await fx.as_("dev")
    assert (await dev.get(f"/match-requests/{req['id']}")).status_code == 404
    assert (await dev.post(f"/match-requests/{req['id']}/accept", {},
                           idempotent=True)).status_code == 404
    assert (await fx.founder.post(f"/match-requests/{req['id']}/accept", {},
                                  idempotent=True)).status_code == 403
    asha = await fx.as_("asha")
    assert (await asha.post(f"/match-requests/{req['id']}/withdraw", {},
                            idempotent=True)).status_code == 403
    assert (await asha.get("/match-requests?box=sent")).status_code == 403
    assert (await fx.founder.get("/match-requests?box=inbox")).status_code == 403
    assert (await rival.get("/match-requests?box=sent")).json()["data"] == []


async def test_requires_completed_report_same_pair_consent_and_current_gates(cf):
    fx = await cf()
    pending = (await fx.f.invite(fx.founder, "dev"))["id"]
    early = await fx.send_request(pending, "dev")
    assert early.status_code == 409 and early.json()["error"]["code"] == "INVALID_STATE"
    iid = await fx.evaluated_interview("asha")
    assert (await fx.send_request(iid, "dev")).status_code == 404
    # Changed gates: the candidate's hours dropped below the brief's mandatory minimum.
    uid = fx.users["asha"].id
    original = (await fx.c.profile_store.find_candidate(uid)).available_hours_per_week
    await fx.db["candidate_profiles"].update_one({"userId": ObjectId(uid)},
                                                 {"$set": {"availableHoursPerWeek": 2}})
    gated = await fx.send_request(iid, "asha")
    assert gated.json()["error"]["code"] == "GATE_CHANGED"
    await fx.db["candidate_profiles"].update_one({"userId": ObjectId(uid)},
                                                 {"$set": {"availableHoursPerWeek": original}})
    asha = await fx.as_("asha")
    await asha.post(f"/interviews/{iid}/consent/withdraw", {})
    withdrawn = await fx.send_request(iid, "asha")
    assert withdrawn.status_code == 409 and withdrawn.json()["error"]["code"] == "INVALID_STATE"


async def test_one_request_per_brief_and_candidate_idempotent_replays(cf):
    fx, iid = await with_report(cf)
    key = "0b1f0c7e-5f7a-4c9b-9a51-1f3a7c1d2e3f"
    body = {"briefId": fx.brief_id, "interviewId": iid, "candidateUserId": fx.users["asha"].id,
            "message": "Hi"}
    first = await fx.founder.post("/match-requests", body, idempotent=key)
    replay = await fx.founder.post("/match-requests", body, idempotent=key)
    assert first.status_code == 201 and replay.status_code == 201
    assert replay.json()["data"]["id"] == first.json()["data"]["id"]
    conflict = await fx.founder.post("/match-requests", {**body, "message": "Other"}, idempotent=key)
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    dup = await fx.founder.post("/match-requests", body, idempotent=True)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "DUPLICATE_PAIR"
    asha = await fx.as_("asha")
    declined = await asha.post(f"/match-requests/{first.json()['data']['id']}/decline",
                               {"reason": "Busy"}, idempotent=True)
    d = declined.json()["data"]
    assert d["status"] == "declined" and d["responseReason"] == "Busy"
    again = await fx.founder.post("/match-requests", body, idempotent=True)
    assert again.json()["error"]["code"] == "DUPLICATE_PAIR"
    assert await fx.db["match_requests"].count_documents({}) == 1


async def test_simultaneous_creates_leave_one_request_and_accepts_one_match(cf):
    fx, iid = await with_report(cf)
    body = {"briefId": fx.brief_id, "interviewId": iid, "candidateUserId": fx.users["asha"].id,
            "message": ""}
    a, b = await asyncio.gather(fx.founder.post("/match-requests", body, idempotent=True),
                                fx.founder.post("/match-requests", body, idempotent=True))
    assert sorted([a.status_code, b.status_code]) == [201, 409]
    assert await fx.db["match_requests"].count_documents({}) == 1
    rid = (a if a.status_code == 201 else b).json()["data"]["id"]
    asha, asha2 = await fx.as_("asha"), await fx.as_("asha")
    x, y = await asyncio.gather(asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True),
                                asha2.post(f"/match-requests/{rid}/accept", {}, idempotent=True))
    assert x.status_code == 200, x.text
    assert y.status_code == 200, y.text
    assert x.json()["data"]["match"]["id"] == y.json()["data"]["match"]["id"]
    assert await fx.db["matches"].count_documents({}) == 1


async def test_a_failed_match_insert_rolls_the_acceptance_back(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    store = fx.c.match_store
    original = store.insert

    async def failing(*_a, **_k):
        raise RuntimeError("simulated write failure")

    store.insert = failing
    asha = await fx.as_("asha")
    res = await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)
    assert res.status_code == 500
    store.insert = original
    assert (await fx.c.match_request_store.find_by_id(rid)).status == "pending"
    assert await fx.db["matches"].count_documents({}) == 0
    assert (await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)).status_code == 200


async def test_requests_expire_after_7_days_in_handlers(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    asha = await fx.as_("asha")
    await fx.later(7 * DAY)
    res = await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)
    assert res.status_code == 409 and res.json()["error"]["code"] == "EXPIRED"
    view = (await asha.get(f"/match-requests/{rid}")).json()["data"]
    assert view["status"] == "expired" and view["allowedActions"] == []
    assert await fx.db["matches"].count_documents({}) == 0
    assert (await fx.send_request(iid, "asha")).json()["error"]["code"] == "DUPLICATE_PAIR"


async def test_the_sweep_expires_pending_requests_durably(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    fx.clock.advance(days=7, milliseconds=1)
    assert (await fx.c.collaboration.sweep())["expired"] == 1
    assert (await fx.c.match_request_store.find_by_id(rid)).status == "expired"


async def test_founder_withdraws_and_closing_the_brief_withdraws_pending(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    w = await fx.founder.post(f"/match-requests/{rid}/withdraw", {"reason": "Role filled"},
                              idempotent=True)
    assert w.json()["data"]["status"] == "withdrawn"
    assert w.json()["data"]["withdrawReason"] == "founder_withdrew"
    again = await fx.founder.post(f"/match-requests/{rid}/withdraw", {}, idempotent=True)
    assert again.json()["data"]["status"] == "withdrawn"
    asha = await fx.as_("asha")
    assert (await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)).status_code == 409


async def test_closing_the_brief_withdraws_pending_requests(cf):
    gx, giid = await with_report(cf)
    grid = (await gx.send_request(giid, "asha")).json()["data"]["id"]
    close = await gx.founder.post(f"/startups/{gx.brief_id}/close", {"reason": "Paused"},
                                  idempotent=True)
    assert close.status_code == 200, close.text
    rec = await gx.c.match_request_store.find_by_id(grid)
    assert rec.status == "withdrawn" and rec.withdraw_reason == "brief_closed"


async def test_a_daily_founder_limit_of_20_requests_applies(cf):
    fx, iid = await with_report(cf)
    seed = (await fx.send_request(iid, "asha")).json()["data"]
    base = await fx.c.match_request_store.find_by_id(seed["id"])
    for i in range(20):
        oid = f"{'f' * 22}{i:02d}"
        assert await fx.c.match_request_store.insert(
            base.model_copy(update={"id": oid, "brief_id": oid, "rev": 0})) == "created"
    await fx.db["match_requests"].delete_one({"_id": ObjectId(seed["id"])})
    res = await fx.send_request(iid, "asha")
    assert res.status_code == 429
    assert res.headers.get("retry-after") == "3600"


# ------------------------------------------------------------------ match lifecycle
async def test_either_participant_ends_an_active_match(cf):
    fx = await cf()
    m = await fx.matched()
    match = m["match"]
    ended = await m["candidate"].post(f"/matches/{match['id']}/end",
                                      {"reason": "Timing does not work"}, idempotent=True)
    assert ended.status_code == 200
    d = ended.json()["data"]
    assert d["status"] == "ended" and d["endReason"] == "participant_ended"
    assert d["endNote"] == "Timing does not work" and d["allowedActions"] == []
    assert (await fx.founder.get(f"/matches/{match['id']}")).json()["data"]["status"] == "ended"
    sprint = await fx.founder.post(f"/matches/{match['id']}/sprints", fx.proposal(), idempotent=True)
    assert sprint.status_code == 409
    again = await fx.founder.post(f"/matches/{match['id']}/end", {"reason": "x"}, idempotent=True)
    assert again.json()["data"]["status"] == "ended"
    assert again.json()["data"]["endNote"] == "Timing does not work"


async def test_an_active_match_with_no_sprint_ends_after_30_days(cf):
    fx = await cf()
    m = await fx.matched()
    await fx.later(31 * DAY)
    assert (await fx.c.collaboration.sweep())["dormant"] == 1
    d = (await fx.founder.get(f"/matches/{m['match']['id']}")).json()["data"]
    assert d["status"] == "ended" and d["endReason"] == "inactivity"


async def test_outsiders_cannot_read_a_match(cf):
    fx = await cf()
    m = await fx.matched()
    dev = await fx.as_("dev")
    assert (await dev.get(f"/matches/{m['match']['id']}")).status_code == 404
    assert (await dev.post(f"/matches/{m['match']['id']}/end", {"reason": "x"},
                           idempotent=True)).status_code == 404


# ------------------------------------------------------------------ review regressions
async def test_a_brief_closed_during_acceptance_never_leaves_an_active_match(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    guards = fx.c.relationship_guards
    touch = guards.touch

    async def closing_touch(a, b, tx=None):
        await close_brief(fx)
        return await touch(a, b, tx)

    guards.touch = closing_touch
    asha = await fx.as_("asha")
    assert (await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)).status_code == 409
    guards.touch = touch
    assert await fx.db["matches"].count_documents({"status": "active"}) == 0


async def test_a_brief_closed_right_after_the_match_insert_ends_the_new_match(cf):
    gx, giid = await with_report(cf)
    grid = (await gx.send_request(giid, "asha")).json()["data"]["id"]
    store = gx.c.match_store
    insert = store.insert

    async def closing_insert(m, tx=None):
        res = await insert(m, tx)
        await close_brief(gx)
        return res

    store.insert = closing_insert
    asha2 = await gx.as_("asha")
    res = await asha2.post(f"/match-requests/{grid}/accept", {}, idempotent=True)
    store.insert = insert
    match = res.json()["data"]["match"]
    assert match["status"] == "ended" and match["endReason"] == "brief_closed"


async def test_the_sweep_repairs_an_accepted_request_whose_match_was_lost(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    asha = await fx.as_("asha")
    await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)
    await fx.db["matches"].delete_many({})  # simulate a crash between the two writes
    assert (await fx.c.collaboration.sweep())["repaired"] == 1
    assert await fx.c.match_store.find_by_request(rid) is not None


async def test_the_founder_finds_the_request_for_one_interview_directly(cf):
    fx, iid = await with_report(cf)
    rid = (await fx.send_request(iid, "asha")).json()["data"]["id"]
    res = await fx.founder.get(f"/match-requests?box=sent&interviewId={iid}&limit=1")
    assert [r["id"] for r in res.json()["data"]] == [rid]
    none = await fx.founder.get(f"/match-requests?box=sent&interviewId={'a' * 24}")
    assert none.json()["data"] == []


async def test_list_queries_are_strict(cf):
    fx = await cf()
    r = await fx.founder.get("/match-requests?box=sent&nope=1")
    assert r.status_code == 422 and "query.nope" in r.json()["error"]["fieldErrors"]
    r = await fx.founder.get("/match-requests")
    assert r.status_code == 422 and "query.box" in r.json()["error"]["fieldErrors"]
    r = await fx.founder.get("/matches?role=admin")
    assert r.status_code == 422
    assert (await fx.founder.get(f"/match-requests/{'z' * 24}")).status_code == 404
