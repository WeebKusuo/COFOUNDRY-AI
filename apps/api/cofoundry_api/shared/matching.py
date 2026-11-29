"""Deterministic matching contracts, algorithm match-v3.0 (Sections 04, 05, 15, 19).

Port of ``packages/shared/src/matching.ts``.

Scores rank self-reported profile data against a brief. A recommendation is not a probability,
a project tag is not verified evidence, and no AI or semantic inference is involved.

The recommendation DTOs (``RecommendationEntry``, ``MatchComponents``, ``SkillMatchDetail``,
``RecommendationSearchResponse``, ...) are API models owned by the matching module.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Literal

from ._jscompat import js_round, js_to_fixed
from .constants import VERSIONS

__all__ = [
    "MATCH_ALGORITHM_VERSION",
    "GATE_CODES",
    "GateCode",
    "MATCH_WEIGHTS",
    "PROVISIONAL_COVERAGE",
    "PROVISIONAL_WEIGHTS",
    "MATCH_SCORE_THRESHOLD",
    "MATCH_GROUP_LIMIT",
    "RECOMMENDATION_TTL_MS",
    "RECOMMENDATION_ENTRY_RETENTION_MS",
    "DISCOVERY_SEARCHES_PER_MINUTE",
    "DISCOVERY_POOL_MAX",
    "MATCH_GROUPS",
    "MatchGroup",
    "GATE_LABELS",
    "format_match_score",
    "MATCH_LIMITATION_NOTICE",
]

MATCH_ALGORITHM_VERSION: Final = VERSIONS["algorithm"]

# Section 04 business gates, in a fixed display order.
GATE_CODES: Final = ("opportunity_type", "essential_skill", "minimum_hours", "minimum_commitment")
GateCode = Literal["opportunity_type", "essential_skill", "minimum_hours", "minimum_commitment"]

MATCH_WEIGHTS: Final[Mapping[str, float]] = MappingProxyType(
    {"S": 0.4, "A": 0.25, "I": 0.15, "P": 0.2}
)
# Section 05: weight available without project evidence.
PROVISIONAL_COVERAGE: Final = 0.8
# The weights used without project evidence: MATCH_WEIGHTS / 0.80, exactly.
PROVISIONAL_WEIGHTS: Final[Mapping[str, float | None]] = MappingProxyType(
    {"S": 0.5, "A": 0.3125, "I": 0.1875, "P": None}
)
MATCH_SCORE_THRESHOLD: Final = 50
MATCH_GROUP_LIMIT: Final = 3
# Section 06: a stored batch is usable for 15 minutes.
RECOMMENDATION_TTL_MS: Final = 15 * 60_000
# Section 15: personal entry contents are removed after 24 hours.
RECOMMENDATION_ENTRY_RETENTION_MS: Final = 24 * 60 * 60_000
# Section 23: discovery searches per founder per minute, and the cohort pool cap.
DISCOVERY_SEARCHES_PER_MINUTE: Final = 10
DISCOVERY_POOL_MAX: Final = 1000

MATCH_GROUPS: Final = ("recommendations", "provisional", "nearMatches")
MatchGroup = Literal["recommendations", "provisional", "nearMatches"]

GATE_LABELS: Final[Mapping[GateCode, str]] = MappingProxyType(
    {
        "opportunity_type": "Not open to contributor roles",
        "essential_skill": "Below a mandatory skill level",
        "minimum_hours": "Fewer weekly hours than required",
        "minimum_commitment": "Shorter commitment than required",
    }
)


def format_match_score(score: float) -> str:
    """Two decimals for display only; ranking and thresholds always use the unrounded score.

    ``(Math.round(score * 100) / 100).toFixed(2)`` with JS rounding semantics.
    """
    return js_to_fixed(js_round(score * 100) / 100, 2)


MATCH_LIMITATION_NOTICE: Final = (
    "Scores compare self-reported profile data with your brief. They are not a probability of "
    "success, and project tags are not verified."
)
