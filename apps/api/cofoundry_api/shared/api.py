"""API envelope contract (Section 17). Every response carries a requestId.

Port of ``packages/shared/src/api.ts``. The generic envelopes ``ApiSuccess<T>`` / ``ApiList<T>``
and ``HealthData`` are response models and are left to the module authors; only the error body
(needed by ``is_api_error_body``) is ported as a ``TypedDict``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final, Literal, NotRequired, TypedDict, TypeGuard

__all__ = [
    "ERROR_CODES",
    "ErrorCode",
    "ERROR_STATUS",
    "FieldErrors",
    "ApiErrorDetail",
    "ApiErrorBody",
    "is_error_code",
    "is_api_error_body",
    "CLIENT_ERRORS_PATH",
    "CLIENT_ERROR_KINDS",
    "ClientErrorKind",
    "CLIENT_ERROR_LIMITS",
]

ERROR_CODES: Final = (
    "BAD_REQUEST",
    "UNAUTHENTICATED",
    "FORBIDDEN",
    "CSRF_INVALID",
    "NOT_FOUND",
    "INVALID_STATE",
    "VERSION_CONFLICT",
    "STALE_RECOMMENDATION",
    "DUPLICATE_PAIR",
    "GATE_CHANGED",
    "EXPIRED",
    "QUESTION_CLOSED",
    "IDEMPOTENCY_CONFLICT",
    "BODY_TOO_LARGE",
    "VALIDATION_FAILED",
    "NO_SKILL_GAP",
    "RATE_LIMITED",
    "INTERNAL_ERROR",
    "UPSTREAM_FAILED",
    "SERVICE_UNAVAILABLE",
    "CAPACITY_LIMIT",
    "RESUME_REQUIRED",
    "PREPARATION_REQUIRED",
    "ACTIVE_ELSEWHERE",
    # Added with the FastAPI backend (accounts, payments, plans).
    "MFA_REQUIRED",
    "EMAIL_NOT_VERIFIED",
    "INSUFFICIENT_BALANCE",
    "SUBSCRIPTION_REQUIRED",
)

ErrorCode = Literal[
    "BAD_REQUEST",
    "UNAUTHENTICATED",
    "FORBIDDEN",
    "CSRF_INVALID",
    "NOT_FOUND",
    "INVALID_STATE",
    "VERSION_CONFLICT",
    "STALE_RECOMMENDATION",
    "DUPLICATE_PAIR",
    "GATE_CHANGED",
    "EXPIRED",
    "QUESTION_CLOSED",
    "IDEMPOTENCY_CONFLICT",
    "BODY_TOO_LARGE",
    "VALIDATION_FAILED",
    "NO_SKILL_GAP",
    "RATE_LIMITED",
    "INTERNAL_ERROR",
    "UPSTREAM_FAILED",
    "SERVICE_UNAVAILABLE",
    "CAPACITY_LIMIT",
    "RESUME_REQUIRED",
    "PREPARATION_REQUIRED",
    "ACTIVE_ELSEWHERE",
    "MFA_REQUIRED",
    "EMAIL_NOT_VERIFIED",
    "INSUFFICIENT_BALANCE",
    "SUBSCRIPTION_REQUIRED",
]

# Canonical HTTP status for each stable error code.
ERROR_STATUS: Final[Mapping[ErrorCode, int]] = MappingProxyType(
    {
        "BAD_REQUEST": 400,
        "UNAUTHENTICATED": 401,
        "FORBIDDEN": 403,
        "CSRF_INVALID": 403,
        "NOT_FOUND": 404,
        "INVALID_STATE": 409,
        "VERSION_CONFLICT": 409,
        "STALE_RECOMMENDATION": 409,
        "DUPLICATE_PAIR": 409,
        "GATE_CHANGED": 409,
        "EXPIRED": 409,
        "QUESTION_CLOSED": 409,
        "IDEMPOTENCY_CONFLICT": 409,
        "BODY_TOO_LARGE": 413,
        "VALIDATION_FAILED": 422,
        "NO_SKILL_GAP": 422,
        "RATE_LIMITED": 429,
        "INTERNAL_ERROR": 500,
        "UPSTREAM_FAILED": 502,
        "SERVICE_UNAVAILABLE": 503,
        "CAPACITY_LIMIT": 503,
        "RESUME_REQUIRED": 409,
        "PREPARATION_REQUIRED": 409,
        "ACTIVE_ELSEWHERE": 409,
        "MFA_REQUIRED": 403,
        "EMAIL_NOT_VERIFIED": 403,
        "INSUFFICIENT_BALANCE": 409,
        "SUBSCRIPTION_REQUIRED": 402,
    }
)

#: Field path (dot notation) -> human-readable messages.
FieldErrors = dict[str, list[str]]


class ApiErrorDetail(TypedDict):
    code: ErrorCode
    message: str
    fieldErrors: NotRequired[FieldErrors]


class ApiErrorBody(TypedDict):
    error: ApiErrorDetail
    requestId: str


def is_error_code(value: Any) -> TypeGuard[ErrorCode]:
    """``isErrorCode``: a string that is one of the stable error codes."""
    return isinstance(value, str) and value in ERROR_CODES


def is_api_error_body(value: Any) -> TypeGuard[ApiErrorBody]:
    """``isApiErrorBody``: ``{error: {code: ErrorCode, message: string}}`` (requestId not checked).

    JS objects correspond to mappings here; lists (JS arrays) never qualify because they have
    no ``error`` property.
    """
    if not isinstance(value, Mapping):
        return False
    err = value.get("error")
    if not isinstance(err, Mapping):
        return False
    return is_error_code(err.get("code")) and isinstance(err.get("message"), str)


# POST /api/v1/client-errors (contract C5): browser crash reports. Public and CSRF-exempt, JSON
# only, at most ``bodyMaxBytes``; unknown fields and over-long values are refused with 422.
# The route (``core/client_errors.py``) enforces these limits; a parity test keeps them equal.
CLIENT_ERRORS_PATH: Final = "/client-errors"
CLIENT_ERROR_KINDS: Final = ("error", "unhandledrejection", "react", "resource")
ClientErrorKind = Literal["error", "unhandledrejection", "react", "resource"]
# Field limits of a ClientErrorReport (characters), and the request body cap (bytes).
CLIENT_ERROR_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "messageMax": 500,
        "routeMax": 200,
        "stackMax": 4000,
        "buildIdMax": 64,
        "bodyMaxBytes": 8192,
    }
)
