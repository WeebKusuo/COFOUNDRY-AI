"""Fixed-window rate limiting (port of apps/server/src/http/middleware/rate-limit.ts).

Counters live in process memory, which matches the single API/worker instance of the
deployment contract; a shared store (Redis) is required before running more than one instance.
Semantics follow express-rate-limit: every hit counts, the request that pushes the count past
the limit is refused with 429 RATE_LIMITED and ``Retry-After``; ``count_failures_only``
limiters give the hit back when the request succeeds (``Ticket.refund``).

Every refusal names its limiter (``AppError.limiter``; the HTTP layer counts it in
``cofoundry_rate_limited_total{limiter=...}``) and the FIRST refusal of a key in each window is
logged at WARNING (``event=security.rate_limited``, limiter name, hashed key), so a flood of
refused requests cannot flood the log.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .errors import AppError
from .logs import get_logger

log = get_logger("ratelimit")


def key_hash(key: str) -> str:
    """Correlates refusals for one key without logging it (keys may hold addresses or emails)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


@dataclass
class _Window:
    start: float
    count: int


class Ticket:
    __slots__ = ("_limiter", "_key", "_start", "_done")

    def __init__(self, limiter: RateLimiter, key: str, start: float):
        self._limiter, self._key, self._start, self._done = limiter, key, start, False

    def refund(self) -> None:
        """Give the hit back (successful request on a failures-only limiter)."""
        if not self._done:
            self._done = True
            self._limiter._refund(self._key, self._start)


class RateLimiter:
    def __init__(
        self,
        name: str,
        window_seconds: float,
        limit: int,
        *,
        count_failures_only: bool = False,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 100_000,
    ):
        self.name = name
        self.window = float(window_seconds)
        self.limit = limit
        self.count_failures_only = count_failures_only
        self._clock = clock
        self._max_keys = max_keys
        self._windows: dict[str, _Window] = {}
        self._lock = threading.Lock()

    def _evict(self, now: float) -> None:
        if len(self._windows) < self._max_keys:
            return
        for k in [k for k, w in self._windows.items() if now - w.start >= self.window]:
            del self._windows[k]
        if len(self._windows) >= self._max_keys:  # still full: drop the oldest half
            for k, _ in sorted(self._windows.items(), key=lambda kv: kv[1].start)[
                : self._max_keys // 2
            ]:
                del self._windows[k]

    def hit(self, key: str) -> Ticket:
        """Counts one request for ``key``; raises 429 when the limit is exceeded."""
        now = self._clock()
        with self._lock:
            w = self._windows.get(key)
            if w is None or now - w.start >= self.window:
                self._evict(now)
                w = _Window(now, 0)
                self._windows[key] = w
            w.count += 1
            count, start = w.count, w.start
        if count > self.limit:
            retry = max(1, math.ceil(start + self.window - now))
            if count == self.limit + 1:
                log.warning("rate limit reached", event="security.rate_limited",
                            limiter=self.name, keyHash=key_hash(key), limit=self.limit,
                            windowSeconds=self.window, retryAfterSeconds=retry)
            err = AppError(
                "RATE_LIMITED",
                "Too many requests. Try again shortly.",
                headers={"Retry-After": str(retry)},
            )
            err.limiter = self.name
            raise err
        return Ticket(self, key, start)

    def peek(self, key: str) -> int:
        now = self._clock()
        with self._lock:
            w = self._windows.get(key)
            return 0 if w is None or now - w.start >= self.window else w.count

    def _refund(self, key: str, start: float) -> None:
        with self._lock:
            w = self._windows.get(key)
            if w is not None and w.start == start and w.count > 0:
                w.count -= 1

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._windows.clear()
            else:
                self._windows.pop(key, None)


FIFTEEN_MINUTES = 15 * 60


@dataclass
class RateLimits:
    """Every limiter the app uses. Tests replace individual entries with tiny windows."""

    general: RateLimiter
    login_account: RateLimiter
    login_account_global: RateLimiter
    login_ip: RateLimiter
    csrf: RateLimiter
    # --- added with the migration ---
    mfa: RateLimiter
    signup_ip: RateLimiter
    email_action: RateLimiter
    email_action_global: RateLimiter
    token_redeem_ip: RateLimiter
    payments: RateLimiter
    webhook_ip: RateLimiter
    extra: dict[str, RateLimiter]
    # --- added by the audit fixes (defaults keep older RateLimits(...) calls working) ---
    #: Every signed-in request also counts per ACCOUNT, every anonymous one per client IP, so
    #: opening more sessions (sign-in, CSRF bootstrap) does not multiply the general budget.
    general_user: RateLimiter = field(
        default_factory=lambda: RateLimiter("general_user", 60, 300))
    general_ip: RateLimiter = field(
        default_factory=lambda: RateLimiter("general_ip", 60, 600))
    #: Browser crash reports (POST /client-errors): per client IP, and a process-wide cap that
    #: bounds the log volume a distributed flood can cause.
    client_errors: RateLimiter = field(
        default_factory=lambda: RateLimiter("client_errors", 60, 10))
    client_errors_global: RateLimiter = field(
        default_factory=lambda: RateLimiter("client_errors_global", 60, 300))

    def get(self, name: str) -> RateLimiter:
        if hasattr(self, name) and isinstance(getattr(self, name), RateLimiter):
            return getattr(self, name)
        return self.extra[name]


def default_rate_limits() -> RateLimits:
    return RateLimits(
        # 120 requests per minute per session (per IP before a session exists), health excluded;
        # plus 300 per account (signed in) or 600 per client IP (anonymous): see general_user.
        general=RateLimiter("general", 60, 120),
        # 5 failed sign-ins per (account, client IP) and 20 per IP per 15 minutes. Keying the
        # account limit by IP too means a stranger cannot lock the owner out by failing 5 times;
        # a high per-account cap still stops distributed guessing across many IPs.
        login_account=RateLimiter("login_account", FIFTEEN_MINUTES, 5, count_failures_only=True),
        login_account_global=RateLimiter("login_account_global", FIFTEEN_MINUTES, 100,
                                         count_failures_only=True),
        login_ip=RateLimiter("login_ip", FIFTEEN_MINUTES, 20, count_failures_only=True),
        # The CSRF bootstrap creates sessions: 30 per minute per IP.
        csrf=RateLimiter("csrf", 60, 30),
        # OTP brute force: 5 wrong codes per account per 15 minutes (the pending sign-in also
        # dies after 5 wrong codes, so a 6-digit code cannot be enumerated).
        mfa=RateLimiter("mfa", FIFTEEN_MINUTES, 5, count_failures_only=True),
        signup_ip=RateLimiter("signup_ip", 60 * 60, 10),
        # Verification / reset emails: 3 per address per hour (silently capped, no enumeration).
        # Per (address, client IP); the looser per-address cap bounds mail volume to one inbox
        # without letting one requester exhaust the owner's own requests.
        email_action=RateLimiter("email_action", 60 * 60, 3),
        email_action_global=RateLimiter("email_action_global", 60 * 60, 10),
        token_redeem_ip=RateLimiter("token_redeem_ip", FIFTEEN_MINUTES, 20, count_failures_only=True),
        payments=RateLimiter("payments", 60, 10),
        webhook_ip=RateLimiter("webhook_ip", 60, 300),
        extra={},
    )
