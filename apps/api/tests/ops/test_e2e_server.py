"""E2E server database guard (apps/api/scripts/e2e_server.py, audit L48).

The E2E server drops its database before and after a run. E2E_MONGODB_URI may point at a
developer's or a shared server, so dropping must be refused for anything that is not a
disposable E2E database: the name must contain "e2e" and only demo accounts may exist in it.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cofoundry_api.db.mongo import connect_mongo
from tests.conftest import connect_test_database, with_test_database

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "e2e_server.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("cofoundry_e2e_server_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


e2e = _load_script()


@pytest.fixture
async def open_db(mongo_uri):
    """A new database ``<prefix>_<random>`` on the test server. The teardown drops that
    generated name only: building the URI by appending to MONGODB_TEST_URI used to open the
    database the URI named, and this teardown dropped it (security review S6)."""
    opened = []

    def factory(prefix: str):
        name = f"{prefix}_{uuid.uuid4().hex[:8]}"
        m = connect_test_database(mongo_uri, name)
        opened.append((name, m))
        return m

    yield factory
    for name, m in opened:
        await m.client.drop_database(name)
        await m.client.close()


async def _collections(m) -> list[str]:
    return sorted(await m.db.list_collection_names())


def test_only_e2e_names_are_disposable():
    for name in ("cofoundry", "cofoundry_pilot", "production", "test"):
        with pytest.raises(e2e.UnsafeDatabaseError):
            e2e.assert_disposable_name(name)
    for name in ("cofoundry_e2e_1a2b3c4d", "cofoundry-e2e", "E2E"):
        e2e.assert_disposable_name(name)


async def test_refuses_to_drop_a_database_without_e2e_in_its_name(open_db):
    # e.g. E2E_MONGODB_URI=mongodb://127.0.0.1:27017/?replicaSet=rs0 used to resolve to the
    # main "cofoundry" database and wipe it.
    m = open_db("cofoundry_main")
    await m.db["users"].insert_one({"emailLower": "real@example.com", "accountMode": "pilot"})
    with pytest.raises(e2e.UnsafeDatabaseError):
        await e2e.prepare_database(m)
    assert await m.db["users"].count_documents({}) == 1


async def test_refuses_an_e2e_database_that_holds_real_accounts(open_db):
    m = open_db("cofoundry_e2e")
    await m.db["users"].insert_one({"emailLower": "demo@demo.cofoundry.test", "accountMode": "demo"})
    await m.db["users"].insert_one({"emailLower": "real@example.com", "accountMode": "pilot"})
    with pytest.raises(e2e.UnsafeDatabaseError):
        await e2e.prepare_database(m)
    assert await m.db["users"].count_documents({}) == 2

    legacy = open_db("old_e2e")
    await legacy.db["users"].insert_one({"emailLower": "nomode@example.com"})  # no accountMode
    with pytest.raises(e2e.UnsafeDatabaseError):
        await e2e.prepare_database(legacy)
    assert await legacy.db["users"].count_documents({}) == 1


async def test_drops_a_disposable_e2e_database(open_db):
    m = open_db("cofoundry_e2e")
    await m.db["users"].insert_one({"emailLower": "demo@demo.cofoundry.test", "accountMode": "demo"})
    await m.db["briefs"].insert_one({"title": "left over from the last run"})
    await e2e.prepare_database(m)
    assert await _collections(m) == []

    fresh = open_db("cofoundry_e2e")  # a new, empty database is fine too
    await e2e.prepare_database(fresh)


async def test_only_stale_generated_run_databases_are_swept(mongo_uri):
    # Runs killed before their shutdown (Windows) leave cofoundry_e2e_<hex8> databases behind.
    now = datetime.now(UTC)
    client = connect_mongo(mongo_uri).client
    tag = uuid.uuid4().hex[:6]
    names = {
        "stale": f"cofoundry_e2e_{tag}aa",       # marker two days old: swept
        "recent": f"cofoundry_e2e_{tag}bb",      # a concurrent run (1 h): kept
        "unmarked": f"cofoundry_e2e_{tag}cc",    # not created by this script: kept
        "custom": f"cofoundry_e2e_custom_{tag}",  # not a generated name: kept
        "main": f"cofoundry_main_{tag}",
    }
    try:
        for key, name in names.items():
            db = client[name]
            await db["users"].insert_one({"emailLower": f"{key}@demo.cofoundry.test",
                                          "accountMode": "demo"})
            if key in ("stale", "custom", "main"):
                await db[e2e.RUN_MARKER].insert_one({"startedAt": now - timedelta(days=2)})
            if key == "recent":
                await db[e2e.RUN_MARKER].insert_one({"startedAt": now - timedelta(hours=1)})
        current = connect_test_database(mongo_uri, f"cofoundry_e2e_{tag}dd")
        dropped = await e2e.drop_stale_runs(current, now)
        assert dropped == [names["stale"]]
        remaining = set(await client.list_database_names())
        assert names["stale"] not in remaining
        assert {names["recent"], names["unmarked"], names["custom"], names["main"]} <= remaining
        await current.client.close()
    finally:
        for name in names.values():
            await client.drop_database(name)
        await client.close()


async def test_the_run_database_is_removed_afterwards_unless_kept(open_db, monkeypatch):
    m = open_db("cofoundry_e2e")
    await m.db["users"].insert_one({"emailLower": "signup@example.com", "accountMode": "pilot"})
    monkeypatch.setenv("E2E_KEEP_DATABASE", "1")
    await e2e.drop_after_run(m)
    assert await _collections(m) == ["users"]
    monkeypatch.delenv("E2E_KEEP_DATABASE")
    await e2e.drop_after_run(m)
    assert await _collections(m) == []

    other = open_db("cofoundry_main")
    await other.db["users"].insert_one({"emailLower": "real@example.com", "accountMode": "pilot"})
    with pytest.raises(e2e.UnsafeDatabaseError):
        await e2e.drop_after_run(other)
    assert await other.db["users"].count_documents({}) == 1


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _spawn(args: list[str], env: dict[str, str], log_path: Path) -> subprocess.Popen:
    # A new process group on Windows, so CTRL_BREAK_EVENT (SIGBREAK) reaches only the child.
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return subprocess.Popen(args, env={**os.environ, **env}, stdout=log_path.open("wb"),
                            stderr=subprocess.STDOUT, creationflags=flags)


def _get(url: str) -> None:
    with urllib.request.urlopen(url, timeout=2):
        pass


def _stop(proc: subprocess.Popen) -> None:
    """What Playwright's gracefulShutdown does on POSIX (SIGTERM); the Windows equivalent of a
    catchable stop signal is CTRL_BREAK_EVENT."""
    proc.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM)


def test_a_stop_signal_still_runs_the_clean_up(tmp_path):
    # uvicorn re-raises the stop signal after serve() returns; with the default handler that
    # killed the process before the `finally` that drops the run database.
    script = tmp_path / "serve.py"
    script.write_text(textwrap.dedent(f"""
        import asyncio, importlib.util, signal, sys, uvicorn
        spec = importlib.util.spec_from_file_location("e2e_server", {str(SCRIPT)!r})
        e2e = importlib.util.module_from_spec(spec); spec.loader.exec_module(e2e)

        async def app(scope, receive, send):
            pass

        async def main():
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off",
                                                   log_config=None))
            async def stop_when_started():
                while not server.started:
                    await asyncio.sleep(0.02)
                print("started", flush=True)
                signal.raise_signal(e2e.STOP_SIGNALS[1])  # SIGTERM
            async def clean_up():
                print("cleaned up", flush=True)
            task = asyncio.ensure_future(stop_when_started())
            await e2e.serve_then_clean_up(server, clean_up)
            await task
            print("exited normally", flush=True)

        asyncio.run(main())
    """))
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                            timeout=60, cwd=SCRIPT.parents[1])
    assert result.stdout.split() == ["started", "cleaned", "up", "exited", "normally"], result
    assert result.returncode == 0


async def test_the_real_server_drops_its_database_when_stopped(mongo_uri, tmp_path):
    name = f"cofoundry_e2e_{uuid.uuid4().hex[:8]}"
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>e2e</title>")
    port = _free_port()
    log_path = tmp_path / "server.log"
    proc = _spawn([sys.executable, str(SCRIPT)], {
        "E2E_PORT": str(port),
        "E2E_MONGODB_URI": with_test_database(mongo_uri, name),
        "E2E_WEB_DIST_DIR": str(dist),
        "E2E_RESUME_DIR": str(tmp_path / "resumes"),
        "E2E_OUTBOX_DIR": str(tmp_path / "outbox"),
        "E2E_PASSWORD": "e2e-test-password-2026",
    }, log_path)
    client = connect_mongo(mongo_uri).client
    try:
        deadline = time.monotonic() + 120
        while True:
            assert proc.poll() is None, log_path.read_text(errors="replace")
            try:
                await asyncio.to_thread(_get, f"http://127.0.0.1:{port}/api/v1/health")
                break
            except OSError:
                assert time.monotonic() < deadline, log_path.read_text(errors="replace")
                await asyncio.sleep(0.2)
        assert name in await client.list_database_names()
        assert await client[name]["users"].count_documents({}) > 0  # seeded demo accounts

        _stop(proc)
        await asyncio.to_thread(proc.wait, 30)
        assert name not in await client.list_database_names(), log_path.read_text(errors="replace")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        await client.drop_database(name)
        await client.close()
