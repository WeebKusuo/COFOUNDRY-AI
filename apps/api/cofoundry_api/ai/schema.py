"""Pydantic building blocks with zod's acceptance rules (used by the AI and speech schemas).

The TypeScript backend validated provider output with zod v4 (``z.strictObject``,
``z.string().trim().min().max()``, ``z.number().int()``...). These types reproduce exactly
those rules so the same output is accepted or rejected:

* ``StrictModel``: unknown keys are rejected (``z.strictObject``); every field is required —
  nullable fields must be present (``.nullable()`` is not ``.optional()``).
* ``js_str(min, max, trim)``: only real strings (no coercion); ``trim`` applies JS
  ``String.prototype.trim`` BEFORE the length checks and the trimmed value is the output;
  lengths are UTF-16 code units.
* ``js_num(...)``/``js_int(...)``: finite JSON numbers only (``bool`` is not a number); ``int``
  means a safe integer (``2.0`` is accepted, like JS ``2``) and is returned as ``int``.
* ``js_enum(values)``: exact string match; ``StrictBool``: real booleans only.

Validated data is used as plain dicts: ``validate_output(schema, raw)`` returns
``schema.model_validate(raw).model_dump()`` (field names are the wire names).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainValidator,
    StrictBool,
    TypeAdapter,
)

from ._js import is_js_number, is_safe_integer, js_trim, utf16_len

__all__ = [
    "StrictModel",
    "StrictBool",
    "js_str",
    "js_num",
    "js_int",
    "js_enum",
    "js_literal",
    "js_list",
    "validate_output",
    "OutputSchema",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())


def js_str(min_len: int | None = None, max_len: int | None = None, *, trim: bool = False) -> Any:
    def check(v: Any) -> str:
        if not isinstance(v, str):
            raise ValueError("expected string")
        s = js_trim(v) if trim else v
        n = utf16_len(s)
        if min_len is not None and n < min_len:
            raise ValueError(f"too_small: at least {min_len} characters")
        if max_len is not None and n > max_len:
            raise ValueError(f"too_big: at most {max_len} characters")
        return s

    return Annotated[str, PlainValidator(check)]


def js_num(min_value: float | None = None, max_value: float | None = None) -> Any:
    def check(v: Any) -> int | float:
        if not is_js_number(v):
            raise ValueError("expected number")
        if min_value is not None and v < min_value:
            raise ValueError(f"too_small: >= {min_value}")
        if max_value is not None and v > max_value:
            raise ValueError(f"too_big: <= {max_value}")
        return v

    return Annotated[float, PlainValidator(check)]


def js_int(min_value: int | None = None, max_value: int | None = None) -> Any:
    def check(v: Any) -> int:
        if not is_js_number(v):
            raise ValueError("expected number")
        if not is_safe_integer(v):
            raise ValueError("expected int")
        if min_value is not None and v < min_value:
            raise ValueError(f"too_small: >= {min_value}")
        if max_value is not None and v > max_value:
            raise ValueError(f"too_big: <= {max_value}")
        return int(v)

    return Annotated[int, PlainValidator(check)]


def js_enum(values: Iterable[str]) -> Any:
    allowed = frozenset(values)

    def check(v: Any) -> str:
        if not isinstance(v, str) or v not in allowed:
            raise ValueError("invalid_value")
        return v

    return Annotated[str, PlainValidator(check)]


def js_literal(*values: Any) -> Any:
    """``z.union([z.literal(a), z.literal(b), ...])`` over numbers/strings/None (``===``)."""

    def matches(v: Any, lit: Any) -> bool:
        if lit is None:
            return v is None
        if isinstance(lit, bool) or isinstance(v, bool):
            return v is lit
        if isinstance(lit, (int, float)):
            return is_js_number(v) and v == lit
        return type(v) is type(lit) and v == lit

    def check(v: Any) -> Any:
        for lit in values:
            if matches(v, lit):
                return int(v) if isinstance(lit, int) and v is not None else v
        raise ValueError("invalid_union")

    return Annotated[Any, PlainValidator(check)]


def js_list(item: Any, *, min_len: int | None = None, max_len: int | None = None) -> Any:
    """``z.array(item).min().max()``: only real lists."""

    def check(v: Any) -> Any:
        if not isinstance(v, list):
            raise ValueError("expected array")
        return v

    return Annotated[list[item], BeforeValidator(check), Field(min_length=min_len, max_length=max_len)]


#: A pydantic model class or a TypeAdapter.
OutputSchema = Any


def validate_output(schema: OutputSchema, raw: Any) -> Any:
    """Validate ``raw`` and return plain data (raises ``pydantic.ValidationError``)."""
    if isinstance(schema, TypeAdapter):
        return schema.dump_python(schema.validate_python(raw), by_alias=True)
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        return schema.model_validate(raw).model_dump(by_alias=True)
    raise TypeError("output_schema must be a pydantic model class or TypeAdapter")
