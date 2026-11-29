"""Deterministic report assembly (Phase 10). Port of apps/server/src/interviews/report.ts.

Every number comes from the rubric functions in ``shared/rubric.py`` applied to stored,
evidence-checked per-dimension levels. No model writes the summary, scores or recommendations:
they are templates over computed values, so nothing in the report is invented. The stored
report (``StoredReport``) is the ``InterviewReportView`` without the per-request fields
(``evaluationStatus``, ``retryAllowed``, overlays, and the read-time trust sections of
trust.py).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from ..ai._js import js_trim
from ..coding import find_task
from ..core.models import iso
from ..shared import (
    CODE_REVIEW_DIMENSIONS,
    CODING_WEIGHTS,
    COMMUNICATION_DIMENSIONS,
    EVIDENCE_BANDS,
    EXPECTED_QUESTIONS,
    INTERVIEW_REPORT_NOTICE,
    MIN_TECHNICAL_COVERAGE,
    OVERALL_WEIGHTS,
    QUESTION_TYPE_LABELS,
    QUESTION_TYPES,
    RUBRIC_VERSION,
    TECHNICAL_DIMENSIONS,
    TECHNICAL_RUBRIC,
    answer_score,
    coding_aggregate,
    communication_score,
    format_score,
    overall_aggregate,
    technical_aggregate,
)
from ..shared._jscompat import js_number_to_string as jsn
from .policy import question_turns

from ..shared import looks_like_prompt_injection  # noqa: E402

_INJECTION_IN_CODE = re.compile(r"ignore (all |previous |prior )?instructions|system prompt", re.I)

#: Stated in the methodology (Part 3 product requirement): the platform keeps no recordings.
NO_RECORDINGS_NOTE = (
    "No audio or video recordings are stored: spoken answers are transcribed and the audio is "
    "discarded, so the transcript (with its confidence and edit indicators) is the record."
)

#: ``overall.evidenceLevel`` is the band of the AI-computed overall score, not evidence strength
#: (that is ``reliability.evidenceStrength``), so the summary names it as a score band.
SCORE_BAND_PHRASES: dict[str, str] = {
    "strong": "high AI score band",
    "moderate": "middle AI score band",
    "limited": "low AI score band",
    "insufficient": "no AI score band (too few assessed answers)",
}


def overall_sentence(score_text: str, band: str) -> str:
    return (
        f"Overall technical assessment: {score_text} — "
        f"{SCORE_BAND_PHRASES.get(band, SCORE_BAND_PHRASES['insufficient'])} "
        "(communication reported separately)."
    )


def _coverage_explanation(legacy: bool = False) -> str:
    head = (
        f"Technical score = mean answer score. Coverage = assessed answers / max(asked, "
        f"{EXPECTED_QUESTIONS}); below {jsn(MIN_TECHNICAL_COVERAGE * 100)}% "
    )
    return head + ('the evidence level is "insufficient".' if legacy
                   else 'no AI score band is given ("insufficient").')


def _overall_explanation(legacy: bool = False) -> str:
    head = (
        f"Overall technical assessment = {jsn(OVERALL_WEIGHTS['technical'] * 100)}% technical + "
        f"{jsn(OVERALL_WEIGHTS['coding'] * 100)}% coding (re-normalised when a part is missing). "
    )
    if legacy:
        return head + (
            f"Bands: >= {EVIDENCE_BANDS['strong']} strong, >= {EVIDENCE_BANDS['moderate']} mixed, "
            "otherwise limited."
        )
    return head + (
        f"AI score bands: >= {EVIDENCE_BANDS['strong']} high, >= {EVIDENCE_BANDS['moderate']} "
        "middle, otherwise low. A band describes the AI score only, not how much evidence "
        "supports it (see the reliability section)."
    )


_LEGACY_OVERALL_SENTENCE = re.compile(
    r"Overall technical assessment: (.*?) — (strong|moderate|limited|insufficient) evidence "
    r"\(communication reported separately\)\.$"
)


def current_wording(data: dict[str, Any]) -> dict[str, Any]:
    """Reports are stored with the template wording of the version that built them. The
    summary's overall sentence and the methodology sentences are deterministic templates (never
    model output), so reports stored before the score-band wording are shown with the current
    wording: an AI score band is never presented as evidence strength. Numbers are untouched."""
    out = dict(data)
    summary = out.get("summary")
    if isinstance(summary, str):
        out["summary"] = _LEGACY_OVERALL_SENTENCE.sub(
            lambda m: overall_sentence(m.group(1), m.group(2)), summary
        )
    methodology = out.get("methodology")
    if isinstance(methodology, dict) and isinstance(methodology.get("explanation"), list):
        legacy = {
            _coverage_explanation(legacy=True): _coverage_explanation(),
            _overall_explanation(legacy=True): _overall_explanation(),
        }
        out["methodology"] = {
            **methodology,
            "explanation": [legacy.get(e, e) for e in methodology["explanation"]],
        }
    return out


def with_original_transcripts(data: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """Reports stored before ``answer.transcriptOriginal`` existed get it from the session's
    turns (the unedited speech-to-text output, bounded like the answer; None for typed answers),
    so the founder and the candidate can compare an edited transcript with what was recognised."""
    questions = data.get("questions") or []
    if all("transcriptOriginal" in (q.get("answer") or {"transcriptOriginal": None}) for q in questions):
        return data
    turns = {t["index"]: t for t in rec.get("turns") or []}
    out = []
    for q in questions:
        a = q.get("answer")
        if a is not None and "transcriptOriginal" not in a:
            original = ((turns.get(q["index"]) or {}).get("answer") or {}).get("transcriptOriginal")
            q = {**q, "answer": {**a, "transcriptOriginal": original}}
        out.append(q)
    return {**data, "questions": out}


def _levels(dims: dict[str, Any] | None, keys: Sequence[str]) -> dict[str, Any] | None:
    if not dims:
        return None
    return {k: (dims.get(k) or {}).get("level") for k in keys}


def _judgments(dims: dict[str, Any] | None, keys: Sequence[str]) -> dict[str, Any] | None:
    if not dims:
        return None
    out: dict[str, Any] = {}
    for k in keys:
        j = dims.get(k) or {}
        out[k] = {
            "level": j.get("level"),
            "rationale": j.get("rationale") or "",
            "evidence": list(j.get("evidence") or []),
        }
    return out


def outcome_of(e: dict[str, Any] | None) -> dict[str, Any]:
    if not e or e["status"] == "not_assessed":
        return {"kind": "not_assessed"}
    if e["status"] == "skipped":
        return {"kind": "skipped"}
    return {"kind": "evaluated", "levels": _levels(e.get("dimensions"), TECHNICAL_DIMENSIONS)}


def mean(xs: Sequence[float]) -> float | None:
    if not xs:
        return None
    total: float = 0
    for x in xs:
        total = total + x
    return total / len(xs)


def _scores(questions: Sequence[dict[str, Any]]) -> list[float]:
    return [q["score"] for q in questions if q["score"] is not None]


def build_report(
    rec: dict[str, Any], steps: dict[str, Any], *, candidate: dict[str, Any],
    report_version: int, now: datetime,
) -> dict[str, Any]:
    qs = [t for t in question_turns(rec["turns"]) if t.get("answer")]
    answers = steps.get("answers") or {}
    questions: list[dict[str, Any]] = []
    for t in qs:
        e = answers.get(str(t["index"]))
        outcome = outcome_of(e)
        score = answer_score(outcome)
        # Evaluated, but correctness had no quoted evidence: excluded, and labelled as such.
        insufficient = outcome["kind"] == "evaluated" and score is None
        a = t["answer"]
        reason = (e or {}).get("notAssessedReason")
        if reason is None:
            if insufficient:
                reason = (
                    "Correctness could not be judged from quoted evidence, so this answer is "
                    "excluded from the technical score."
                )
            elif outcome["kind"] == "not_assessed":
                reason = "Not evaluated."
        questions.append({
            "index": t["index"],
            "questionType": t.get("questionType"),
            "topic": t.get("topic"),
            "intent": t.get("intent"),
            "difficulty": t.get("difficulty"),
            "prompt": t["prompt"],
            "resumeEvidence": t.get("resumeEvidence"),
            "answer": {
                "text": a["text"],
                "inputMode": a["inputMode"],
                # The unedited speech-to-text output (voice answers only), so an edited
                # transcript can be compared with what was recognised.
                "transcriptOriginal": a.get("transcriptOriginal"),
                "transcriptConfidence": a.get("transcriptConfidence"),
                "uncertainSegments": a.get("uncertainSegments", 0),
                "edited": a.get("edited", False),
                "editRatio": a.get("editRatio"),
                "skipped": a["skipped"],
                "skipReason": a.get("skipReason"),
            },
            "status": "not_assessed" if insufficient else outcome["kind"],
            "notAssessedReason": reason,
            "score": score,
            "dimensions": _judgments((e or {}).get("dimensions"), TECHNICAL_DIMENSIONS),
            "conceptsDemonstrated": list((e or {}).get("conceptsDemonstrated") or []),
            "conceptsMissing": list((e or {}).get("conceptsMissing") or []),
            "incorrectStatements": list((e or {}).get("incorrectStatements") or []),
            "strengths": list((e or {}).get("strengths") or []),
            "gaps": list((e or {}).get("gaps") or []),
            "uncertainty": (e or {}).get("uncertainty"),
            "transcriptionIssuesSuspected": bool((e or {}).get("transcriptionIssuesSuspected")),
            "provenance": (e or {}).get("provenance"),
        })

    technical = technical_aggregate([outcome_of(answers.get(str(t["index"]))) for t in qs])
    by_type = []
    for typ in QUESTION_TYPES:
        of = [q for q in questions if q["questionType"] == typ]
        if of:
            by_type.append({"questionType": typ, "count": len(of), "score": mean(_scores(of))})
    by_dimension = []
    for d in TECHNICAL_DIMENSIONS:
        lv = [
            q["dimensions"][d]["level"]
            for q in questions
            if q["status"] != "skipped"
            and q["dimensions"]
            and isinstance(q["dimensions"][d]["level"], (int, float))
            and not isinstance(q["dimensions"][d]["level"], bool)
        ]
        by_dimension.append({"dimension": d, "meanLevel": mean(lv)})

    # Coding
    coding_rec = rec.get("coding")
    task = find_task(coding_rec["taskId"]) if coding_rec else None
    grade = steps.get("codeGrade")
    review = steps.get("codeReview")
    tests = (grade or {}).get("tests") or []
    functional_tests = [t for t in tests if t["category"] != "performance"]
    perf_tests = [t for t in tests if t["category"] == "performance"]
    executed = (grade or {}).get("status") == "executed"
    submission = (coding_rec or {}).get("submission")
    coding = coding_aggregate({
        # Blank code counts as no submission (0), not as "not assessed".
        "noSubmission": bool(coding_rec) and (not submission or js_trim(submission["code"]) == ""),
        "compileError": bool((grade or {}).get("compileError")),
        "functional": {
            "passed": sum(1 for t in functional_tests if t["outcome"] == "passed"),
            "total": len(functional_tests),
        }
        if executed
        else None,
        "efficiency": {
            "passed": sum(1 for t in perf_tests if t["outcome"] == "passed"),
            "total": len(perf_tests),
        }
        if executed and perf_tests
        else None,
        "review": _levels(review.get("dimensions"), CODE_REVIEW_DIMENSIONS)
        if review and review["status"] == "evaluated"
        else None,
    })
    coding_view: dict[str, Any] | None = None
    if coding_rec and task:
        coding_view = {
            "task": {
                "taskId": task.id,
                "taskVersion": task.version,
                "title": task.title,
                "kind": task.kind,
                "prompt": task.prompt,
                "selectionReason": coding_rec["selection"]["reason"],
            },
            "submission": submission,
            "execution": {
                "status": (grade or {}).get("status") or "not_run",
                "message": (grade or {}).get("message"),
                "compileError": bool((grade or {}).get("compileError")),
                "diagnostics": (grade or {}).get("diagnostics"),
            },
            "tests": tests,
            "testsPassed": sum(1 for t in tests if t["outcome"] == "passed"),
            "testsTotal": len(tests),
            "functionalScore": coding["functional"],
            "efficiencyScore": coding["efficiency"],
            "review": {
                "status": (review or {}).get("status") or "not_assessed",
                "notAssessedReason": (review or {}).get("notAssessedReason")
                if review
                else "No code review was produced.",
                "dimensions": _judgments((review or {}).get("dimensions"), CODE_REVIEW_DIMENSIONS),
                "explanationFeedback": (review or {}).get("explanationFeedback") or "",
                "improvements": list((review or {}).get("improvements") or []),
                "issues": list((review or {}).get("issues") or []),
                "summary": (review or {}).get("summary") or "",
                "provenance": (review or {}).get("provenance"),
            },
            "qualityScore": coding["quality"],
            "score": coding["score"],
        }

    overall = overall_aggregate(technical, coding)
    comm = steps.get("communication")
    comm_levels = (
        _levels(comm.get("dimensions"), COMMUNICATION_DIMENSIONS)
        if comm and comm["status"] == "evaluated"
        else None
    )
    communication = {
        "status": (comm or {}).get("status") or "not_assessed",
        "notAssessedReason": comm.get("notAssessedReason") if comm else "Communication was not evaluated.",
        "score": communication_score(comm_levels) if comm_levels else None,
        "dimensions": _judgments((comm or {}).get("dimensions"), COMMUNICATION_DIMENSIONS),
        "overallFeedback": (comm or {}).get("overallFeedback") or "",
        "strengths": list((comm or {}).get("strengths") or []),
        "suggestions": list((comm or {}).get("suggestions") or []),
        "provenance": (comm or {}).get("provenance"),
        "notice": (
            "Communication feedback is separate and never changes technical or coding scores. "
            "Accent, fluency and transcription errors are not penalised."
        ),
    }

    project_qs = [q for q in questions if q["questionType"] == "resume_project"]
    strengths = [
        {**s, "questionIndex": q["index"]} for q in questions for s in q["strengths"]
    ][:10]
    knowledge_gaps = [{**g, "questionIndex": q["index"]} for q in questions for g in q["gaps"]][:12]

    # Limitations and review recommendations (deterministic, from recorded facts).
    limitations: list[str] = [
        "AI evaluations can be wrong; quoted evidence shows what each judgment is based on.",
        "Personal-data removal before AI processing is best-effort, not a guarantee of anonymity.",
        NO_RECORDINGS_NOTE,
    ]
    providers = {
        p
        for p in [
            *((q["provenance"] or {}).get("provider") for q in questions),
            ((comm or {}).get("provenance") or {}).get("provider"),
            ((review or {}).get("provenance") or {}).get("provider"),
        ]
        if p
    }
    if "mock" in providers:
        limitations.insert(
            0, "TEST DATA: produced by the deterministic mock AI provider, not a real model."
        )
    low_conf = sum(1 for q in questions if q["answer"]["transcriptConfidence"] == "low")
    if low_conf > 0:
        limitations.append(f"{low_conf} answer(s) had low speech-recognition confidence.")
    edited = sum(1 for q in questions if q["answer"]["edited"])
    if edited > 0:
        limitations.append(
            f"The candidate edited {edited} transcript(s) before submitting (edit share shown per answer)."
        )
    typed = sum(
        1 for q in questions if not q["answer"]["skipped"] and q["answer"]["inputMode"] == "typed"
    )
    if typed > 0:
        limitations.append(f"{typed} answer(s) were typed rather than spoken.")
    not_assessed = sum(1 for q in questions if q["status"] == "not_assessed")
    if not_assessed > 0:
        limitations.append(
            f"{not_assessed} answer(s) could not be assessed and are excluded from the technical score."
        )
    if technical["coverage"] < MIN_TECHNICAL_COVERAGE:
        limitations.append(
            f"Only {technical['assessed']} assessed answer(s) out of at least {EXPECTED_QUESTIONS} "
            "expected: evidence is insufficient for an overall level."
        )
    if coding_view and coding_view["execution"]["status"] == "unavailable":
        limitations.append(
            "Code execution was unavailable: tests did not run and no coding score was produced."
        )
    elif coding_view and coding_view["execution"]["status"] == "failed":
        limitations.append(
            "The code execution sandbox failed: tests did not complete and no coding score was produced."
        )
    if not coding_rec:
        limitations.append(
            "The coding round did not take place (time ran out or it was not reached)."
        )
    if coding_rec and coding_rec["selection"]["method"] == "rule_based":
        limitations.append(
            "The coding task was chosen by rule because AI task selection was unavailable."
        )
    injection_flags: list[dict[str, Any]] = []
    if rec.get("resumeInjectionSuspected"):
        injection_flags.append({"source": "resume", "questionIndex": None})
    for t in qs:
        if t["answer"].get("injectionSuspected"):
            injection_flags.append({"source": "answer", "questionIndex": t["index"]})
    if submission and (
        _INJECTION_IN_CODE.search(submission["code"] + submission["explanation"])
        or looks_like_prompt_injection(submission["explanation"])
        or looks_like_prompt_injection(submission["code"])
    ):
        injection_flags.append({"source": "code", "questionIndex": None})
    if injection_flags:
        limitations.append(
            "Text resembling instructions to the AI was found in candidate content; it was treated "
            "as data, but review those items manually."
        )

    recommendations: list[str] = [
        "Use this report as one input to a human decision; it never accepts or rejects a candidate on its own.",
    ]
    if project_qs:
        recommendations.append(
            "Verify the resume project claims discussed here in a follow-up conversation."
        )
    if knowledge_gaps:
        recommendations.append(
            f"Discuss the listed knowledge gaps, starting with: {knowledge_gaps[0]['point']}"
        )
    if low_conf > 0 or edited > 0:
        recommendations.append(
            "Read the answers flagged for transcription confidence or edits in full before relying on them."
        )
    if any((q["uncertainty"] or {}).get("level") == "high" for q in questions):
        recommendations.append(
            "Some judgments were marked highly uncertain by the evaluator; review those answers yourself."
        )
    if overall["evidenceLevel"] == "insufficient":
        recommendations.append(
            "Consider a live conversation: there is not enough evidence for an overall level."
        )

    answered = sum(1 for q in questions if not q["answer"]["skipped"])
    skipped = sum(1 for q in questions if q["answer"]["skipped"])
    topics = ", ".join(QUESTION_TYPE_LABELS[b["questionType"]].lower() for b in by_type)
    if coding_view:
        if coding_view["score"] is None:
            st = coding_view["execution"]["status"]
            why = (
                "execution unavailable" if st == "unavailable"
                else "the sandbox failed" if st == "failed"
                else "tests did not run"
            )
            coding_line = f'Coding task "{coding_view["task"]["title"]}": no coding score ({why}).'
        else:
            coding_line = (
                f'Coding task "{coding_view["task"]["title"]}": {coding_view["testsPassed"]}/'
                f'{coding_view["testsTotal"]} tests passed, coding score {format_score(coding_view["score"])}.'
            )
    else:
        coding_line = "No coding task was completed."
    summary = " ".join([
        f"{candidate['displayName']} answered {answered} of {len(questions)} question(s)"
        + (f" ({skipped} skipped)" if skipped else "")
        + f" covering {topics or 'no topics'}.",
        f"Technical answers: {format_score(technical['score'])} / 100 from {technical['assessed']} assessed answer(s).",
        coding_line,
        overall_sentence(format_score(overall["score"]), overall["evidenceLevel"]),
    ])

    return {
        "interviewId": rec["id"],
        "reportVersion": report_version,
        "rubricVersion": RUBRIC_VERSION,
        "generatedAt": iso(now),
        "candidate": candidate,
        "briefTitle": rec["briefPreview"]["title"],
        "briefVersion": rec["briefVersion"],
        "summary": summary,
        "overall": overall,
        "technical": {**technical, "byType": by_type, "byDimension": by_dimension},
        "questions": questions,
        "resumeUnderstanding": {
            "projectQuestions": len(project_qs),
            "meanScore": mean(_scores(project_qs)),
            "notes": [c for q in project_qs for c in q["conceptsDemonstrated"][:2]][:6],
        },
        "strengths": strengths,
        "knowledgeGaps": knowledge_gaps,
        "communication": communication,
        "coding": coding_view,
        "methodology": {
            "technicalWeights": {d: TECHNICAL_RUBRIC[d]["weight"] for d in TECHNICAL_DIMENSIONS},
            "codingWeights": dict(CODING_WEIGHTS),
            "overallWeights": dict(OVERALL_WEIGHTS),
            "evidenceBands": dict(EVIDENCE_BANDS),
            "minCoverage": MIN_TECHNICAL_COVERAGE,
            "explanation": [
                f"Rubric {RUBRIC_VERSION}. Each answer is judged on six dimensions (0-4) by the evaluator model, which must quote the answer as evidence; a level without a valid quote is discarded as \"insufficient evidence\".",
                "Answer score = weighted mean of the available dimension levels x 25. An answer whose correctness cannot be assessed is excluded; a skipped or timed-out question scores 0.",
                _coverage_explanation(),
                f"Coding score = {jsn(CODING_WEIGHTS['functional'] * 100)}% deterministic functional tests (visible + hidden), {jsn(CODING_WEIGHTS['efficiency'] * 100)}% performance check, {jsn(CODING_WEIGHTS['quality'] * 100)}% AI code review; without executed tests there is no coding score.",
                _overall_explanation(),
                "Communication is scored on its own scale and never enters the overall technical assessment.",
                "The weights are an initial documented configuration, not an empirically validated model; calibrate against human-reviewed interviews before relying on them.",
            ],
        },
        "limitations": limitations,
        "reviewRecommendations": recommendations,
        "injectionFlags": injection_flags,
        "notice": INTERVIEW_REPORT_NOTICE,
    }
