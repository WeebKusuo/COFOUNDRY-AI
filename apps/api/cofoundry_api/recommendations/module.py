"""Matching engine and recommendation batches (Sections 04-06, 15, 19, 23-25).

``setup`` attaches ``container.recommendation_store`` and ``container.recommendations``
(``RecommendationService``), registers the discovery search limiter
(``container.limits.extra["discovery_search"]``, 10 per minute per founder; a pre-set limiter is
kept so tests can inject a smaller one) and the 5-minute retention sweep.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.logs import get_logger
from ..core.ratelimit import RateLimiter
from ..safety.blocks import NO_BLOCKS_YET
from ..shared.matching import DISCOVERY_SEARCHES_PER_MINUTE
from .routes import SEARCH_LIMITER, router
from .service import RecommendationService
from .store import RecommendationStore

if TYPE_CHECKING:
    from ..container import Container

__all__ = ["router", "setup"]

log = get_logger("recommendations")


def setup(container: Container) -> None:
    container.recommendation_store = RecommendationStore(container.mongo)
    container.recommendations = RecommendationService(
        container.recommendation_store,
        # Set up by the earlier profiles/briefs modules.
        container.brief_store,
        container.identity,
        container.profile_store,
        getattr(container, "block_policy", NO_BLOCKS_YET),
        now=container.now,
    )
    container.limits.extra.setdefault(
        SEARCH_LIMITER, RateLimiter(SEARCH_LIMITER, 60, DISCOVERY_SEARCHES_PER_MINUTE)
    )

    async def sweep() -> int:
        # Section 24: recommendation entries older than 24 h (validity is checked on every
        # request, so the sweep only keeps the collection small).
        purged = await container.recommendations.purge_expired_entries()
        if purged > 0:
            log.info("recommendation entries purged", purged=purged)
        return purged

    container.add_periodic("recommendations", 300, sweep)
