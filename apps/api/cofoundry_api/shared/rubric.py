"""Interview scoring rubric ``rubric-interview-v1`` (Phase 10).

Port of ``packages/shared/src/rubric.ts``.

The rubric is configuration: every weight, scale and band below is documented in
docs/architecture/INTERVIEW_SCORING.md and pinned by the calibration fixtures at the end of
this file (tests assert the aggregation reproduces them exactly). Changing a number requires a
new rubric version and updated fixtures; stored reports keep the version they were computed
with.

Principles:
 - Models return per-dimension levels 0-4 with quoted evidence; the backend computes every
   aggregate. A model can never set or override an aggregate score.
 - A dimension without supporting evidence is ``None`` ("insufficient evidence"), which is
   excluded — it is not treated as wrong. An answer whose correctness cannot be assessed is
   excluded from the technical score and reduces coverage instead.
 - Technical and coding dominate the overall technical assessment. Communication is reported
   separately and never enters any technical or coding number.
 - The initial weights are a documented starting point chosen for transparency (correctness
   first, then reasoning), not an empirically validated model; they must be calibrated against
   human-reviewed interviews before any decision relies on them.

Numerical fidelity: weights are converted to integer micro-units with JS ``Math.round``
semantics, and every sum is a left-to-right fold (``Array.prototype.reduce``). Python's built-in
``sum()`` is deliberately not used on floats: since Python 3.12 it uses compensated summation and
can differ from JS in the last bit.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict

from ._jscompat import is_integer, js_number_to_string, js_round, js_to_fixed

__all__ = [
    "RUBRIC_VERSION",
    "LEVEL_MAX",
    "TECHNICAL_DIMENSIONS",
    "TechnicalDimension",
    "COMMUNICATION_DIMENSIONS",
    "CommunicationDimension",
    "CODE_REVIEW_DIMENSIONS",
    "CodeReviewDimension",
    "DimensionDefinition",
    "TECHNICAL_RUBRIC",
    "COMMUNICATION_RUBRIC",
    "CODE_REVIEW_RUBRIC",
    "CODING_WEIGHTS",
    "OVERALL_WEIGHTS",
    "MIN_TECHNICAL_COVERAGE",
    "EXPECTED_QUESTIONS",
    "EVIDENCE_LEVELS",
    "EvidenceLevel",
    "EVIDENCE_LEVEL_LABELS",
    "EVIDENCE_BANDS",
    "LevelMap",
    "weighted_level_score",
    "EvaluatedOutcome",
    "SkippedOutcome",
    "NotAssessedOutcome",
    "AnswerOutcome",
    "answer_score",
    "TechnicalAggregate",
    "technical_aggregate",
    "TestCounts",
    "CodingAggregateInput",
    "CodingAggregate",
    "coding_aggregate",
    "OverallAggregate",
    "overall_aggregate",
    "communication_score",
    "format_score",
    "RUBRIC_CALIBRATION_FIXTURES",
]

RUBRIC_VERSION: Final = "rubric-interview-v1"
LEVEL_MAX: Final = 4

TECHNICAL_DIMENSIONS: Final = (
    "correctness",
    "relevance",
    "reasoning",
    "practical_understanding",
    "specificity",
    "consistency",
)
TechnicalDimension = Literal[
    "correctness",
    "relevance",
    "reasoning",
    "practical_understanding",
    "specificity",
    "consistency",
]

COMMUNICATION_DIMENSIONS: Final = (
    "clarity",
    "structure",
    "technical_explanation",
    "reasoning_communication",
    "grammar",
)
CommunicationDimension = Literal[
    "clarity",
    "structure",
    "technical_explanation",
    "reasoning_communication",
    "grammar",
]

CODE_REVIEW_DIMENSIONS: Final = ("readability", "approach", "edge_case_handling")
CodeReviewDimension = Literal["readability", "approach", "edge_case_handling"]


class DimensionDefinition(TypedDict):
    label: str
    weight: float
    #: What each level 0-4 means; shown to evaluators and in the report methodology.
    levels: tuple[str, str, str, str, str]


def _freeze(value: Any) -> Any:
    """Deep read-only copy (``as const``): dicts -> MappingProxyType, lists -> tuples."""
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    return value


TECHNICAL_RUBRIC: Final[Mapping[TechnicalDimension, DimensionDefinition]] = _freeze(
    {
        "correctness": {
            "label": "Correctness",
            "weight": 0.3,
            "levels": [
                "Central claims are wrong.",
                "Mostly wrong with some correct fragments.",
                "Partly correct with notable errors or gaps.",
                "Correct with minor imprecision.",
                "Correct and precise.",
            ],
        },
        "relevance": {
            "label": "Relevance",
            "weight": 0.1,
            "levels": [
                "Does not address the question.",
                "Mostly off-topic.",
                "Addresses part of the question.",
                "Addresses the question.",
                "Addresses the question directly and completely.",
            ],
        },
        "reasoning": {
            "label": "Reasoning quality",
            "weight": 0.2,
            "levels": [
                "No reasoning given.",
                "Assertions without justification.",
                "Some justification; trade-offs missing.",
                "Sound reasoning with trade-offs.",
                "Rigorous reasoning, alternatives and trade-offs weighed.",
            ],
        },
        "practical_understanding": {
            "label": "Practical understanding",
            "weight": 0.15,
            "levels": [
                "No practical grounding.",
                "Textbook only.",
                "Some practical awareness.",
                "Clear practical experience or application.",
                "Deep practical insight (failure modes, operations, testing).",
            ],
        },
        "specificity": {
            "label": "Specificity & depth",
            "weight": 0.15,
            "levels": [
                "Entirely generic.",
                "Mostly generic.",
                "Some concrete detail.",
                "Concrete details and examples.",
                "Detailed, implementation-level specifics.",
            ],
        },
        "consistency": {
            "label": "Consistency",
            "weight": 0.1,
            "levels": [
                "Contradicts earlier answers or the resume claim.",
                "Major inconsistencies.",
                "Minor inconsistencies.",
                "Consistent.",
                "Consistent and builds on earlier answers.",
            ],
        },
    }
)

COMMUNICATION_RUBRIC: Final[Mapping[CommunicationDimension, DimensionDefinition]] = _freeze(
    {
        "clarity": {
            "label": "Clarity",
            "weight": 0.25,
            "levels": [
                "Hard to follow.",
                "Often unclear.",
                "Understandable with effort.",
                "Clear.",
                "Very clear and concise.",
            ],
        },
        "structure": {
            "label": "Sentence & answer structure",
            "weight": 0.2,
            "levels": [
                "No discernible structure.",
                "Disorganised.",
                "Some structure.",
                "Well organised.",
                "Logically sequenced throughout.",
            ],
        },
        "technical_explanation": {
            "label": "Technical explanation",
            "weight": 0.25,
            "levels": [
                "Cannot explain technical points.",
                "Explanations are confusing.",
                "Explains with gaps.",
                "Explains technical points well.",
                "Explains complex points simply and accurately.",
            ],
        },
        "reasoning_communication": {
            "label": "Communicating reasoning",
            "weight": 0.2,
            "levels": [
                "Reasoning is not expressed.",
                "Reasoning is hard to follow.",
                "Reasoning partly expressed.",
                "Reasoning expressed clearly.",
                "Reasoning expressed step by step with justification.",
            ],
        },
        "grammar": {
            "label": "Grammar (lenient)",
            "weight": 0.1,
            "levels": [
                "Errors prevent understanding.",
                "Frequent errors that impede understanding.",
                "Errors that rarely impede understanding.",
                "Few errors.",
                "Essentially error-free.",
            ],
        },
    }
)

CODE_REVIEW_RUBRIC: Final[Mapping[CodeReviewDimension, DimensionDefinition]] = _freeze(
    {
        "readability": {
            "label": "Readability",
            "weight": 1 / 3,
            "levels": [
                "Unreadable.",
                "Hard to read.",
                "Readable with effort.",
                "Readable and well named.",
                "Exemplary readability.",
            ],
        },
        "approach": {
            "label": "Approach",
            "weight": 1 / 3,
            "levels": [
                "No workable approach.",
                "Flawed approach.",
                "Workable but weak.",
                "Sound approach.",
                "Excellent, idiomatic approach.",
            ],
        },
        "edge_case_handling": {
            "label": "Edge-case handling",
            "weight": 1 / 3,
            "levels": [
                "Ignores edge cases.",
                "Handles few edge cases.",
                "Handles some edge cases.",
                "Handles the important edge cases.",
                "Handles edge cases thoroughly.",
            ],
        },
    }
)

# Coding score parts. Functional tests are required: the review alone never produces a score.
CODING_WEIGHTS: Final[Mapping[str, float]] = MappingProxyType(
    {"functional": 0.6, "efficiency": 0.15, "quality": 0.25}
)
# Overall technical assessment. Communication is deliberately absent.
OVERALL_WEIGHTS: Final[Mapping[str, float]] = MappingProxyType({"technical": 0.6, "coding": 0.4})
# Coverage below this makes the evidence level "insufficient".
MIN_TECHNICAL_COVERAGE: Final = 0.6
# Coverage = assessed answers / max(asked questions, EXPECTED_QUESTIONS), so ending the
# conversation after one or two answers can never produce a confident result.
EXPECTED_QUESTIONS: Final = 6

EVIDENCE_LEVELS: Final = ("strong", "moderate", "limited", "insufficient")
EvidenceLevel = Literal["strong", "moderate", "limited", "insufficient"]
# ``overall.evidenceLevel`` (stored key kept for compatibility) is the band of the AI-computed
# overall SCORE (>= 75 / >= 50 / below, or no band when coverage is under the minimum). It says
# nothing about how much evidence exists: that is ``reliability.evidenceStrength`` of the report
# (interviews/trust.py). The labels therefore name score bands, never evidence strength.
EVIDENCE_LEVEL_LABELS: Final[Mapping[EvidenceLevel, str]] = MappingProxyType(
    {
        "strong": "High AI score band",
        "moderate": "Middle AI score band",
        "limited": "Low AI score band",
        "insufficient": "Too little evidence for a band",
    }
)
EVIDENCE_BANDS: Final[Mapping[str, int]] = MappingProxyType({"strong": 75, "moderate": 50})

# --- Aggregation (pure; used by the server and asserted against the fixtures) ---------------

#: Dimension -> level 0-4, or None for "insufficient evidence".
LevelMap = Mapping[str, "int | None"]

_UNDEFINED: Final = object()  # a missing key, i.e. JS `undefined`


def _js_repr(value: Any) -> str:
    """Template-literal rendering of a value in an error message (`${v}`)."""
    if value is _UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    return js_number_to_string(value)


def _assert_level(v: Any) -> None:
    if v is None:
        return
    if not is_integer(v) or v < 0 or v > LEVEL_MAX:
        # TS throws RangeError; ValueError is the Python equivalent.
        raise ValueError(f"Rubric level must be an integer 0-{LEVEL_MAX}, got {_js_repr(v)}")


def _units(w: float) -> int:
    """Weights as exact integers (micro-units), so sums like 0.3 + 0.1 + ... never drift in
    floating point. Uses JS ``Math.round`` (ties toward +infinity)."""
    return int(js_round(w * 1_000_000))


def weighted_level_score(
    levels: Mapping[str, Any], rubric: Mapping[str, DimensionDefinition]
) -> float | None:
    """Weighted mean of non-null levels, scaled to 0-100; None when no level is present."""
    num = 0
    den = 0
    for key in rubric:  # Object.keys(rubric): insertion order
        v = levels.get(key, _UNDEFINED)
        _assert_level(v)
        if v is None:
            continue
        num += _units(rubric[key]["weight"]) * v
        den += _units(rubric[key]["weight"])
    return None if den == 0 else (100 * num) / (den * LEVEL_MAX)


class EvaluatedOutcome(TypedDict):
    kind: Literal["evaluated"]
    levels: Mapping[TechnicalDimension, int | None]


class SkippedOutcome(TypedDict):
    """The candidate skipped or ran out of time: counts as 0."""

    kind: Literal["skipped"]


class NotAssessedOutcome(TypedDict):
    """Evaluation failed or the answer could not be assessed (e.g. unclear audio): excluded."""

    kind: Literal["not_assessed"]


AnswerOutcome = EvaluatedOutcome | SkippedOutcome | NotAssessedOutcome


def answer_score(outcome: AnswerOutcome | Mapping[str, Any]) -> float | None:
    """Per-answer technical score, or None when the answer is excluded (correctness unassessable)."""
    if outcome["kind"] == "skipped":
        return 0
    if outcome["kind"] == "not_assessed":
        return None
    levels = outcome["levels"]  # type: ignore[typeddict-item]
    if levels.get("correctness", _UNDEFINED) is None:
        return None
    return weighted_level_score(levels, TECHNICAL_RUBRIC)


class TechnicalAggregate(TypedDict):
    score: float | None
    asked: int
    assessed: int
    coverage: float


def _fold_sum(values: Sequence[float]) -> float:
    total: float = 0
    for v in values:
        total = total + v
    return total


def technical_aggregate(
    outcomes: Sequence[AnswerOutcome | Mapping[str, Any]],
) -> TechnicalAggregate:
    scores = [s for s in (answer_score(o) for o in outcomes) if s is not None]
    asked = len(outcomes)
    return {
        "score": None if len(scores) == 0 else _fold_sum(scores) / len(scores),
        "asked": asked,
        "assessed": len(scores),
        "coverage": len(scores) / max(asked, EXPECTED_QUESTIONS),
    }


class TestCounts(TypedDict):
    passed: int
    total: int


TestCounts.__test__ = False  # type: ignore[attr-defined]  # not a pytest test class


class CodingAggregateInput(TypedDict):
    #: None when tests could not be executed (sandbox unavailable).
    functional: TestCounts | None
    efficiency: TestCounts | None
    #: True when the submission failed to compile/parse: functional and efficiency count 0.
    compileError: bool
    review: Mapping[CodeReviewDimension, int | None] | None
    #: No code was submitted at all.
    noSubmission: bool


class CodingAggregate(TypedDict):
    score: float | None
    functional: float | None
    efficiency: float | None
    quality: float | None


def _ratio(r: Mapping[str, Any] | None) -> float | None:
    if r is None or r["total"] == 0:
        return None
    return (100 * r["passed"]) / r["total"]


def coding_aggregate(input: CodingAggregateInput | Mapping[str, Any]) -> CodingAggregate:  # noqa: A002
    if input["noSubmission"]:
        return {"score": 0, "functional": 0, "efficiency": 0, "quality": None}
    if input["functional"] is None:
        functional = None
    else:
        functional = 0 if input["compileError"] else _ratio(input["functional"])
    if input["efficiency"] is None or input["functional"] is None:
        efficiency = None
    else:
        efficiency = 0 if input["compileError"] else _ratio(input["efficiency"])
    # `input.review ? ... : null`: any object is truthy in JS, so only None means "no review".
    review = input.get("review")
    quality = weighted_level_score(review, CODE_REVIEW_RUBRIC) if review is not None else None
    if functional is None:
        return {"score": None, "functional": functional, "efficiency": efficiency, "quality": quality}
    parts: list[tuple[int, float]] = [(_units(CODING_WEIGHTS["functional"]), functional)]
    if efficiency is not None:
        parts.append((_units(CODING_WEIGHTS["efficiency"]), efficiency))
    if quality is not None:
        parts.append((_units(CODING_WEIGHTS["quality"]), quality))
    den = 0
    for w, _ in parts:
        den += w
    num: float = 0
    for w, v in parts:
        num = num + w * v
    return {
        "score": num / den,
        "functional": functional,
        "efficiency": efficiency,
        "quality": quality,
    }


class OverallAggregate(TypedDict):
    score: float | None
    evidenceLevel: EvidenceLevel
    #: Which parts contributed.
    basis: list[Literal["technical", "coding"]]


def overall_aggregate(
    technical: TechnicalAggregate | Mapping[str, Any],
    coding: CodingAggregate | Mapping[str, Any],
) -> OverallAggregate:
    parts: list[tuple[int, float, Literal["technical", "coding"]]] = []
    if technical["score"] is not None:
        parts.append((_units(OVERALL_WEIGHTS["technical"]), technical["score"], "technical"))
    if coding["score"] is not None:
        parts.append((_units(OVERALL_WEIGHTS["coding"]), coding["score"], "coding"))
    den = 0
    for w, _, _ in parts:
        den += w
    num: float = 0
    for w, v, _ in parts:
        num = num + w * v
    basis = [k for _, _, k in parts]
    if len(parts) == 0 or technical["coverage"] < MIN_TECHNICAL_COVERAGE:
        return {
            "score": None if den == 0 else num / den,
            "evidenceLevel": "insufficient",
            "basis": basis,
        }
    score = num / den
    if score >= EVIDENCE_BANDS["strong"]:
        level: EvidenceLevel = "strong"
    elif score >= EVIDENCE_BANDS["moderate"]:
        level = "moderate"
    else:
        level = "limited"
    return {"score": score, "evidenceLevel": level, "basis": basis}


def communication_score(levels: Mapping[str, Any]) -> float | None:
    return weighted_level_score(levels, COMMUNICATION_RUBRIC)


def format_score(score: float | None) -> str:
    """Display rounding only; stored scores keep full precision."""
    return "—" if score is None else js_to_fixed(js_round(score * 100) / 100, 2)


# --- Calibration fixtures (asserted by tests before aggregation is trusted) ------------------


def _lv(
    correctness: int | None,
    relevance: int | None,
    reasoning: int | None,
    practical_understanding: int | None,
    specificity: int | None,
    consistency: int | None,
) -> dict[str, int | None]:
    return {
        "correctness": correctness,
        "relevance": relevance,
        "reasoning": reasoning,
        "practical_understanding": practical_understanding,
        "specificity": specificity,
        "consistency": consistency,
    }


RUBRIC_CALIBRATION_FIXTURES: Final[Mapping[str, Any]] = _freeze(
    {
        "answers": [
            {"name": "all 4", "outcome": {"kind": "evaluated", "levels": _lv(4, 4, 4, 4, 4, 4)}, "score": 100},
            {"name": "all 2", "outcome": {"kind": "evaluated", "levels": _lv(2, 2, 2, 2, 2, 2)}, "score": 50},
            {
                # 25*(0.3*3 + 0.1*4 + 0.2*2 + 0.15*3 + 0.15*1 + 0.1*4) = 25*2.7 = 67.5
                "name": "mixed",
                "outcome": {"kind": "evaluated", "levels": _lv(3, 4, 2, 3, 1, 4)},
                "score": 67.5,
            },
            {
                # Missing evidence is excluded, not zero: 25*(0.3*4+0.2*4)/(0.5) = 100
                "name": "missing evidence excluded",
                "outcome": {"kind": "evaluated", "levels": _lv(4, None, 4, None, None, None)},
                "score": 100,
            },
            {
                "name": "correctness unassessable",
                "outcome": {"kind": "evaluated", "levels": _lv(None, 4, 4, 4, 4, 4)},
                "score": None,
            },
            {"name": "skipped", "outcome": {"kind": "skipped"}, "score": 0},
            {"name": "not assessed", "outcome": {"kind": "not_assessed"}, "score": None},
        ],
        "coding": [
            {
                # 0.6*80 + 0.15*100 + 0.25*75 = 48 + 15 + 18.75 = 81.75
                "name": "full",
                "input": {
                    "functional": {"passed": 8, "total": 10},
                    "efficiency": {"passed": 1, "total": 1},
                    "compileError": False,
                    "review": {"readability": 3, "approach": 3, "edge_case_handling": 3},
                    "noSubmission": False,
                },
                "score": 81.75,
            },
            {
                "name": "execution unavailable: review alone never scores",
                "input": {
                    "functional": None,
                    "efficiency": None,
                    "compileError": False,
                    "review": {"readability": 4, "approach": 4, "edge_case_handling": 4},
                    "noSubmission": False,
                },
                "score": None,
            },
            {
                # Compile error: 0.6*0 + 0.15*0 + 0.25*50 = 12.5
                "name": "compile error",
                "input": {
                    "functional": {"passed": 0, "total": 10},
                    "efficiency": {"passed": 0, "total": 1},
                    "compileError": True,
                    "review": {"readability": 2, "approach": 2, "edge_case_handling": 2},
                    "noSubmission": False,
                },
                "score": 12.5,
            },
        ],
        "overall": [
            # 0.6*70 + 0.4*90 = 78 -> strong
            {"name": "both parts", "technical": 70, "coverage": 1, "coding": 90, "score": 78, "level": "strong"},
            # coding unavailable -> technical only, still banded
            {
                "name": "technical only",
                "technical": 60,
                "coverage": 0.8,
                "coding": None,
                "score": 60,
                "level": "moderate",
            },
            # low coverage -> insufficient regardless of score
            {
                "name": "low coverage",
                "technical": 90,
                "coverage": 0.5,
                "coding": 90,
                "score": 90,
                "level": "insufficient",
            },
        ],
    }
)
