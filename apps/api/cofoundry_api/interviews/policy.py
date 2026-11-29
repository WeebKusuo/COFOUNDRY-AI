"""Explicit interview state machine rules (Phase 8). Port of apps/server/src/interviews/policy.ts.

Pure functions: the server computes the policy for each turn, the model must follow it, and
``check_turn_policy`` (ai/contracts.py) verifies the result. This is what keeps questioning
varied, bounded and non-repetitive. Turns are the stored camelCase dicts (records.py).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from ..shared import INTERVIEW_LIMITS

L = INTERVIEW_LIMITS

#: Order in which new topics are opened; after the plan, the last three types rotate.
COVERAGE_PLAN: tuple[str, ...] = (
    "background",
    "resume_project",
    "fundamentals",
    "resume_project",
    "architecture",
    "problem_solving",
    "scenario",
    "resume_project",
    "architecture",
    "fundamentals",
)

#: Types that must each be covered before the conversation may end early.
REQUIRED_COVERAGE: tuple[str, ...] = ("background", "resume_project", "fundamentals", "architecture")

#: Topics prepared before the interview: the first PLANNED_TOPICS entries of the coverage plan.
#: Slot i is the i-th opened topic, so a prepared question always has the type the policy
#: expects. Follow-ups stay adaptive and are generated live.
PLANNED_TOPICS = 7

Turn = dict[str, Any]


def question_turns(turns: Sequence[Turn]) -> list[Turn]:
    return [t for t in turns if t["kind"] == "question"]


def opened_topics(turns: Sequence[Turn]) -> int:
    """Number of topics opened so far (questions that are not follow-ups)."""
    return sum(1 for t in question_turns(turns) if t.get("parentIndex") is None)


#: The opening (background) topic introduces the candidate; every later planned topic assesses
#: role skills. A question targets at most this many skills (the AI output schema's bound).
SKILL_SLOT_START = 1
MAX_TARGET_SKILLS = 4


def ordered_required_skills(required: Sequence[Mapping[str, Any]]) -> list[str]:
    """The brief's required skill ids, most important first: importance descending, mandatory
    before optional on a tie, then brief order; duplicates removed."""
    indexed = sorted(
        enumerate(required),
        key=lambda p: (-(p[1].get("importance") or 0), 0 if p[1].get("mandatory") else 1, p[0]),
    )
    out: list[str] = []
    for _, s in indexed:
        sid = s.get("skillId")
        if sid and sid not in out:
            out.append(sid)
    return out


def merge_skills(first: Sequence[str], then: Sequence[str]) -> list[str]:
    """``first`` (server-assigned) before ``then`` (model-chosen), deduplicated, capped."""
    out: list[str] = []
    for s in [*first, *then]:
        if s and s not in out:
            out.append(s)
    return out[:MAX_TARGET_SKILLS]


#: Topics every conversation reaches within its question budget, however many follow-ups the
#: interviewer asks: each topic takes at most 1 + maxFollowUpDepth questions, so with 10
#: questions and depth 2 the first four topics (3 + 3 + 3 + 1) are always opened. Only the
#: conversation time limit (or the candidate finishing early) can end it sooner.
GUARANTEED_TOPICS = min(PLANNED_TOPICS, math.ceil(L["maxQuestions"] / (L["maxFollowUpDepth"] + 1)))


def _deal(skills: Sequence[str], slots: Sequence[list[str]]) -> None:
    """Deals ``skills`` round-robin over ``slots`` (at least one pass over each), at most
    ``MAX_TARGET_SKILLS`` per slot."""
    if not skills or not slots:
        return
    for i in range(max(len(slots), len(skills))):
        slot = slots[i % len(slots)]
        sid = skills[i % len(skills)]
        if sid not in slot and len(slot) < MAX_TARGET_SKILLS:
            slot.append(sid)


def assign_slot_skills(required: Sequence[Mapping[str, Any]],
                       slots: int = PLANNED_TOPICS) -> list[list[str]]:
    """Server-side assignment of the brief's required skills to the planned topics, so every
    required skill is targeted whatever the model chooses (audit gap M14). Skills, most
    important first, are dealt round-robin over the skill slots of the topics EVERY
    conversation reaches (slots 1 .. GUARANTEED_TOPICS-1, after the opening background
    question): two candidates for the same brief are asked about the same skills even when the
    interviewer uses every follow-up. The later prepared topics, reached only when topics end
    early, get a second pass of the same dealing (the important skills are asked again). With
    at most 8 required skills a slot gets at most 3 (``MAX_TARGET_SKILLS`` is 4)."""
    skills = ordered_required_skills(required)
    out: list[list[str]] = [[] for _ in range(slots)]
    guaranteed = min(GUARANTEED_TOPICS, slots)
    _deal(skills, out[SKILL_SLOT_START:guaranteed])
    _deal(skills, out[max(SKILL_SLOT_START, guaranteed):])
    return out


def question_plan_slots(required_skills: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    assigned = assign_slot_skills(required_skills)
    return [
        {
            "slot": slot,
            "type": typ,
            "difficultyMin": 1 if slot == 0 else 2,
            "difficultyMax": 2 if slot == 0 else (3 if slot < 3 else 4),
            # Skills this topic must assess (assigned by the server, see assign_slot_skills).
            "targetSkills": assigned[slot],
        }
        for slot, typ in enumerate(COVERAGE_PLAN[:PLANNED_TOPICS])
    ]


def repair_plan_targets(questions: Sequence[Mapping[str, Any]],
                        slots: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every planned question targets (at least) its slot's assigned skills: the model's own
    additions are kept after them. Applied after the plan passed its checks, so a plan never
    fails only because the model left ``targetSkills`` empty."""
    return [
        {**q, "targetSkills": merge_skills((slots[i] if i < len(slots) else {}).get("targetSkills") or [],
                                           q.get("targetSkills") or [])}
        for i, q in enumerate(questions)
    ]


def uncovered_required_skills(questions: Sequence[Mapping[str, Any]],
                              required: Sequence[Mapping[str, Any]]) -> list[str]:
    """Required skills no planned question targets (empty after ``repair_plan_targets``)."""
    targeted = {s for q in questions for s in q.get("targetSkills") or []}
    return [s for s in ordered_required_skills(required) if s not in targeted]


def new_topic_skills(turns: Sequence[Turn], plan: Sequence[Mapping[str, Any]] | None,
                     required: Sequence[Mapping[str, Any]]) -> list[str]:
    """Skills the next NEW topic must assess: the prepared slot's skills for a planned topic
    (also when the live interviewer writes the replacement question, or for plans prepared
    before skills were assigned), and beyond the plan the required skill targeted least so far
    (most important first on a tie)."""
    opened = opened_topics(turns)
    planned = list((plan[opened].get("targetSkills") or []) if plan and opened < len(plan) else [])
    if opened < PLANNED_TOPICS:
        return merge_skills(assign_slot_skills(required)[opened], planned)
    skills = ordered_required_skills(required)
    if not skills:
        return planned
    counts = dict.fromkeys(skills, 0)
    for t in question_turns(turns):
        for s in t.get("targetSkills") or []:
            if s in counts:
                counts[s] += 1
    return merge_skills([min(skills, key=lambda s: (counts[s], skills.index(s)))], planned)


def new_topic_type(turns: Sequence[Turn]) -> str:
    opened = opened_topics(turns)
    if opened < len(COVERAGE_PLAN):
        return COVERAGE_PLAN[opened]
    tail = COVERAGE_PLAN[-3:]
    return tail[(opened - len(COVERAGE_PLAN)) % len(tail)]


def _find(turns: Sequence[Turn], index: int | None) -> Turn | None:
    return next((t for t in turns if t["index"] == index), None)


def follow_up_depth(turns: Sequence[Turn], index: int) -> int:
    depth = 0
    current = _find(turns, index)
    while current is not None and current.get("parentIndex") is not None and depth < 20:
        depth += 1
        current = _find(turns, current["parentIndex"])
    return depth


def intent_for_signal(last: Turn | None) -> dict[str, str]:
    """Follow-up intent the model must use for each reading of the last answer."""
    return {
        "strong": "implementation_detail"
        if last is not None and last.get("questionType") == "resume_project"
        else "go_deeper",
        "partial": "focused_follow_up",
        "vague": "request_example",
        "incorrect": "check_understanding",
        "unclear_audio": "clarify",
        "no_answer": "new_topic",
        "not_applicable": "new_topic",
    }


def remaining_seconds(now: datetime, conversation_deadline: datetime) -> int:
    ms = (conversation_deadline - now).total_seconds() * 1000
    return max(0, math.floor(round(ms) / 1000))


def conversation_must_end(turns: Sequence[Turn], now: datetime, deadline: datetime) -> bool:
    """Server-side end of the conversation: question budget or time used up. No model call."""
    return len(question_turns(turns)) >= L["maxQuestions"] or remaining_seconds(now, deadline) < 60


def _answered(t: Turn) -> bool:
    a = t.get("answer")
    return bool(a) and not a["skipped"]


def answered_count(turns: Sequence[Turn]) -> int:
    return sum(1 for t in question_turns(turns) if _answered(t))


def covered_types(turns: Sequence[Turn]) -> list[str]:
    seen: list[str] = []
    for t in question_turns(turns):
        if t.get("questionType") and _answered(t) and t["questionType"] not in seen:
            seen.append(t["questionType"])
    return seen


def compute_turn_policy(turns: Sequence[Turn], now: datetime, deadline: datetime) -> dict[str, Any]:
    questions = question_turns(turns)
    last = questions[-1] if questions else None
    depth = follow_up_depth(turns, last["index"]) if last else 0
    last_skipped = bool(last and last.get("answer") and last["answer"]["skipped"])
    # One understanding check or clarification per topic, then move on (no repeated trapping).
    exhausted_probe = last is not None and last.get("intent") in ("check_understanding", "clarify")
    must_change = last is None or last_skipped or depth >= L["maxFollowUpDepth"] or exhausted_probe
    d = last.get("difficulty") if last and last.get("difficulty") is not None else 2
    covered = covered_types(turns)
    topics: list[str] = []
    for q in questions:
        if q.get("topic") and q["topic"] not in topics:
            topics.append(q["topic"])
    return {
        "newTopicType": new_topic_type(turns),
        "mustChangeTopic": must_change,
        "followUpDepth": depth,
        "maxFollowUpDepth": L["maxFollowUpDepth"],
        "coveredTopics": topics,
        "difficultyMin": max(1, d - 1) if last else 1,
        "difficultyMax": min(5, d + 1) if last else 3,
        "remainingQuestions": max(0, L["maxQuestions"] - len(questions)),
        "remainingMinutes": math.floor(remaining_seconds(now, deadline) / 60),
        "mayEnd": answered_count(turns) >= L["minQuestions"]
        and all(t in covered for t in REQUIRED_COVERAGE),
        "intentForSignal": intent_for_signal(last),
    }


RECENT_ANSWERS = 4
ANSWER_CHARS_FOR_PROMPT = 1_500


def history_for_prompt(turns: Sequence[Turn], redact: Callable[[str], str]) -> list[dict[str, Any]]:
    """History sent to the interviewer: recent answers in full (bounded), older ones as topics."""
    questions = [t for t in question_turns(turns) if t.get("answer")]
    recent = {t["index"] for t in questions[-RECENT_ANSWERS:]}
    out: list[dict[str, Any]] = []
    for t in questions:
        a = t["answer"]
        out.append({
            "index": t["index"],
            "questionType": t["questionType"],
            "topic": t.get("topic") or "",
            "intent": t["intent"],
            "difficulty": t["difficulty"] if t.get("difficulty") is not None else 2,
            "prompt": t["prompt"],
            # Array.from(...).slice(0, n): code points, which Python strings index by.
            "answer": redact(a["text"])[:ANSWER_CHARS_FOR_PROMPT]
            if t["index"] in recent and not a["skipped"]
            else None,
            "answerStatus": "skipped" if a["skipped"] else "answered",
            "inputMode": None if a["skipped"] else a["inputMode"],
            "transcriptConfidence": a.get("transcriptConfidence"),
        })
    return out
