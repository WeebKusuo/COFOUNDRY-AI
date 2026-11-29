"""MongoDB foundation (ports apps/server/test/db.integration.test.ts; audit L2): connectivity,
idempotent versioned migrations, required indexes, and the loopback readiness/metrics app."""

from __future__ import annotations

import json
import re
import uuid

import httpx
import pytest
import pytest_asyncio

from cofoundry_api.container import Container
from cofoundry_api.db.migrations import (
    MIGRATIONS,
    Migration,
    latest_version,
    migration_status,
    register_migration,
    run_migrations,
)
from cofoundry_api.db.mongo import check_transaction_support, connect_mongo, ping_database
from cofoundry_api.main import create_internal_app


@pytest_asyncio.fixture(loop_scope="session")
async def fresh_db(mongo_uri):
    """An empty database (the shared test database is already migrated)."""
    name = f"cofoundry_fresh_{uuid.uuid4().hex[:8]}"
    uri = mongo_uri.replace("/?", f"/{name}?") if "/?" in mongo_uri else f"{mongo_uri}/{name}"
    mongo = connect_mongo(uri)
    yield mongo
    await mongo.client.drop_database(name)
    await mongo.client.close()


async def get(app, path: str) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://internal") as http:
        return await http.get(path)


async def test_pings_the_database_and_runs_transactions(fresh_db):
    ping = await ping_database(fresh_db)
    assert ping["ok"] is True and isinstance(ping["latencyMs"], int)
    ok, reason = await check_transaction_support(fresh_db)
    assert ok is True and reason is None


async def test_migrations_start_pending_apply_once_and_are_idempotent(fresh_db):
    status = await migration_status(fresh_db)
    assert status == {"current": 0, "expected": latest_version(),
                      "pending": [m.version for m in sorted(MIGRATIONS, key=lambda m: m.version)],
                      "upToDate": False}
    applied = await run_migrations(fresh_db)
    assert applied == sorted(m.version for m in MIGRATIONS) and applied[:8] == list(range(1, 9))
    assert await run_migrations(fresh_db) == []
    status = await migration_status(fresh_db)
    assert status["upToDate"] is True and status["pending"] == []
    assert status["current"] == latest_version()


async def test_creates_the_identity_profile_and_consent_indexes(fresh_db):
    await run_migrations(fresh_db)

    async def index(collection: str, name: str) -> dict:
        info = await fresh_db.db[collection].index_information()
        assert name in info, (collection, name, sorted(info))
        return info[name]

    users = await index("users", "emailLower_unique")
    assert users["unique"] and users["key"] == [("emailLower", 1)]
    tokens = await index("sessions", "tokenHash_unique")
    assert tokens["unique"] and tokens["key"] == [("tokenHash", 1)]
    for name, field in (("expiresAt", "expiresAt"), ("lastSeenAt", "lastSeenAt"), ("userId", "userId")):
        assert (await index("sessions", name))["key"] == [(field, 1)]
    for collection in ("candidate_profiles", "founder_profiles"):
        assert (await index(collection, "userId_unique"))["unique"]
    active = await index("consent_records", "active_consent_unique")
    assert active["unique"] and active.get("sparse") is True and active["key"] == [("activeKey", 1)]


def test_rejects_duplicate_migration_versions():
    before = list(MIGRATIONS)

    async def noop(_):
        return None

    with pytest.raises(RuntimeError, match="duplicate migration version 1"):
        register_migration(Migration(1, "something-else", noop))
    register_migration(Migration(1, MIGRATIONS[0].name, noop))  # same migration: a no-op
    assert MIGRATIONS == before


async def test_readiness_reports_every_check_without_secrets(app_ctx):
    _, c = app_ctx
    r = await get(create_internal_app(c), "/ready")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()["data"]
    assert body["status"] == "ready"
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["transactions"] == {"ok": True}
    assert body["checks"]["migrations"] == {"ok": True, "current": latest_version(),
                                            "expected": latest_version()}
    assert "mongodb://" not in r.text


async def test_readiness_is_503_while_migrations_are_pending(fresh_db, app_ctx):
    _, c = app_ctx
    pending = Container(c.settings, fresh_db, transactions=True, overrides={"background": False})
    r = await get(create_internal_app(pending), "/ready")
    assert r.status_code == 503
    checks = r.json()["data"]["checks"]
    assert checks["migrations"]["ok"] is False and checks["migrations"]["current"] == 0


async def test_readiness_is_503_without_a_database(settings_factory):
    s = settings_factory()
    unreachable = connect_mongo("mongodb://127.0.0.1:1/cofoundry_none?directConnection=true",
                                server_selection_timeout_ms=200)
    try:
        c = Container(s, unreachable, transactions=False, overrides={"background": False})
        r = await get(create_internal_app(c), "/ready")
    finally:
        await unreachable.client.close()
    assert r.status_code == 503
    body = r.json()["data"]
    assert body["status"] == "not_ready" and body["checks"]["database"]["ok"] is False
    assert "mongodb://" not in r.text and "127.0.0.1" not in r.text


async def test_metrics_are_served_on_the_internal_app(app_ctx, client):
    _, c = app_ctx
    await client.get("/health")
    await client.get("/me")
    r = await get(create_internal_app(c), "/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    text = r.text
    # labelled by route TEMPLATE (never the raw path); refused before routing: "/api/*"
    assert re.search(r'cofoundry_http_requests_total\{method="GET",route="(/api/v1)?/health",'
                     r'status="200"\} 1', text)
    assert 'cofoundry_http_requests_total{method="GET",route="/api/*",status="401"} 1' in text
    for family in ("cofoundry_http_request_duration_seconds_bucket", "cofoundry_events_total",
                   "cofoundry_job_failures_total", "cofoundry_rate_limited_total"):
        assert f"# TYPE {family}" in text
    json.dumps(text)  # plain text, no envelope
