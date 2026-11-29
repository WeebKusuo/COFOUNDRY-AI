"""Collaboration requests, matches and paid trial sprints (Phases 11-13).

``setup(container)`` attaches:

* ``container.match_request_store``, ``container.match_store``, ``container.sprint_store``
  (``store.py``) and ``container.relationship_guards`` (``safety/store.py``: the Section 25
  RelationshipGuard shared with the safety module);
* ``container.sprint_payments`` (``SprintPayments``: escrow funding/settlement of paid sprints);
* ``container.collaboration`` (``CollaborationService``: requests, matches, pair cascades,
  ``on_brief_closed(brief_id)`` called by the brief close route) and ``container.sprints``
  (``SprintService``: the sprint state machine and ``admin_resolve``);
* the periodic jobs ``collaboration_sweep`` (60 s: request expiry, accepted-without-match
  repair, dormant matches) and ``sprint_sweep`` (60 s: proposal expiry, missed deadlines,
  review and acknowledgement windows — each settles held Berry).

The brief preview's completed-trial count is wired here
(``briefs.attach_completed_trials``); the safety module wires the rest (``safety/module.py``).
"""

from __future__ import annotations

from ..core.logs import get_logger
from ..safety.store import RelationshipGuardStore
from .payments import SprintPayments
from .requests import CollaborationService
from .routes import router
from .sprints import SprintService
from .store import MatchRequestStore, MatchStore, SprintStore

__all__ = ["router", "setup"]

log = get_logger("collaboration")


def setup(container) -> None:
    requests = MatchRequestStore(container.mongo)
    matches = MatchStore(container.mongo)
    sprints = SprintStore(container.mongo)
    guards = getattr(container, "relationship_guards", None) or RelationshipGuardStore(container.mongo)
    container.match_request_store = requests
    container.match_store = matches
    container.sprint_store = sprints
    container.relationship_guards = guards
    payments = SprintPayments(container)
    container.sprint_payments = payments
    collaboration = CollaborationService(container, requests, matches, sprints, guards, payments)
    sprint_service = SprintService(container, sprints, matches, guards, payments)
    container.collaboration = collaboration
    container.sprints = sprint_service
    briefs = getattr(container, "briefs", None)
    if briefs is not None:
        briefs.attach_completed_trials(sprints.count_completed_for_founder)

    async def sweep() -> None:
        r = await collaboration.sweep()
        if r["expired"] or r["repaired"] or r["dormant"]:
            log.info("collaboration sweep", **r)

    async def sprint_sweep() -> None:
        n = await sprint_service.sweep()
        if n:
            log.info("sprint sweep", cancelled=n)

    container.add_periodic("collaboration_sweep", 60, sweep)
    container.add_periodic("sprint_sweep", 60, sprint_sweep)
