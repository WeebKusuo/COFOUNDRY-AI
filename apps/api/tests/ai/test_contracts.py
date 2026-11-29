"""Port of apps/server/test/ai/contracts.test.ts.

The turn policies and plan slots come from ``fixtures/turn_policies.json``, generated from the
TS ``computeTurnPolicy`` / ``questionPlanSlots`` (apps/server/src/interviews/policy.ts) for the
exact turns the TS test builds. ``TestPolicyModule`` checks that the ported
``cofoundry_api.interviews.policy`` reproduces every fixture and holds the policy-only assertions
of the TS test (e.g. ``intentForSignal`` for resume projects).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from cofoundry_api.ai import (
    answer_evaluation_schema,
    check_question_plan,
    check_turn_policy,
    enforce_evidence,
    filter_resume_context,
    interview_turn_output_schema,
    is_quote_of,
    normalize_for_quote,
    prompt_similarity,
    question_plan_output_schema,
    resume_context_schema,
    validate_output,
)

FIX = json.loads((Path(__file__).parent / "fixtures" / "turn_policies.json").read_text("utf-8"))

RESUME = (
    "Built a payment reconciliation REST API in Node.js and MongoDB.\nImplemented idempotent webhooks."
)


def turn(index: int, **over: Any) -> dict[str, Any]:
    t = {
        "index": index,
        "questionType": "fundamentals",
        "topic": f"topic {index}",
        "intent": "new_topic",
        "difficulty": 2,
        "prompt": f"Question number {index} about something different {'x' * index}",
        "answer": "An answer because reasons and more reasons to be long enough for a test.",
        "skipped": False,
    }
    t.update(over)
    return t


def input_for(turns: list[dict[str, Any]], policy_key: str) -> dict[str, Any]:
    last = turns[-1] if turns else None
    return {
        "contractVersion": "ai-interview-contract-v2",
        "roleKey": "backend-node-v1",
        "language": "en",
        "role": {"requiredSkills": []},
        "candidate": {
            "skills": [],
            "resumeContext": {"skills": [], "projects": [], "experience": [], "achievements": []},
        },
        "history": [
            {
                "index": t["index"],
                "questionType": t["questionType"],
                "topic": t["topic"],
                "intent": t["intent"],
                "difficulty": t["difficulty"],
                "prompt": t["prompt"],
                "answer": t["answer"],
                "answerStatus": "skipped" if t["skipped"] else "answered",
                "inputMode": "typed",
                "transcriptConfidence": None,
            }
            for t in turns
        ],
        "lastAnswerIndex": last["index"] if last else None,
        "policy": copy.deepcopy(FIX[policy_key]),
        "plannedNext": None,
    }


def output(signal: str = "strong", **q: Any) -> dict[str, Any]:
    question = {
        "type": "fundamentals",
        "topic": "event loop",
        "intent": "new_topic",
        "difficulty": 2,
        "prompt": "How does the Node.js event loop schedule timers versus I/O callbacks?",
        "targetSkills": ["nodejs"],
        "resumeEvidence": None,
        "followsUp": None,
        "expectedConcepts": ["phases"],
    }
    question.update(q)
    return {"assessment": {"signal": signal, "note": ""}, "decision": "ask", "question": question}


def accepts(schema: Any, value: Any) -> bool:
    try:
        validate_output(schema, value)
        return True
    except ValidationError:
        return False


class TestInterviewTurnPolicy:
    def test_first_question_must_open_the_background_topic(self):
        inp = input_for([], "empty")
        assert inp["policy"]["newTopicType"] == "background"
        assert inp["policy"]["mustChangeTopic"] is True
        assert check_turn_policy(output(type="background", topic="background"), inp, RESUME) is None
        assert (
            check_turn_policy(output(type="fundamentals"), inp, RESUME)
            == "unexpected_question_type"
        )

    def test_requires_the_follow_up_intent_that_matches_the_answer_signal(self):
        inp = input_for([turn(1, questionType="background")], "background1")

        def follow(intent: str, signal: str) -> str | None:
            return check_turn_policy(
                output(signal, type="background", topic="topic 1", intent=intent, followsUp=1),
                inp,
                RESUME,
            )

        assert follow("go_deeper", "strong") is None
        assert follow("focused_follow_up", "partial") is None
        assert follow("request_example", "vague") is None
        assert follow("check_understanding", "incorrect") is None
        assert follow("clarify", "unclear_audio") is None
        assert follow("go_deeper", "vague") == "intent_does_not_match_policy"
        assert follow("go_deeper", "strong") is None

    def test_limits_follow_up_depth(self):
        chain = [
            turn(1),
            turn(2, intent="go_deeper"),
            turn(3, intent="go_deeper"),
        ]
        deep = input_for(chain, "deep")
        assert deep["policy"]["followUpDepth"] == 2
        assert deep["policy"]["mustChangeTopic"] is True
        assert (
            check_turn_policy(output(followsUp=3, intent="go_deeper"), deep, RESUME)
            == "follow_up_not_allowed"
        )
        assert FIX["checked"]["mustChangeTopic"] is True

    def test_moves_to_a_new_topic_after_a_skipped_answer(self):
        assert FIX["skipped"]["mustChangeTopic"] is True

    def test_rejects_repeated_questions_and_already_covered_topics(self):
        turns = [
            turn(
                1,
                questionType="background",
                topic="background",
                prompt="How does the Node.js event loop schedule timers versus I/O callbacks?",
            )
        ]
        inp = input_for(turns, "repeated")
        inp["policy"]["mustChangeTopic"] = True
        inp["policy"]["newTopicType"] = "fundamentals"
        assert check_turn_policy(output(), inp, RESUME) == "repeated_question"
        assert (
            check_turn_policy(
                output(
                    topic="Background",
                    prompt="A completely different question about indexing strategies?",
                ),
                inp,
                RESUME,
            )
            == "topic_already_covered"
        )

    def test_requires_resume_project_questions_to_quote_the_resume_exactly(self):
        inp = input_for([turn(1, questionType="background")], "background1")
        inp["policy"]["mustChangeTopic"] = True
        inp["policy"]["newTopicType"] = "resume_project"
        ok = output(
            type="resume_project",
            topic="reconciliation",
            resumeEvidence="payment reconciliation REST API in Node.js",
            prompt="Walk me through the reconciliation API you built.",
        )
        assert check_turn_policy(ok, inp, RESUME) is None
        invented = output(
            type="resume_project",
            topic="reconciliation",
            resumeEvidence="led a team of 40 engineers at Google",
            prompt="Walk me through leading forty engineers.",
        )
        assert check_turn_policy(invented, inp, RESUME) == "resume_evidence_not_in_resume"

    def test_only_allows_ending_once_enough_questions_were_answered_and_coverage_is_met(self):
        end = {"assessment": {"signal": "strong", "note": ""}, "decision": "end", "question": None}
        assert check_turn_policy(end, input_for([turn(1)], "fundamentals1"), RESUME) == (
            "decision_end_not_allowed"
        )
        many = [
            turn(i + 1, questionType=t)
            for i, t in enumerate(
                ["background", "resume_project", "fundamentals", "architecture",
                 "problem_solving", "scenario"]
            )
        ]
        assert check_turn_policy(end, input_for(many, "many"), RESUME) is None
        ending = {**end, "question": output()["question"]}
        assert check_turn_policy(ending, input_for(many, "many"), RESUME) == "end_with_question"

    def test_keeps_difficulty_within_one_step_of_the_previous_question(self):
        inp = input_for([turn(1, difficulty=3)], "difficulty3")
        assert [inp["policy"]["difficultyMin"], inp["policy"]["difficultyMax"]] == [2, 4]
        inp["policy"]["mustChangeTopic"] = True
        assert (
            check_turn_policy(
                output(difficulty=5, type=inp["policy"]["newTopicType"]), inp, RESUME
            )
            == "difficulty_out_of_range"
        )

    def test_missing_question_and_follow_up_reference(self):
        inp = input_for([turn(1, questionType="background")], "background1")
        no_q = {"assessment": {"signal": "strong", "note": ""}, "decision": "ask", "question": None}
        assert check_turn_policy(no_q, inp, RESUME) == "missing_question"
        wrong_parent = output(type="background", intent="go_deeper", followsUp=0)
        assert (
            check_turn_policy(wrong_parent, inp, RESUME) == "follow_up_must_reference_last_answer"
        )
        assert check_turn_policy(output(intent="go_deeper", type="resume_project"), inp, RESUME) == (
            "new_topic_intent_required"
        )


class TestOutputSchemasAndEvidence:
    def test_rejects_extra_keys_such_as_model_supplied_totals(self):
        good = output()
        assert accepts(interview_turn_output_schema, good)
        assert not accepts(interview_turn_output_schema, {**good, "score": 99})

    def test_downgrades_levels_whose_quotes_are_not_in_the_answer(self):
        answer = "I would add an index on userId because the query filters by it."
        dims, downgraded = enforce_evidence(
            {
                "correctness": {"level": 4, "rationale": "r", "evidence": ["add an index on userId"]},
                "reasoning": {"level": 4, "rationale": "r", "evidence": ["I benchmarked it carefully"]},
            },
            answer,
        )
        assert dims["correctness"]["level"] == 4
        assert dims["reasoning"] == {
            "level": None,
            "rationale": "Insufficient quoted evidence to support a level.",
            "evidence": [],
        }
        assert downgraded == ["reasoning"]

    def test_matches_quotes_regardless_of_whitespace_and_case_but_not_paraphrases(self):
        assert is_quote_of("ADD  an\nindex", "I would add an index") is True
        assert is_quote_of("create an index", "I would add an index") is False
        # Trivial fragments are not evidence, even when verbatim; a whole short answer is.
        assert is_quote_of("the", "I would add the index") is False
        assert is_quote_of("add the", "I would add the index") is False
        assert is_quote_of("Use a Set", "Use a Set") is True

    def test_normalisation_uses_nfkc_and_js_whitespace(self):
        assert normalize_for_quote("  ＡＢＣ   def﻿ ") == "abc def"
        # \x1c is whitespace for Python's str.split but not for JavaScript's \s.
        assert normalize_for_quote("a\x1cb") == "a\x1cb"

    def test_drops_resume_context_items_whose_evidence_is_not_verbatim(self):
        ctx = filter_resume_context(
            {
                "skills": ["Node.js"],
                "projects": [
                    {"name": "Recon", "summary": "s", "technologies": [], "contributions": [],
                     "evidence": "payment reconciliation REST API"},
                    {"name": "Invented", "summary": "s", "technologies": [], "contributions": [],
                     "evidence": "built a rocket"},
                ],
                "experience": [],
                "achievements": [{"text": "t", "evidence": "idempotent webhooks"}],
            },
            RESUME,
        )
        assert [p["name"] for p in ctx["projects"]] == ["Recon"]
        assert len(ctx["achievements"]) == 1

    def test_accepts_null_levels_and_rejects_out_of_range_levels(self):
        dims = {
            d: {"level": None, "rationale": "", "evidence": []}
            for d in ["correctness", "relevance", "reasoning", "practical_understanding",
                      "specificity", "consistency"]
        }
        base = {
            "dimensions": dims,
            "conceptsDemonstrated": [],
            "conceptsMissing": [],
            "incorrectStatements": [],
            "strengths": [],
            "gaps": [],
            "uncertainty": {"level": "high", "reasons": []},
            "transcriptionIssuesSuspected": False,
        }
        assert accepts(answer_evaluation_schema, base)
        bad = {**base, "dimensions": {**dims, "correctness": {"level": 5, "rationale": "", "evidence": []}}}
        assert not accepts(answer_evaluation_schema, bad)
        # JS-specific acceptance: 2.0 is the integer 2, booleans are not numbers, keys required.
        two = {**base, "dimensions": {**dims, "correctness": {"level": 2.0, "rationale": "", "evidence": []}}}
        assert validate_output(answer_evaluation_schema, two)["dimensions"]["correctness"]["level"] == 2
        true_level = {**base, "dimensions": {**dims, "correctness": {"level": True, "rationale": "", "evidence": []}}}
        assert not accepts(answer_evaluation_schema, true_level)
        assert not accepts(answer_evaluation_schema, {**base, "transcriptionIssuesSuspected": 0})
        missing = {k: v for k, v in base.items() if k != "gaps"}
        assert not accepts(answer_evaluation_schema, missing)

    def test_strings_are_trimmed_and_measured_in_utf16_units(self):
        ctx = {
            "skills": ["  Node.js  "],
            "projects": [],
            "experience": [],
            "achievements": [],
        }
        assert validate_output(resume_context_schema, ctx)["skills"] == ["Node.js"]
        assert not accepts(resume_context_schema, {**ctx, "skills": ["   "]})
        # 30 astral characters are 60 UTF-16 units (limit 60); 31 are too long.
        assert accepts(resume_context_schema, {**ctx, "skills": ["\U0001F600" * 30]})
        assert not accepts(resume_context_schema, {**ctx, "skills": ["\U0001F600" * 31]})
        assert not accepts(resume_context_schema, {**ctx, "skills": [5]})
        assert not accepts(resume_context_schema, "nope")

    def test_scores_near_identical_prompts_as_similar(self):
        assert prompt_similarity(
            "How does the event loop work in Node?", "How does the Node event loop work?"
        ) > 0.75
        assert prompt_similarity(
            "How does the event loop work?", "Design a rate limiter for an API."
        ) < 0.2
        assert prompt_similarity("a b", "c d") == 0


SLOTS = FIX["slots3"]


def good_plan() -> dict[str, Any]:
    return {
        "questions": [
            {
                "slot": 0,
                "type": "background",
                "topic": "Backend background",
                "difficulty": 1,
                "prompt": "Could you walk me through the backend work you did on the reconciliation API?",
                "targetSkills": [],
                "resumeEvidence": None,
                "expectedConcepts": ["scope of own work"],
            },
            {
                "slot": 1,
                "type": "resume_project",
                "topic": "Payment reconciliation API",
                "difficulty": 2,
                "prompt": "You built a reconciliation REST API on MongoDB. How did you match ledger rows?",
                "targetSkills": ["nodejs"],
                "resumeEvidence": "payment reconciliation REST API in Node.js",
                "expectedConcepts": ["matching keys"],
            },
            {
                "slot": 2,
                "type": "fundamentals",
                "topic": "MongoDB indexes",
                "difficulty": 3,
                "prompt": "Which MongoDB index would you add for a reconciliation lookup, and what does it cost on writes?",
                "targetSkills": [],
                "resumeEvidence": None,
                "expectedConcepts": ["compound index", "write amplification"],
            },
        ]
    }


class TestQuestionPlanContract:
    def test_accepts_one_grounded_question_per_slot(self):
        assert check_question_plan(good_plan(), {"slots": SLOTS}, RESUME) is None

    def test_rejects_wrong_counts_slot_order_difficulty_invented_quotes_duplicates(self):
        count = good_plan()
        count["questions"].pop()
        assert check_question_plan(count, {"slots": SLOTS}, RESUME) == "wrong_question_count"
        order = good_plan()
        order["questions"].reverse()
        assert check_question_plan(order, {"slots": SLOTS}, RESUME) == "slot_mismatch"
        hard = good_plan()
        hard["questions"][0]["difficulty"] = 5
        assert check_question_plan(hard, {"slots": SLOTS}, RESUME) == "difficulty_out_of_range"
        invented = good_plan()
        invented["questions"][1]["resumeEvidence"] = "Led a team of forty engineers at a large company"
        assert check_question_plan(invented, {"slots": SLOTS}, RESUME) == (
            "resume_evidence_not_in_resume"
        )
        missing = good_plan()
        missing["questions"][1]["resumeEvidence"] = None
        assert check_question_plan(missing, {"slots": SLOTS}, RESUME) == (
            "resume_evidence_not_in_resume"
        )
        dup_topic = good_plan()
        dup_topic["questions"][2]["topic"] = "payment reconciliation api"
        assert check_question_plan(dup_topic, {"slots": SLOTS}, RESUME) == "duplicate_topic"
        repeat = good_plan()
        repeat["questions"][2]["prompt"] = repeat["questions"][1]["prompt"]
        assert check_question_plan(repeat, {"slots": SLOTS}, RESUME) == "repeated_question"

    def test_validates_the_output_shape_strictly(self):
        assert accepts(question_plan_output_schema, good_plan())
        assert not accepts(question_plan_output_schema, {**good_plan(), "note": "x"})
        assert not accepts(question_plan_output_schema, {"questions": []})
        unknown_skill = good_plan()
        unknown_skill["questions"][1]["targetSkills"] = ["Node.js"]
        assert not accepts(question_plan_output_schema, unknown_skill)


@pytest.mark.parametrize(
    ("quote", "source", "expected"),
    [
        ("abc", "abc", True),
        ("ab", "ab", False),
        ("one two six", "say one two six now", True),
        ("twelve chars", "it has twelve chars", True),
    ],
)
def test_is_quote_of_thresholds(quote, source, expected):
    assert is_quote_of(quote, source) is expected


# ------------------------------------------------------------------ interviews/policy.py
def _record(index: int, **over: Any) -> dict[str, Any]:
    """The TS test's ``turn()`` TurnRecord."""
    t = {
        "index": index, "kind": "question", "questionType": "fundamentals", "topic": f"topic {index}",
        "intent": "new_topic", "difficulty": 2,
        "prompt": f"Question number {index} about something different {'x' * index}",
        "parentIndex": None, "resumeEvidence": None, "targetSkills": [], "expectedConcepts": ["a"],
        "askedAt": "2026-10-17T10:00:00.000Z", "steeringSignal": None, "generatedBy": None,
        "draft": None,
        "answer": {
            "text": "An answer because reasons and more reasons to be long enough for a test.",
            "inputMode": "typed", "transcriptOriginal": None, "transcriptConfidence": None,
            "uncertainSegments": 0, "edited": False, "editRatio": None, "skipped": False,
            "skipReason": None, "submittedAt": "2026-10-17T10:01:00.000Z", "injectionSuspected": False,
        },
    }
    t.update(over)
    return t


class TestPolicyModule:
    def _policy(self, turns):
        from datetime import UTC, datetime

        from cofoundry_api.interviews.policy import compute_turn_policy

        return compute_turn_policy(turns, datetime(2026, 10, 17, 10, 5, tzinfo=UTC),
                                   datetime(2026, 10, 17, 10, 25, tzinfo=UTC))

    def test_reproduces_every_ts_fixture(self):
        from cofoundry_api.interviews.policy import question_plan_slots

        skipped = _record(1, answer={**_record(1)["answer"], "skipped": True, "text": "",
                                     "skipReason": "manual_skip"})
        cases = {
            "empty": [],
            "background1": [_record(1, questionType="background")],
            "fundamentals1": [_record(1)],
            "deep": [_record(1), _record(2, parentIndex=1, intent="go_deeper"),
                     _record(3, parentIndex=2, intent="go_deeper")],
            "checked": [_record(1), _record(2, parentIndex=1, intent="check_understanding")],
            "skipped": [skipped],
            "repeated": [_record(1, questionType="background", topic="background",
                                 prompt="How does the Node.js event loop schedule timers versus I/O callbacks?")],
            "many": [_record(i + 1, questionType=t) for i, t in enumerate(
                ["background", "resume_project", "fundamentals", "architecture", "problem_solving", "scenario"])],
            "difficulty3": [_record(1, difficulty=3)],
        }
        for key, turns in cases.items():
            assert self._policy(turns) == FIX[key], key
        # The TS slots plus the server-assigned targetSkills (none without required skills).
        slots = question_plan_slots()[:3]
        assert [{k: v for k, v in s.items() if k != "targetSkills"} for s in slots] == FIX["slots3"]
        assert all(s["targetSkills"] == [] for s in slots)

    def test_asks_implementation_detail_after_a_strong_answer_about_a_resume_project(self):
        from cofoundry_api.interviews.policy import intent_for_signal

        assert intent_for_signal(_record(1, questionType="resume_project"))["strong"] == (
            "implementation_detail"
        )
