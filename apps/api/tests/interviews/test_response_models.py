"""Response contract of the interview routes (audit gap M1): every route documents its body with
``response_model=Envelope[...]`` and real responses must round-trip through that model exactly —
a field the model does not declare, or a declared field the response lacks, fails here."""

from __future__ import annotations

import asyncio
from typing import Any

from cofoundry_api.ai import ProviderCallError
from cofoundry_api.core.models import Envelope, ListEnvelope
from cofoundry_api.interviews.routes import router
from cofoundry_api.interviews.schemas import (
    EvaluationRetryData,
    HeartbeatData,
    HumanReviewView,
    InterviewAvailability,
    InterviewSessionView,
    InterviewSummary,
    ReportResponse,
    ReviewData,
)

from .audio_files import webm_opus
from .fixture import Spy, mock_run
from .test_evaluation import SOLVED, STRONG

Session = Envelope[InterviewSessionView]


def conforms(model: Any, res, status: int = 200) -> dict:
    assert res.status_code == status, res.text
    body = res.json()
    validated = model.model_validate(body)
    assert validated.model_dump(by_alias=True, mode="json", exclude_unset=True) == body
    return body["data"]


def test_every_interview_route_declares_its_response():
    for route in router.routes:
        binary = route.path.endswith(("/speech", "/voice-test"))
        assert binary or route.response_model is not None, route.path


async def test_a_whole_interview_matches_the_documented_models(build_iv):
    state = {"fail": True}

    async def comm(inp, ctx):
        if state["fail"]:
            raise ProviderCallError("upstream_failed", "502")
        return await mock_run("communication_evaluation")(inp, ctx)

    f = await build_iv(ai=Spy({"communication_evaluation": comm}).registry)
    founder = await f.as_("founder")
    asha = await f.as_("asha")
    conforms(Envelope[InterviewAvailability], await founder.get("/interviews/availability"))
    batch = await f.search(founder)
    created = conforms(Session, await founder.post("/interviews", {
        "briefId": f.brief_id, "candidateUserId": f.users["asha"].id, "batchId": batch["batchId"],
    }, idempotent=True), 201)
    iid = created["id"]
    conforms(ListEnvelope[InterviewSummary], await founder.get("/interviews?role=founder"))
    conforms(ListEnvelope[InterviewSummary], await asha.get("/interviews?role=candidate"))
    conforms(Session, await asha.get(f"/interviews/{iid}"))  # invited, readiness: no resume
    conforms(Session, await asha.post(f"/interviews/{iid}/brief-access", {
        "confidentialityAcknowledged": True, "noticeVersion": "conf-v3.0"}))
    view = (await asha.get(f"/interviews/{iid}")).json()["data"]
    conforms(Session, await asha.post(f"/interviews/{iid}/accept", {
        "briefVersion": view["briefVersion"], "profileRevision": view["currentProfileRevision"],
        "consent": {"policyVersion": "interview-ai-v1", "items": {
            "assessment": True, "external_ai_processing": True, "speech_transcription": True}},
    }))
    await f.seed_resume("asha")
    conforms(Session, await asha.post(f"/interviews/{iid}/prepare", {}))
    await f.idle()
    conforms(Session, await asha.get(f"/interviews/{iid}"))  # readiness ready
    conforms(Session, await founder.get(f"/interviews/{iid}"))
    h = {"X-Interview-Client": "11111111-2222-4333-8444-555555555555"}
    conforms(Session, await asha.post(f"/interviews/{iid}/start", {}, headers=h))
    await f.idle()
    conforms(Session, await asha.post(f"/interviews/{iid}/attach", {}, headers=h))
    conforms(Envelope[HeartbeatData], await asha.post(f"/interviews/{iid}/heartbeat", {}, headers=h))
    v = conforms(Session, await asha.post(f"/interviews/{iid}/turns/1/audio",
                                          raw=(webm_opus(2), "audio/webm"), headers=h))
    assert v["turns"][1]["draft"] is not None
    conforms(Session, await asha.post(f"/interviews/{iid}/turns/1/answer",
                                      {"text": STRONG, "inputMode": "voice"}, headers=h))
    await f.idle()
    conforms(Session, await asha.post(f"/interviews/{iid}/next-question", {}, headers=h))
    await f.idle()
    cur = (await f.get(asha, iid, h["X-Interview-Client"]))["currentTurnIndex"]
    conforms(Session, await asha.post(f"/interviews/{iid}/turns/{cur}/answer",
                                      {"text": STRONG, "inputMode": "typed"}, headers=h))
    await f.idle()
    conforms(Session, await asha.post(f"/interviews/{iid}/conversation/finish", {"confirm": True},
                                      headers=h))
    await f.idle()
    conforms(Session, await asha.put(f"/interviews/{iid}/coding/draft",
                                     {"language": "python", "code": "def x(): pass"}, headers=h))
    conforms(Session, await asha.post(f"/interviews/{iid}/coding/run",
                                      {"language": "javascript", "code": SOLVED}, headers=h))
    conforms(Session, await asha.post(f"/interviews/{iid}/coding/submit", {
        "language": "javascript", "code": SOLVED, "explanation": "A set.", "confirm": True}, headers=h))
    pending = conforms(Envelope[ReportResponse], await founder.get(f"/interviews/{iid}/report"))
    assert pending["state"] == "pending"
    await f.drain_jobs()  # communication keeps failing: the evaluation fails
    failed = conforms(Envelope[ReportResponse], await asha.get(f"/interviews/{iid}/report"))
    assert failed["pending"]["evaluationStatus"] == "failed"
    state["fail"] = False
    conforms(Envelope[EvaluationRetryData], await founder.post(f"/interviews/{iid}/evaluation/retry", {}))
    await f.drain_jobs()
    ready = conforms(Envelope[ReportResponse], await founder.get(f"/interviews/{iid}/report"))
    assert ready["state"] == "ready" and ready["report"]["humanReview"] is None
    mine = conforms(Envelope[ReportResponse], await asha.get(f"/interviews/{iid}/report"))
    assert "humanReview" not in mine["report"]
    conforms(Envelope[ReviewData], await founder.get(f"/interviews/{iid}/review"))
    saved = conforms(Envelope[HumanReviewView], await founder.put(f"/interviews/{iid}/review", {
        "expectedRevision": 0,
        "areaReviews": [{"area": "technical", "verdict": "agree", "humanScore": 70, "note": "ok"}],
        "answerFlags": [], "overallNote": "", "decision": "hold",
    }))
    assert saved["revision"] == 1
    got = conforms(Envelope[ReviewData], await founder.get(f"/interviews/{iid}/review"))
    assert got["review"]["revision"] == 1
    with_review = conforms(Envelope[ReportResponse], await founder.get(f"/interviews/{iid}/report"))
    assert with_review["report"]["humanReview"]["revision"] == 1
    # The submitted session as both participants see it.
    conforms(Session, await founder.get(f"/interviews/{iid}"))
    conforms(Session, await asha.get(f"/interviews/{iid}"))
    # Quarantined report and consent withdrawal (founder loses access, candidate keeps it).
    await f.c.interviews.set_report_quarantine(iid)
    q = conforms(Envelope[ReportResponse], await asha.get(f"/interviews/{iid}/report"))
    assert q["report"]["quarantine"] is not None
    conforms(Session, await asha.post(f"/interviews/{iid}/consent/withdraw", {}))
    conforms(Session, await asha.get(f"/interviews/{iid}"))


async def test_ended_invitations_match_the_documented_models(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    batch = await f.search(founder)
    a = (await f.invite(founder, "asha", batch))["id"]
    d = (await f.invite(founder, "dev", batch))["id"]
    asha = await f.as_("asha")
    conforms(Session, await asha.post(f"/interviews/{a}/decline", {"reason": "Busy"}))
    conforms(Session, await founder.post(f"/interviews/{d}/cancel", {"reason": "Filled"}))
    dev = await f.as_("dev")
    conforms(Session, await dev.get(f"/interviews/{d}"))
    await asyncio.sleep(0)
