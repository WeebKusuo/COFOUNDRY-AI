"""Visible lockouts and the one re-authentication budget per account.

``hit_limiter`` is ``limiter.hit`` that makes lockouts visible (counted, first refusal per window
audited). ``reauth_ticket`` is the single failures-only budget every password re-check inside a
signed-in session draws from — password change, payout details, withdrawals, two-step
verification on/off: ``login_account`` keyed ``acct:<email>`` (5 failures per 15 minutes per
account), refunded by the caller on success. A stolen session therefore cannot use any of
these routes as a faster password oracle than the others.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from ..core.deps import client_ip_of
from ..core.errors import AppError
from ..core.http import ip_key
from ..core.ratelimit import Ticket

#: A refusal by these limiters means guessing from many networks at one account.
CRITICAL_LIMITERS = frozenset({"login_account_global"})
REAUTH_LIMITER = "login_account"


async def hit_limiter(c: Any, name: str, key: str, *, action: str, target_type: str,
                      target_id: str, ip: str, context: str | None = None) -> Ticket:
    """``limiter.hit`` that makes lockouts visible: every refusal is counted
    (``security.rate_limited.<name>``) and the FIRST refusal per window and key is audited and
    logged at warning (critical for the per-address sign-in cap). Only the first is written, so
    a flood of refused requests cannot flood the audit trail."""
    limiter = c.limits.get(name)
    try:
        return limiter.hit(key)
    except AppError as err:
        if err.code != "RATE_LIMITED":
            raise
        c.metrics.count(f"security.rate_limited.{name}")
        if limiter.peek(key) == limiter.limit + 1:
            meta: dict[str, str | int] = {"limiter": name, "ipKey": ip, "limit": limiter.limit}
            if context:
                meta["context"] = context
            await c.audit.record(  # the actor is unknown: whoever is guessing
                actor_id=None, action=action, target_type=target_type, target_id=target_id,
                metadata=meta, level="critical" if name in CRITICAL_LIMITERS else "warning",
            )
        raise


def wrong_password(err: AppError, field: str = "body.password") -> bool:
    """The refusal is the password re-check itself (what the budget counts)."""
    return err.code == "VALIDATION_FAILED" and field in (err.field_errors or {})


async def reauth_ticket(c: Any, request: Request, user: Any, context: str) -> Ticket:
    """One failure from the account's re-authentication budget; ``refund()`` it on success."""
    return await hit_limiter(c, REAUTH_LIMITER, f"acct:{user.email_lower}",
                             action="auth.login_locked", target_type="user", target_id=user.id,
                             ip=ip_key(client_ip_of(request))[:48], context=context)
