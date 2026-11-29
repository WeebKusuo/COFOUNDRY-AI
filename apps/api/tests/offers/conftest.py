"""``cf()`` builds a CollabFixture (the seeded cohort, a published brief, interviews, matches)
for offer tests that need real relationships; background interview work is cancelled at
teardown."""

from __future__ import annotations

import pytest_asyncio

from tests.collaboration.fixture import build_collab


@pytest_asyncio.fixture(loop_scope="session")
async def cf(make_app, create_user, api_client_factory):
    built = []

    async def factory(**options):
        fx = await build_collab(make_app, create_user, api_client_factory, **options)
        built.append(fx)
        return fx

    yield factory
    for fx in built:
        await fx.c.interviews.shutdown()
