"""Test harness: a real single-node MongoDB replica set (transactions work), one migrated
database per pytest process, collections emptied before each test.

* ``MONGODB_TEST_URI`` — use an existing replica set instead of starting ``mongod``. Only
  its server reaches the tests: the ``mongo_uri`` fixture drops its database path
  (``server_uri``), and every database a test opens gets its own random name. The shared
  one is this run's ``cofoundry_test_<random>`` (``assert_disposable_test_database``); the
  database the URI named is never migrated, emptied or dropped.
* ``MONGOD_BINARY`` — path to mongod (default: PATH, then the standard Windows install path).

Fixtures:
  ``settings_factory(**env)`` → Settings for tests (memory email, mock payments...)
  ``make_app(settings=None, **container_kwargs)`` → (app, container)
  ``app_ctx`` → default (app, container); ``client`` → ApiClient bound to it
  ``api_client_factory(app)`` → new browser-like client (own cookie jar)
  ``create_user(email, roles, **fields)`` → UserRecord with password TEST_PASSWORD
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pymongo
import pytest
import pytest_asyncio

from cofoundry_api.auth.models import UserRecord
from cofoundry_api.config import load_settings
from cofoundry_api.container import Container
from cofoundry_api.core.crypto import hash_password
from cofoundry_api.core.email import EmailSender
from cofoundry_api.core.logs import configure_logging
from cofoundry_api.core.models import new_id, utcnow
from cofoundry_api.db.migrations import run_migrations
from cofoundry_api.db.mongo import connect_mongo
from cofoundry_api.main import create_app

TEST_ORIGIN = "http://localhost:5173"
TEST_PASSWORD = "correct-horse-battery"
_WIN_MONGOD = r"C:\Program Files\MongoDB\Server\9.0\bin\mongod.exe"

configure_logging(os.environ.get("TEST_LOG_LEVEL", "silent"), "console")

# Every tempfile.mkdtemp() of this test process (resume storage, web dist dirs, outboxes, the
# throwaway mongod dbpath...) lands under ONE per-session root that is removed when the session
# ends, so a full run no longer leaves thousands of empty directories in the system temp dir.
_SESSION_TMP = tempfile.mkdtemp(prefix="cofoundry-tests-")
tempfile.tempdir = _SESSION_TMP


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    # Session-scoped fixtures (mongod shutdown) are finalised before this hook runs.
    tempfile.tempdir = None
    shutil.rmtree(_SESSION_TMP, ignore_errors=True)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _mongod_binary() -> str:
    for candidate in (os.environ.get("MONGOD_BINARY"), shutil.which("mongod"), _WIN_MONGOD):
        if candidate and Path(candidate).exists():
            return candidate
    pytest.exit("mongod not found: install MongoDB or set MONGOD_BINARY / MONGODB_TEST_URI", 2)


@pytest.fixture(scope="session")
def mongo_uri() -> Any:
    """The test server, never a database: ``host/?options`` (or ``host``), so both
    ``with_test_database`` and the ``uri.replace("/?", f"/{name}?")`` idiom some tests use
    open the database they name. The raw MONGODB_TEST_URI path (often a real ``cofoundry``)
    used to reach those tests, which then migrated and dropped it."""
    existing = os.environ.get("MONGODB_TEST_URI")
    if existing:
        yield server_uri(existing)
        return
    port = _free_port()
    dbpath = tempfile.mkdtemp(prefix="cofoundry-test-mongo-")
    proc = subprocess.Popen(
        [_mongod_binary(), "--replSet", "rs0", "--dbpath", dbpath, "--port", str(port),
         "--bind_ip", "127.0.0.1", "--quiet", "--setParameter", "diagnosticDataCollectionEnabled=false"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        direct = pymongo.MongoClient(f"mongodb://127.0.0.1:{port}/?directConnection=true",
                                     serverSelectionTimeoutMS=20_000)
        deadline = time.time() + 30
        while True:
            try:
                direct.admin.command("ping")
                break
            except pymongo.errors.PyMongoError:
                if time.time() > deadline:
                    raise
                time.sleep(0.2)
        direct.admin.command("replSetInitiate",
                             {"_id": "rs0", "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]})
        while not direct.admin.command("hello").get("isWritablePrimary"):
            time.sleep(0.2)
        direct.close()
        yield f"mongodb://127.0.0.1:{port}/?replicaSet=rs0"
    finally:
        try:
            pymongo.MongoClient(f"mongodb://127.0.0.1:{port}/?directConnection=true",
                                serverSelectionTimeoutMS=2000).admin.command("shutdown", force=True)
        except pymongo.errors.PyMongoError:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(dbpath, ignore_errors=True)


@pytest.fixture(scope="session")
def db_name() -> str:
    return f"cofoundry_test_{uuid.uuid4().hex[:8]}"


#: The only database the shared fixtures (``migrated``, ``clean_db``) migrate, empty or drop.
TEST_DB_NAME = re.compile(r"cofoundry_test_[0-9a-f]{8}")
_MONGO_URI = re.compile(r"(mongodb(?:\+srv)?://[^/?]+)(?:/([^?]*))?(?:\?(.*))?")


def _split_uri(uri: str) -> tuple[str, list[str]]:
    """(``scheme://credentials@hosts``, options) of a MongoDB URI, its database path removed.
    With credentials and no ``authSource``, the database the URI named stays the
    authentication database (as e2e/shared.ts ``withDatabase`` does)."""
    m = _MONGO_URI.fullmatch(uri.strip())
    if not m:
        pytest.exit("MONGODB_TEST_URI must start with mongodb:// or mongodb+srv://", 2)
    authority, previous_db, query = m.group(1), m.group(2) or "", m.group(3) or ""
    params = [p for p in query.split("&") if p]
    if "@" in authority and not any(p.lower().startswith("authsource=") for p in params):
        params.append(f"authSource={previous_db or 'admin'}")
    return authority, params


def server_uri(uri: str) -> str:
    """``uri`` without its database path: ``scheme://hosts/?options``, or ``scheme://hosts``."""
    authority, params = _split_uri(uri)
    return authority + (f"/?{'&'.join(params)}" if params else "")


def with_test_database(uri: str, db_name: str) -> str:
    """``uri`` (MONGODB_TEST_URI) with its database path REPLACED by ``db_name``; the options
    are kept. Appending the name to the string instead turned ``.../cofoundry?...&appName=x``
    into ``appName=x/cofoundry_test_…`` and the harness emptied and dropped ``cofoundry``."""
    authority, params = _split_uri(uri)
    return f"{authority}/{db_name}" + (f"?{'&'.join(params)}" if params else "")


def assert_disposable_test_database(name: str) -> None:
    """Exit (code 2) before migrating, emptying or dropping anything but this run's database."""
    if not TEST_DB_NAME.fullmatch(name):
        pytest.exit(f"refusing to migrate, empty or drop database {name!r}: the test harness only "
                    "touches its own cofoundry_test_<random> database (check MONGODB_TEST_URI)", 2)


def connect_test_database(uri: str, name: str):
    """``connect_mongo`` on database ``name`` of the test server, checked: exits (code 2)
    unless the client really opened ``name``, so a test that later writes to, migrates or
    drops ``m.db`` can only reach the database it generated."""
    m = connect_mongo(with_test_database(uri, name))
    if m.db.name != name:
        pytest.exit(f"refusing to use database {m.db.name!r}: the test asked for {name!r} "
                    "(check MONGODB_TEST_URI)", 2)
    return m


def _base_env(mongo_uri: str, db_name: str) -> dict[str, str]:
    uri = with_test_database(mongo_uri, db_name)
    return {
        "NODE_ENV": "test",
        "APP_ORIGIN": TEST_ORIGIN,
        "MONGODB_URI": uri,
        "EMAIL_PROVIDER": "memory",
        "LOG_LEVEL": "silent",
        "RESUME_STORAGE_DIR": tempfile.mkdtemp(prefix="cofoundry-test-resumes-"),
        "RAZORPAY_MODE": "mock",
        "RAZORPAY_KEY_ID": "rzp_test_mockkey000",
        "RAZORPAY_KEY_SECRET": "mock-key-secret-for-tests-only",
        "RAZORPAY_WEBHOOK_SECRET": "mock-webhook-secret-for-tests",
    }


@pytest.fixture(scope="session")
def settings_factory(mongo_uri, db_name):
    def factory(**env: str):
        return load_settings({**_base_env(mongo_uri, db_name), **{k: str(v) for k, v in env.items()}})

    return factory


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def migrated(settings_factory) -> AsyncIterator[None]:
    s = settings_factory()
    m = connect_mongo(s.mongodb_uri)
    assert_disposable_test_database(m.db.name)
    await run_migrations(m)
    yield
    assert_disposable_test_database(m.db.name)
    await m.client.drop_database(m.db.name)
    await m.client.close()


@pytest_asyncio.fixture(loop_scope="session")
async def clean_db(migrated, settings_factory) -> AsyncIterator[None]:
    s = settings_factory()
    m = connect_mongo(s.mongodb_uri)
    assert_disposable_test_database(m.db.name)
    for name in await m.db.list_collection_names():
        if name != "schema_migrations":
            await m.db[name].delete_many({})
    await m.client.close()
    yield


class ApiClient:
    """Browser-like client: same-origin header, lazy CSRF token with one stale-token retry."""

    def __init__(self, app, ip: str = "203.0.113.7"):
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(ip, 50000)),
            base_url="http://testserver",
            headers={"Accept": "application/json"},
        )
        self.csrf: str | None = None

    async def aclose(self):
        await self.http.aclose()

    async def fetch_csrf(self) -> str:
        r = await self.http.get("/api/v1/auth/csrf")
        assert r.status_code == 200, r.text
        self.csrf = r.json()["data"]["csrfToken"]
        return self.csrf

    async def get(self, path: str, **kw) -> httpx.Response:
        return await self.http.get(f"/api/v1{path}", **kw)

    async def send(self, method: str, path: str, json: Any = None, *, headers=None,
                   idempotent: bool | str = False, raw: tuple[bytes, str] | None = None,
                   csrf: bool = True, origin: str | None = TEST_ORIGIN) -> httpx.Response:
        h = dict(headers or {})
        if origin is not None:
            h["Origin"] = origin
        if idempotent:
            h["Idempotency-Key"] = idempotent if isinstance(idempotent, str) else str(uuid.uuid4())
        if csrf:
            h["X-CSRF-Token"] = self.csrf or await self.fetch_csrf()
        kwargs: dict[str, Any] = {"headers": h}
        if raw is not None:
            kwargs["content"] = raw[0]
            h["Content-Type"] = raw[1]
        else:
            kwargs["json"] = {} if json is None else json
        r = await self.http.request(method, f"/api/v1{path}", **kwargs)
        if csrf and r.status_code == 403 and r.json().get("error", {}).get("code") == "CSRF_INVALID" \
                and origin == TEST_ORIGIN:
            h["X-CSRF-Token"] = await self.fetch_csrf()
            r = await self.http.request(method, f"/api/v1{path}", **kwargs)
        return r

    async def post(self, path: str, json: Any = None, **kw) -> httpx.Response:
        return await self.send("POST", path, json, **kw)

    async def put(self, path: str, json: Any = None, **kw) -> httpx.Response:
        return await self.send("PUT", path, json, **kw)

    async def patch(self, path: str, json: Any = None, **kw) -> httpx.Response:
        return await self.send("PATCH", path, json, **kw)

    async def delete(self, path: str, json: Any = None, **kw) -> httpx.Response:
        return await self.send("DELETE", path, json, **kw)

    async def login(self, email: str, password: str = TEST_PASSWORD) -> httpx.Response:
        r = await self.post("/auth/login", {"email": email, "password": password})
        self.csrf = None  # sign-in rotates the session and its CSRF secret
        return r


class FakeClock:
    """Controllable UTC clock for services (``container.now``)."""

    def __init__(self, start=None):
        self.value = start or utcnow()

    def __call__(self):
        return self.value

    def advance(self, **delta):
        from datetime import timedelta

        self.value = self.value + timedelta(**delta)
        return self.value


@pytest_asyncio.fixture(loop_scope="session")
async def make_app(clean_db, settings_factory):
    built: list[Container] = []

    def factory(settings=None, **kwargs):
        s = settings or settings_factory()
        mongo = connect_mongo(s.mongodb_uri)
        kwargs.setdefault("email", EmailSender(s.email))
        overrides = kwargs.pop("overrides", {})
        overrides.setdefault("background", False)
        c = Container(s, mongo, transactions=True, overrides=overrides, **kwargs)
        built.append(c)
        return create_app(c), c

    yield factory
    for c in built:
        await c.mongo.client.close()


@pytest_asyncio.fixture(loop_scope="session")
async def app_ctx(make_app):
    return make_app()


@pytest_asyncio.fixture(loop_scope="session")
async def api_client_factory():
    clients: list[ApiClient] = []

    def factory(app, ip: str = "203.0.113.7") -> ApiClient:
        c = ApiClient(app, ip)
        clients.append(c)
        return c

    yield factory
    for c in clients:
        await c.aclose()


@pytest_asyncio.fixture(loop_scope="session")
async def client(app_ctx, api_client_factory) -> ApiClient:
    return api_client_factory(app_ctx[0])


_hash_cache: dict[str, str] = {}


async def shared_password_hash(password: str = TEST_PASSWORD) -> str:
    # Real Argon2id parameters are deliberately slow; share one hash across tests.
    if password not in _hash_cache:
        _hash_cache[password] = await hash_password(password)
    return _hash_cache[password]


@pytest_asyncio.fixture(loop_scope="session")
async def create_user(app_ctx):
    _, container = app_ctx

    async def factory(email: str, roles: list[str], container_override: Container | None = None,
                      **fields) -> UserRecord:
        c = container_override or container
        now = utcnow()
        user = UserRecord(
            id=new_id(),
            email_lower=email,
            password_hash=await shared_password_hash(),
            display_name=fields.pop("display_name", email.split("@")[0]),
            roles=roles,  # type: ignore[arg-type]
            cohort_id=fields.pop("cohort_id", "test"),
            status=fields.pop("status", "active"),
            account_mode=fields.pop("account_mode", "demo"),
            auth_version=1,
            email_verified_at=fields.pop("email_verified_at", None),
            created_at=now,
            updated_at=now,
            **fields,
        )
        await c.identity.create_user(user)
        return user

    return factory

