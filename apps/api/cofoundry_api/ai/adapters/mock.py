"""Deterministic test double for every LLM capability (port of ai/adapters/mock.ts).

FOR AUTOMATED TESTS AND LOCAL E2E ONLY. Configuration refuses LLM_PROVIDER=mock in production,
and every stored artefact records providerId "mock", so mock output can never pass for a real
model's judgment.

Outputs are simple functions of the input (keywords, lengths) so tests can assert behaviour;
they make no claim about answer quality.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping
from typing import Any

from ...shared import CODE_REVIEW_DIMENSIONS, COMMUNICATION_DIMENSIONS, TECHNICAL_DIMENSIONS
from .._js import js_trim, json_clone, utf16_len, utf16_slice
from ..prompts import PROMPT_VERSIONS
from ..types import AI_CAPABILITIES, AdapterOutput, AiCapability, CallContext, ProviderDescriptor

MOCK_MODEL = "mock-deterministic-v1"

TEMPLATES: dict[str, Callable[[str], str]] = {
    "background": lambda t: (
        "To start, could you walk me through your background and the backend work you enjoy most?"
    ),
    "fundamentals": lambda t: (
        f"Let us cover a fundamental: how does the Node.js event loop handle I/O, and where can it block? ({t})"
    ),
    "architecture": lambda t: (
        f"Thinking about architecture: how would you design a rate-limited REST API that stays reliable under load? ({t})"
    ),
    "problem_solving": lambda t: (
        f"Here is a practical problem: a production endpoint became slow after a release. How would you investigate it? ({t})"
    ),
    "scenario": lambda t: (
        f"Scenario: two requests update the same record at once and one change is lost. How would you prevent that? ({t})"
    ),
}

INTENT_TEMPLATES: dict[str, list[Callable[[str], str]]] = {
    "go_deeper": [
        lambda t: f"Good. Going one level deeper on {t}: what trade-offs did you weigh and why?",
        lambda t: f"How would your approach to {t} change if traffic grew tenfold overnight?",
        lambda t: (
            f"What failure modes did you plan for in {t}, and how would you detect them in production?"
        ),
        lambda t: f"If you rebuilt {t} today, which decision would you reverse first?",
        lambda t: f"Which metric would tell you that {t} is degrading before users notice?",
    ],
    "implementation_detail": [
        lambda t: (
            f"You mentioned {t}. Which parts did you implement yourself, and how exactly did they work?"
        ),
        lambda t: f"Walk me through the data model and the main code path you wrote for {t}.",
        lambda t: f"How did you test {t}, and which bug was the hardest to find?",
        lambda t: (
            f"Which library or framework choices in {t} were yours, and what alternatives did you reject?"
        ),
        lambda t: f"Describe one pull request you wrote for {t} and what reviewers asked you to change.",
    ],
    "focused_follow_up": [
        lambda t: f"On {t}, which part of your answer would you expand on to make it complete?",
    ],
    "request_example": [
        lambda t: f"Could you give a concrete example from your own work that illustrates {t}?",
    ],
    "check_understanding": [
        lambda t: (
            f"Let us check one detail about {t}: what would actually happen in that case, step by step?"
        ),
    ],
    "clarify": [
        lambda t: f"Some of that audio was unclear. Could you briefly repeat the key points about {t}?",
    ],
}

# JS regexes without the `u` flag: \b and \w are ASCII-only.
_INCORRECT = re.compile(r"\bwrong\b|\bnot sure\b|\bno idea\b", re.IGNORECASE | re.ASCII)
_STRONG = re.compile(r"\bbecause\b|\bfor example\b|\btrade-?off\b", re.IGNORECASE | re.ASCII)
_BECAUSE = re.compile(r"\bbecause\b", re.IGNORECASE | re.ASCII)
_SENTENCE_END = re.compile(r"[.!?](?:[\t\n\v\f\r    -     　﻿]|\Z)")
_PROJECT_VERB = re.compile(
    r"\b(built|developed|implemented|designed|created|led|wrote)\b", re.IGNORECASE | re.ASCII
)
_NEWLINES = re.compile(r"\n+")


def _read_signal(answer: str | None, skipped: bool) -> str:
    if skipped or answer is None:
        return "no_answer"
    if "[unclear audio]" in answer:
        return "unclear_audio"
    if _INCORRECT.search(answer):
        return "incorrect"
    if utf16_len(answer) < 60:
        return "vague"
    return "strong" if _STRONG.search(answer) else "partial"


def _first_sentence(text: str, max_chars: int = 200) -> str:
    trimmed = js_trim(text)
    m = _SENTENCE_END.search(trimmed)
    sentence = trimmed[: m.start() + 1] if m and m.start() > 0 else trimmed
    return sentence[:max_chars]  # Array.from(...).slice(0, max): code points


def _resume_context(text: str) -> dict[str, Any]:
    lines = [js_trim(line) for line in _NEWLINES.split(text)]
    lines = [line for line in lines if utf16_len(line) >= 20]
    projects = []
    for i, line in enumerate([line for line in lines if _PROJECT_VERB.search(line)][:4]):
        evidence = line[:160]
        projects.append(
            {
                "name": f"Project {i + 1}",
                "summary": evidence,
                "technologies": [],
                "contributions": [evidence],
                "evidence": evidence,
            }
        )
    lower = text.lower()
    skills = [
        s
        for s in ("Node.js", "TypeScript", "MongoDB", "REST", "Docker")
        if s.lower().replace(".js", "", 1) in lower
    ]
    return {"skills": skills, "projects": projects, "experience": [], "achievements": []}


def _question_plan(input: Mapping[str, Any]) -> dict[str, Any]:  # noqa: A002
    """One question per slot; resume_project slots quote a different resume project each. Each
    question targets the skills the server assigned to its slot (like a compliant model), so
    dev, demo and E2E runs show real per-skill rows in the report."""
    projects = input["candidate"]["resumeContext"]["projects"]
    next_project = 0
    questions = []
    for slot in input["slots"]:
        topic = f"{slot['type'].replace('_', ' ', 1)} plan {slot['slot'] + 1}"
        difficulty = slot["difficultyMin"]
        target = list(slot.get("targetSkills") or [])
        if slot["type"] == "resume_project":
            occurrence = next_project
            idx = occurrence % max(1, len(projects))
            project = projects[idx] if idx < len(projects) else None
            next_project += 1
            evidence = project["evidence"] if project else None
            quote = utf16_slice(evidence, 80) if evidence is not None else "a project"
            # A one-project resume gets a different angle on the same project each time.
            prompt = (
                f'Your resume says: "{quote}". What did you build yourself there, and how did it work? ({topic})'
                if occurrence % 2 == 0
                else f'Looking again at "{quote}": which decision there was hardest, which alternatives did you reject, and why? ({topic})'
            )
            questions.append(
                {
                    "slot": slot["slot"],
                    "type": slot["type"],
                    "topic": topic,
                    "difficulty": difficulty,
                    "prompt": prompt,
                    "targetSkills": target,
                    "resumeEvidence": evidence,
                    "expectedConcepts": ["own contribution", "implementation detail"],
                }
            )
            continue
        make = TEMPLATES.get(slot["type"]) or TEMPLATES["fundamentals"]
        questions.append(
            {
                "slot": slot["slot"],
                "type": slot["type"],
                "topic": topic,
                "difficulty": difficulty,
                "prompt": make(topic),
                "targetSkills": target,
                "resumeEvidence": None,
                "expectedConcepts": ["core concept", "trade-offs"],
            }
        )
    return {"questions": questions}


def _interview_turn(input: Mapping[str, Any]) -> dict[str, Any]:  # noqa: A002
    policy = input["policy"]
    # A new topic targets the skills the server assigned to it; follow-ups inherit their thread.
    new_topic_skills = list(policy.get("newTopicTargetSkills") or [])
    last = next((h for h in input["history"] if h["index"] == input["lastAnswerIndex"]), None)
    signal = (
        _read_signal(last["answer"], last["answerStatus"] == "skipped")
        if last is not None
        else "not_applicable"
    )
    if policy["mayEnd"] and policy["remainingQuestions"] <= 0:
        return {"assessment": {"signal": signal, "note": "mock"}, "decision": "end", "question": None}
    difficulty = min(policy["difficultyMax"], max(policy["difficultyMin"], 2))
    follow_up = (
        last is not None
        and not policy["mustChangeTopic"]
        and last["answerStatus"] == "answered"
        and signal != "not_applicable"
        and signal != "no_answer"
    )
    if follow_up:
        intent = policy["intentForSignal"].get(signal)
        variants = INTENT_TEMPLATES.get(intent) or INTENT_TEMPLATES["focused_follow_up"]
        used = sum(1 for h in input["history"] if h["intent"] == intent)
        make = variants[used % len(variants)]
        return {
            "assessment": {"signal": signal, "note": "mock"},
            "decision": "ask",
            "question": {
                "type": last["questionType"],
                "topic": last["topic"],
                "intent": intent,
                "difficulty": difficulty,
                "prompt": make(last["topic"]),
                "targetSkills": [],
                "resumeEvidence": None,
                "followsUp": last["index"],
                "expectedConcepts": ["trade-offs", "concrete example"],
            },
        }
    planned = input.get("plannedNext")
    if planned:
        return {
            "assessment": {"signal": signal, "note": "mock"},
            "decision": "ask",
            "question": {
                "type": planned["type"],
                "topic": planned["topic"],
                "intent": "new_topic",
                "difficulty": difficulty,
                "prompt": planned["prompt"],
                "targetSkills": new_topic_skills,
                "resumeEvidence": None,
                "followsUp": None,
                "expectedConcepts": ["core concept"],
            },
        }
    qtype = policy["newTopicType"]
    n = len(input["history"]) + 1
    topic = f"{qtype.replace('_', ' ', 1)} {n}"
    if qtype == "resume_project":
        used_prompts = {h["prompt"] for h in input["history"]}
        projects = input["candidate"]["resumeContext"]["projects"]
        project = next(
            (
                p
                for p in projects
                if not any(utf16_slice(p["evidence"], 40) in u for u in used_prompts)
            ),
            projects[0] if projects else None,
        )
        evidence = project["evidence"] if project else None
        quote = utf16_slice(evidence, 80) if evidence is not None else "a project"
        return {
            "assessment": {"signal": signal, "note": "mock"},
            "decision": "ask",
            "question": {
                "type": qtype,
                "topic": topic,
                "intent": "new_topic",
                "difficulty": difficulty,
                "prompt": f'Your resume says: "{quote}". What was your own contribution, and how did you build it? ({topic})',
                "targetSkills": new_topic_skills,
                "resumeEvidence": evidence,
                "followsUp": None,
                "expectedConcepts": ["own contribution", "implementation detail"],
            },
        }
    make = TEMPLATES.get(qtype) or TEMPLATES["fundamentals"]
    return {
        "assessment": {"signal": signal, "note": "mock"},
        "decision": "ask",
        "question": {
            "type": qtype,
            "topic": topic,
            "intent": "new_topic",
            "difficulty": difficulty,
            "prompt": make(topic),
            "targetSkills": new_topic_skills,
            "resumeEvidence": None,
            "followsUp": None,
            "expectedConcepts": ["core concept", "trade-offs"],
        },
    }


def _levels_for(text: str) -> int:
    if utf16_len(js_trim(text)) == 0:
        return 0
    if _BECAUSE.search(text) and utf16_len(text) > 120:
        return 3
    return 2 if utf16_len(text) > 60 else 1


def _js_compare(a: str, b: str) -> int:
    # localeCompare for the ASCII task ids of the bank (code-unit order).
    return (a > b) - (a < b)


def _coding_task_selection(input: Mapping[str, Any]) -> dict[str, Any]:  # noqa: A002
    role = set(input["roleSkills"])

    def overlap(t: Mapping[str, Any]) -> int:
        return sum(1 for s in t["skills"] if s in role)

    ranked = sorted(
        input["tasks"],
        key=functools.cmp_to_key(
            lambda a, b: (overlap(b) - overlap(a)) or _js_compare(a["id"], b["id"])
        ),
    )
    return {"taskId": ranked[0]["id"], "reason": "Matches the role skills (deterministic test choice)."}


def _answer_evaluation(input: Mapping[str, Any]) -> dict[str, Any]:  # noqa: A002
    answer = input["answer"]
    quote = _first_sentence(answer["text"])
    level = _levels_for(answer["text"])
    has_quote = utf16_len(quote) >= 3
    dims = {
        d: (
            {"level": level, "rationale": "mock judgment", "evidence": [quote]}
            if has_quote
            else {"level": None, "rationale": "no evidence", "evidence": []}
        )
        for d in TECHNICAL_DIMENSIONS
    }
    low = answer["transcriptConfidence"] == "low"
    return {
        "dimensions": dims,
        "conceptsDemonstrated": ["reasoning"] if level >= 3 else [],
        "conceptsMissing": ["trade-offs"] if level < 3 else [],
        "incorrectStatements": [],
        "strengths": (
            [{"point": "Explains reasoning", "evidence": quote}] if level >= 3 and has_quote else []
        ),
        "gaps": (
            [{"point": "Could discuss trade-offs", "kind": "missing_evidence"}] if level < 3 else []
        ),
        "uncertainty": {
            "level": "high" if low else "low",
            "reasons": ["Low transcript confidence"] if low else [],
        },
        "transcriptionIssuesSuspected": "[unclear audio]" in answer["text"],
    }


def _communication_evaluation(input: Mapping[str, Any]) -> dict[str, Any]:  # noqa: A002
    answers = input["answers"]
    quote = _first_sentence(answers[0]["text"] if answers else "")
    dims = {
        d: (
            {"level": 3, "rationale": "mock judgment", "evidence": [quote]}
            if utf16_len(quote) >= 3
            else {"level": None, "rationale": "no evidence", "evidence": []}
        )
        for d in COMMUNICATION_DIMENSIONS
    }
    return {
        "dimensions": dims,
        "overallFeedback": "Mock communication feedback for automated tests.",
        "strengths": ["Answers were understandable."],
        "suggestions": ["Structure answers as context, approach, result."],
    }


def _code_review(input: Mapping[str, Any]) -> dict[str, Any]:  # noqa: A002
    first = next((ln for ln in input["code"].split("\n") if utf16_len(js_trim(ln)) >= 3), None)
    first_line = js_trim(first) if first is not None else ""
    dims = {
        d: (
            {"level": 3, "rationale": "mock review", "evidence": [utf16_slice(first_line, 200)]}
            if first_line
            else {"level": None, "rationale": "no code", "evidence": []}
        )
        for d in CODE_REVIEW_DIMENSIONS
    }
    return {
        "dimensions": dims,
        "explanationFeedback": "Explanation present." if input["explanation"] else "No explanation given.",
        "improvements": ["Add input validation."],
        "issues": [],
        "summary": "Mock code review for automated tests.",
    }


OUTPUTS: Mapping[AiCapability, Callable[[Mapping[str, Any]], Any]] = {
    "resume_context": lambda input: _resume_context(input["resumeText"]),
    "question_plan": _question_plan,
    "interview_turn": _interview_turn,
    "coding_task_selection": _coding_task_selection,
    "answer_evaluation": _answer_evaluation,
    "communication_evaluation": _communication_evaluation,
    "code_review": _code_review,
}


class MockAdapter:
    def __init__(self, capability: AiCapability) -> None:
        self.descriptor = ProviderDescriptor(
            capability=capability,
            provider_id="mock",
            model=MOCK_MODEL,
            adapter_version="mock-v1",
            prompt_version=PROMPT_VERSIONS[capability],
        )

    async def run(self, input: Mapping[str, Any], ctx: CallContext) -> AdapterOutput:  # noqa: A002, ARG002
        return AdapterOutput(output=json_clone(OUTPUTS[self.descriptor.capability](input)))


def create_mock_adapters() -> dict[AiCapability, MockAdapter]:
    return {c: MockAdapter(c) for c in AI_CAPABILITIES}
