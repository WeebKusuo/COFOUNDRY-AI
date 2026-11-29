"""Assessment trust & reliability (product requirement): skill-wise breakdown, reliability
section and the founder's private human review. AI numbers and the rubric are never changed."""

from __future__ import annotations

import json
import re

import pytest
from bson import ObjectId

from cofoundry_api.interviews.report import NO_RECORDINGS_NOTE
from cofoundry_api.interviews.trust import (
    DISCARDED_RATIONALE,
    RELIABILITY_NOTICE,
    reliability,
    skill_breakdown,
    trust_sections,
)
from cofoundry_api.shared import TECHNICAL_DIMENSIONS

from .test_evaluation import flow, submit_code

# ------------------------------------------------------------------ unit: synthetic reports
DIMS = TECHNICAL_DIMENSIONS


def dims(level: int | None, quoted: bool = True, rationale: str = "r") -> dict:
    return {d: {"level": level, "rationale": rationale,
                "evidence": ["a verbatim quote"] if quoted and level is not None else []} for d in DIMS}


def q(index: int, status: str = "evaluated", level: int | None = 3, qtype: str = "fundamentals",
      text: str = "A long enough answer that explains the approach because of the trade-offs involved.",
      quoted: bool = True, **answer):
    score = {"evaluated": None if level is None else level * 25, "skipped": 0}.get(status)
    a = {"text": "" if status == "skipped" else text, "inputMode": "typed", "transcriptConfidence": None,
         "uncertainSegments": 0, "edited": False, "editRatio": None, "skipped": status == "skipped",
         "skipReason": answer.pop("skipReason", "manual_skip" if status == "skipped" else None)}
    a.update(answer)
    return {
        "index": index, "questionType": qtype, "topic": f"t{index}", "prompt": f"Q{index}?",
        "answer": a, "status": status,
        "notAssessedReason": "Correctness could not be assessed from the answer." if status == "not_assessed" else None,
        "score": score,
        "dimensions": dims(level, quoted) if status != "skipped" else None,
        "strengths": [{"point": "p", "evidence": "e"}] if status == "evaluated" and (level or 0) >= 3 else [],
        "gaps": [{"point": "g", "kind": "missing_evidence"}] if status == "evaluated" and (level or 0) < 3 else [],
        "uncertainty": None, "transcriptionIssuesSuspected": False,
        "provenance": {"provider": "groq"},
    }


def report(questions, *, coverage=1.0, evidence="strong", coding="executed", communication="evaluated",
           injection=()):
    return {
        "questions": questions,
        "technical": {"coverage": coverage, "asked": len(questions)},
        "overall": {"evidenceLevel": evidence, "score": 80},
        "coding": None if coding is None else {
            "execution": {"status": coding}, "testsTotal": 10, "testsPassed": 8, "score": 80,
            "review": {"status": "evaluated", "provenance": {"provider": "groq"}},
        },
        "communication": {"status": communication,
                          "notAssessedReason": None if communication == "evaluated" else "No answers to assess.",
                          "provenance": {"provider": "groq"}},
        "injectionFlags": list(injection),
    }


def rec(turns=None, required=("nodejs", "rest-api"), selection="ai"):
    return {
        "turns": turns or [],
        "briefFull": {"requiredSkills": [{"skillId": s} for s in required]},
        "coding": {"selection": {"method": selection}},
    }


def six():
    return [q(i + 1) for i in range(6)]


def test_strong_only_with_coverage_answers_quotes_executed_code_and_no_failures():
    r = reliability(report(six()), rec())
    assert r["evidenceStrength"] == "strong"
    assert r["notice"] == RELIABILITY_NOTICE
    assert "NOT a probability" in r["notice"]
    assert r["measures"]["judgmentsWithQuotes"] == 36 and r["measures"]["judgmentsTotal"] == 36
    assert any("verbatim quote (100%)" in b for b in r["basis"])
    assert any("executed against 10 deterministic test(s); 8 passed" in b for b in r["basis"])


@pytest.mark.parametrize("change, expected", [
    ({"coding": "unavailable"}, "moderate"),          # code not executed
    ({"coding": None}, "moderate"),                   # no coding round
    ({"coverage": 0.7}, "moderate"),                  # coverage below 80 %
    ({"evidence": "insufficient"}, "insufficient"),   # rubric says insufficient
])
def test_evidence_strength_rules(change, expected):
    assert reliability(report(six(), **change), rec())["evidenceStrength"] == expected


def test_a_failed_answer_evaluation_prevents_strong():
    qs = [*six(), q(7, status="not_assessed", level=None)]
    r = reliability(report(qs), rec())
    assert r["evidenceStrength"] == "moderate"
    assert {"questionIndex": 7, "area": "technical",
            "reason": "Correctness could not be assessed from the answer."} in r["missingEvidence"]


def test_few_or_unquoted_judgments_are_limited_or_insufficient():
    assert reliability(report([q(1), q(2)]), rec())["evidenceStrength"] == "insufficient"
    assert reliability(report([q(1), q(2), q(3)]), rec())["evidenceStrength"] == "limited"
    half = [q(i + 1, quoted=i % 2 == 0) for i in range(6)]
    r = reliability(report(half), rec())
    assert r["evidenceStrength"] == "limited"
    assert r["measures"]["judgmentsWithQuotes"] == 18
    # moderate needs >= 4 answers and >= 60 % quoted
    mostly = [q(i + 1, quoted=i != 0) for i in range(5)]
    assert reliability(report(mostly, coding=None), rec())["evidenceStrength"] == "moderate"


def test_missing_evidence_lists_what_was_not_assessed():
    discarded = q(3)
    discarded["dimensions"]["reasoning"] = {"level": None, "rationale": DISCARDED_RATIONALE, "evidence": []}
    discarded["dimensions"]["consistency"] = {"level": None, "rationale": "no evidence", "evidence": []}
    qs = [q(1), q(2, status="skipped", skipReason="conversation_timeout"), discarded]
    r = reliability(report(qs, coding="failed", communication="not_assessed"), rec())
    m = r["missingEvidence"]
    assert {"questionIndex": 2, "area": "technical",
            "reason": "The conversation time ran out before this question was answered."} in m
    assert {"questionIndex": 3, "area": "technical",
            "reason": "Reasoning quality: the evaluator's level was discarded because no verbatim quote supported it."} in m
    assert {"questionIndex": 3, "area": "technical",
            "reason": "Consistency: the evaluator could not judge this from the answer."} in m
    assert {"questionIndex": None, "area": "coding",
            "reason": "Code was not executed: the execution sandbox failed."} in m
    assert {"questionIndex": None, "area": "communication",
            "reason": "Communication not assessed: No answers to assess."} in m
    # Required role skills no question targeted.
    assert {"questionIndex": None, "area": "skill:nodejs",
            "reason": "No question targeted this required skill."} in m
    assert reliability(report(qs, coding=None), rec())["missingEvidence"].count(
        {"questionIndex": None, "area": "coding", "reason": "The coding round did not take place."}) == 1


def test_cautions_flag_where_the_ai_may_be_unreliable():
    qs = [
        q(1, transcriptConfidence="low", inputMode="voice"),
        q(2, edited=True, editRatio=0.5, inputMode="voice"),
        q(3, text="Yes, indexes."),
        q(4),
    ]
    qs[3]["uncertainty"] = {"level": "high", "reasons": []}
    qs[3]["transcriptionIssuesSuspected"] = True
    qs[0]["provenance"] = {"provider": "mock"}
    r = reliability(report(qs, injection=[{"source": "answer", "questionIndex": 2},
                                          {"source": "resume", "questionIndex": None}]),
                    rec(selection="rule_based"))
    kinds = {(c["kind"], c["questionIndex"]) for c in r["cautions"]}
    assert {("low_transcript_confidence", 1), ("heavily_edited_transcript", 2), ("very_short_answer", 3),
            ("evaluator_uncertainty_high", 4), ("transcription_issues_suspected", 4),
            ("prompt_injection_flag", 2), ("prompt_injection_flag", None), ("ai_only_code_review", None),
            ("ai_only_communication", None), ("provider_fallback", None),
            ("test_data_provider", None)} <= kinds
    heavy = next(c for c in r["cautions"] if c["kind"] == "heavily_edited_transcript")
    assert "50%" in heavy["message"]
    # Never a number labelled as confidence or probability of competence.
    assert not re.search(r'"[a-zA-Z]*(confidence|probability)[a-zA-Z]*"\s*:', json.dumps(r), re.I)


def test_skill_breakdown_groups_by_targeted_skills_threads_and_question_types():
    turns = [
        {"index": 1, "kind": "question", "targetSkills": ["nodejs"], "parentIndex": None},
        {"index": 2, "kind": "question", "targetSkills": [], "parentIndex": 1},   # follow-up inherits
        {"index": 3, "kind": "question", "targetSkills": ["nodejs"], "parentIndex": None},
        {"index": 4, "kind": "question", "targetSkills": ["rest-api"], "parentIndex": None},
        {"index": 5, "kind": "question", "targetSkills": ["rest-api", "testing"], "parentIndex": None},
        {"index": 6, "kind": "question", "targetSkills": [], "parentIndex": None},
        {"index": 7, "kind": "question", "targetSkills": [], "parentIndex": None},
    ]
    qs = [
        q(1, level=3), q(2, level=2), q(3, level=2),          # nodejs: 75, 50, 50
        q(4, status="skipped"),                                 # rest-api: 0
        q(5, level=4),                                          # rest-api + testing: 100
        q(6, status="not_assessed", level=None, qtype="architecture"),
        q(7, level=3, qtype="background"),
    ]
    b = skill_breakdown(report(qs), rec(turns))
    by = {s["id"]: s for s in b["skills"]}
    assert [s["id"] for s in b["skills"]] == ["nodejs", "rest-api", "testing", "background", "architecture"]
    n = by["nodejs"]
    assert (n["kind"], n["required"], n["questionsAsked"], n["questionIndexes"], n["assessedAnswers"]) == (
        "role_skill", True, 3, [1, 2, 3], 3)
    assert n["meanScore"] == 58.33  # (75 + 50 + 50) / 3, rounded half-up to 2 decimals
    assert n["status"] == "assessed"
    assert n["evidenceQuotes"] == 18
    assert n["strengthQuestionIndexes"] == [1] and n["gapQuestionIndexes"] == [2, 3]
    r = by["rest-api"]
    assert (r["questionsAsked"], r["assessedAnswers"], r["meanScore"], r["status"]) == (2, 1, 50, "partially_assessed")
    t = by["testing"]
    assert (t["required"], t["questionsAsked"], t["meanScore"], t["status"]) == (False, 1, 100, "assessed")
    a = by["architecture"]
    assert (a["kind"], a["assessedAnswers"], a["meanScore"], a["status"]) == ("question_type", 0, None, "not_assessed")
    assert by["background"]["label"] == "Background" and by["background"]["meanScore"] == 75


def test_trust_sections_do_not_change_the_report():
    data = report(six())
    before = json.dumps(data, sort_keys=True)
    trust_sections(data, rec())
    assert json.dumps(data, sort_keys=True) == before


# ------------------------------------------------------------------ integration: report + review
@pytest.fixture
async def evaluated(build_iv):
    fl = await flow(build_iv)
    await submit_code(fl)
    await fl.f.drain_jobs()
    return fl


async def get_report(client, iid):
    r = await client.get(f"/interviews/{iid}/report")
    assert r.status_code == 200, r.text
    return r.json()["data"]["report"]


def review_body(rev: int, **over):
    body = {
        "expectedRevision": rev,
        "areaReviews": [
            {"area": "technical", "verdict": "agree", "humanScore": 70, "note": "Solid answers."},
            {"area": "coding", "verdict": "disagree", "humanScore": 60, "note": "Missed edge cases."},
            {"area": "skill:background", "verdict": "unsure", "humanScore": None, "note": ""},
        ],
        "answerFlags": [{"questionIndex": 3, "concern": "evidence_misread", "note": "Read it again."}],
        "overallNote": "Worth a live follow-up.",
        "decision": "advance",
    }
    body.update(over)
    return body


async def test_report_carries_skill_breakdown_and_reliability_for_both_viewers(evaluated):
    fl = evaluated
    founder_rep = await get_report(fl.founder, fl.iid)
    cand_rep = await get_report(fl.asha, fl.iid)
    for rep in (founder_rep, cand_rep):
        rel = rep["reliability"]
        assert rel["evidenceStrength"] == "strong"
        assert rel["measures"]["evaluatedAnswers"] == 7 and rel["measures"]["codeExecuted"] is True
        kinds = {c["kind"] for c in rel["cautions"]}
        assert {"prompt_injection_flag", "ai_only_code_review", "ai_only_communication",
                "test_data_provider"} <= kinds
        areas = {m["area"] for m in rel["missingEvidence"]}
        # M14: every required skill was assigned to a prepared topic and assessed.
        assert not {a for a in areas if a.startswith("skill:")}
        skills = {s["id"]: s for s in rep["skillBreakdown"]["skills"]}
        for sid in ("nodejs", "rest-api"):
            assert skills[sid]["kind"] == "role_skill" and skills[sid]["required"] is True
            assert skills[sid]["questionsAsked"] >= 1 and skills[sid]["assessedAnswers"] >= 1
            assert skills[sid]["status"] in ("assessed", "partially_assessed")
        # The opening background thread targets no skill and is grouped by question type.
        by_type = [s for s in rep["skillBreakdown"]["skills"] if s["kind"] == "question_type"]
        assert [s["id"] for s in by_type] == ["background"]
        # Every question is counted exactly once here (one skill or type per thread).
        assert sum(s["questionsAsked"] for s in rep["skillBreakdown"]["skills"]) == len(rep["questions"]) == 8
        assert sum(s["evidenceQuotes"] for s in rep["skillBreakdown"]["skills"]) == 7 * 6
        # AI numbers unchanged by the read-time sections.
        assert rep["technical"]["score"] == (7 * 75) / 8
        assert NO_RECORDINGS_NOTE in rep["limitations"]
    assert founder_rep["humanReview"] is None
    assert "humanReview" not in cand_rep
    # The founder sees, per question, the prompt, the final answer, transcript indicators and quotes.
    q0 = founder_rep["questions"][0]
    assert q0["prompt"] and q0["answer"]["text"]
    assert {"transcriptConfidence", "edited", "editRatio", "uncertainSegments", "inputMode"} <= set(q0["answer"])
    assert q0["dimensions"]["correctness"]["evidence"][0] in q0["answer"]["text"]


async def test_founder_review_crud_with_revisions_history_and_audit(evaluated):
    fl = evaluated
    path = f"/interviews/{fl.iid}/review"
    empty = (await fl.founder.get(path)).json()["data"]
    assert empty["review"] is None and empty["revision"] == 0 and empty["history"] == []
    assert {"technical", "coding", "communication", "overall", "skill:nodejs", "skill:rest-api",
            "skill:background"} <= set(
        empty["allowedAreas"])
    before = await get_report(fl.founder, fl.iid)

    saved = await fl.founder.put(path, review_body(0))
    assert saved.status_code == 200, saved.text
    v = saved.json()["data"]
    assert v["revision"] == 1 and v["reportVersion"] == 1 and v["decision"] == "advance"
    tech = next(a for a in v["areaReviews"] if a["area"] == "technical")
    assert tech["humanScore"] == 70 and tech["aiScore"] == before["technical"]["score"]
    coding = next(a for a in v["areaReviews"] if a["area"] == "coding")
    assert coding["aiScore"] == before["coding"]["score"]
    assert v["answerFlags"][0]["aiScore"] == next(x["score"] for x in before["questions"] if x["index"] == 3)

    stale = await fl.founder.put(path, review_body(0, overallNote="lost update"))
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    second = await fl.founder.put(path, review_body(1, decision="hold", answerFlags=[]))
    assert second.status_code == 200 and second.json()["data"]["revision"] == 2

    got = (await fl.founder.get(path)).json()["data"]
    assert got["revision"] == 2 and got["review"]["decision"] == "hold"
    assert [h["revision"] for h in got["history"]] == [1]
    assert got["history"][0]["overallNote"] == "Worth a live follow-up."

    after = await get_report(fl.founder, fl.iid)
    assert after["humanReview"]["revision"] == 2 and after["humanReview"]["decision"] == "hold"
    # A review never changes AI scores or the candidate's report.
    for key in ("technical", "overall", "coding", "communication", "questions"):
        assert after[key] == before[key]
    cand = await get_report(fl.asha, fl.iid)
    assert "humanReview" not in cand and "Worth a live follow-up" not in json.dumps(cand)

    events = await fl.f.c.audit.list_for_target("interview", fl.iid)
    saves = [e for e in events if e.action == "interview.review_saved"]
    assert len(saves) == 2
    assert "follow-up" not in json.dumps([e.model_dump(mode="json") for e in saves])


async def test_review_is_private_to_the_owning_founder(evaluated, create_user):
    fl = evaluated
    path = f"/interviews/{fl.iid}/review"
    assert (await fl.founder.put(path, review_body(0))).status_code == 200
    # The candidate never sees (or writes) the founder's review.
    assert (await fl.asha.get(path)).status_code == 404
    assert (await fl.asha.put(path, review_body(1))).status_code == 404
    # Another founder or candidate: 404 (no existence probing).
    fl.f.users["rival"] = await create_user("rival2@demo.test", ["founder"], cohort_id="demo-v3.0")
    rival = await fl.f.as_("rival")
    assert (await rival.get(path)).status_code == 404
    assert (await rival.put(path, review_body(1))).status_code == 404
    dev = await fl.f.as_("dev")
    assert (await dev.get(path)).status_code == 404
    assert (await fl.founder.get(f"/interviews/{ObjectId()}/review")).status_code == 404


async def test_review_validates_areas_question_indexes_and_body(evaluated):
    fl = evaluated
    path = f"/interviews/{fl.iid}/review"
    bad_area = await fl.founder.put(path, review_body(0, areaReviews=[
        {"area": "skill:docker", "verdict": "agree", "humanScore": 50, "note": ""}]))
    assert bad_area.status_code == 422
    assert "areaReviews.0.area" in bad_area.json()["error"]["fieldErrors"]
    bad_q = await fl.founder.put(path, review_body(0, answerFlags=[
        {"questionIndex": 42, "concern": "other", "note": ""}]))
    assert bad_q.status_code == 422
    assert "answerFlags.0.questionIndex" in bad_q.json()["error"]["fieldErrors"]
    twice = await fl.founder.put(path, review_body(0, areaReviews=[
        {"area": "overall", "verdict": "agree", "humanScore": 1, "note": ""},
        {"area": "overall", "verdict": "unsure", "humanScore": None, "note": ""}]))
    assert twice.status_code == 422
    assert (await fl.founder.put(path, review_body(0, decision="hire"))).status_code == 422
    assert (await fl.founder.put(path, review_body(0, areaReviews=[
        {"area": "technical", "verdict": "agree", "humanScore": 101, "note": ""}]))).status_code == 422
    assert (await fl.founder.put(path, {**review_body(0), "aiScore": 3})).status_code == 422
    assert (await fl.founder.get(path)).json()["data"]["revision"] == 0


async def test_review_needs_an_evaluated_report(build_iv):
    fl = await flow(build_iv, answers=2)
    await submit_code(fl)  # submitted, evaluation still queued
    path = f"/interviews/{fl.iid}/review"
    r = await fl.founder.get(path)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert (await fl.founder.put(path, review_body(0))).status_code == 409
    await fl.f.drain_jobs()
    assert (await fl.founder.get(path)).status_code == 200
