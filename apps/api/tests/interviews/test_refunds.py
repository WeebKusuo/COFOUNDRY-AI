"""Interview requests are never charged for interviews the platform cannot run, and invitations
that end without the interview ever starting give their request back (audit gap L62).

* ``POST /interviews`` answers 503 SERVICE_UNAVAILABLE before charging when the AI interviewer
  is not configured; ``GET /interviews/availability`` says so up front.
* Declined, expired, cancelled (either side, brief closed) and consent-withdrawn-before-start
  invitations release the request when ``REFUND_UNSTARTED_INTERVIEW_REQUESTS`` is on (default),
  once per interview id, audited as ``interview.request_refunded``. A started interview is never
  refunded.
"""

from __future__ import annotations

from bson import ObjectId

from cofoundry_api.ai import AiProviderRegistry

from .fixture import InterviewFixture
from .test_quota import body, plan, search, sessions_of, three_used


async def usage_rows(f: InterviewFixture) -> int:
    return await f.db["interview_quota_usage"].count_documents(
        {"founderUserId": ObjectId(f.users["founder"].id)}
    )


async def refund_events(f: InterviewFixture, iid: str) -> list:
    return [e for e in await f.c.audit.list_for_target("interview", iid)
            if e.action == "interview.request_refunded"]


# ------------------------------------------------------------------ AI interviewer disabled
async def test_invitations_are_refused_before_charging_when_the_ai_interviewer_is_off(build_iv):
    f = await build_iv(ai=AiProviderRegistry())
    founder = await f.as_("founder")
    avail = await founder.get("/interviews/availability")
    assert avail.status_code == 200, avail.text
    a = avail.json()["data"]
    assert a["interviewsAvailable"] is False and "not configured" in a["message"]
    assert a["refundsUnstartedInvitations"] is True

    batch = await search(founder, f.brief_id)
    r = await founder.post("/interviews", body(f, f.brief_id, "asha", batch), idempotent=True)
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "No interview request was used" in r.json()["error"]["message"]
    p = await plan(founder)
    assert p["freeUsed"] == 0 and p["freeRemaining"] == 3
    assert await sessions_of(f) == 0 and await usage_rows(f) == 0
    # Other validation keeps its own answer.
    dup_batch = await founder.post("/interviews", body(f, f.brief_id, "kabir", batch), idempotent=True)
    assert dup_batch.json()["error"]["code"] == "STALE_RECOMMENDATION"


async def test_availability_when_the_interviewer_is_configured(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    a = (await founder.get("/interviews/availability")).json()["data"]
    assert a["interviewsAvailable"] is True and a["message"] is None
    assert a["providers"] == ["mock:mock-deterministic-v1"]
    assert a["codeExecution"]["available"] is True
    assert (await founder.get("/interviews/availability?x=1")).status_code == 422


# ------------------------------------------------------------------ refunds for unstarted invitations
async def test_a_declined_invitation_gives_the_request_back_once(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]
    assert (await plan(founder))["freeUsed"] == 1
    asha = await f.as_("asha")
    r = await asha.post(f"/interviews/{iid}/decline", {"reason": "Busy this month"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "declined"
    p = await plan(founder)
    assert p["freeUsed"] == 0 and p["freeRemaining"] == 3
    assert await usage_rows(f) == 0
    events = await refund_events(f, iid)
    assert len(events) == 1
    assert events[0].metadata == {"founderUserId": f.users["founder"].id, "fromStatus": "invited",
                                  "endStatus": "declined", "reason": "declined"}
    # Replays and a second release never refund twice.
    again = await asha.post(f"/interviews/{iid}/decline", {})
    assert again.status_code == 200
    assert await f.c.billing.release_interview_request(iid) is False
    assert (await plan(founder))["freeUsed"] == 0
    assert len(await refund_events(f, iid)) == 1


async def test_cancellations_expiry_and_consent_withdrawal_before_start_are_refunded(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    other, b2 = await three_used(f, founder)
    assert (await plan(founder))["freeRemaining"] == 0
    rows = {
        (r["briefId"], r["candidateUserId"]): r["id"]
        for r in await f.c.interview_store.list({"founderUserId": f.users["founder"].id}, None, 10)
    }
    asha_main = rows[(f.brief_id, f.users["asha"].id)]
    dev_main = rows[(f.brief_id, f.users["dev"].id)]
    asha_other = rows[(other, f.users["asha"].id)]

    # Founder cancels an invited interview.
    assert (await founder.post(f"/interviews/{dev_main}/cancel", {"reason": "Role filled"})).status_code == 200
    assert (await plan(founder))["freeRemaining"] == 1
    # Accepted, then consent withdrawn before the start.
    asha = await f.as_("asha")
    await f.acknowledge(asha, asha_main)
    await f.accept(asha, asha_main)
    await f.idle()
    w = await asha.post(f"/interviews/{asha_main}/consent/withdraw", {})
    assert w.json()["data"]["cancellationReason"] == "consent_withdrawn"
    assert (await plan(founder))["freeRemaining"] == 2
    # Expiry after seven days (reconciled by the sweeper).
    f.later(days=7, seconds=1)
    await f.c.interviews.sweep()
    assert (await f.record(asha_other))["status"] == "expired"
    await f.relogin(founder)
    assert (await plan(founder))["freeRemaining"] == 3
    reasons = {(await refund_events(f, i))[0].metadata["reason"] for i in (dev_main, asha_main, asha_other)}
    assert reasons == {"founder_cancelled", "consent_withdrawn", "expired"}
    # The refunded requests can be used again without a subscription.
    fresh = await search(founder, f.brief_id)
    again = await founder.post("/interviews", body(f, f.brief_id, "dev", fresh), idempotent=True)
    assert again.status_code == 409  # the pair keeps its one interview...
    assert again.json()["error"]["code"] == "DUPLICATE_PAIR"
    ok = await founder.post("/interviews", body(f, other, "dev", await search(founder, other)),
                            idempotent=True)
    assert ok.status_code == 201, ok.text  # ...but the allowance is back


async def test_closing_the_brief_refunds_its_unstarted_invitations(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    batch = await f.search(founder)
    for local in ("asha", "dev"):
        await f.invite(founder, local, batch)
    assert (await plan(founder))["freeUsed"] == 2
    close = await founder.post(f"/startups/{f.brief_id}/close", {"reason": "Hired"}, idempotent=True)
    assert close.status_code == 200, close.text
    assert (await plan(founder))["freeUsed"] == 0
    events = [e for e in await f.c.audit.list_recent(limit=50, action_prefix="interview.")
              if e.action == "interview.cancelled"]
    assert {e.metadata["reason"] for e in events} == {"brief_closed"}
    assert all(e.actor_id is None and e.metadata["byRole"] == "system" for e in events)


async def test_a_started_interview_is_never_refunded(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]
    asha = await f.as_("asha")
    await f.acknowledge(asha, iid)
    await f.accept(asha, iid)
    await f.seed_resume("asha")
    await f.start(asha, iid)
    r = await asha.post(f"/interviews/{iid}/cancel", {"reason": "Something came up"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "cancelled"
    assert (await plan(founder))["freeUsed"] == 1
    assert await refund_events(f, iid) == []


async def test_refunds_can_be_switched_off(build_iv, settings_factory):
    f = await build_iv(settings=settings_factory(REFUND_UNSTARTED_INTERVIEW_REQUESTS="false"))
    founder = await f.as_("founder")
    assert (await founder.get("/interviews/availability")).json()["data"][
        "refundsUnstartedInvitations"] is False
    iid = (await f.invite(founder, "asha"))["id"]
    asha = await f.as_("asha")
    assert (await asha.post(f"/interviews/{iid}/decline", {})).status_code == 200
    assert (await plan(founder))["freeUsed"] == 1
    assert await refund_events(f, iid) == []


async def test_a_failed_refund_never_fails_the_status_change(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]

    async def broken(_iid, tx=None):
        raise RuntimeError("billing store down")

    real = f.c.billing.release_interview_request
    f.c.billing.release_interview_request = broken
    asha = await f.as_("asha")
    r = await asha.post(f"/interviews/{iid}/decline", {})
    assert r.status_code == 200 and r.json()["data"]["status"] == "declined"
    assert await refund_events(f, iid) == []
    assert (await plan(founder))["freeUsed"] == 1
    # The refund is not lost (reviewer finding): the session keeps a durable marker and the
    # sweeper retries the release once billing works again.
    assert (await f.record(iid))["requestRefundPending"] == "invited"
    await f.c.interviews.sweep()  # still failing: kept for the next sweep
    assert (await f.record(iid))["requestRefundPending"] == "invited"
    f.c.billing.release_interview_request = real
    await f.c.interviews.sweep()
    assert (await plan(founder))["freeUsed"] == 0 and await usage_rows(f) == 0
    assert "requestRefundPending" not in await f.record(iid)
    events = await refund_events(f, iid)
    assert len(events) == 1 and events[0].metadata["fromStatus"] == "invited"
    # Later sweeps never refund again.
    await f.c.interviews.sweep()
    assert len(await refund_events(f, iid)) == 1


async def test_a_crash_between_the_status_change_and_the_refund_is_recovered(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]

    async def died_after_commit(_from_status, _nxt):  # the process stops right after the commit
        return None

    service = f.c.interviews
    original = service._refund_unstarted
    service._refund_unstarted = died_after_commit
    asha = await f.as_("asha")
    assert (await asha.post(f"/interviews/{iid}/decline", {})).status_code == 200
    assert (await plan(founder))["freeUsed"] == 1
    assert (await f.record(iid))["requestRefundPending"] == "invited"
    service._refund_unstarted = original
    await service.sweep()
    assert (await plan(founder))["freeUsed"] == 0
    assert len(await refund_events(f, iid)) == 1
    # A started interview never gets the marker.
    iid2 = (await f.invite(founder, "dev"))["id"]
    dev = await f.as_("dev")
    await f.acknowledge(dev, iid2)
    await f.accept(dev, iid2)
    await f.seed_resume("dev")
    await f.start(dev, iid2)
    assert (await dev.post(f"/interviews/{iid2}/cancel", {"reason": "Busy"})).status_code == 200
    assert "requestRefundPending" not in await f.record(iid2)
    await service.sweep()
    assert (await plan(founder))["freeUsed"] == 1


async def test_no_refund_marker_when_refunds_are_off(build_iv, settings_factory):
    f = await build_iv(settings=settings_factory(REFUND_UNSTARTED_INTERVIEW_REQUESTS="false"))
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]
    asha = await f.as_("asha")
    assert (await asha.post(f"/interviews/{iid}/decline", {})).status_code == 200
    assert "requestRefundPending" not in await f.record(iid)
    await f.c.interviews.sweep()
    assert (await plan(founder))["freeUsed"] == 1
