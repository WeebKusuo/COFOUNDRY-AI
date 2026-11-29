"""E2E server: the real FastAPI app on E2E_PORT serving the built SPA and the API from one
origin, on a freshly dropped, migrated and demo-seeded database. Started by e2e/start-server.ts
(which provides the MongoDB replica set and a unique ``cofoundry_e2e_<random>`` database name)
for Playwright.

The database is dropped before the run and again when the server stops on SIGTERM, SIGINT or
SIGBREAK (unless E2E_KEEP_DATABASE=1); Playwright sends SIGTERM on POSIX
(``webServer.gracefulShutdown`` in e2e/playwright.config.ts). Because E2E_MONGODB_URI may point
at a developer's or a shared server, dropping is refused unless the database name contains "e2e"
and the database holds no account other than demo accounts — the main ``cofoundry`` database is
never wiped by a test run. A run killed outright (SIGKILL; Playwright on Windows kills the
process tree) leaves its database behind; a later run drops such databases once their run
marker is a day old.

Deterministic TEST DOUBLES are used for the AI interviewer/evaluator, the speech service, the
code sandbox and Razorpay (all refused in production); reports produced here say so.

Besides the demo accounts, one administrator is created at startup (E2E_ADMIN_EMAIL, the E2E
password): a pilot account like one made with ``cli create-admin``, for the admin console spec.
MFA_REQUIRED_FOR_PRIVILEGED is off on this development-mode server, so it works without
two-step verification.
"""

from __future__ import annotations

import asyncio
import os
import re
import signal
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn  # noqa: E402

from cofoundry_api.auth.models import UserRecord  # noqa: E402
from cofoundry_api.auth.store import IdentityStore  # noqa: E402
from cofoundry_api.config import Settings, load_settings  # noqa: E402
from cofoundry_api.container import Container  # noqa: E402
from cofoundry_api.core.audit import AuditLog  # noqa: E402
from cofoundry_api.core.crypto import hash_password  # noqa: E402
from cofoundry_api.core.models import new_id, utcnow  # noqa: E402
from cofoundry_api.core.logs import configure_logging, get_logger  # noqa: E402
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits  # noqa: E402
from cofoundry_api.db.migrations import run_migrations  # noqa: E402
from cofoundry_api.db.mongo import Mongo, check_transaction_support, connect_mongo  # noqa: E402
from cofoundry_api.main import create_app  # noqa: E402
from cofoundry_api.seed import seed_demo  # noqa: E402

log = get_logger("e2e")

#: Collection holding this script's run marker ({startedAt}) in every database it prepares.
RUN_MARKER = "_e2e_run"
#: Names e2e/start-server.ts generates; only these are ever swept as stale.
GENERATED_NAME = re.compile(r"cofoundry_e2e_[0-9a-f]{8}")
STALE_AFTER = timedelta(hours=24)
#: The E2E administrator's email when E2E_ADMIN_EMAIL is unset (ACCOUNTS.admin in e2e/shared.ts).
DEFAULT_ADMIN_EMAIL = "admin@e2e.cofoundry.test"
#: Signals that stop the server (uvicorn handles the same ones).
STOP_SIGNALS = tuple(
    sig for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)) if sig
)


class UnsafeDatabaseError(RuntimeError):
    """The database named by E2E_MONGODB_URI must not be dropped by a test run."""


def assert_disposable_name(name: str) -> None:
    if "e2e" not in name.lower():
        raise UnsafeDatabaseError(
            f"Refusing to drop database {name!r}: E2E databases must have 'e2e' in their name "
            "(e2e/start-server.ts creates cofoundry_e2e_<random> on the E2E_MONGODB_URI server)."
        )


async def prepare_database(mongo: Mongo) -> None:
    """Drops the E2E database before a run, after checking it is a disposable test database."""
    name = mongo.db.name
    assert_disposable_name(name)
    # Documents without accountMode count as real accounts too ($ne matches a missing field).
    if await mongo.db["users"].find_one({"accountMode": {"$ne": "demo"}}, {"_id": 1}):
        raise UnsafeDatabaseError(
            f"Refusing to drop database {name!r}: it holds accounts that are not demo accounts."
        )
    await mongo.client.drop_database(name)


async def mark_run(mongo: Mongo, now: datetime) -> None:
    await mongo.db[RUN_MARKER].insert_one({"startedAt": now, "pid": os.getpid()})


async def drop_stale_runs(mongo: Mongo, now: datetime) -> list[str]:
    """Drops databases of earlier runs that never reached their own cleanup: only names that
    e2e/start-server.ts generates, carrying this script's run marker from more than
    STALE_AFTER ago (so a concurrent run on a shared server is never touched)."""
    try:
        names = await mongo.client.list_database_names()
    except Exception:  # noqa: BLE001 - no listDatabases privilege: nothing to sweep
        return []
    dropped = []
    for name in names:
        if name == mongo.db.name or not GENERATED_NAME.fullmatch(name):
            continue
        marker = await mongo.client[name][RUN_MARKER].find_one({}, sort=[("startedAt", -1)])
        started = marker.get("startedAt") if marker else None
        if not isinstance(started, datetime) or now - started < STALE_AFTER:
            continue
        await mongo.client.drop_database(name)
        dropped.append(name)
    return dropped


async def drop_after_run(mongo: Mongo) -> None:
    """Removes the database this run created (it now holds sign-up accounts of the run)."""
    if os.environ.get("E2E_KEEP_DATABASE", "").lower() in ("1", "true", "yes"):
        return
    assert_disposable_name(mongo.db.name)
    await mongo.client.drop_database(mongo.db.name)


async def create_admin(mongo: Mongo, settings: Settings, email: str, password: str) -> str:
    """The admin console spec's administrator: a verified pilot account with the admin role,
    created and audited the way ``cli create-admin`` does it (no two-step verification yet)."""
    now = utcnow()
    user = UserRecord(
        id=new_id(), email_lower=email.strip().lower(), password_hash=await hash_password(password),
        display_name="E2E Admin", roles=["admin"], cohort_id=settings.default_cohort_id,
        status="active", account_mode="pilot", auth_version=1, email_verified_at=now,
        created_at=now, updated_at=now, password_changed_at=now,
    )
    await IdentityStore(mongo).create_user(user)
    await AuditLog(mongo).record(actor_id=None, action="admin.created", target_type="user",
                                 target_id=user.id, metadata={"actor": "e2e", "roles": "admin"},
                                 level="warning")
    return user.id


async def serve_then_clean_up(server: uvicorn.Server,
                              clean_up: Callable[[], Awaitable[None]]) -> None:
    """Runs the server until a stop signal, then always runs ``clean_up``.

    uvicorn re-raises the stop signal once ``serve()`` returns, into whatever handler was
    installed before it. With the default handlers that kills the process (SIGTERM, SIGBREAK) or
    raises KeyboardInterrupt (SIGINT) before the clean-up runs, so the run database would never
    be dropped. So no-op handlers are installed first: uvicorn still sees each stop signal
    (through its own handlers while serving), and the re-raised one then lands in the no-op.
    """
    previous = {sig: signal.signal(sig, lambda _sig, _frame: None) for sig in STOP_SIGNALS}
    try:
        try:
            await server.serve()
        finally:
            await clean_up()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


async def main() -> None:
    port = int(os.environ["E2E_PORT"])
    uri = os.environ["E2E_MONGODB_URI"]
    settings = load_settings({
        "NODE_ENV": "development",
        "PORT": str(port),
        "INTERNAL_PORT": "0",
        "APP_ORIGIN": f"http://localhost:{port}",
        "MONGODB_URI": uri,
        "DEMO_MODE": "true",
        "SERVE_WEB": "true",
        "WEB_DIST_DIR": os.environ["E2E_WEB_DIST_DIR"],
        "RESUME_STORAGE_DIR": os.environ["E2E_RESUME_DIR"],
        "LOG_LEVEL": os.environ.get("E2E_LOG_LEVEL", "warning"),
        "LLM_PROVIDER": "mock",
        "SPEECH_PROVIDER": "mock",
        "CODE_EXECUTION_PROVIDER": "mock",
        "RAZORPAY_MODE": "mock",
        "RAZORPAY_KEY_ID": "rzp_test_e2e",
        "RAZORPAY_KEY_SECRET": "e2e-key-secret",
        "RAZORPAY_WEBHOOK_SECRET": "e2e-webhook-secret",
        "EMAIL_PROVIDER": "console",
        "EMAIL_OUTBOX_DIR": os.environ.get("E2E_OUTBOX_DIR", os.environ["E2E_RESUME_DIR"] + "-outbox"),
        "REQUIRE_EMAIL_VERIFICATION": "true",
        # The production default is on; the E2E administrator signs in without a second step.
        "MFA_REQUIRED_FOR_PRIVILEGED": "false",
    })
    configure_logging(settings.log_level, "console")
    mongo = connect_mongo(settings.mongodb_uri)
    try:
        await prepare_database(mongo)
    except UnsafeDatabaseError as exc:
        await mongo.client.close()
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(2) from None
    now = datetime.now(UTC)
    await mark_run(mongo, now)
    for name in await drop_stale_runs(mongo, now):
        log.warning("dropped the database of an earlier, killed E2E run", database=name)
    await run_migrations(mongo)
    await seed_demo(mongo, demo_mode=True, password=os.environ["E2E_PASSWORD"])
    # After seeding: demo seeding refuses a database that already holds pilot accounts.
    await create_admin(mongo, settings, os.environ.get("E2E_ADMIN_EMAIL", DEFAULT_ADMIN_EMAIL),
                       os.environ["E2E_PASSWORD"])
    atomic, _ = await check_transaction_support(mongo)

    # The suite signs in dozens of times per minute from one IP. Only the CSRF bootstrap limit is
    # raised; its real 30/min value is covered by tests/test_app.py, and every other limit keeps
    # its production value.
    limits = default_rate_limits()
    limits.csrf = RateLimiter("csrf", 60, 600)
    container = Container(settings, mongo, transactions=atomic, limits=limits)
    # Faster sweeps than production (deadlines, evaluation, collaboration) as in the TS E2E server.
    for job in container.periodic:
        job.interval_seconds = min(job.interval_seconds, 2.0)

    server = uvicorn.Server(uvicorn.Config(
        create_app(container), host="127.0.0.1", port=port, log_config=None,
        server_header=False, lifespan="on",
    ))
    print(f"e2e server ready on http://localhost:{port} (database {mongo.db.name})", flush=True)

    async def clean_up() -> None:
        try:
            await drop_after_run(mongo)
        except Exception as exc:  # noqa: BLE001 - e.g. the in-memory mongod stopped first
            log.warning("could not drop the E2E database", database=mongo.db.name,
                        error=type(exc).__name__)
        finally:
            await mongo.client.close()

    await serve_then_clean_up(server, clean_up)


if __name__ == "__main__":
    asyncio.run(main())
