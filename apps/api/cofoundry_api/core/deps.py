"""FastAPI dependencies: container access, current user, server-side RBAC and ownership rules.

``require_role`` is the ONLY way routes check roles. For moderator/admin roles it also enforces
MFA when ``MFA_REQUIRED_FOR_PRIVILEGED`` is on: the session must have passed TOTP.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request

from ..auth.models import PRIVILEGED_ROLES, ResolvedSession, SessionRecord, UserRecord
from .errors import AppError

if TYPE_CHECKING:
    from ..container import Container


def get_container(request: Request) -> Container:
    return request.app.state.container


Ctr = Annotated["Container", Depends(get_container)]


def get_resolved(request: Request) -> ResolvedSession | None:
    return getattr(request.state, "auth", None)


def require_user(request: Request) -> UserRecord:
    resolved = get_resolved(request)
    if resolved is None or resolved.user is None:
        raise AppError("UNAUTHENTICATED", "Sign in to continue.")
    return resolved.user


def require_session(request: Request) -> SessionRecord:
    resolved = get_resolved(request)
    if resolved is None:
        raise AppError("UNAUTHENTICATED", "Sign in to continue.")
    return resolved.session


CurrentUser = Annotated[UserRecord, Depends(require_user)]
CurrentSession = Annotated[SessionRecord, Depends(require_session)]


def require_role(*roles: str):
    """Server-side RBAC: the user must hold at least one of ``roles``."""

    def dependency(request: Request) -> UserRecord:
        user = require_user(request)
        if not any(r in user.roles for r in roles):
            raise AppError("FORBIDDEN", "Your account does not have access to this area.")
        container = get_container(request)
        if (
            container.settings.mfa_required_for_privileged
            and all(r in PRIVILEGED_ROLES for r in roles)
        ):
            session = require_session(request)
            if not session.mfa_verified:
                raise AppError(
                    "MFA_REQUIRED",
                    "Turn on two-step verification and sign in with it to use this area.",
                )
        return user

    return Depends(dependency)


def assert_owned_by(owner_user_id: str | None, user: UserRecord) -> None:
    """Unrelated resources are NOT_FOUND so their existence is never confirmed (anti-IDOR)."""
    if not owner_user_id or owner_user_id != user.id:
        raise AppError("NOT_FOUND", "The requested resource was not found.")


def assert_allowed(allowed: bool, message: str = "This action is not allowed.") -> None:
    if not allowed:
        raise AppError("FORBIDDEN", message)


def client_ip_of(request: Request) -> str:
    return getattr(request.state, "client_ip", None) or "unknown"


def user_agent_of(request: Request) -> str | None:
    ua = request.headers.get("user-agent")
    return ua[:200] if ua else None


def _pending_cookies(request: Request) -> list[str]:
    # The guard middleware appends these to the response (scope state is shared with it).
    return request.scope.setdefault("state", {}).setdefault("set_cookies", [])


def set_session_cookie(request: Request, token: str, max_age: int) -> None:
    from .http import serialize_cookie

    _pending_cookies(request).append(
        serialize_cookie(get_container(request).cookies, token, max_age)
    )


def clear_session_cookie(request: Request) -> None:
    from .http import serialize_cookie

    _pending_cookies(request).append(serialize_cookie(get_container(request).cookies, "", 0))
