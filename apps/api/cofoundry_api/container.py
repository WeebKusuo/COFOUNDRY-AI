"""Composition root: builds every store and service once per process (or per test).

Feature modules attach their services as attributes (``container.profiles = ...``) from their
``setup(container)`` function, listed in ``cofoundry_api.modules``. Periodic jobs (sweepers,
evaluation worker) are registered with ``add_periodic`` and started/stopped by the app lifespan.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .auth.service import AuthService
from .auth.store import IdentityStore
from .auth.tokens import EmailTokenStore
from .config import Settings
from .core.audit import AuditLog
from .core.email import EmailSender
from .core.http import CookieSettings, Metrics, cookie_settings
from .core.idempotency import IdempotencyStore
from .core.logs import get_logger
from .core.models import utcnow
from .core.ratelimit import RateLimits, default_rate_limits
from .db.mongo import Mongo
from .db.transactions import TransactionRunner

log = get_logger("container")


@dataclass
class PeriodicJob:
    name: str
    interval_seconds: float
    run: Callable[[], Awaitable[Any]]


class Container:
    settings: Settings
    mongo: Mongo
    tx: TransactionRunner
    limits: RateLimits
    metrics: Metrics
    cookies: CookieSettings
    audit: AuditLog
    email: EmailSender
    idempotency: IdempotencyStore
    identity: IdentityStore
    email_tokens: EmailTokenStore
    auth: AuthService

    def __init__(
        self,
        settings: Settings,
        mongo: Mongo,
        *,
        transactions: bool,
        limits: RateLimits | None = None,
        now: Callable[[], Any] = utcnow,
        email: EmailSender | None = None,
        overrides: dict[str, Any] | None = None,
    ):
        self.settings = settings
        self.mongo = mongo
        self.now = now
        self.overrides = overrides or {}
        self.tx = TransactionRunner(mongo, atomic=transactions)
        self.limits = limits or default_rate_limits()
        self.metrics = Metrics()
        self.cookies = cookie_settings(settings.is_production)
        self.audit = AuditLog(mongo, now=now)
        self.email = email or EmailSender(settings.email)
        self.idempotency = IdempotencyStore(mongo)
        self.identity = IdentityStore(mongo)
        self.email_tokens = EmailTokenStore(mongo, now=now)
        self.auth = AuthService(
            self.identity, self.email_tokens, self.email, self.audit, settings, now=now,
            **self.overrides.get("auth_options", {}),
        )
        self.periodic: list[PeriodicJob] = []
        self._shutdown_hooks: list[Callable[[], Awaitable[Any]]] = []
        self._tasks: list[asyncio.Task] = []
        self._sentry = None

        self.add_periodic("sessions", 300, self.auth.purge_expired_sessions)
        self.add_periodic("idempotency", 300, lambda: self.idempotency.purge_expired(self.now()))
        self.add_periodic("email_tokens", 3600, lambda: self.email_tokens.purge(self.now()))

        from .modules import setup_modules

        setup_modules(self)

    def add_periodic(self, name: str, interval: float, run: Callable[[], Awaitable[Any]]) -> None:
        self.periodic.append(PeriodicJob(name, interval, run))

    def add_shutdown_hook(self, hook: Callable[[], Awaitable[Any]]) -> None:
        """Awaited by ``stop_background`` (e.g. cancel a module's own background tasks)."""
        self._shutdown_hooks.append(hook)

    async def run_job_once(self, job: PeriodicJob) -> None:
        """One run of a periodic job; a failure is logged, counted and reported, never raised."""
        try:
            result = await job.run()
            if result:
                log.info("periodic job ran", job=job.name, result=str(result)[:200])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.report_job_failure(job.name, exc)

    async def _loop(self, job: PeriodicJob) -> None:
        while True:
            await asyncio.sleep(job.interval_seconds)
            await self.run_job_once(job)

    def start_background(self) -> None:
        for job in self.periodic:
            self._tasks.append(asyncio.create_task(self._loop(job), name=f"periodic:{job.name}"))

    async def stop_background(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks.clear()
        for hook in self._shutdown_hooks:
            try:
                await hook()
            except Exception:  # noqa: BLE001
                log.warning("shutdown hook failed", exc_info=True)
        # Deliver emails still queued in the background (verification/reset links).
        try:
            await asyncio.wait_for(self.email.drain(), timeout=10)
        except (TimeoutError, Exception):  # noqa: BLE001
            log.warning("some queued emails were not sent before shutdown")

    def report_exception(self, exc: BaseException | None = None) -> None:
        """Error tracking hook (Sentry when SENTRY_DSN is set). Without ``exc`` it reports the
        exception being handled."""
        if self._sentry is not None:
            try:
                self._sentry.capture_exception(exc)
            except Exception:  # noqa: BLE001
                pass

    def report_job_failure(self, job: str, exc: BaseException | None = None) -> None:
        """For periodic jobs, background tasks and workers (evaluation, sweepers, reconciliation,
        payout retries...): logs at ERROR with the stack, counts
        ``cofoundry_job_failures_total{job=...}`` and reports to error tracking."""
        exc_info: Any = (type(exc), exc, exc.__traceback__) if exc is not None else True
        log.error("background job failed", event="job.failed", job=job, exc_info=exc_info)
        self.metrics.job_failed(job)
        self.report_exception(exc)
