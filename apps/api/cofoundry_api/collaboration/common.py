"""Shared helpers of the collaboration services. Port of
``apps/server/src/collaboration/common.ts``."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from ..auth.models import UserRecord
from ..core.errors import AppError
from ..core.models import iso as _iso
from ..shared import UNAVAILABLE_NOTICE
from .records import TimelineRecord


def not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def invalid(message: str) -> AppError:
    return AppError("INVALID_STATE", message)


def forbidden(message: str) -> AppError:
    return AppError("FORBIDDEN", message)


def unavailable() -> AppError:
    return invalid(UNAVAILABLE_NOTICE)


def conflict(message: str) -> AppError:
    return AppError("VERSION_CONFLICT", message)


def participant_role(rec: Any, user: UserRecord) -> str | None:
    if rec.founder_user_id == user.id:
        return "founder"
    if rec.candidate_user_id == user.id:
        return "candidate"
    return None


def summary_of(user: UserRecord | None, fallback_id: str) -> dict[str, Any]:
    return {
        "userId": fallback_id,
        "displayName": user.display_name if user else "Former user",
        "demoAccount": bool(user and user.account_mode == "demo"),
    }


def timeline_view(t: Sequence[TimelineRecord]) -> list[dict[str, Any]]:
    return [{"at": _iso(e.at), "event": e.event, "actor": e.actor} for e in t]


iso = _iso


def both_active(a: UserRecord | None, b: UserRecord | None) -> bool:
    """Both accounts must be active for any new interaction (Sections 11, 21)."""
    return a is not None and b is not None and a.status == "active" and b.status == "active"


class ReportSafetyPort(Protocol):
    """Open correction cases on an interview report (implemented by the safety service)."""

    async def open_corrections(self, interview_id: str) -> int: ...


class _NoReportSafety:
    async def open_corrections(self, interview_id: str) -> int:  # noqa: ARG002
        return 0


NO_REPORT_SAFETY: ReportSafetyPort = _NoReportSafety()
