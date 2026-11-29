"""The pytest harness touches only its own database (security review S6).

``MONGODB_TEST_URI`` may name a developer's or a shared replica set, often with the same URI
as ``MONGODB_URI`` (a database path plus options, Atlas style). The harness used to append
``/cofoundry_test_<random>`` to the end of such a URI, where it became part of the last
option's value: the database path stayed ``cofoundry``, so a test run migrated it, emptied
every collection before each test and dropped it at the end. Fixtures that build their own
database URIs from ``mongo_uri`` the same way (tests/test_db.py ``fresh_db``, the E2E guard
tests' ``open_db``) migrated and dropped it too, so the fixture now yields the server only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from urllib.parse import urlsplit

import pymongo
import pytest
from pymongo.uri_parser import parse_uri

from cofoundry_api.config import API_ROOT
from cofoundry_api.db.mongo import default_db_name
import tests.conftest as harness
from tests.conftest import (
    _base_env,
    assert_disposable_test_database,
    connect_test_database,
    server_uri,
    with_test_database,
)

DB = "cofoundry_test_0123abcd"


@pytest.mark.parametrize(("server_uri", "expected"), [
    # The case that dropped the named database: a path plus a free-form last option.
    ("mongodb+srv://u:p@cluster0.example.net/cofoundry?retryWrites=true&w=majority&appName=Cluster0",
     f"mongodb+srv://u:p@cluster0.example.net/{DB}?retryWrites=true&w=majority&appName=Cluster0"
     "&authSource=cofoundry"),
    ("mongodb://127.0.0.1:27017/cofoundry?replicaSet=rs0",
     f"mongodb://127.0.0.1:27017/{DB}?replicaSet=rs0"),
    ("mongodb://127.0.0.1:27017/?replicaSet=rs0", f"mongodb://127.0.0.1:27017/{DB}?replicaSet=rs0"),
    ("mongodb://127.0.0.1:27017", f"mongodb://127.0.0.1:27017/{DB}"),
    ("mongodb://127.0.0.1:27017/", f"mongodb://127.0.0.1:27017/{DB}"),
    ("mongodb://127.0.0.1:27017/victim", f"mongodb://127.0.0.1:27017/{DB}"),
    # Credentials: the authentication database does not silently change.
    ("mongodb://u:p@h1:27017,h2:27017/?replicaSet=rs0",
     f"mongodb://u:p@h1:27017,h2:27017/{DB}?replicaSet=rs0&authSource=admin"),
    ("mongodb://u:p@h1:27017/app?authSource=admin&replicaSet=rs0",
     f"mongodb://u:p@h1:27017/{DB}?authSource=admin&replicaSet=rs0"),
])
def test_the_run_database_replaces_the_uri_database_path(server_uri, expected):
    uri = with_test_database(server_uri, DB)
    assert uri == expected
    assert default_db_name(uri) == DB  # what connect_mongo (and so every fixture) opens
    assert _base_env(server_uri, DB)["MONGODB_URI"] == uri
    if not server_uri.startswith("mongodb+srv"):  # +srv parsing needs a DNS lookup
        parsed = parse_uri(uri)
        assert parsed["database"] == DB
        if "appName" in server_uri:
            assert parsed["options"]["appname"] == "Cluster0"


@pytest.mark.parametrize("name", ["cofoundry", "victimdb", "admin", "cofoundry_test_",
                                  "cofoundry_test_0123abcd_x", "x_cofoundry_test_0123abcd",
                                  "cofoundry_test_0123ABCD"])
def test_the_guard_refuses_every_other_database(name):
    with pytest.raises(pytest.exit.Exception) as err:
        assert_disposable_test_database(name)
    assert err.value.returncode == 2


def test_the_guard_accepts_the_run_database(db_name):
    assert_disposable_test_database(db_name)


def _legacy_append(uri: str, name: str) -> str:
    # The idiom tests/test_db.py ``fresh_db`` (and the E2E guard tests) used on ``mongo_uri``.
    return uri.replace("/?", f"/{name}?") if "/?" in uri else f"{uri}/{name}"


@pytest.mark.parametrize(("test_uri", "expected"), [
    ("mongodb://127.0.0.1:27017/victim?replicaSet=rs0&retryWrites=true&w=majority&appName=Cluster0",
     "mongodb://127.0.0.1:27017/?replicaSet=rs0&retryWrites=true&w=majority&appName=Cluster0"),
    ("mongodb://127.0.0.1:27017/cofoundry?replicaSet=rs0", "mongodb://127.0.0.1:27017/?replicaSet=rs0"),
    ("mongodb://127.0.0.1:27017/?replicaSet=rs0", "mongodb://127.0.0.1:27017/?replicaSet=rs0"),
    ("mongodb://127.0.0.1:27017/victim", "mongodb://127.0.0.1:27017"),
    ("mongodb://127.0.0.1:27017", "mongodb://127.0.0.1:27017"),
    ("mongodb://u:p@h1:27017/app?replicaSet=rs0", "mongodb://u:p@h1:27017/?replicaSet=rs0&authSource=app"),
])
def test_the_mongo_uri_fixture_value_names_no_database(test_uri, expected):
    """What the ``mongo_uri`` fixture yields for a MONGODB_TEST_URI: the server only. Every
    database a fixture derives from it, by either construction, is the one it names."""
    server = server_uri(test_uri)
    assert server == expected
    for build in (with_test_database, _legacy_append):
        uri = build(server, "cofoundry_fresh_0123abcd")
        assert default_db_name(uri) == "cofoundry_fresh_0123abcd", (build, uri)
        assert parse_uri(uri)["database"] == "cofoundry_fresh_0123abcd"
    if "/victim?" in test_uri:  # before: the raw URI reached them and kept naming the victim
        assert default_db_name(_legacy_append(test_uri, "cofoundry_fresh_0123abcd")) == "victim"


def test_the_mongo_uri_fixture_names_no_database(mongo_uri):
    # Also run by the nested end-to-end test below, where MONGODB_TEST_URI names a database.
    assert urlsplit(mongo_uri).path in ("", "/"), mongo_uri
    assert server_uri(mongo_uri) == mongo_uri


def test_a_checked_connection_refuses_a_database_it_did_not_ask_for(monkeypatch):
    victim = "mongodb://127.0.0.1:1/victim?replicaSet=rs0&appName=Cluster0"
    m = connect_test_database(victim, "cofoundry_e2e_0123abcd")  # the database path is replaced
    assert m.db.name == "cofoundry_e2e_0123abcd"
    monkeypatch.setattr(harness, "with_test_database", _legacy_append)  # the old construction
    with pytest.raises(pytest.exit.Exception) as err:
        connect_test_database(victim, "cofoundry_e2e_0123abcd")
    assert err.value.returncode == 2 and "victim" in str(err.value)


#: Everything that opens, migrates or drops a database built from ``mongo_uri`` (the shared
#: harness database, tests/test_db.py ``fresh_db``, the E2E guard tests' ``open_db`` and the
#: real E2E server), plus the check that the fixture itself carries no database path.
NESTED_TARGETS = [
    "tests/test_smoke.py::test_health_and_envelope",
    "tests/test_db.py",
    "tests/ops/test_e2e_server.py",
    "tests/ops/test_test_harness.py::test_the_mongo_uri_fixture_names_no_database",
]


def test_a_test_uri_naming_a_real_database_leaves_it_intact(mongo_uri):
    """End to end: a nested pytest run pointed at a database that holds data (with the Atlas
    style options) passes and leaves that database exactly as it was."""
    victim = f"victim_{uuid.uuid4().hex[:8]}"
    victim_uri = with_test_database(mongo_uri, victim)
    victim_uri += ("&" if "?" in victim_uri else "?") + "retryWrites=true&w=majority&appName=Cluster0"
    client = pymongo.MongoClient(victim_uri, serverSelectionTimeoutMS=20_000)
    try:
        client[victim].users.insert_one({"_id": "real-user", "email": "someone@example.com"})
        client[victim].payment_orders.insert_one({"_id": "real-order", "amount": 500})
        env = {**os.environ, "MONGODB_TEST_URI": victim_uri}
        run = subprocess.run(
            [sys.executable, "-m", "pytest", *NESTED_TARGETS, "-q", "-p", "no:cacheprovider",
             "--color=no"],
            cwd=API_ROOT, env=env, capture_output=True, text=True, timeout=600,
        )
        assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
        summary = run.stdout.strip().splitlines()[-1]
        # Every target ran (test_db.py and test_e2e_server.py hold several tests each).
        assert "skipped" not in summary and "deselected" not in summary, summary
        assert int(summary.split(" passed")[0].split()[-1]) > len(NESTED_TARGETS), summary
        assert victim in client.list_database_names()
        assert client[victim].users.count_documents({}) == 1
        assert client[victim].payment_orders.count_documents({}) == 1
        # Migrations never ran there either (they create collections and indexes).
        assert sorted(client[victim].list_collection_names()) == ["payment_orders", "users"]
    finally:
        client.drop_database(victim)
        client.close()
