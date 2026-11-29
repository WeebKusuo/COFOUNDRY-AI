"""Assessment trust sections computed at read time (product requirement: an AI score alone is
never presented as proof of competence).

Nothing here changes a stored AI number or the rubric math: the sections are derived from the
stored report (``report.py``) and the session record, every time the report is read, and are
shown to both participants (the founder's private human review lives in ``reviews.py``).

``skill_breakdown`` — evaluated answers grouped by skill:

* a question belongs to the skills in its ``targetSkills`` (set when it was planned or
  generated); a follow-up without its own targets inherits the targets of the question it
  follows up (same topic thread); a question with no targets in its thread is grouped under its
  coverage-plan question type (``background``, ``resume_project``, ...), because the coverage
  plan assigns question types, not skills;
* every required skill of the brief is listed, even when no question targeted it
  (``not_assessed``);
* per entry: ``questionsAsked``, ``assessedAnswers`` (status ``evaluated``), ``meanScore``
  (``technical_aggregate`` over the entry's outcomes — skipped = 0, not assessed = excluded —
  rounded half-up to 2 decimals like ``Math.round(x * 100) / 100``), ``evidenceQuotes`` (verbatim
  quotes behind the technical dimension levels), ``strengthQuestionIndexes`` /
  ``gapQuestionIndexes`` and ``status``: ``assessed`` (every question of the entry evaluated),
  ``partially_assessed`` (some), ``not_assessed`` (none).

``reliability`` — how much evidence the assessment rests on (NOT a probability that the
candidate is competent; no confidence/probability number is ever produced). Deterministic rules,
first match wins:

* ``insufficient``: overall evidence level ``insufficient`` (coverage below the rubric minimum of
  60 %), or fewer than 3 evaluated answers;
* ``strong``: coverage >= 0.8, >= 6 evaluated answers, >= 80 % of the technical dimension
  judgments of evaluated answers backed by a verbatim quote, the code was executed against the
  deterministic tests, and no answer evaluation failed (no ``not_assessed`` answer);
* ``moderate``: >= 4 evaluated answers and >= 60 % quoted judgments;
* ``limited``: everything else.

``basis`` explains the inputs in plain language, ``missingEvidence`` lists what was not assessed
(skipped/timed-out questions, answers excluded for missing evidence, dimensions discarded for a
missing quote, coding not executed, code review / communication not assessed, required skills
never asked), ``cautions`` lists where the AI may be unreliable (low transcript confidence,
suspected transcription issues, heavily edited transcripts, prompt-injection flags, very short
answers, high evaluator uncertainty, AI-only parts such as the code review and communication
feedback, rule-based task-selection fallback, a coding task that exercises none of the role's
required skills, test-data provider).

Required skills are assigned to the planned topics by the server before the interview
(``policy.assign_slot_skills``), so a required skill shows ``not_assessed`` only when its topic
was never reached (the interview ended early) or its answers could not be assessed.

Quarantine (``trust_sections(..., redacted=...)``): the numbers still describe the full report,
while strength/gap links and narrative-derived cautions come from the redacted copy and both
sections say that the quoted evidence is hidden while the report is under review.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..coding import find_task
from ..shared import (
    QUESTION_TYPE_LABELS,
    QUESTION_TYPES,
    TECHNICAL_DIMENSIONS,
    TECHNICAL_RUBRIC,
    technical_aggregate,
)
from ..shared._jscompat import js_round

#: Rationale written by ``enforce_evidence`` when a level was discarded for lack of a quote.
DISCARDED_RATIONALE = "Insufficient quoted evidence to support a level."

STRONG_MIN_COVERAGE = 0.8
STRONG_MIN_ANSWERS = 6
STRONG_MIN_QUOTED_SHARE = 0.8
MODERATE_MIN_ANSWERS = 4
MODERATE_MIN_QUOTED_SHARE = 0.6
INSUFFICIENT_BELOW_ANSWERS = 3
#: An answer this short (code points) gives the evaluator little to judge.
VERY_SHORT_ANSWER_CHARS = 60
#: Share of transcript words changed by the candidate that counts as a heavy edit.
HEAVY_EDIT_RATIO = 0.3

RELIABILITY_NOTICE = (
    "This describes how much evidence the assessment rests on. It is NOT a probability that the "
    "candidate is competent, and no score in this report is proof of competence: read the "
    "quoted answers, the code and the executed tests, and decide yourself."
)

SKIP_REASONS = {
    "manual_skip": "The candidate skipped this question.",
    "conversation_timeout": "The conversation time ran out before this question was answered.",
    "session_timeout": "The interview time ran out before this question was answered.",
}


def _round2(x: float | None) -> float | None:
    return None if x is None else js_round(x * 100) / 100


def _outcome(q: dict[str, Any]) -> dict[str, Any]:
    if q["status"] == "skipped":
        return {"kind": "skipped"}
    if q["status"] == "evaluated":
        dims = q.get("dimensions") or {}
        return {
            "kind": "evaluated",
            "levels": {d: (dims.get(d) or {}).get("level") for d in TECHNICAL_DIMENSIONS},
        }
    return {"kind": "not_assessed"}


def _quotes(q: dict[str, Any]) -> int:
    dims = q.get("dimensions") or {}
    return sum(
        len((dims.get(d) or {}).get("evidence") or [])
        for d in TECHNICAL_DIMENSIONS
        if (dims.get(d) or {}).get("level") is not None
    )


def _thread_skills(turns: Sequence[dict[str, Any]], index: int) -> list[str]:
    by_index = {t["index"]: t for t in turns}
    cur = by_index.get(index)
    hops = 0
    while cur is not None and hops < 20:
        skills = [s for s in (cur.get("targetSkills") or []) if s]
        if skills:
            return list(dict.fromkeys(skills))
        if cur.get("parentIndex") is None:
            return []
        cur = by_index.get(cur["parentIndex"])
        hops += 1
    return []


def skill_breakdown(report: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    turns = rec.get("turns") or []
    required = [s["skillId"] for s in (rec.get("briefFull") or {}).get("requiredSkills") or []]
    groups: dict[str, dict[str, Any]] = {}

    def entry(key: str, kind: str) -> dict[str, Any]:
        if key not in groups:
            label = key if kind == "role_skill" else QUESTION_TYPE_LABELS.get(key, key)
            groups[key] = {"id": key, "kind": kind, "label": label,
                           "required": key in required, "questions": []}
        return groups[key]

    for sid in required:
        entry(sid, "role_skill")
    for q in report.get("questions") or []:
        skills = _thread_skills(turns, q["index"])
        if skills:
            for sid in skills:
                entry(sid, "role_skill")["questions"].append(q)
        elif q.get("questionType"):
            entry(q["questionType"], "question_type")["questions"].append(q)

    def order(g: dict[str, Any]) -> tuple[int, int]:
        if g["kind"] == "role_skill":
            return (0, required.index(g["id"])) if g["id"] in required else (1, 0)
        return (2, QUESTION_TYPES.index(g["id"]) if g["id"] in QUESTION_TYPES else 99)

    out = []
    for g in sorted(groups.values(), key=order):  # stable: first appearance within a rank
        qs = g["questions"]
        agg = technical_aggregate([_outcome(q) for q in qs])
        assessed = sum(1 for q in qs if q["status"] == "evaluated")
        status = (
            "not_assessed" if assessed == 0
            else "assessed" if assessed == len(qs)
            else "partially_assessed"
        )
        out.append({
            "id": g["id"],
            "kind": g["kind"],
            "label": g["label"],
            "required": g["required"],
            "questionsAsked": len(qs),
            "questionIndexes": [q["index"] for q in qs],
            "assessedAnswers": assessed,
            "meanScore": _round2(agg["score"]),
            "evidenceQuotes": sum(_quotes(q) for q in qs),
            "strengthQuestionIndexes": [q["index"] for q in qs if q.get("strengths")],
            "gapQuestionIndexes": [q["index"] for q in qs if q.get("gaps")],
            "status": status,
        })
    return {
        "basis": (
            "Questions are grouped by the skills the interviewer targeted (a follow-up counts for "
            "the skills of the question it follows up); questions without targeted skills are "
            "grouped by question type. Every required skill of the brief is assigned to at least "
            "one prepared topic before the interview. A question can count for several skills. "
            "Scores use the same rubric as the technical score."
        ),
        "skills": out,
    }


def _pct(x: float) -> str:
    return f"{int(js_round(x * 100))}%"


def reliability(report: dict[str, Any], rec: dict[str, Any],
                breakdown: dict[str, Any] | None = None) -> dict[str, Any]:
    questions = report.get("questions") or []
    technical = report.get("technical") or {}
    coverage = float(technical.get("coverage") or 0)
    evaluated = [q for q in questions if q["status"] == "evaluated"]
    not_assessed = [q for q in questions if q["status"] == "not_assessed"]
    skipped = [q for q in questions if q["status"] == "skipped"]
    judged = 0
    quoted = 0
    for q in evaluated:
        dims = q.get("dimensions") or {}
        for d in TECHNICAL_DIMENSIONS:
            judged += 1
            j = dims.get(d) or {}
            if j.get("level") is not None and j.get("evidence"):
                quoted += 1
    quoted_share = quoted / judged if judged else 0.0
    coding = report.get("coding")
    execution = (coding or {}).get("execution", {}).get("status") if coding else None
    code_executed = execution == "executed"
    overall_level = (report.get("overall") or {}).get("evidenceLevel")

    if overall_level == "insufficient" or len(evaluated) < INSUFFICIENT_BELOW_ANSWERS:
        strength = "insufficient"
    elif (
        coverage >= STRONG_MIN_COVERAGE
        and len(evaluated) >= STRONG_MIN_ANSWERS
        and quoted_share >= STRONG_MIN_QUOTED_SHARE
        and code_executed
        and not not_assessed
    ):
        strength = "strong"
    elif len(evaluated) >= MODERATE_MIN_ANSWERS and quoted_share >= MODERATE_MIN_QUOTED_SHARE:
        strength = "moderate"
    else:
        strength = "limited"

    asked = int(technical.get("asked") or len(questions))
    basis = [
        f"{len(evaluated)} of {asked} answer(s) were evaluated against the rubric "
        f"(technical coverage {_pct(coverage)}).",
        f"{quoted} of {judged} technical judgment(s) on evaluated answers are backed by a "
        f"verbatim quote ({_pct(quoted_share)})." if judged else
        "No technical judgment is backed by a verbatim quote.",
    ]
    if coding is None:
        basis.append("No code was assessed: the coding round did not take place.")
    elif code_executed:
        basis.append(
            f"The submitted code was executed against {coding.get('testsTotal', 0)} deterministic "
            f"test(s); {coding.get('testsPassed', 0)} passed."
        )
    else:
        basis.append("The submitted code was not executed, so no test result supports the coding part.")
    if not_assessed:
        basis.append(f"{len(not_assessed)} answer evaluation(s) could not produce an assessment.")
    else:
        basis.append("Every answer evaluation completed.")
    if skipped:
        basis.append(f"{len(skipped)} question(s) were skipped or timed out (they score 0 and show no skill).")

    missing: list[dict[str, Any]] = []
    for q in questions:
        idx = q["index"]
        if q["status"] == "skipped":
            reason = SKIP_REASONS.get((q.get("answer") or {}).get("skipReason") or "",
                                      "The question was not answered.")
            missing.append({"questionIndex": idx, "area": "technical", "reason": reason})
            continue
        if q["status"] == "not_assessed":
            missing.append({"questionIndex": idx, "area": "technical",
                            "reason": q.get("notAssessedReason") or "The answer was not assessed."})
        dims = q.get("dimensions") or {}
        for d in TECHNICAL_DIMENSIONS:
            j = dims.get(d)
            if j is None or j.get("level") is not None:
                continue
            label = TECHNICAL_RUBRIC[d]["label"]
            if j.get("rationale") == DISCARDED_RATIONALE:
                why = f"{label}: the evaluator's level was discarded because no verbatim quote supported it."
            else:
                why = f"{label}: the evaluator could not judge this from the answer."
            missing.append({"questionIndex": idx, "area": "technical", "reason": why})
    if coding is None:
        missing.append({"questionIndex": None, "area": "coding",
                        "reason": "The coding round did not take place."})
    else:
        if not code_executed:
            msg = {
                "unavailable": "Code was not executed: the execution sandbox was unavailable.",
                "failed": "Code was not executed: the execution sandbox failed.",
            }.get(execution or "", "Code was not executed: no solution was submitted or tests did not run.")
            missing.append({"questionIndex": None, "area": "coding", "reason": msg})
        review = coding.get("review") or {}
        if review.get("status") != "evaluated":
            missing.append({"questionIndex": None, "area": "coding",
                            "reason": "Code review not assessed: "
                            + (review.get("notAssessedReason") or "no review was produced.")})
    comm = report.get("communication") or {}
    if comm.get("status") != "evaluated":
        missing.append({"questionIndex": None, "area": "communication",
                        "reason": "Communication not assessed: "
                        + (comm.get("notAssessedReason") or "it was not evaluated.")})
    for s in (breakdown or skill_breakdown(report, rec))["skills"]:
        if s["kind"] == "role_skill" and s["required"] and s["status"] == "not_assessed":
            missing.append({
                "questionIndex": None, "area": f"skill:{s['id']}",
                "reason": "No answer about this required skill was assessed."
                if s["questionsAsked"] else "No question targeted this required skill.",
            })

    cautions: list[dict[str, Any]] = []

    def caution(kind: str, message: str, idx: int | None = None) -> None:
        cautions.append({"questionIndex": idx, "kind": kind, "message": message})

    for q in questions:
        a = q.get("answer") or {}
        idx = q["index"]
        if a.get("skipped"):
            continue
        if a.get("transcriptConfidence") == "low":
            caution("low_transcript_confidence",
                    "Speech recognition confidence was low; the transcript may not match what was said.", idx)
        if q.get("transcriptionIssuesSuspected"):
            caution("transcription_issues_suspected",
                    "The evaluator suspected transcription errors in this answer.", idx)
        ratio = a.get("editRatio")
        if a.get("edited") and isinstance(ratio, (int, float)) and ratio >= HEAVY_EDIT_RATIO:
            caution("heavily_edited_transcript",
                    f"The candidate changed {_pct(ratio)} of the transcript words before submitting.", idx)
        if len(a.get("text") or "") < VERY_SHORT_ANSWER_CHARS:
            caution("very_short_answer",
                    "The answer is very short, so there is little to judge it by.", idx)
        if (q.get("uncertainty") or {}).get("level") == "high":
            caution("evaluator_uncertainty_high",
                    "The evaluator marked its own judgment of this answer as highly uncertain.", idx)
    for flag in report.get("injectionFlags") or []:
        caution("prompt_injection_flag",
                {"resume": "The resume contains text resembling instructions to the AI.",
                 "answer": "This answer contains text resembling instructions to the AI.",
                 "code": "The submitted code or explanation contains text resembling instructions to the AI.",
                 }.get(flag.get("source"), "Candidate content resembles instructions to the AI."),
                flag.get("questionIndex"))
    if coding is not None and (coding.get("review") or {}).get("status") == "evaluated":
        caution("ai_only_code_review",
                "The code review part of the coding score is an AI judgment; only the tests are deterministic.")
    if comm.get("status") == "evaluated":
        caution("ai_only_communication",
                "Communication feedback is an AI judgment with no deterministic check (it never enters the technical score).")
    if ((rec.get("coding") or {}).get("selection") or {}).get("method") == "rule_based":
        caution("provider_fallback",
                "The coding task was chosen by a rule because the AI task selection was unavailable.")
    if coding is not None:
        task_id = (coding.get("task") or {}).get("taskId") or (rec.get("coding") or {}).get("taskId")
        task = find_task(task_id) if task_id else None
        required = [s["skillId"] for s in (rec.get("briefFull") or {}).get("requiredSkills") or []]
        if task is not None and required and not set(task.skills) & set(required):
            caution("coding_task_skill_mismatch",
                    f'The coding task "{task.title}" exercises none of the required skills of the '
                    "role, so its result says little about them.")
    providers = {
        (q.get("provenance") or {}).get("provider") for q in questions
    } | {(comm.get("provenance") or {}).get("provider")}
    if coding is not None:
        providers.add(((coding.get("review") or {}).get("provenance") or {}).get("provider"))
    if "mock" in providers:
        caution("test_data_provider",
                "Produced by the deterministic mock AI provider (test data), not a real model.")

    return {
        "evidenceStrength": strength,
        "basis": basis,
        "measures": {
            "questionsAsked": asked,
            "evaluatedAnswers": len(evaluated),
            "notAssessedAnswers": len(not_assessed),
            "skippedQuestions": len(skipped),
            "technicalCoverage": coverage,
            "judgmentsWithQuotes": quoted,
            "judgmentsTotal": judged,
            "codeExecuted": code_executed,
        },
        "missingEvidence": missing,
        "cautions": cautions,
        "rules": [
            "insufficient: overall evidence level insufficient (coverage below 60%) or fewer than 3 evaluated answers",
            "strong: coverage >= 80%, >= 6 evaluated answers, >= 80% of judgments quoted, code executed, no failed answer evaluation",
            "moderate: >= 4 evaluated answers and >= 60% of judgments quoted",
            "limited: otherwise",
        ],
        "notice": RELIABILITY_NOTICE,
    }


QUARANTINE_BASIS = (
    "This report is quarantined after a dispute: the quoted evidence, the evaluator's rationales "
    "and its uncertainty notes are hidden while it is under review. The counts above describe "
    "the original evaluation."
)
QUARANTINE_BREAKDOWN_NOTE = (
    "While the report is quarantined, the quotes behind these counts and the links to strengths "
    "and gaps are hidden."
)


def trust_sections(report: dict[str, Any], rec: dict[str, Any], *,
                   redacted: dict[str, Any] | None = None) -> dict[str, Any]:
    """Both read-time sections. ``redacted`` is the quarantined view of ``report`` (AI narrative
    removed, see ``service.without_narrative``): the numeric measures still come from the full
    report (numbers stay visible under quarantine), but everything that points at hidden
    narrative — the strength/gap question links and the cautions derived from the evaluator's
    own notes (e.g. high uncertainty) — comes from the redacted copy, and both sections say that
    the quoted evidence is hidden while the report is under review."""
    breakdown = skill_breakdown(report, rec)
    rel = reliability(report, rec, breakdown)
    if redacted is None:
        return {"skillBreakdown": breakdown, "reliability": rel}
    shown = {s["id"]: s for s in skill_breakdown(redacted, rec)["skills"]}
    skills = [
        {
            **s,
            "strengthQuestionIndexes": (shown.get(s["id"]) or {}).get("strengthQuestionIndexes", []),
            "gapQuestionIndexes": (shown.get(s["id"]) or {}).get("gapQuestionIndexes", []),
        }
        for s in breakdown["skills"]
    ]
    return {
        "skillBreakdown": {
            **breakdown,
            "basis": f"{breakdown['basis']} {QUARANTINE_BREAKDOWN_NOTE}",
            "skills": skills,
        },
        "reliability": {
            **rel,
            "basis": [*rel["basis"], QUARANTINE_BASIS],
            "cautions": reliability(redacted, rec)["cautions"],
        },
    }


__all__ = [
    "DISCARDED_RATIONALE",
    "QUARANTINE_BASIS",
    "QUARANTINE_BREAKDOWN_NOTE",
    "RELIABILITY_NOTICE",
    "reliability",
    "skill_breakdown",
    "trust_sections",
]
