"""Administration tests: ``collab()`` builds the collaboration fixture (an evaluated interview,
a match and paid-sprint helpers, see tests/collaboration/fixture.py); ``admin_of(app, c)``
signs in a fresh administrator; ``audit_levels`` records ``(action, level)`` of every audit
event (the level decides how the event reaches the central log)."""

from __future__ import annotations

import pytest
import pytest_asyncio

from cofoundry_api.core.audit import AuditLog
from tests.collaboration.fixture import build_collab


@pytest.fixture
def audit_levels(monkeypatch) -> list[tuple[str, str]]:
    seen: list[tuple[str, str]] = []
    original = AuditLog.record

    async def record(self, **kwargs):
        seen.append((kwargs["action"], kwargs.get("level", "info")))
        return await original(self, **kwargs)

    monkeypatch.setattr(AuditLog, "record", record)
    return seen


@pytest_asyncio.fixture(loop_scope="session")
async def collab(make_app, create_user, api_client_factory):
    built = []

    async def factory(**options):
        fx = await build_collab(make_app, create_user, api_client_factory, **options)
        built.append(fx)
        return fx

    yield factory
    for fx in built:
        await fx.c.interviews.shutdown()


@pytest_asyncio.fixture(loop_scope="session")
async def admin_of(create_user, api_client_factory):
    async def factory(app, c, email: str = "root@example.test", **fields):
        user = await create_user(email, ["admin"], container_override=c, **fields)
        client = api_client_factory(app)
        r = await client.login(email)
        assert r.status_code == 200, r.text
        return user, client

    return factory
