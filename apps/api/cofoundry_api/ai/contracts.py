"""Strict output schemas and semantic checks (contract ai-interview-contract-v2).

Port of apps/server/src/ai/contracts.ts. Provider output is validated with these through
invoke_capability; anything that does not match is ``invalid_output`` — never repaired or
clamped. Semantic checks (evidence quotes, interview policy) follow below.

The schemas are pydantic models with zod's acceptance rules (see ``ai/schema.py``). Validated
values are plain dicts with the wire keys; every check function takes such dicts.
"""

# NOTE: no ``from __future__ import annotations`` — pydantic resolves the field types below
# from the module-level aliases directly.

import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

from pydantic import create_model

from ..shared import (
    ANSWER_SIGNALS,
    CODE_REVIEW_DIMENSIONS,
    COMMUNICATION_DIMENSIONS,
    INTERVIEW_LIMITS,
    QUESTION_TYPES,
    SKILL_IDS,
    TECHNICAL_DIMENSIONS,
    TURN_INTENTS,
)
from ._js import JS_WHITESPACE, JS_WS_RUN, js_trim, utf16_len
from .schema import StrictBool, StrictModel, js_enum, js_int, js_list, js_literal, js_str

__all__ = [
    "ResumeContextSchema",
    "TurnQuestionSchema",
    "PlannedQuestionSchema",
    "QuestionPlanOutputSchema",
    "InterviewTurnOutputSchema",
    "CodingTaskSelectionSchema",
    "AnswerEvaluationSchema",
    "CommunicationEvaluationSchema",
    "CodeReviewSchema",
    "resume_context_schema",
    "turn_question_schema",
    "planned_question_schema",
    "question_plan_output_schema",
    "interview_turn_output_schema",
    "coding_task_selection_schema",
    "answer_evaluation_schema",
    "communication_evaluation_schema",
    "code_review_schema",
    "normalize_for_quote",
    "is_quote_of",
    "filter_resume_context",
    "prompt_similarity",
    "REPEAT_SIMILARITY_THRESHOLD",
    "check_turn_policy",
    "check_question_plan",
    "check_task_selection",
    "EnforcedEvidence",
    "enforce_evidence",
]


def _short(max_len: int):
    """``z.string().trim().min(1).max(max)``."""
    return js_str(1, max_len, trim=True)


Skill = js_enum(SKILL_IDS)
QuestionType = js_enum(QUESTION_TYPES)
TurnIntent = js_enum(TURN_INTENTS)
AnswerSignal = js_enum(ANSWER_SIGNALS)
Level = js_literal(0, 1, 2, 3, 4, None)
Difficulty = js_int(1, 5)
Prompt = js_str(15, INTERVIEW_LIMITS["questionMaxChars"], trim=True)
ResumeQuote = js_str(10, 300, trim=True)
Short60 = _short(60)
Short80 = _short(80)
Short120 = _short(120)
Short160 = _short(160)
Short240 = _short(240)
Short300 = _short(300)
Short400 = _short(400)
Short600 = _short(600)
Short800 = _short(800)


class ResumeProjectSchema(StrictModel):
    name: Short120
    summary: Short400
    technologies: js_list(Short60, max_len=12)
    contributions: js_list(Short240, max_len=6)
    evidence: Short300


class ResumeExperienceSchema(StrictModel):
    summary: Short300
    evidence: Short300


class ResumeAchievementSchema(StrictModel):
    text: Short240
    evidence: Short300


class ResumeContextSchema(StrictModel):
    skills: js_list(Short60, max_len=30)
    projects: js_list(ResumeProjectSchema, max_len=8)
    experience: js_list(ResumeExperienceSchema, max_len=8)
    achievements: js_list(ResumeAchievementSchema, max_len=8)


class TurnQuestionSchema(StrictModel):
    type: QuestionType
    topic: Short80
    intent: TurnIntent
    difficulty: Difficulty
    prompt: Prompt
    targetSkills: js_list(Skill, max_len=4)
    resumeEvidence: ResumeQuote | None
    followsUp: js_int(0) | None
    expectedConcepts: js_list(Short160, min_len=1, max_len=6)


class PlannedQuestionSchema(StrictModel):
    slot: js_int(0)
    type: QuestionType
    topic: Short80
    difficulty: Difficulty
    prompt: Prompt
    targetSkills: js_list(Skill, max_len=4)
    resumeEvidence: ResumeQuote | None
    expectedConcepts: js_list(Short160, min_len=1, max_len=6)


class QuestionPlanOutputSchema(StrictModel):
    questions: js_list(PlannedQuestionSchema, min_len=1, max_len=12)


class TurnAssessmentSchema(StrictModel):
    signal: AnswerSignal
    note: js_str(None, 300)


class InterviewTurnOutputSchema(StrictModel):
    assessment: TurnAssessmentSchema
    decision: js_enum(("ask", "end"))
    question: TurnQuestionSchema | None


class CodingTaskSelectionSchema(StrictModel):
    taskId: Short60
    reason: Short300


def _judgment(evidence_max: int, name: str) -> type[StrictModel]:
    return create_model(
        name,
        __base__=StrictModel,
        level=(Level, ...),
        rationale=(js_str(None, 400, trim=True), ...),
        evidence=(js_list(js_str(3, evidence_max, trim=True), max_len=3), ...),
    )


Judgment240 = _judgment(240, "Judgment240")
Judgment300 = _judgment(300, "Judgment300")


def _dimension_object(dims: Sequence[str], judgment: type[StrictModel], name: str):
    return create_model(name, __base__=StrictModel, **{d: (judgment, ...) for d in dims})


TechnicalDimensionsSchema = _dimension_object(
    TECHNICAL_DIMENSIONS, Judgment240, "TechnicalDimensionsSchema"
)
CommunicationDimensionsSchema = _dimension_object(
    COMMUNICATION_DIMENSIONS, Judgment240, "CommunicationDimensionsSchema"
)
CodeReviewDimensionsSchema = _dimension_object(
    CODE_REVIEW_DIMENSIONS, Judgment300, "CodeReviewDimensionsSchema"
)


class IncorrectStatementSchema(StrictModel):
    quote: js_str(3, 240, trim=True)
    issue: Short300


class StrengthSchema(StrictModel):
    point: Short240
    evidence: js_str(3, 240, trim=True)


class GapSchema(StrictModel):
    point: Short240
    kind: js_enum(("incorrect", "missing_evidence"))


class UncertaintySchema(StrictModel):
    level: js_enum(("low", "medium", "high"))
    reasons: js_list(Short240, max_len=4)


class AnswerEvaluationSchema(StrictModel):
    dimensions: TechnicalDimensionsSchema
    conceptsDemonstrated: js_list(Short160, max_len=8)
    conceptsMissing: js_list(Short160, max_len=8)
    incorrectStatements: js_list(IncorrectStatementSchema, max_len=5)
    strengths: js_list(StrengthSchema, max_len=5)
    gaps: js_list(GapSchema, max_len=6)
    uncertainty: UncertaintySchema
    transcriptionIssuesSuspected: StrictBool


class CommunicationEvaluationSchema(StrictModel):
    dimensions: CommunicationDimensionsSchema
    overallFeedback: Short800
    strengths: js_list(Short240, max_len=5)
    suggestions: js_list(Short240, max_len=5)


class CodeIssueSchema(StrictModel):
    line: js_int(1) | None
    comment: Short300


class CodeReviewSchema(StrictModel):
    dimensions: CodeReviewDimensionsSchema
    explanationFeedback: js_str(None, 600, trim=True)
    improvements: js_list(Short300, max_len=6)
    issues: js_list(CodeIssueSchema, max_len=8)
    summary: Short600


# camelCase-named aliases matching the TS exports (``resumeContextSchema`` ...).
resume_context_schema = ResumeContextSchema
turn_question_schema = TurnQuestionSchema
planned_question_schema = PlannedQuestionSchema
question_plan_output_schema = QuestionPlanOutputSchema
interview_turn_output_schema = InterviewTurnOutputSchema
coding_task_selection_schema = CodingTaskSelectionSchema
answer_evaluation_schema = AnswerEvaluationSchema
communication_evaluation_schema = CommunicationEvaluationSchema
code_review_schema = CodeReviewSchema


# --- Semantic checks ------------------------------------------------------------------------


def normalize_for_quote(s: str) -> str:
    """Whitespace- and case-insensitive containment, so line breaks in transcripts do not
    matter."""
    return js_trim(JS_WS_RUN.sub(" ", unicodedata.normalize("NFKC", s))).lower()


def is_quote_of(quote: str, source: str) -> bool:
    """A quote counts as evidence only when it is verbatim AND substantial: at least 12
    characters, or at least 3 words and 8 characters, or the entire (short) source. A model
    cannot back a judgment with "the" or "and"."""
    q = normalize_for_quote(quote)
    src = normalize_for_quote(source)
    n = utf16_len(q)
    if n < 3 or q not in src:
        return False
    return n >= 12 or (len(q.split(" ")) >= 3 and n >= 8) or q == src


def filter_resume_context(ctx: Mapping[str, Any], resume_text: str) -> dict[str, Any]:
    """Keep only resume-context items whose evidence is an exact quote of the redacted resume
    text. Guards against invented resume claims; it does not prove the summary is accurate."""
    return {
        "skills": ctx["skills"],
        "projects": [p for p in ctx["projects"] if is_quote_of(p["evidence"], resume_text)],
        "experience": [e for e in ctx["experience"] if is_quote_of(e["evidence"], resume_text)],
        "achievements": [
            a for a in ctx["achievements"] if is_quote_of(a["evidence"], resume_text)
        ],
    }


def _keep_char(ch: str) -> str:
    # JS: .replace(/[^\p{L}\p{N}\s]/gu, ' ')
    if ch in JS_WHITESPACE or unicodedata.category(ch)[0] in ("L", "N"):
        return ch
    return " "


def _tokens(s: str) -> set[str]:
    cleaned = "".join(_keep_char(c) for c in normalize_for_quote(s))
    return {t for t in cleaned.split(" ") if utf16_len(t) > 2}


def prompt_similarity(a: str, b: str) -> float:
    """Token-set similarity used to reject repeated questions."""
    ta = _tokens(a)
    tb = _tokens(b)
    if not ta or not tb:
        return 0
    inter = sum(1 for t in ta if t in tb)
    return inter / (len(ta) + len(tb) - inter)


REPEAT_SIMILARITY_THRESHOLD = 0.75


def check_turn_policy(
    output: Mapping[str, Any], input: Mapping[str, Any], resume_text: str  # noqa: A002
) -> str | None:
    """Interview policy checks on a generated turn (Phase 8). Returns a reason (no candidate
    content) or None. The server, not the model, decides depth limits, coverage and when the
    conversation may end; the model must follow the supplied policy.

    ``input`` needs ``policy``, ``history``, ``lastAnswerIndex`` (and ``candidate``)."""
    policy = input["policy"]
    if output["decision"] == "end":
        if not policy["mayEnd"]:
            return "decision_end_not_allowed"
        return None if output["question"] is None else "end_with_question"
    q = output["question"]
    if not q:
        return "missing_question"
    if q["difficulty"] < policy["difficultyMin"] or q["difficulty"] > policy["difficultyMax"]:
        return "difficulty_out_of_range"
    last = next((h for h in input["history"] if h["index"] == input["lastAnswerIndex"]), None)
    if q["followsUp"] is None:
        if q["intent"] != "new_topic":
            return "new_topic_intent_required"
        if q["type"] != policy["newTopicType"]:
            return "unexpected_question_type"
        topic = normalize_for_quote(q["topic"])
        if any(normalize_for_quote(t) == topic for t in policy["coveredTopics"]):
            return "topic_already_covered"
    else:
        if policy["mustChangeTopic"]:
            return "follow_up_not_allowed"
        if not last or q["followsUp"] != last["index"]:
            return "follow_up_must_reference_last_answer"
        if q["intent"] != policy["intentForSignal"].get(output["assessment"]["signal"]):
            return "intent_does_not_match_policy"
    # A new resume-project topic must quote the resume; follow-ups inherit their parent's quote,
    # and any quote that is given must still be real.
    if q["type"] == "resume_project" and q["followsUp"] is None and not q["resumeEvidence"]:
        return "resume_evidence_not_in_resume"
    if q["resumeEvidence"] and not is_quote_of(q["resumeEvidence"], resume_text):
        return "resume_evidence_not_in_resume"
    for h in input["history"]:
        if prompt_similarity(h["prompt"], q["prompt"]) >= REPEAT_SIMILARITY_THRESHOLD:
            return "repeated_question"
    return None


def check_question_plan(
    output: Mapping[str, Any], input: Mapping[str, Any], resume_text: str  # noqa: A002
) -> str | None:
    """Question-plan checks: exactly one question per slot, in order, with the slot's type and
    difficulty range; distinct topics and prompts; resume_project questions quote the resume,
    and any quote given is verbatim. Returns a reason (no candidate content) or None."""
    qs = output["questions"]
    slots = input["slots"]
    if len(qs) != len(slots):
        return "wrong_question_count"
    topics: set[str] = set()
    for i, q in enumerate(qs):
        slot = slots[i]
        if q["slot"] != slot["slot"] or q["type"] != slot["type"]:
            return "slot_mismatch"
        if q["difficulty"] < slot["difficultyMin"] or q["difficulty"] > slot["difficultyMax"]:
            return "difficulty_out_of_range"
        if q["type"] == "resume_project" and not q["resumeEvidence"]:
            return "resume_evidence_not_in_resume"
        if q["resumeEvidence"] and not is_quote_of(q["resumeEvidence"], resume_text):
            return "resume_evidence_not_in_resume"
        topic = normalize_for_quote(q["topic"])
        if topic in topics:
            return "duplicate_topic"
        topics.add(topic)
        for j in range(i):
            if prompt_similarity(qs[j]["prompt"], q["prompt"]) >= REPEAT_SIMILARITY_THRESHOLD:
                return "repeated_question"
    return None


def check_task_selection(
    output: Mapping[str, Any], input: Mapping[str, Any]  # noqa: A002
) -> str | None:
    return None if any(t["id"] == output["taskId"] for t in input["tasks"]) else "unknown_task"


class EnforcedEvidence(NamedTuple):
    dims: dict[str, dict[str, Any]]
    downgraded: list[str]


def enforce_evidence(dims: Mapping[str, Mapping[str, Any]], source: str) -> EnforcedEvidence:
    """Evidence rule for judgments: drop quotes that are not in the source; a level that is left
    without any supporting quote becomes None (insufficient evidence) — never a guess. Returns
    the cleaned judgments and which were downgraded (``dims, downgraded = enforce_evidence(...)``).
    """
    out: dict[str, dict[str, Any]] = {}
    downgraded: list[str] = []
    for key, j in dims.items():
        evidence = [e for e in j["evidence"] if is_quote_of(e, source)]
        if j["level"] is not None and not evidence:
            downgraded.append(key)
            out[key] = {
                "level": None,
                "rationale": "Insufficient quoted evidence to support a level.",
                "evidence": [],
            }
        else:
            out[key] = {"level": j["level"], "rationale": j["rationale"], "evidence": evidence}
    return EnforcedEvidence(out, downgraded)
