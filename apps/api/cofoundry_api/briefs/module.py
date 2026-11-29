"""Startup briefs (draft -> open -> closed).

Attaches ``container.brief_store`` (BriefStore) and ``container.briefs`` (BriefService). The
idempotency store is the shared ``container.idempotency``.
"""

from __future__ import annotations

from .routes import router
from .service import BriefService
from .store import BriefStore

__all__ = ["router", "setup"]


def setup(container) -> None:
    store = BriefStore(container.mongo, now=container.now)
    container.brief_store = store
    container.briefs = BriefService(store, container.identity, container.profile_store,
                                    now=container.now)
