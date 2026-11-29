"""Block store and block policy (needed by recommendations and interviews).

``setup`` attaches ``container.block_store`` (``BlockStore``) and ``container.block_policy``
(``BlockPolicy`` backed by the store). Block creation/removal routes belong to the safety
module, which reuses ``container.block_store``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .blocks import BlockStore, block_policy_from_store

if TYPE_CHECKING:
    from ..container import Container

router = None


def setup(container: Container) -> None:
    container.block_store = BlockStore(container.mongo)
    container.block_policy = block_policy_from_store(container.block_store)
