"""Profiles (candidate/founder profiles, consent).

Attaches ``container.profile_store`` (ProfileStore), ``container.profiles`` (ProfileService)
and ``container.profile_summaries`` (used by ``GET /me``).
"""

from __future__ import annotations

from .routes import router
from .service import ProfileService
from .store import ProfileStore

__all__ = ["router", "setup"]


def setup(container) -> None:
    store = ProfileStore(container.mongo, now=container.now)
    container.profile_store = store
    container.profiles = ProfileService(store, container.identity, now=container.now)
    container.profile_summaries = container.profiles.summaries
