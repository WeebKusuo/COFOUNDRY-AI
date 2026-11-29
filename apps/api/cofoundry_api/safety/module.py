"""Blocking, reports, corrections and moderation (Phase 14). Port of
``apps/server/src/safety/{service,store,wiring}.ts`` and ``http/routes/safety.ts``.

``setup(container)`` attaches ``container.safety_cases`` (``SafetyCaseStore``) and
``container.safety`` (``SafetyService``; ``suspend_user_cascade(user_id, *, actor_id)`` is also
used by the administrator suspend route), registers the per-user limiters ``safety_blocks`` and
``safety_reports`` (30/min each, ``setdefault``) and wires the earlier modules like
``wiring.ts``:

* interviews: ``attach_safety`` (block checks, report overlays, dispute holds, report-read audit);
* collaboration: report correction counts (``attach_report_safety``) and open sprint disputes
  (``sprint_payments.attach_disputes``: a dispute keeps a delivered sprint's Berry held);
* profiles: ``attach_blocks`` (a block hides current public profiles in both directions).

The block store itself (``container.block_store``) is set up by ``blocks_module``.
"""

from __future__ import annotations

from typing import Any

from ..core.ratelimit import RateLimiter
from .routes import SAFETY_LIMITERS, router
from .service import SafetyService
from .store import RelationshipGuardStore, SafetyCaseStore

__all__ = ["router", "setup"]


class _InterviewHooks:
    """``InterviewSafetyHooks`` backed by the block store and the safety service."""

    def __init__(self, container: Any, safety: SafetyService):
        self._c = container
        self._safety = safety

    async def is_blocked(self, a: str, b: str) -> bool:
        return await self._c.block_store.exists_either(a, b)

    async def report_overlays(self, interview_id: str) -> dict[str, Any]:
        return await self._safety.report_overlays(interview_id)

    async def held_session_ids(self) -> set[str]:
        return await self._safety.held_session_ids()

    async def audit_report_read(self, actor_id: str, interview_id: str) -> None:
        await self._c.audit.record(actor_id=actor_id, action="report.read",
                                   target_type="interview", target_id=interview_id)


async def _never(_f: str, _c: str) -> bool:
    return False


def setup(container) -> None:
    for name, (_, limit) in SAFETY_LIMITERS.items():
        container.limits.extra.setdefault(name, RateLimiter(name, 60, limit))
    guards = getattr(container, "relationship_guards", None) or RelationshipGuardStore(container.mongo)
    container.relationship_guards = guards
    cases = SafetyCaseStore(container.mongo)
    container.safety_cases = cases
    recommendations = getattr(container, "recommendations", None)
    recently = recommendations.recently_recommended if recommendations is not None else _never
    safety = SafetyService(container, container.block_store, guards, cases, recently)
    container.safety = safety

    collaboration = getattr(container, "collaboration", None)
    if collaboration is not None:
        collaboration.attach_report_safety(safety)
    payments = getattr(container, "sprint_payments", None)
    if payments is not None:
        payments.attach_disputes(safety.open_sprint_dispute)
    interviews = getattr(container, "interviews", None)
    if interviews is not None:
        interviews.attach_safety(_InterviewHooks(container, safety))
    profiles = getattr(container, "profiles", None)
    if profiles is not None:
        profiles.attach_blocks(container.block_store.exists_either)
