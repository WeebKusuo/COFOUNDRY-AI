"""Stable error codes and the only exception type route code raises for expected failures.

Port of apps/server/src/http/errors.ts and the ERROR_CODES/ERROR_STATUS contract in
packages/shared/src/api.ts. Anything else reaching the error handler becomes a generic
500 INTERNAL_ERROR with no internals exposed. New codes added by the FastAPI migration are
mirrored in packages/shared/src/api.ts so the web client recognises them.
"""

from __future__ import annotations

from typing import Literal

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
    # --- added with the FastAPI migration ---
    "MFA_REQUIRED",
    "EMAIL_NOT_VERIFIED",
    "INSUFFICIENT_BALANCE",
    "SUBSCRIPTION_REQUIRED",
]

ERROR_STATUS: dict[str, int] = {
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

FieldErrors = dict[str, list[str]]


class AppError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        field_errors: FieldErrors | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = ERROR_STATUS[code]
        self.field_errors = field_errors
        self.headers = headers
        #: Name of the rate limiter that refused the request (RATE_LIMITED from RateLimiter.hit).
        self.limiter: str | None = None


def bad_request(message: str = "The request could not be processed.") -> AppError:
    return AppError("BAD_REQUEST", message)


def not_found(message: str = "The requested resource was not found.") -> AppError:
    return AppError("NOT_FOUND", message)


def forbidden(message: str = "You are not allowed to perform this action.") -> AppError:
    return AppError("FORBIDDEN", message)


def unauthenticated(message: str = "Sign in to continue.") -> AppError:
    return AppError("UNAUTHENTICATED", message)


def validation(field_errors: FieldErrors, message: str = "Some fields are invalid.") -> AppError:
    return AppError("VALIDATION_FAILED", message, field_errors=field_errors)


def invalid_state(message: str) -> AppError:
    return AppError("INVALID_STATE", message)


def service_unavailable(message: str = "This service is temporarily unavailable.") -> AppError:
    return AppError("SERVICE_UNAVAILABLE", message)
