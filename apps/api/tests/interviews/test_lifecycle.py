"""Port of apps/server/test/interviews.lifecycle.test.ts (Phase 7: invitations, acceptance,
consent, resume readiness and session start)."""

from __future__ import annotations

import json
import re
import uuid

import pytest

from cofoundry_api.ai import AiProviderRegistry
from cofoundry_api.profiles.models import ConsentKey
from cofoundry_api.shared import INTERVIEW_CONSENT_ITEMS, INTERVIEW_CONSENT_POLICY_VERSION, INTERVIEW_INTRO_TEXT
from cofoundry_api.shared._jscompat import epoch_ms
from cofoundry_api.core.models import parse_iso

from .fixture import InterviewFixture


def ms(iso_value: str) -> int:
    return epoch_ms(parse_iso(iso_value))


def consent(**items) -> dict:
    return {
        "policyVersion": INTERVIEW_CONSENT_POLICY_VERSION,
        "items": {"assessment": True, "external_ai_processing": True, "speech_transcription": True,
                  **items},
    }


async def set_profile(f: InterviewFixture, local: str, **changes) -> None:
    uid = f.users[local].id
    doc = await f.db["candidate_profiles"].find_one({"userId": __import__("bson").ObjectId(uid)})
    await f.db["candidate_profiles"].update_one({"_id": doc["_id"]}, {"$set": changes})


async def has_assessment_consent(f: InterviewFixture, local: str, iid: str) -> bool:
    return await f.c.profile_store.has_active_consent(
        ConsentKey(user_id=f.users[local].id, purpose="assessment", target_id=iid)
    )


# ------------------------------------------------------------------ Phase 7 — invitations
async def test_founder_invites_a_recommended_candidate_and_the_candidate_sees_it(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    view = await f.invite(founder, "asha")
    assert view["status"] == "invited" and view["viewerRole"] == "founder"
    assert view["candidate"]["displayName"] == "Asha"
    assert view["turns"] == [] and isinstance(view["fullBrief"], dict)
    assert ms(view["expiresAt"]) - ms(view["invitedAt"]) == 7 * 24 * 3600_000
    assert "cancel" in view["allowedActions"]

    asha = await f.as_("asha")
    lst = await asha.get("/interviews?role=candidate")
    assert lst.status_code == 200
    items = lst.json()["data"]
    assert len(items) == 1
    assert items[0]["allowedActions"] == ["acknowledge_brief", "decline"]
    mine = await f.get(asha, view["id"])
    assert mine["fullBrief"] is None
    assert not re.search(r'"problem"|"solution"', json.dumps(mine["brief"]))


async def test_enforces_fresh_batches_listed_candidates_ownership_and_uniqueness(build_iv, create_user):
    f = await build_iv()
    founder = await f.as_("founder")
    batch = await f.search(founder)

    def body(local, batch_id=batch["batchId"]):
        return {"briefId": f.brief_id, "candidateUserId": f.users[local].id, "batchId": batch_id}

    # Kabir fails a hard gate, so he is not in the batch.
    r = await founder.post("/interviews", body("kabir"), idempotent=True)
    assert r.json()["error"]["code"] == "STALE_RECOMMENDATION"
    # Idempotent replay returns the same invitation.
    k = str(uuid.uuid4())
    first = await founder.post("/interviews", body("asha"), idempotent=k)
    again = await founder.post("/interviews", body("asha"), idempotent=k)
    assert first.status_code == 201
    assert again.json()["data"]["id"] == first.json()["data"]["id"]
    # One interview per brief/candidate pair.
    dup = await founder.post("/interviews", body("asha"), idempotent=True)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "DUPLICATE_PAIR"
    # Another founder cannot probe someone else's brief: 404 whether or not a pair exists.
    f.users["rival"] = await create_user("rival@demo.test", ["founder"], display_name="Rival",
                                         cohort_id="demo-v3.0")
    rival = await f.as_("rival")
    for local in ("asha", "dev"):
        probe = await rival.post("/interviews", body(local), idempotent=True)
        assert probe.status_code == 404
    # Batches expire after 15 minutes.
    f.later(minutes=16)
    r = await founder.post("/interviews", body("dev"), idempotent=True)
    assert r.json()["error"]["code"] == "STALE_RECOMMENDATION"


async def test_revalidates_the_candidate_profile_revision_before_inviting(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    batch = await f.search(founder)
    uid = f.users["dev"].id
    await f.db["candidate_profiles"].update_one({"userId": __import__("bson").ObjectId(uid)},
                                                {"$inc": {"revision": 1}})
    r = await founder.post("/interviews", {"briefId": f.brief_id, "candidateUserId": uid,
                                           "batchId": batch["batchId"]}, idempotent=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_RECOMMENDATION"


async def test_only_founders_invite_at_most_20_per_day(build_iv):
    f = await build_iv()
    asha = await f.as_("asha")
    r = await asha.post("/interviews", {"briefId": f.brief_id, "candidateUserId": f.users["dev"].id,
                                        "batchId": f.brief_id}, idempotent=True)
    assert r.status_code == 403
    founder = await f.as_("founder")
    seeded = await f.invite(founder, "asha")
    template = await f.record(seeded["id"])
    from bson import ObjectId

    for _ in range(19):
        nid = str(ObjectId())
        await f.put_record({**template, "id": nid, "candidateUserId": nid})
    r = await founder.post("/interviews", {
        "briefId": f.brief_id, "candidateUserId": f.users["dev"].id,
        "batchId": (await f.search(founder))["batchId"],
    }, idempotent=True)
    assert r.status_code == 429
    assert r.headers.get("retry-after") is not None


async def test_hides_interviews_from_everyone_except_the_two_participants(build_iv, create_user):
    f = await build_iv()
    founder = await f.as_("founder")
    view = await f.invite(founder, "asha")
    dev = await f.as_("dev")
    assert (await dev.get(f"/interviews/{view['id']}")).status_code == 404
    assert (await dev.post(f"/interviews/{view['id']}/decline", {})).status_code == 404
    f.users["other-founder"] = await create_user("other-founder@example.com", ["founder"],
                                                 cohort_id="demo-v3.0")
    other = await f.as_("other-founder")
    assert (await other.get(f"/interviews/{view['id']}")).status_code == 404
    assert (await other.post(f"/interviews/{view['id']}/cancel", {"reason": "x"})).status_code == 404
    assert (await dev.get("/interviews/not-an-id")).status_code == 404


# ------------------------------------------------------------------ acceptance and consent
@pytest.fixture
async def invited(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]
    asha = await f.as_("asha")
    return f, founder, asha, iid


async def test_releases_the_full_brief_only_after_the_confidentiality_acknowledgement(invited):
    f, _, asha, iid = invited
    assert (await asha.post(f"/interviews/{iid}/accept", {})).status_code == 422
    view = await f.acknowledge(asha, iid)
    assert view["fullBrief"]["id"] == f.brief_id
    assert "accept" in view["allowedActions"]


async def test_requires_assessment_and_external_ai_consent_speech_optional(invited):
    f, _, asha, iid = invited
    await f.acknowledge(asha, iid)
    view = await f.get(asha, iid)
    res = await asha.post(f"/interviews/{iid}/accept", {
        "briefVersion": view["briefVersion"], "profileRevision": view["currentProfileRevision"],
        "consent": consent(external_ai_processing=False, speech_transcription=False),
    })
    assert res.status_code == 422
    assert list(res.json()["error"]["fieldErrors"]) == ["consent.items.external_ai_processing"]
    accepted = await f.accept(asha, iid, speech_transcription=False)
    assert accepted["status"] == "accepted"
    c = accepted["consent"]
    assert c["policyVersion"] == "interview-ai-v1" and c["items"]["speech_transcription"] is False
    assert c["disclosedProviders"] == ["mock:mock-deterministic-v1"] and c["withdrawnAt"] is None
    assert await has_assessment_consent(f, "asha", iid)


def test_never_asks_for_webcam_access_or_video_analysis():
    assert not re.search(r"webcam|camera|video", " ".join(INTERVIEW_CONSENT_ITEMS))


async def test_rejects_a_stale_profile_revision_and_a_profile_that_no_longer_passes_the_gates(invited):
    f, _, asha, iid = invited
    await f.acknowledge(asha, iid)
    view = await f.get(asha, iid)
    stale = await asha.post(f"/interviews/{iid}/accept", {
        "briefVersion": 1, "profileRevision": view["currentProfileRevision"] - 1, "consent": consent(),
    })
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"
    from bson import ObjectId

    uid = ObjectId(f.users["asha"].id)
    doc = await f.db["candidate_profiles"].find_one({"userId": uid})
    await f.db["candidate_profiles"].update_one({"userId": uid}, {"$set": {
        "revision": doc["revision"] + 1,
        "skills": [{**s, "level": 1} for s in doc["skills"]],
    }})
    gated = await asha.post(f"/interviews/{iid}/accept", {
        "briefVersion": 1, "profileRevision": doc["revision"] + 1, "consent": consent(),
    })
    assert gated.status_code == 409 and gated.json()["error"]["code"] == "GATE_CHANGED"


async def test_refuses_acceptance_when_no_ai_provider_is_configured(build_iv):
    off = await build_iv()
    fo = await off.as_("founder")
    iid = (await off.invite(fo, "asha"))["id"]
    # The provider is switched off after the invitation was sent (new invitations get 503).
    off.c.ai = AiProviderRegistry()
    c = await off.as_("asha")
    await off.acknowledge(c, iid)
    v = await off.get(c, iid)
    assert v["readiness"]["interviewer"]["available"] is False
    res = await c.post(f"/interviews/{iid}/accept", {
        "briefVersion": 1, "profileRevision": v["currentProfileRevision"], "consent": consent(),
    })
    assert res.status_code == 503


async def test_declines_are_terminal_expired_invitations_cannot_be_accepted(invited):
    f, founder, asha, iid = invited
    r = await asha.post(f"/interviews/{iid}/decline", {"reason": "Not now"})
    assert r.json()["data"]["status"] == "declined"
    r = await asha.post(f"/interviews/{iid}/brief-access",
                        {"confidentialityAcknowledged": True, "noticeVersion": "conf-v3.0"})
    assert r.status_code == 409

    dev = await f.as_("dev")
    dev_id = (await f.invite(founder, "dev"))["id"]
    await f.acknowledge(dev, dev_id)
    f.later(days=7, seconds=1)
    await f.relogin(dev)
    expired = await f.get(dev, dev_id)
    assert expired["status"] == "expired"
    assert expired["allowedActions"] == []


async def test_founder_or_candidate_can_cancel_closing_the_brief_cancels_too(invited):
    f, founder, asha, iid = invited
    await f.acknowledge(asha, iid)
    await f.accept(asha, iid)
    cancelled = await founder.post(f"/interviews/{iid}/cancel", {"reason": "Role filled"})
    d = cancelled.json()["data"]
    assert d["status"] == "cancelled" and d["cancellationReason"] == "founder_cancelled"
    r = await asha.post(f"/interviews/{iid}/start", {}, headers={"X-Interview-Client": str(uuid.uuid4())})
    assert r.status_code == 409

    dev = await f.as_("dev")
    dev_id = (await f.invite(founder, "dev"))["id"]
    close = await founder.post(f"/startups/{f.brief_id}/close", {"reason": "Hired"}, idempotent=True)
    assert close.status_code == 200, close.text
    assert (await f.get(dev, dev_id))["cancellationReason"] == "brief_closed"


async def test_withdrawing_consent_before_the_interview_cancels_it(invited):
    f, _, asha, iid = invited
    await f.acknowledge(asha, iid)
    await f.accept(asha, iid)
    res = await asha.post(f"/interviews/{iid}/consent/withdraw", {})
    d = res.json()["data"]
    assert d["status"] == "cancelled" and d["cancellationReason"] == "consent_withdrawn"
    assert not await has_assessment_consent(f, "asha", iid)


# ------------------------------------------------------------------ readiness and start
@pytest.fixture
async def accepted(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]
    asha = await f.as_("asha")
    await f.acknowledge(asha, iid)
    await f.accept(asha, iid)
    return f, asha, iid


async def test_blocks_start_without_a_usable_resume(accepted):
    f, asha, iid = accepted
    view = await f.get(asha, iid)
    assert view["readiness"]["resume"]["ready"] is False
    assert view["readiness"]["resume"]["reason"] == "no_resume"
    res = await asha.post(f"/interviews/{iid}/start", {}, headers={"X-Interview-Client": str(uuid.uuid4())})
    assert res.status_code == 409 and res.json()["error"]["code"] == "RESUME_REQUIRED"
    assert re.search(r"Upload your English resume", res.json()["error"]["message"])

    await f.seed_resume("asha", "")
    no_text = await f.get(asha, iid)
    assert no_text["readiness"]["resume"]["ready"] is False
    assert no_text["readiness"]["resume"]["reason"] == "no_text"
    assert re.search(r"scanned", no_text["readiness"]["resume"]["message"])
    r = await asha.post(f"/interviews/{iid}/start", {}, headers={"X-Interview-Client": str(uuid.uuid4())})
    assert r.status_code == 409


async def test_reports_microphone_voice_ai_execution_readiness_without_camera(accepted):
    f, asha, iid = accepted
    await f.seed_resume("asha")
    r = (await f.get(asha, iid))["readiness"]
    assert r["resume"]["ready"] is True
    assert r["speechToText"]["available"] and r["textToSpeech"]["available"]
    assert r["interviewer"]["available"] and r["codeExecution"]["available"]
    assert r["approximateMinutes"] == 40
    assert not re.search(r"camera|webcam|video", json.dumps(r), re.I)


async def test_starts_with_the_fixed_spoken_introduction_and_prepares_the_first_question(accepted):
    f, asha, iid = accepted
    await f.seed_resume("asha")
    view, _ = await f.start(asha, iid)
    assert view["status"] == "in_progress"
    t0 = view["turns"][0]
    assert (t0["index"], t0["kind"], t0["prompt"]) == (0, "intro", INTERVIEW_INTRO_TEXT)
    t1 = view["turns"][1]
    assert (t1["kind"], t1["questionType"], t1["intent"]) == ("question", "background", "new_topic")
    assert view["currentTurnIndex"] == 1
    assert view["generation"]["status"] == "idle"
    started = ms(view["startedAt"])
    assert ms(view["conversationDeadline"]) - started == 20 * 60_000
    assert ms(view["globalDeadline"]) - started == 45 * 60_000
    # Hidden fields never leave the server.
    assert not re.search(r"expectedConcepts|resumeTextForAi|resumeContext|activeClientId", json.dumps(view))
    # The founder sees progress only.
    founder_view = await f.get(await f.as_("founder"), iid)
    assert founder_view["turns"] == []
    assert founder_view["progress"]["questionsAsked"] == 1


async def test_prevents_duplicate_live_sessions(accepted):
    f, asha, iid = accepted
    await f.seed_resume("asha")
    _, first = await f.start(asha, iid)
    second = str(uuid.uuid4())
    seen = await f.get(asha, iid, second)
    assert seen["activeElsewhere"] is True and "resume" in seen["allowedActions"]
    r = await asha.post(f"/interviews/{iid}/attach", {}, headers={"X-Interview-Client": second})
    assert r.status_code == 200
    stale = await asha.post(f"/interviews/{iid}/turns/1/answer", {"text": "hello", "inputMode": "typed"},
                            headers={"X-Interview-Client": first})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "ACTIVE_ELSEWHERE"
    # Starting again is idempotent (attach), never a second session.
    restart = await asha.post(f"/interviews/{iid}/start", {}, headers={"X-Interview-Client": second})
    assert len(restart.json()["data"]["turns"]) == 2


async def test_reconnect_keeps_the_same_question_and_deadlines(accepted):
    f, asha, iid = accepted
    await f.seed_resume("asha")
    view, cid = await f.start(asha, iid)
    f.later(minutes=5)
    back = await f.get(asha, iid, cid)
    assert back["currentTurnIndex"] == view["currentTurnIndex"]
    assert back["conversationDeadline"] == view["conversationDeadline"]
    assert back["activeElsewhere"] is False


async def test_minimises_declined_expired_cancelled_sessions_after_30_days(accepted):
    f, asha, iid = accepted
    await asha.post(f"/interviews/{iid}/consent/withdraw", {})
    f.later(days=31)
    await f.c.interviews.purge_retention()
    rec = await f.record(iid)
    assert rec["minimizedAt"] is not None
    assert rec["profileSnapshot"] is None
    assert rec["status"] == "cancelled"
