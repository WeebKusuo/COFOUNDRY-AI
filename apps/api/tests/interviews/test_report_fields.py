"""Report wording and evidence fields (audit gaps M13, L40, L41, L42).

* M13: ``overall.evidenceLevel`` is an AI score band; labels and the summary never present it
  as evidence strength (stored reports are shown with the current wording).
* L40: coding diagnostics, code-review issues and explanation feedback, communication strengths
  and suggestions are carried in the report.
* L41: the original (unedited) transcript of a voice answer is in the report.
* L42: a quarantined report's trust sections no longer point at hidden narrative.
"""

from __future__ import annotations

import json
import re

from bson import ObjectId

from cofoundry_api.interviews.report import NO_RECORDINGS_NOTE, SCORE_BAND_PHRASES
from cofoundry_api.interviews.trust import QUARANTINE_BASIS, QUARANTINE_BREAKDOWN_NOTE
from cofoundry_api.shared import EVIDENCE_LEVEL_LABELS, EVIDENCE_LEVELS
from cofoundry_api.speech.services import MOCK_TRANSCRIPT_TEXT

from .audio_files import webm_opus
from .fixture import Spy, mock_run
from .test_evaluation import STRONG, flow, rep_of, report, submit_code


# ------------------------------------------------------------------ M13: score bands
def test_score_band_labels_never_claim_evidence_strength():
    assert tuple(EVIDENCE_LEVEL_LABELS) == EVIDENCE_LEVELS  # keys unchanged
    for level in ("strong", "moderate", "limited"):
        label = EVIDENCE_LEVEL_LABELS[level]
        assert "AI score band" in label and "evidence" not in label.lower()
    assert EVIDENCE_LEVEL_LABELS["strong"] == "High AI score band"
    assert set(SCORE_BAND_PHRASES) == set(EVIDENCE_LEVELS)


async def test_the_summary_names_the_score_band_not_evidence(build_iv):
    fl = await flow(build_iv)
    await submit_code(fl)
    await fl.f.drain_jobs()
    rep = rep_of(await report(fl.founder, fl.iid))
    assert rep["overall"]["evidenceLevel"] == "strong"  # stored key and math unchanged
    overall = rep["summary"].split("Overall technical assessment: ")[1]
    assert "high AI score band" in overall and "evidence" not in overall
    expl = " ".join(rep["methodology"]["explanation"])
    assert "AI score bands: >= 75 high, >= 50 middle, otherwise low" in expl
    assert "not how much evidence supports it" in expl
    assert "Bands: >= 75 strong" not in expl
    # The only "evidence" judgment is the reliability section.
    assert rep["reliability"]["evidenceStrength"] == "strong"
    # Moderators see the band too.
    ev = await fl.f.c.interviews.moderator_evidence(fl.iid)
    overall_row = next(e for e in ev["evidence"] if e["label"] == "Overall (rubric-computed)")
    assert overall_row["value"].endswith("— high AI score band")


async def test_reports_stored_with_the_old_wording_are_shown_with_the_current_one(build_iv):
    fl = await flow(build_iv, answers=2)
    await submit_code(fl)
    await fl.f.drain_jobs()
    col = fl.f.db["interview_reports"]
    doc = await col.find_one({"sessionId": ObjectId(fl.iid)})
    data = doc["data"]
    old_summary = re.sub(r"Overall technical assessment: (.*?) — .*$",
                         r"Overall technical assessment: \1 — insufficient evidence (communication reported separately).",
                         data["summary"])
    explanation = [
        e.replace('no AI score band is given ("insufficient").', 'the evidence level is "insufficient".')
        .replace("AI score bands: >= 75 high, >= 50 middle, otherwise low. A band describes the AI "
                 "score only, not how much evidence supports it (see the reliability section).",
                 "Bands: >= 75 strong, >= 50 mixed, otherwise limited.")
        for e in data["methodology"]["explanation"]
    ]
    await col.update_one({"_id": doc["_id"]}, {"$set": {
        "data.summary": old_summary, "data.methodology.explanation": explanation}})
    rep = rep_of(await report(fl.founder, fl.iid))
    assert "insufficient evidence" not in rep["summary"]
    assert rep["summary"].endswith(
        "— no AI score band (too few assessed answers) (communication reported separately).")
    assert not any("Bands: >= 75 strong" in e or 'the evidence level is "insufficient"' in e
                   for e in rep["methodology"]["explanation"])


# ------------------------------------------------------------------ L40: evidence fields
async def test_the_report_carries_diagnostics_review_issues_and_communication_feedback(build_iv):
    async def review(inp, ctx):
        out = await mock_run("code_review")(inp, ctx)
        out.output["issues"] = [{"line": 1, "comment": "The marker comment is not code."}]
        out.output["explanationFeedback"] = "The explanation names the data structure."
        return out

    fl = await flow(build_iv, answers=2, ai=Spy({"code_review": review}).registry)
    await submit_code(fl, "// MOCK_COMPILE_ERROR\nfunction broken( {")
    await fl.f.drain_jobs()
    for client in (fl.founder, fl.asha):
        rep = rep_of(await report(client, fl.iid))
        c = rep["coding"]
        assert c["execution"]["status"] == "executed" and c["execution"]["compileError"] is True
        assert c["execution"]["diagnostics"] == "SyntaxError: Unexpected token (mock)"
        assert c["review"]["issues"] == [{"line": 1, "comment": "The marker comment is not code."}]
        assert c["review"]["explanationFeedback"] == "The explanation names the data structure."
        comm = rep["communication"]
        assert comm["strengths"] == ["Answers were understandable."]
        assert comm["suggestions"] == ["Structure answers as context, approach, result."]
        assert isinstance(rep["resumeUnderstanding"]["notes"], list)
        assert NO_RECORDINGS_NOTE in rep["limitations"]


# ------------------------------------------------------------------ L41: original transcript
async def _voice_flow(build_iv):
    from .test_conversation import setup, upload

    cv = await setup(build_iv)
    await cv.start()
    assert (await upload(cv, 1, body=webm_opus(3))).status_code == 200
    edited = MOCK_TRANSCRIPT_TEXT.replace("Node.js", "Node.js and TypeScript")
    v = await cv.answer(1, edited, inputMode="voice")
    i = v["currentTurnIndex"]
    for _ in range(2):
        v = await cv.answer(i, STRONG)
        i = v["currentTurnIndex"]
    await cv.post("/conversation/finish", {"confirm": True})
    await cv.f.idle()
    return cv, edited


async def test_voice_answers_carry_their_original_transcript(build_iv):
    cv, edited = await _voice_flow(build_iv)
    r = await cv.post("/coding/submit", {"language": "python", "code": "def x():\n    return 1",
                                         "explanation": "x", "confirm": True})
    assert r.status_code == 200, r.text
    await cv.f.drain_jobs()
    founder = await cv.f.as_("founder")
    for client in (founder, cv.asha):
        rep = rep_of(await report(client, cv.iid))
        q1 = next(q for q in rep["questions"] if q["index"] == 1)
        assert q1["answer"]["text"] == edited and q1["answer"]["edited"] is True
        assert q1["answer"]["transcriptOriginal"] == MOCK_TRANSCRIPT_TEXT
        typed = [q for q in rep["questions"] if q["answer"]["inputMode"] == "typed"]
        assert typed and all(q["answer"]["transcriptOriginal"] is None for q in typed)
    # Reports stored before the field existed are filled in from the session at read time.
    col = cv.f.db["interview_reports"]
    doc = await col.find_one({"sessionId": ObjectId(cv.iid)})
    await col.update_one({"_id": doc["_id"]}, {"$unset": {
        f"data.questions.{i}.answer.transcriptOriginal": "" for i in range(len(doc["data"]["questions"]))}})
    rep = rep_of(await report(founder, cv.iid))
    q1 = next(q for q in rep["questions"] if q["index"] == 1)
    assert q1["answer"]["transcriptOriginal"] == MOCK_TRANSCRIPT_TEXT


# ------------------------------------------------------------------ L42: quarantine
async def test_a_quarantined_report_no_longer_points_at_hidden_narrative(build_iv):
    async def uncertain(inp, ctx):
        out = await mock_run("answer_evaluation")(inp, ctx)
        out.output["uncertainty"] = {"level": "high", "reasons": ["Ambiguous wording"]}
        return out

    fl = await flow(build_iv, ai=Spy({"answer_evaluation": uncertain}).registry)
    await submit_code(fl)
    await fl.f.drain_jobs()
    before = rep_of(await report(fl.founder, fl.iid))
    kinds = {c["kind"] for c in before["reliability"]["cautions"]}
    assert "evaluator_uncertainty_high" in kinds
    assert any(s["strengthQuestionIndexes"] for s in before["skillBreakdown"]["skills"])

    assert await fl.f.c.interviews.set_report_quarantine(fl.iid) is True
    for client in (fl.founder, fl.asha):
        after = rep_of(await report(client, fl.iid))
        assert after["quarantine"] is not None
        # The narrative is hidden ...
        assert after["strengths"] == [] and all(q["uncertainty"] is None for q in after["questions"])
        # ... and the trust sections no longer point at it.
        rel = after["reliability"]
        assert "evaluator_uncertainty_high" not in {c["kind"] for c in rel["cautions"]}
        assert not any("highly uncertain" in c["message"] for c in rel["cautions"])
        assert all(s["strengthQuestionIndexes"] == [] and s["gapQuestionIndexes"] == []
                   for s in after["skillBreakdown"]["skills"])
        assert rel["basis"][-1] == QUARANTINE_BASIS
        assert after["skillBreakdown"]["basis"].endswith(QUARANTINE_BREAKDOWN_NOTE)
        # Numbers stay (they describe the original evaluation).
        assert rel["measures"] == before["reliability"]["measures"]
        assert rel["evidenceStrength"] == before["reliability"]["evidenceStrength"]
        assert [(s["id"], s["meanScore"], s["evidenceQuotes"]) for s in after["skillBreakdown"]["skills"]] == [
            (s["id"], s["meanScore"], s["evidenceQuotes"]) for s in before["skillBreakdown"]["skills"]]
        assert after["overall"] == before["overall"] and after["technical"] == before["technical"]
        assert "Ambiguous wording" not in json.dumps(after)
