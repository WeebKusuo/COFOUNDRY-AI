"""BlockStore read side and BlockPolicy (apps/server/src/safety/{blocks,store}.ts)."""

from __future__ import annotations

from datetime import timedelta

from bson import ObjectId

from cofoundry_api.core.models import new_id, utcnow
from cofoundry_api.safety.blocks import (
    NO_BLOCKS_YET,
    BlockPolicy,
    BlockStore,
    StoreBlockPolicy,
    is_pair_blocked,
)


async def _block(c, blocker: str, blocked: str, at=None) -> str:
    bid = ObjectId()
    await c.mongo.db["blocks"].insert_one({
        "_id": bid,
        "blockerUserId": ObjectId(blocker),
        "blockedUserId": ObjectId(blocked),
        "createdAt": at or utcnow(),
    })
    return str(bid)


async def test_setup_attaches_store_and_policy(app_ctx):
    _, c = app_ctx
    assert isinstance(c.block_store, BlockStore)
    assert isinstance(c.block_policy, StoreBlockPolicy)
    assert isinstance(c.block_policy, BlockPolicy)


async def test_blocked_among_is_either_direction_and_limited_to_others(app_ctx):
    _, c = app_ctx
    me, a, b, d, stranger = (new_id() for _ in range(5))
    await _block(c, me, a)  # I blocked a
    await _block(c, b, me)  # b blocked me
    await _block(c, d, stranger)  # unrelated
    store: BlockStore = c.block_store
    assert await store.blocked_among(me, [a, b, d, stranger]) == {a, b}
    assert await store.blocked_among(me, [d]) == set()
    assert await store.blocked_among(me, []) == set()
    assert await c.block_policy.blocked_among(me, [a, b]) == {a, b}


async def test_exists_either_and_is_pair_blocked(app_ctx):
    _, c = app_ctx
    a, b, x = new_id(), new_id(), new_id()
    await _block(c, a, b)
    assert await c.block_store.exists_either(a, b)
    assert await c.block_store.exists_either(b, a)
    assert not await c.block_store.exists_either(a, x)
    assert await is_pair_blocked(c.block_policy, b, a)
    assert not await is_pair_blocked(c.block_policy, x, a)


async def test_is_pair_blocked_falls_back_to_blocked_among():
    class OnlyAmong:
        async def blocked_among(self, user_id, others):
            return {o for o in others if o == "b"}

    assert await is_pair_blocked(OnlyAmong(), "a", "b")
    assert not await is_pair_blocked(OnlyAmong(), "a", "c")


async def test_no_blocks_yet():
    assert await NO_BLOCKS_YET.blocked_among("a", ["b"]) == set()
    assert await is_pair_blocked(NO_BLOCKS_YET, "a", "b") is False


async def test_list_by_blocker_newest_first_with_string_ids(app_ctx):
    _, c = app_ctx
    me, a, b = new_id(), new_id(), new_id()
    t = utcnow()
    first = await _block(c, me, a, t - timedelta(minutes=5))
    second = await _block(c, me, b, t)
    await _block(c, a, me, t)
    rows = await c.block_store.list_by_blocker(me)
    assert [r.id for r in rows] == [second, first]
    assert rows[0].blocker_user_id == me and rows[0].blocked_user_id == b
    assert await c.block_store.list_by_blocker("not-an-id") == []
