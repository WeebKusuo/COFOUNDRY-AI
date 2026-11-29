"""Reusable route-boundary field types (port of apps/server/src/http/schemas.ts and the zod
primitives the profile/brief routes use).

Each type is an ``Annotated`` pydantic type with a *before* validator so the exact zod semantics
and messages are kept: values are type-checked like ``z.number()`` / ``z.string()`` (no
coercion of ``"3"`` or ``true``), text is NFKC-normalised and trimmed before its length checks
(Section 03), skill aliases resolve to canonical ids, links follow the Section 23 rules.
Messages raised here surface verbatim as field errors (``ValueError`` -> ``value_error``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator

from ..shared import SKILL_IDS, check_https_url, normalize_text, resolve_skill_id
from ..shared._jscompat import MAX_SAFE_INTEGER, is_integer, is_js_number, js_trim, utf16_len


def js_typeof(value: Any) -> str:
    """The ``received`` word of zod's type errors."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _expected(kind: str, value: Any) -> ValueError:
    return ValueError(f"Invalid input: expected {kind}, received {js_typeof(value)}")


def _string(value: Any, max_len: int) -> str:
    if not isinstance(value, str):
        raise _expected("string", value)
    if utf16_len(value) > max_len:
        raise ValueError(f"Too big: expected string to have <={max_len} characters")
    return value


# ------------------------------------------------------------------ text
def text(minimum: int, maximum: int, label: str):
    """Plain text: NFKC-normalised and trimmed before length checks (Section 03)."""

    def validate(value: Any) -> str:
        out = normalize_text(_string(value, maximum * 4))
        n = utf16_len(out)  # zod counts String.length
        if n < minimum:
            raise ValueError(
                f"{label} is required." if minimum == 1
                else f"{label} needs at least {minimum} characters."
            )
        if n > maximum:
            raise ValueError(f"{label} can be at most {maximum} characters.")
        return out

    return Annotated[str, BeforeValidator(validate)]


# ------------------------------------------------------------------ skills / enums
def _skill_id(value: Any) -> str:
    sid = resolve_skill_id(_string(value, 40))
    if not sid:
        raise ValueError(f"Unknown skill. Choose one of: {', '.join(SKILL_IDS)}.")
    return sid


#: Canonical skill id or one of the fixed aliases; other free text is rejected.
SkillIdField = Annotated[str, BeforeValidator(_skill_id)]


def enum_of(values: Sequence[str], message: str):
    def validate(value: Any) -> str:
        if not isinstance(value, str) or value not in values:
            raise ValueError(message)
        return value

    return Annotated[str, BeforeValidator(validate)]


def distinct(label: str, key: Callable[[Any], Any] = lambda v: v):
    def validate(items: list[Any]) -> list[Any]:
        keys = [key(i) for i in items]
        if len(set(keys)) != len(keys):
            raise ValueError(f"Remove duplicate {label}.")
        return items

    return AfterValidator(validate)


def max_items(maximum: int, message: str | None = None):
    def validate(items: list[Any]) -> list[Any]:
        if len(items) > maximum:
            raise ValueError(message or f"Too big: expected array to have <={maximum} items")
        return items

    return AfterValidator(validate)


def min_items(minimum: int, message: str | None = None):
    def validate(items: list[Any]) -> list[Any]:
        if len(items) < minimum:
            raise ValueError(message or f"Too small: expected array to have >={minimum} items")
        return items

    return AfterValidator(validate)


# ------------------------------------------------------------------ numbers / booleans
def js_int(
    minimum: int | None = None,
    maximum: int | None = None,
    *,
    nullable: bool = False,
    type_message: str | None = None,
    int_message: str | None = None,
    min_message: str | None = None,
    max_message: str | None = None,
):
    """``z.number().int().min().max()`` (optionally ``.nullable()``): no string/bool coercion;
    ``2.0`` is an integer (JSON numbers are doubles in JS), ``2.5`` is not."""

    def validate(value: Any) -> int | None:
        if value is None and nullable:
            return None
        if not is_js_number(value):
            raise ValueError(type_message or str(_expected("number", value)))
        if not is_integer(value):
            raise ValueError(int_message or "Invalid input: expected int, received number")
        n = int(value)
        if minimum is not None and n < minimum:
            raise ValueError(min_message or f"Too small: expected number to be >={minimum}")
        if maximum is not None and n > maximum:
            raise ValueError(max_message or f"Too big: expected number to be <={maximum}")
        return n

    return Annotated[int | None, BeforeValidator(validate)] if nullable else Annotated[
        int, BeforeValidator(validate)
    ]


def int_range(minimum: int, maximum: int, unit: str, *, nullable: bool = False):
    """Whole number within a range, with one message for both bounds."""
    return js_int(
        minimum, maximum, nullable=nullable,
        type_message=f"Enter a whole number of {unit}.",
        int_message=f"Use whole {unit}.",
        min_message=f"Use {minimum}-{maximum} {unit}.",
        max_message=f"Use {minimum}-{maximum} {unit}.",
    )


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise _expected("boolean", value)
    return value


JsBool = Annotated[bool, BeforeValidator(_bool)]

#: ``z.number().int().min(0)`` — expectedRevision / expectedVersion.
Revision = js_int(0)

SAFE_INTEGER_MAX = MAX_SAFE_INTEGER


# ------------------------------------------------------------------ ids / links
def _object_id(value: Any) -> str:
    if not isinstance(value, str):
        raise _expected("string", value)
    import re

    if not re.fullmatch(r"[a-f0-9]{24}", value):
        raise ValueError("Must be a valid identifier.")
    return value


ObjectIdString = Annotated[str, BeforeValidator(_object_id)]
#: ``objectIdString.optional()``: absent is fine, an explicit null is not.
OptionalObjectId = Annotated[str | None, BeforeValidator(_object_id)]

URL_MESSAGES: dict[str, str] = {
    "too_long": "Links can be at most 2,048 characters.",
    "invalid": "Enter a full link starting with https://.",
    "not_https": "Links must start with https://.",
    "credentials": "Links cannot contain a username or password.",
    "fragment": "Remove the # part of the link.",
    "port": "Links cannot use a custom port.",
    "local_host": "Use a public website address.",
    "ip_literal": "Use a website name, not an IP address.",
}


def _https_url_or_null(value: Any) -> str | None:
    if value is None:
        return None
    trimmed = js_trim(_string(value, 2048 * 2))
    if trimmed == "":
        return None
    check = check_https_url(trimmed)
    if not check["ok"]:
        raise ValueError(URL_MESSAGES.get(check["reason"], "Invalid link."))  # type: ignore[typeddict-item]
    return check["url"]  # type: ignore[typeddict-item]


#: Section 23 URL rules; empty input means "no link".
HttpsUrlOrNull = Annotated[str | None, BeforeValidator(_https_url_or_null)]
