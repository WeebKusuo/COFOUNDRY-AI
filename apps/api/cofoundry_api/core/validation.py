"""Route-boundary validation (port of apps/server/src/http/validation.ts).

FastAPI/pydantic validation errors become ``422 VALIDATION_FAILED`` with per-field messages
keyed by dot paths (``body.email``, ``query.limit``, ``params.id``) exactly like the zod
mapping; unknown fields report ``Unknown field.``. Malformed JSON is ``400 BAD_REQUEST``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import Path, Query
from pydantic import ValidationError

from .errors import AppError, FieldErrors

_PART = {"body": "body", "query": "query", "path": "params", "header": "headers"}

_MESSAGES = {
    "missing": "Required.",
    "extra_forbidden": "Unknown field.",
    "string_type": "Expected a string.",
    "int_type": "Expected a whole number.",
    "int_parsing": "Use a whole number.",
    "int_from_float": "Use a whole number.",
    "bool_type": "Expected true or false.",
    "bool_parsing": "Expected true or false.",
    "list_type": "Expected a list.",
    "dict_type": "Expected an object.",
    "model_type": "Expected an object.",
    "model_attributes_type": "Expected an object.",
    "datetime_type": "Expected a date-time.",
    "datetime_parsing": "Expected an ISO 8601 date-time.",
    "datetime_from_date_parsing": "Expected an ISO 8601 date-time.",
    "uuid_parsing": "Must be a UUID.",
    "uuid_type": "Must be a UUID.",
}


def _message(err: dict[str, Any]) -> str:
    t = err.get("type", "")
    ctx = err.get("ctx") or {}
    if t in _MESSAGES:
        return _MESSAGES[t]
    if t == "string_too_short":
        return f"Use at least {ctx.get('min_length')} characters."
    if t == "string_too_long":
        return f"Use at most {ctx.get('max_length')} characters."
    if t == "too_short":
        return f"Add at least {ctx.get('min_length')} items."
    if t == "too_long":
        return f"Use at most {ctx.get('max_length')} items."
    if t in ("greater_than_equal", "greater_than"):
        return f"Must be at least {ctx.get('ge', ctx.get('gt'))}."
    if t in ("less_than_equal", "less_than"):
        return f"Use at most {ctx.get('le', ctx.get('lt'))}."
    if t == "literal_error" or t == "enum":
        return f"Expected one of: {ctx.get('expected')}."
    if t == "value_error":
        msg = str(ctx.get("error") or err.get("msg", "Invalid value."))
        return msg.removeprefix("Value error, ")
    if t == "string_pattern_mismatch":
        return "Has an invalid format."
    if t == "assertion_error":
        return str(err.get("msg", "Invalid value.")).removeprefix("Assertion failed, ")
    return str(err.get("msg", "Invalid value.")).removeprefix("Value error, ")


def errors_to_field_errors(errors: Sequence[dict[str, Any]], prefix: str | None = None) -> FieldErrors:
    out: FieldErrors = {}
    for err in errors:
        loc = [str(p) for p in err.get("loc", ())]
        if loc and loc[0] in _PART and prefix is None:
            loc[0] = _PART[loc[0]]
        elif prefix:
            loc = [prefix, *loc]
        # pydantic reports discriminated/union branches as extra loc segments: drop tagged ones
        loc = [p for p in loc if not p.startswith("function-") and p not in ("json-or-python",)]
        path = ".".join(loc) or (prefix or "_")
        out.setdefault(path, []).append(_message(err))
    return out


def is_json_decode_error(errors: Sequence[dict[str, Any]]) -> bool:
    return any(e.get("type") == "json_invalid" for e in errors)


def validate_model(model: type, value: Any, prefix: str = "body") -> Any:
    """Validates ``value`` against ``model`` and raises 422 with prefixed field errors."""
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        raise AppError(
            "VALIDATION_FAILED",
            "Some fields are invalid.",
            field_errors=errors_to_field_errors(exc.errors(), prefix),
        ) from None


ObjectIdPath = Annotated[str, Path(pattern=r"^[a-f0-9]{24}$")]
CursorQuery = Annotated[str | None, Query(max_length=200)]

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def is_uuid(value: str | None) -> bool:
    if not value or not _UUID_RE.match(value):
        return False
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False
