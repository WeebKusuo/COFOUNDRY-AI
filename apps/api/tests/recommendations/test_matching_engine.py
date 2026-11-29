"""match-v3.0 engine. Ports apps/server/test/matching.engine.test.ts (pure, no database)."""

from __future__ import annotations

import dataclasses
import json
import math

import pytest

from cofoundry_api.recommendations.matching import (
    MatchBrief,
    MatchBriefError,
    MatchCandidate,
    evaluate_candidate,
    match_candidates,
    prepare_brief,
)
from cofoundry_api.shared.matching import format_match_score

from .fixtures import PAYPILOT_FIELDS


def approx(v: float, digits: int) -> object:
    """``toBeCloseTo(v, digits)``: |actual - v| < 10**-digits / 2."""
    return pytest.approx(v, abs=10**-digits / 2, rel=0)


# Section 26 PayPilot brief, taken from the seed fixture itself.
f = PAYPILOT_FIELDS
PAYPILOT = MatchBrief(
    required_skills=f["requiredSkills"],
    team_skills=f["teamSkills"],
    hours_required_per_week=f["hoursRequiredPerWeek"],
    commitment_months=f["commitmentMonths"],
    mandatory_availability=f["mandatoryAvailability"],
    mandatory_commitment=f["mandatoryCommitment"],
    industry_tags=f["industryTags"],
    mission_tags=f["missionTags"],
)

_seq = 0


def candidate(**overrides) -> MatchCandidate:
    global _seq
    _seq += 1
    base = {
        "user_id": f"c{str(_seq).rjust(23, '0')}",
        "profile_revision": 1,
        "skills": [{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 3}],
        "available_hours_per_week": 10,
        "commitment_months": 3,
        "opportunity_types": ["contributor"],
        "industry_tags": ["fintech"],
        "mission_tags": ["reliability", "automation"],
        "projects": [{"id": "p1", "title": "Payments API", "skillTags": ["nodejs", "rest-api"]}],
    }
    base.update(overrides)
    return MatchCandidate(**base)


def brief_with(b: MatchBrief, **changes) -> MatchBrief:
    return dataclasses.replace(b, **changes)


def score_of(brief: MatchBrief, c: MatchCandidate):
    r = evaluate_candidate(prepare_brief(brief), c)
    if not r.passed:
        raise AssertionError(f"gated: {','.join(r.failed_gates)}")
    return r.entry


def wire(model) -> dict:
    return model.model_dump(by_alias=True, mode="json")


# ------------------------------------------------------------ Section 26 PayPilot (MAT-01)
asha = candidate(user_id="a" * 24)
dev = candidate(
    user_id="b" * 24,
    skills=[{"skillId": "nodejs", "level": 2}, {"skillId": "rest-api", "level": 3}],
    available_hours_per_week=8,
    mission_tags=["reliability"],
    projects=[{"id": "p2", "title": "REST service", "skillTags": ["rest-api"]}],
)
isha = candidate(user_id="c" * 24, projects=[])
kabir = candidate(user_id="d" * 24, available_hours_per_week=6)
mira = candidate(
    user_id="e" * 24,
    skills=[{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 2}],
)
nila = candidate(user_id="f" * 24, commitment_months=2)
RESULT = match_candidates(PAYPILOT, [nila, mira, kabir, isha, dev, asha])


def test_places_every_fixture_candidate_in_the_expected_group_with_exact_scores():
    result = RESULT
    assert [e.candidate_user_id for e in result.recommendations] == [asha.user_id, dev.user_id]
    assert [e.candidate_user_id for e in result.provisional] == [isha.user_id]
    assert [e.candidate_user_id for e in result.near_matches] == [nila.user_id]

    a, d = result.recommendations
    assert wire(a.components) == {"S": 100, "A": 100, "I": 100, "P": 100}
    assert a.score == 100
    assert d.components.S == approx(71.428571, 6)
    assert d.components.A == 100
    assert d.components.I == 75
    assert d.components.P == approx(42.857143, 6)
    assert d.score == approx(73.392857, 6)
    assert format_match_score(d.score) == "73.39"

    i = result.provisional[0]
    assert i.score == 100
    assert i.coverage_weight == 0.8
    assert i.provisional is True
    assert i.missing_factors == ["projectRelevance"]
    assert i.components.P is None
    assert wire(i.weights) == {"S": 0.5, "A": 0.3125, "I": 0.1875, "P": None}

    n = result.near_matches[0]
    assert n.components.A == approx(86.666667, 6)
    assert n.score == approx(96.666667, 6)
    assert format_match_score(n.score) == "96.67"
    assert [wire(x) for x in n.near_match_deficits] == [
        {"factor": "months", "required": 3, "offered": 2}
    ]


def test_counts_business_gates_only_once_per_candidate_with_no_identities():
    assert wire(RESULT.exclusions) == {
        "totalExcluded": 2,
        "gates": [
            {"code": "opportunity_type", "count": 0},
            {"code": "essential_skill", "count": 1},
            {"code": "minimum_hours", "count": 1},
            {"code": "minimum_commitment", "count": 0},
        ],
    }
    assert kabir.user_id not in json.dumps(wire(RESULT.exclusions))


def test_never_places_a_candidate_in_two_groups():
    ids = [
        e.candidate_user_id
        for e in [*RESULT.recommendations, *RESULT.provisional, *RESULT.near_matches]
    ]
    assert len(set(ids)) == len(ids)


def test_explains_each_score_with_components_weights_per_skill_fit_and_project_relevance():
    d = RESULT.recommendations[1]
    skills = [wire(s) for s in d.skills]
    assert skills[0] == {
        "skillId": "nodejs",
        "requiredLevel": 4,
        "teamLevel": 2,
        "gap": 2,
        "importance": 2,
        "mandatory": False,
        "candidateLevel": 2,
        "fit": 0.5,
        "weightShare": 4 / 7,
    }
    assert skills[1] == {
        "skillId": "rest-api",
        "requiredLevel": 3,
        "teamLevel": 0,
        "gap": 3,
        "importance": 1,
        "mandatory": True,
        "candidateLevel": 3,
        "fit": 1,
        "weightShare": 3 / 7,
    }
    assert [wire(p) for p in d.projects] == [
        {
            "projectId": "p2",
            "title": "REST service",
            "score": (100 * 3) / 7,
            "matchedGapSkills": ["rest-api"],
        }
    ]
    assert d.best_project_id == "p2"
    assert len(d.reasons) <= 3
    assert d.reasons[0].startswith("Covers 71.43% of the weighted skill gap")
    assert RESULT.near_matches[0].reasons[-1] == (
        "Offers 2 months; the brief asks for 3 (not mandatory)."
    )


def test_reason_templates_match_the_ts_wording():
    a = RESULT.recommendations[0]
    assert a.reasons == [
        "Covers 100% of the weighted skill gap (meets Node.js, REST APIs).",
        'Availability meets 100% of the requested time.',
        'Project "Payments API" is tagged with Node.js, REST APIs (self-reported).',
    ]


# ------------------------------------------------------------ Section 05 fixtures
SECTION05_BRIEF = MatchBrief(
    required_skills=[{"skillId": "nodejs", "level": 5, "importance": 1, "mandatory": False}],
    team_skills=[],
    hours_required_per_week=10,
    commitment_months=4,
    mandatory_availability=False,
    mandatory_commitment=False,
    industry_tags=["fintech", "health"],
    mission_tags=["access", "privacy"],
)


def test_a_ignores_surplus_time_and_penalises_optional_shortfalls_mat02():
    surplus = score_of(PAYPILOT, candidate(available_hours_per_week=12, commitment_months=6))
    assert surplus.components.A == 100
    short = score_of(
        brief_with(PAYPILOT, mandatory_availability=False),
        candidate(available_hours_per_week=6, commitment_months=3),
    )
    assert short.components.A == 85
    assert [wire(x) for x in short.near_match_deficits] == [
        {"factor": "hours", "required": 8, "offered": 6}
    ]
    gated = evaluate_candidate(prepare_brief(PAYPILOT), candidate(available_hours_per_week=6))
    assert gated.passed is False
    assert gated.failed_gates == ["minimum_hours"]
    assert gated.entry is None


def test_missing_projects_are_provisional_irrelevant_project_gives_p0_mat03():
    irrelevant = score_of(
        PAYPILOT, candidate(projects=[{"id": "x", "title": "Blog", "skillTags": ["git"]}])
    )
    assert irrelevant.provisional is False
    assert irrelevant.coverage_weight == 1
    assert irrelevant.components.P == 0
    assert irrelevant.score == 80
    none = score_of(PAYPILOT, candidate(projects=[]))
    assert none.provisional is True
    assert none.score == 100


def _weighted(S, A, I, P):  # noqa: E741
    if P is None:
        return (0.4 * S + 0.25 * A + 0.15 * I) / 0.8
    return 0.4 * S + 0.25 * A + 0.15 * I + 0.2 * P


def test_reproduces_the_89_25_and_91_5625_weighting_and_a90():
    assert _weighted(95, 90, 85, 80) == approx(89.25, 10)
    assert _weighted(95, 90, 85, None) == approx(91.5625, 10)
    e = score_of(
        SECTION05_BRIEF,
        candidate(skills=[{"skillId": "nodejs", "level": 5}], commitment_months=3),
    )
    assert e.components.A == 90
    # The engine's score is exactly that weighting of its own components.
    c = e.components
    assert e.score == approx(_weighted(c.S, c.A, c.I, c.P), 10)


def test_s_a_i_80_with_p0_is_64_complete_versus_80_provisional():
    b = MatchBrief(
        required_skills=[{"skillId": "nodejs", "level": 5, "importance": 1, "mandatory": False}],
        team_skills=[],
        hours_required_per_week=10,
        commitment_months=5,
        mandatory_availability=False,
        mandatory_commitment=False,
        industry_tags=["fintech", "health", "climate", "education", "other"],
        mission_tags=["access", "privacy", "automation", "reliability", "affordability"],
    )
    base = {
        "skills": [{"skillId": "nodejs", "level": 4}],
        "available_hours_per_week": 8,
        "commitment_months": 4,
        "industry_tags": ["fintech", "health", "climate", "education"],
        "mission_tags": ["access", "privacy", "automation", "reliability"],
    }
    # S=80 (level 4 of 5), H=D=0.8 -> A=80, I=80; scores checked on the evaluated entries.
    complete = score_of(
        b, candidate(**base, projects=[{"id": "p", "title": "Docs", "skillTags": ["git"]}])
    )
    assert wire(complete.components) == {"S": 80, "A": 80, "I": 80, "P": 0}
    assert complete.score == approx(64, 10)
    provisional = score_of(b, candidate(**base, projects=[]))
    assert provisional.score == approx(80, 10)


def test_s_uses_denominator_7_and_numerator_5_for_the_node_rest_example():
    e = score_of(
        PAYPILOT,
        candidate(skills=[{"skillId": "nodejs", "level": 2}, {"skillId": "rest-api", "level": 3}]),
    )
    assert e.components.S == approx((100 * 5) / 7, 10)


def test_treats_an_unlisted_skill_as_level_0_and_caps_fit_at_1():
    e = score_of(
        brief_with(
            PAYPILOT,
            required_skills=[
                {"skillId": "nodejs", "level": 4, "importance": 2, "mandatory": False},
                {"skillId": "rest-api", "level": 3, "importance": 1, "mandatory": False},
            ],
        ),
        candidate(skills=[{"skillId": "nodejs", "level": 5}]),
    )
    assert [[s.candidate_level, s.fit] for s in e.skills] == [[5, 1], [0, 0]]


def test_ignores_required_skills_the_team_already_covers():
    e = score_of(
        brief_with(
            PAYPILOT,
            required_skills=[
                *PAYPILOT.required_skills,
                {"skillId": "git", "level": 2, "importance": 5, "mandatory": False},
            ],
            team_skills=[*PAYPILOT.team_skills, {"skillId": "git", "level": 3}],
        ),
        candidate(projects=[{"id": "g", "title": "Git tool", "skillTags": ["git"]}]),
    )
    git = next(s for s in e.skills if s.skill_id == "git")
    assert git.gap == 0 and git.weight_share == 0
    assert e.components.S == 100
    assert e.components.P == 0


def test_uses_the_best_single_project_so_adding_projects_never_inflates_p():
    one = score_of(PAYPILOT, candidate(projects=[{"id": "a", "title": "A", "skillTags": ["rest-api"]}]))
    many = score_of(
        PAYPILOT,
        candidate(
            projects=[
                {"id": "a", "title": "A", "skillTags": ["rest-api"]},
                {"id": "b", "title": "B", "skillTags": ["rest-api"]},
                {"id": "c", "title": "C", "skillTags": ["git"]},
            ]
        ),
    )
    assert many.components.P == one.components.P
    assert many.best_project_id == "a"


# ------------------------------------------------------------ ranking, thresholds, limits (MAT-06)
LOW_BRIEF = MatchBrief(
    required_skills=[{"skillId": "nodejs", "level": 5, "importance": 1, "mandatory": False}],
    team_skills=[],
    hours_required_per_week=10,
    commitment_months=3,
    mandatory_availability=False,
    mandatory_commitment=False,
    industry_tags=["fintech"],
    mission_tags=["reliability"],
)


def test_orders_equal_scores_by_candidate_id_and_keeps_at_most_three_per_group():
    pool = [candidate(user_id=ch * 24) for ch in ["e", "b", "d", "a", "c"]]
    r = match_candidates(PAYPILOT, pool)
    assert [e.candidate_user_id for e in r.recommendations] == [ch * 24 for ch in "abc"]


def test_omits_scores_below_50_even_when_display_rounding_would_show_50():
    c = candidate(
        user_id="1" * 24,
        skills=[{"skillId": "nodejs", "level": 1}],
        industry_tags=["other"],
        mission_tags=["access"],
        projects=[{"id": "p", "title": "P", "skillTags": ["git"]}],
    )
    e = score_of(LOW_BRIEF, c)
    # S=20, A=100, I=0, P=0 -> 8 + 25 = 33.
    assert e.score == 33
    assert match_candidates(LOW_BRIEF, [c]).recommendations == []
    assert format_match_score(49.999) == "50.00"


def test_does_not_pad_a_group_with_low_scorers():
    r = match_candidates(PAYPILOT, [candidate()])
    assert len(r.recommendations) == 1
    assert r.provisional == []
    assert r.near_matches == []


def test_near_match_takes_precedence_over_provisional_and_keeps_the_provisional_badge():
    r = match_candidates(PAYPILOT, [candidate(commitment_months=2, projects=[])])
    assert r.provisional == []
    n = r.near_matches[0]
    assert n.group == "nearMatches" and n.provisional is True and n.coverage_weight == 0.8


def _dump_result(r) -> str:
    return json.dumps(
        {
            "recommendations": [wire(e) for e in r.recommendations],
            "provisional": [wire(e) for e in r.provisional],
            "nearMatches": [wire(e) for e in r.near_matches],
            "exclusions": wire(r.exclusions),
            "scored": r.scored,
        }
    )


def test_is_deterministic_regardless_of_pool_order():
    pool = [
        candidate(
            user_id=format(i, "x").rjust(24, "0"),
            skills=[
                {"skillId": "nodejs", "level": (i % 5) + 1},
                {"skillId": "rest-api", "level": 3},
            ],
            available_hours_per_week=4 + (i % 7),
            projects=[]
            if i % 3 == 0
            else [{"id": f"p{i}", "title": "p", "skillTags": ["nodejs"] if i % 2 else ["rest-api"]}],
        )
        for i in range(12)
    ]
    b = brief_with(PAYPILOT, mandatory_availability=False)
    a_res = match_candidates(b, pool)
    b_res = match_candidates(b, list(reversed(pool)))
    assert _dump_result(b_res) == _dump_result(a_res)


# ------------------------------------------------------------ hard gates, invalid briefs
def test_excludes_candidates_below_a_mandatory_skill_and_counts_each_gate_once():
    p = prepare_brief(
        brief_with(
            PAYPILOT,
            required_skills=[{**s, "mandatory": True} for s in PAYPILOT.required_skills],
            mandatory_commitment=True,
        )
    )
    r = evaluate_candidate(
        p,
        candidate(skills=[], opportunity_types=[], available_hours_per_week=1, commitment_months=1),
    )
    assert r.passed is False
    assert r.failed_gates == [
        "opportunity_type",
        "essential_skill",
        "minimum_hours",
        "minimum_commitment",
    ]


@pytest.mark.parametrize(
    ("patch", "problem"),
    [
        (
            {"team_skills": [{"skillId": "nodejs", "level": 5}, {"skillId": "rest-api", "level": 5}]},
            "no_skill_gap",
        ),
        (
            {"required_skills": [{"skillId": "nodejs", "level": 0, "importance": 1, "mandatory": False}]},
            "invalid_required_skill",
        ),
        (
            {"required_skills": [{"skillId": "nodejs", "level": 3, "importance": 6, "mandatory": False}]},
            "invalid_required_skill",
        ),
        (
            {"required_skills": [{"skillId": "nodejs", "level": 3, "importance": 1.5, "mandatory": False}]},
            "invalid_required_skill",
        ),
        (
            {
                "required_skills": [
                    {"skillId": "nodejs", "level": 3, "importance": 1, "mandatory": False},
                    {"skillId": "nodejs", "level": 4, "importance": 1, "mandatory": False},
                ]
            },
            "duplicate_skill",
        ),
        ({"required_skills": []}, "no_skill_gap"),
        ({"industry_tags": []}, "no_interests"),
        ({"hours_required_per_week": 0}, "invalid_time"),
    ],
)
def test_refuses_briefs_that_cannot_be_scored_instead_of_dividing_by_zero(patch, problem):
    with pytest.raises(MatchBriefError) as exc:
        prepare_brief(brief_with(PAYPILOT, **patch))
    assert exc.value.problem == problem


def test_never_produces_nan_or_infinity():
    r = match_candidates(
        PAYPILOT,
        [candidate(skills=[], available_hours_per_week=40, projects=[]), candidate()],
    )
    for e in [*r.recommendations, *r.provisional, *r.near_matches]:
        assert math.isfinite(e.score)
        for v in (e.components.S, e.components.A, e.components.I, e.components.P):
            if v is not None:
                assert math.isfinite(v)


def test_duplicate_candidates_in_the_pool_are_a_programming_error():
    c = candidate()
    with pytest.raises(ValueError):
        match_candidates(PAYPILOT, [c, c])
