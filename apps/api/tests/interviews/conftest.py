"""``build_iv(**options)`` builds an InterviewFixture; background generation is cancelled at
teardown (some tests leave a deliberately never-ending AI call behind)."""

from __future__ import annotations

import pytest_asyncio

from .fixture import build


@pytest_asyncio.fixture(loop_scope="session")
async def build_iv(make_app, create_user, api_client_factory):
    built = []

    async def factory(**options):
        f = await build(make_app, create_user, api_client_factory, **options)
        built.append(f)
        return f

    yield factory
    for f in built:
        await f.c.interviews.shutdown()
