"""Canonical JSON (port of apps/server/src/lib/canonical-json.ts).

Lexicographically sorted object keys and arrays in order. JavaScript omits ``undefined``
members but keeps ``null`` ones; Python has no ``undefined``, so callers pass ``UNDEFINED`` (or
simply leave the key out) for members that must be omitted, and ``None`` for null. Output must be
byte-identical to the TypeScript implementation because stored hashes (sprint terms,
idempotency bodies) were computed with it.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime
from typing import Any

from .models import iso


class _Undefined:
    __slots__ = ()

    def __repr__(self) -> str:
        return "UNDEFINED"


UNDEFINED: Any = _Undefined()


def _js_number(v: int | float) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if math.isnan(v) or math.isinf(v):
        return "null"  # JSON.stringify(NaN) === 'null'
    if v.is_integer() and abs(v) < 1e21:
        return str(int(v))
    r = repr(v)
    # JS uses e+N / e-N without zero padding: 1e+21, 1.5e-7
    if "e" in r:
        mant, exp = r.split("e")
        sign = "-" if exp.startswith("-") else "+"
        return f"{mant}e{sign}{int(exp.lstrip('+-'))}"
    return r


def _js_string(s: str) -> str:
    # json.dumps(ensure_ascii=False) matches JSON.stringify for well-formed strings: it escapes
    # '"', '\\', \b \f \n \r \t and other C0 controls as \u00XX (lowercase hex).
    return json.dumps(s, ensure_ascii=False)


def canonical_json(value: Any) -> str:
    if value is None or value is UNDEFINED:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _js_number(value)
    if isinstance(value, str):
        return _js_string(value)
    if isinstance(value, datetime):
        return _js_string(iso(value) or "")
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(
            "null" if v is UNDEFINED else canonical_json(v) for v in value
        ) + "]"
    if isinstance(value, dict):
        items = sorted(
            ((str(k), v) for k, v in value.items() if v is not UNDEFINED),
            key=lambda kv: kv[0].encode("utf-16-be"),  # JS compares UTF-16 code units
        )
        return "{" + ",".join(f"{_js_string(k)}:{canonical_json(v)}" for k, v in items) + "}"
    if hasattr(value, "model_dump"):
        return canonical_json(value.model_dump(by_alias=True, mode="json"))
    raise TypeError(f"cannot canonicalise {type(value).__name__}")


def sha256_hex(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()
