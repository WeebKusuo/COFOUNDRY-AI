"""match-v3.0 (Contract Sections 04 and 05). Port of ``apps/server/src/matching/engine.ts``.

Pure and deterministic: no I/O, no clock, no randomness, no AI. Full floating-point precision is
kept until display; thresholds and ranking use the unrounded score. Ties are broken by
candidateUserId ascending.

Numeric results are identical to the TypeScript engine: every formula performs the same IEEE-754
double operations in the same order (Python ``float`` is a double, ``/`` is true division).
Whole results are stored and serialised as integers, like JavaScript numbers.

Inputs use the shared contract shapes: skills/projects are dicts with camelCase keys
(``{"skillId", "level", "importance", "mandatory"}``, ``{"id", "title", "skillTags"}``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from ..shared.matching import (
    GATE_CODES,
    MATCH_GROUP_LIMIT,
    MATCH_SCORE_THRESHOLD,
    MATCH_WEIGHTS,
    PROVISIONAL_COVERAGE,
    PROVISIONAL_WEIGHTS,
    format_match_score,
)
from ..shared.profile import SKILL_LABELS
from .models import (
    GateCount,
    MatchComponents,
    MatchExclusions,
    MatchWeights,
    NearMatchDeficit,
    ProjectRelevance,
    RecommendationEntry,
    SkillMatchDetail,
)

__all__ = [
    "MatchBrief",
    "MatchCandidate",
    "MatchBriefProblem",
    "MatchBriefError",
    "PreparedSkill",
    "PreparedBrief",
    "prepare_brief",
    "failed_gates",
    "CandidateEvaluation",
    "evaluate_candidate",
    "MatchResult",
    "compare_entries",
    "entry_sort_key",
    "match_candidates",
]


@dataclass(frozen=True)
class MatchBrief:
    required_skills: Sequence[Mapping[str, Any]]
    team_skills: Sequence[Mapping[str, Any]]
    hours_required_per_week: Any
    commitment_months: Any
    mandatory_availability: bool
    mandatory_commitment: bool
    industry_tags: Sequence[str]
    mission_tags: Sequence[str]


@dataclass(frozen=True)
class MatchCandidate:
    user_id: str
    profile_revision: int
    skills: Sequence[Mapping[str, Any]]
    available_hours_per_week: int | float
    commitment_months: int | float
    opportunity_types: Sequence[str]
    industry_tags: Sequence[str]
    mission_tags: Sequence[str]
    projects: Sequence[Mapping[str, Any]] = field(default_factory=tuple)


MatchBriefProblem = Literal[
    "no_skill_gap", "invalid_required_skill", "duplicate_skill", "invalid_time", "no_interests"
]


class MatchBriefError(Exception):
    """The brief cannot be scored (Section 04/MAT-04): never divide by zero or invent a score."""

    def __init__(self, problem: MatchBriefProblem):
        super().__init__(f"brief cannot be matched: {problem}")
        self.problem = problem


def _is_int(n: Any, lo: int, hi: int) -> bool:
    """``typeof n === 'number' && Number.isInteger(n) && n >= lo && n <= hi``."""
    if isinstance(n, bool) or not isinstance(n, (int, float)):
        return False
    if isinstance(n, float) and not (math.isfinite(n) and n.is_integer()):
        return False
    return lo <= n <= hi


def _num(x: Any) -> Any:
    """A whole float as int (JavaScript has one number type); other values unchanged."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 2**53:
        return int(x)
    return x


def _js_num_str(x: Any) -> str:
    """``String(n)`` for the small whole/decimal numbers used in reason templates."""
    x = _num(x)
    return str(x) if isinstance(x, int) else repr(x)


@dataclass(frozen=True)
class PreparedSkill:
    skill_id: str
    required_level: Any
    team_level: Any
    gap: Any
    importance: Any
    mandatory: bool
    weight: Any  # importance x gap


@dataclass(frozen=True)
class PreparedBrief:
    brief: MatchBrief
    skills: list[PreparedSkill]
    denominator: Any


def prepare_brief(brief: MatchBrief) -> PreparedBrief:
    """Validates the brief once per search and precomputes gaps (Section 03/04)."""
    ids = [s["skillId"] for s in brief.required_skills]
    if len(set(ids)) != len(ids):
        raise MatchBriefError("duplicate_skill")
    team_ids = [s["skillId"] for s in brief.team_skills]
    if len(set(team_ids)) != len(team_ids):
        raise MatchBriefError("duplicate_skill")
    for s in brief.required_skills:
        if not _is_int(s.get("level"), 1, 5) or not _is_int(s.get("importance"), 1, 5):
            raise MatchBriefError("invalid_required_skill")
    if not _is_int(brief.hours_required_per_week, 1, 40) or not _is_int(
        brief.commitment_months, 1, 12
    ):
        raise MatchBriefError("invalid_time")
    if len(brief.industry_tags) == 0 or len(brief.mission_tags) == 0:
        raise MatchBriefError("no_interests")

    def team_level(skill_id: str) -> Any:
        for t in brief.team_skills:
            if t["skillId"] == skill_id:
                lvl = t.get("level")
                return 0 if lvl is None else lvl
        return 0

    skills: list[PreparedSkill] = []
    for s in brief.required_skills:
        team = team_level(s["skillId"])
        gap = max(0, s["level"] - team)
        skills.append(
            PreparedSkill(
                skill_id=s["skillId"],
                required_level=s["level"],
                team_level=team,
                gap=gap,
                importance=s["importance"],
                mandatory=s["mandatory"],
                weight=s["importance"] * gap,
            )
        )
    denominator: Any = 0
    for s in skills:
        denominator = denominator + s.weight
    if denominator == 0:
        raise MatchBriefError("no_skill_gap")
    return PreparedBrief(brief=brief, skills=skills, denominator=denominator)


def _candidate_level(c: MatchCandidate, skill_id: str) -> Any:
    for s in c.skills:
        if s["skillId"] == skill_id:
            lvl = s.get("level")
            return 0 if lvl is None else lvl
    return 0


def failed_gates(prepared: PreparedBrief, c: MatchCandidate) -> list[str]:
    """Section 04 hard gates. Each failed gate is reported once per candidate."""
    b = prepared.brief
    failed: list[str] = []
    if "contributor" not in c.opportunity_types:
        failed.append("opportunity_type")
    if any(
        s.mandatory and _candidate_level(c, s.skill_id) < s.required_level for s in prepared.skills
    ):
        failed.append("essential_skill")
    if b.mandatory_availability and c.available_hours_per_week < b.hours_required_per_week:
        failed.append("minimum_hours")
    if b.mandatory_commitment and c.commitment_months < b.commitment_months:
        failed.append("minimum_commitment")
    return failed


def _fmt(n: float) -> str:
    """``(Math.round(n * 100) / 100).toFixed(2).replace(/\\.00$/, '')``."""
    s = format_match_score(n)
    return s[:-3] if s.endswith(".00") else s


def _build_reasons(
    components: MatchComponents,
    weights: MatchWeights,
    skills: list[SkillMatchDetail],
    best: ProjectRelevance | None,
    deficits: list[NearMatchDeficit],
) -> list[str]:
    """Deterministic reason templates (Section 05): top three positive contributions + deficits."""
    covered = [SKILL_LABELS[s.skill_id] for s in skills if s.gap > 0 and s.fit >= 1]
    if covered:
        s_text = (
            f"Covers {_fmt(components.S)}% of the weighted skill gap "
            f"(meets {', '.join(covered)})."
        )
    else:
        s_text = f"Covers {_fmt(components.S)}% of the weighted skill gap."
    if best is not None and len(best.matched_gap_skills) > 0:
        labels = ", ".join(SKILL_LABELS[s] for s in best.matched_gap_skills)
        p_text = f'Project "{best.title}" is tagged with {labels} (self-reported).'
    else:
        p_text = "Project tags do not cover the skill gap."
    templates = {
        "S": s_text,
        "A": f"Availability meets {_fmt(components.A)}% of the requested time.",
        "I": f"Interest overlap {_fmt(components.I)}% with the brief's industries and missions.",
        "P": p_text,
    }
    contributions = []
    for order, f in enumerate(("S", "A", "I", "P")):
        w = getattr(weights, f)
        comp = getattr(components, f)
        value = (0 if w is None else w) * (0 if comp is None else comp)
        if value > 0:
            contributions.append((value, order, f))
    # Value descending, then factor order (stable, like the TS comparator).
    contributions.sort(key=lambda c: (-c[0], c[1]))
    out = [templates[f] for _, _, f in contributions[:3]]
    for d in deficits:
        if d.factor == "hours":
            out.append(
                f"Offers {_js_num_str(d.offered)} h/week; the brief asks for "
                f"{_js_num_str(d.required)} (not mandatory)."
            )
        else:
            out.append(
                f"Offers {_js_num_str(d.offered)} months; the brief asks for "
                f"{_js_num_str(d.required)} (not mandatory)."
            )
    return out


@dataclass(frozen=True)
class CandidateEvaluation:
    """``{passed: false, failedGates}`` or ``{passed: true, entry}``.

    ``entry`` already carries its group (near-match takes precedence over provisional), which is
    exactly the group ``match_candidates`` assigns; ``near_match`` mirrors the TS flag.
    """

    passed: bool
    failed_gates: list[str] = field(default_factory=list)
    entry: RecommendationEntry | None = None
    near_match: bool = False


def evaluate_candidate(prepared: PreparedBrief, c: MatchCandidate) -> CandidateEvaluation:
    """Scores one candidate (Section 04 formulas) after the hard gates."""
    failed = failed_gates(prepared, c)
    if failed:
        return CandidateEvaluation(passed=False, failed_gates=failed)
    b = prepared.brief
    denom = prepared.denominator

    fits: list[Any] = []
    skills: list[SkillMatchDetail] = []
    for s in prepared.skills:
        level = _candidate_level(c, s.skill_id)
        fit = min(1, level / s.required_level)
        fits.append(fit)
        skills.append(
            SkillMatchDetail(
                skill_id=s.skill_id,
                required_level=_num(s.required_level),
                team_level=_num(s.team_level),
                gap=_num(s.gap),
                importance=_num(s.importance),
                mandatory=s.mandatory,
                candidate_level=_num(level),
                fit=_num(fit),
                weight_share=_num(s.weight / denom),
            )
        )
    acc: Any = 0
    for i, s in enumerate(prepared.skills):
        acc = acc + s.weight * fits[i]
    S = (100 * acc) / denom

    H = min(1, c.available_hours_per_week / b.hours_required_per_week)
    D = min(1, c.commitment_months / b.commitment_months)
    A = 100 * (0.6 * H + 0.4 * D)

    industry_overlap = len([t for t in b.industry_tags if t in c.industry_tags])
    mission_overlap = len([t for t in b.mission_tags if t in c.mission_tags])
    I = 100 * (  # noqa: E741
        0.5 * (industry_overlap / len(b.industry_tags))
        + 0.5 * (mission_overlap / len(b.mission_tags))
    )

    projects: list[ProjectRelevance] = []
    raw_scores: list[Any] = []
    for p in c.projects:
        tags = p.get("skillTags") or []
        matched = [s for s in prepared.skills if s.gap > 0 and s.skill_id in tags]
        total: Any = 0
        for s in matched:
            total = total + s.weight
        score = (100 * total) / denom
        raw_scores.append(score)
        projects.append(
            ProjectRelevance(
                project_id=p["id"],
                title=p["title"],
                score=_num(score),
                matched_gap_skills=[s.skill_id for s in matched],
            )
        )
    # Best project; ties keep the first listed project (stable, quantity never helps).
    best: ProjectRelevance | None = None
    best_score: Any = None
    for p, sc in zip(projects, raw_scores, strict=True):
        if best is None or sc > best_score:
            best, best_score = p, sc
    P = best_score if best is not None else None

    provisional = P is None
    weights = MatchWeights(**(PROVISIONAL_WEIGHTS if provisional else MATCH_WEIGHTS))
    if provisional:
        score = (
            MATCH_WEIGHTS["S"] * S + MATCH_WEIGHTS["A"] * A + MATCH_WEIGHTS["I"] * I
        ) / PROVISIONAL_COVERAGE
    else:
        score = (
            MATCH_WEIGHTS["S"] * S
            + MATCH_WEIGHTS["A"] * A
            + MATCH_WEIGHTS["I"] * I
            + MATCH_WEIGHTS["P"] * P
        )
    components = MatchComponents(S=_num(S), A=_num(A), I=_num(I), P=_num(P))

    # Gate-passing but below a non-mandatory time target (mandatory shortfalls were excluded).
    deficits: list[NearMatchDeficit] = []
    if c.available_hours_per_week < b.hours_required_per_week:
        deficits.append(
            NearMatchDeficit(
                factor="hours",
                required=_num(b.hours_required_per_week),
                offered=_num(c.available_hours_per_week),
            )
        )
    if c.commitment_months < b.commitment_months:
        deficits.append(
            NearMatchDeficit(
                factor="months",
                required=_num(b.commitment_months),
                offered=_num(c.commitment_months),
            )
        )
    near_match = len(deficits) > 0
    group = "nearMatches" if near_match else "provisional" if provisional else "recommendations"

    entry = RecommendationEntry(
        candidate_user_id=c.user_id,
        profile_revision=c.profile_revision,
        score=_num(score),
        components=components,
        weights=weights,
        coverage_weight=_num(PROVISIONAL_COVERAGE if provisional else 1),
        provisional=provisional,
        missing_factors=["projectRelevance"] if provisional else [],
        near_match_deficits=deficits,
        reasons=_build_reasons(components, weights, skills, best, deficits),
        skills=skills,
        projects=projects,
        best_project_id=best.project_id if best is not None else None,
        group=group,  # type: ignore[arg-type]
    )
    return CandidateEvaluation(passed=True, entry=entry, near_match=near_match)


@dataclass(frozen=True)
class MatchResult:
    recommendations: list[RecommendationEntry]
    provisional: list[RecommendationEntry]
    near_matches: list[RecommendationEntry]
    exclusions: MatchExclusions
    #: Gate-passing candidates scored (including those below the threshold).
    scored: int


def compare_entries(a: RecommendationEntry, b: RecommendationEntry) -> float:
    """Score desc, then candidateUserId asc (Section 05). Comparator form of ``entry_sort_key``."""
    if a.score != b.score:
        return b.score - a.score
    if a.candidate_user_id < b.candidate_user_id:
        return -1
    return 1 if a.candidate_user_id > b.candidate_user_id else 0


def entry_sort_key(e: RecommendationEntry) -> tuple[float, str]:
    return (-e.score, e.candidate_user_id)


def match_candidates(brief: MatchBrief, pool: Sequence[MatchCandidate]) -> MatchResult:
    """Runs the full search over an already privacy-filtered pool.

    The pool is active, discoverable, consenting, same-cohort, unblocked and never the founder.
    Groups are mutually exclusive: near-match takes precedence over provisional. Each group
    keeps its top three with unrounded score >= 50.
    """
    prepared = prepare_brief(brief)
    ids = [c.user_id for c in pool]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate candidate in pool")

    gate_counts: dict[str, int] = {g: 0 for g in GATE_CODES}
    total_excluded = 0
    buckets: dict[str, list[RecommendationEntry]] = {
        "recommendations": [],
        "provisional": [],
        "nearMatches": [],
    }
    scored = 0
    for candidate in pool:
        result = evaluate_candidate(prepared, candidate)
        if not result.passed:
            total_excluded += 1
            for g in result.failed_gates:
                gate_counts[g] = gate_counts.get(g, 0) + 1
            continue
        scored += 1
        assert result.entry is not None
        buckets[result.entry.group].append(result.entry)

    def top(entries: list[RecommendationEntry]) -> list[RecommendationEntry]:
        kept = [
            e for e in entries if math.isfinite(e.score) and e.score >= MATCH_SCORE_THRESHOLD
        ]
        return sorted(kept, key=entry_sort_key)[:MATCH_GROUP_LIMIT]

    return MatchResult(
        recommendations=top(buckets["recommendations"]),
        provisional=top(buckets["provisional"]),
        near_matches=top(buckets["nearMatches"]),
        exclusions=MatchExclusions(
            total_excluded=total_excluded,
            gates=[GateCount(code=code, count=gate_counts.get(code, 0)) for code in GATE_CODES],
        ),
        scored=scored,
    )
