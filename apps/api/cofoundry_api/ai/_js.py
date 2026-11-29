"""JavaScript-semantics helpers used by the AI, speech and coding ports.

The TypeScript implementation relies on ``String.prototype.trim``, ``\\s`` (ECMAScript
whitespace), UTF-16 ``length``/``slice``, ``JSON.stringify`` and ``JSON.parse``. These helpers
reproduce exactly those semantics so validation limits and similarity scores are identical.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

#: ECMAScript WhiteSpace + LineTerminator code points (``\s`` and ``String.prototype.trim``).
JS_WHITESPACE = (
    "\t\n\v\f\r   "
    + "".join(chr(c) for c in range(0x2000, 0x200B))
    + "    　﻿"
)
#: Body of a regex character class matching JS ``\s``.
JS_WS_CLASS = "".join(re.escape(c) for c in JS_WHITESPACE)
JS_WS_RUN = re.compile(f"[{JS_WS_CLASS}]+")

MAX_SAFE_INTEGER = 2**53 - 1


def js_trim(value: str) -> str:
    """``String.prototype.trim``."""
    return value.strip(JS_WHITESPACE)


def js_split_ws(value: str) -> list[str]:
    """``value.split(/\\s+/)``."""
    return JS_WS_RUN.split(value)


def utf16_len(value: str) -> int:
    """``String.prototype.length`` (UTF-16 code units)."""
    return len(value) + sum(1 for ch in value if ord(ch) > 0xFFFF)


def utf16_slice(value: str, end: int) -> str:
    """``value.slice(0, end)`` in UTF-16 code units."""
    if end <= 0:
        return ""
    if utf16_len(value) <= end:
        return value
    units = value.encode("utf-16-le", "surrogatepass")[: 2 * end]
    return units.decode("utf-16-le", "surrogatepass")


def is_js_number(value: Any) -> bool:
    """A finite JSON/JS number (``bool`` is not a number in JS)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def is_safe_integer(value: Any) -> bool:
    """``Number.isSafeInteger`` for JSON values (``2.0`` counts, like JS ``2``)."""
    if not is_js_number(value):
        return False
    if isinstance(value, int):
        return abs(value) <= MAX_SAFE_INTEGER
    return float(value).is_integer() and abs(value) <= MAX_SAFE_INTEGER


def js_round(x: float) -> int:
    """``Math.round`` (half rounds up, towards +infinity)."""
    return math.floor(x + 0.5)


# --- JSON ----------------------------------------------------------------------------------


def _js_number(v: int | float) -> str:
    if isinstance(v, int):
        return str(v)
    if math.isnan(v) or math.isinf(v):
        return "null"
    if v.is_integer() and abs(v) < 1e21:
        return str(int(v))
    r = repr(v)
    if "e" in r:
        mant, exp = r.split("e")
        sign = "-" if exp.startswith("-") else "+"
        return f"{mant}e{sign}{int(exp.lstrip('+-'))}"
    return r


_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _js_string(s: str) -> str:
    out = json.dumps(s, ensure_ascii=False)
    # JSON.stringify escapes lone surrogates (well-formed JSON.stringify).
    return _LONE_SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", out)


def js_stringify(value: Any) -> str:
    """``JSON.stringify(value)`` for JSON-like data (dict insertion order, JS number format)."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _js_number(value)
    if isinstance(value, str):
        return _js_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(js_stringify(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{_js_string(str(k))}:{js_stringify(v)}" for k, v in value.items()) + "}"
    if hasattr(value, "model_dump"):
        return js_stringify(value.model_dump(by_alias=True, mode="json"))
    raise TypeError(f"cannot serialise {type(value).__name__}")


def _reject_constant(name: str) -> Any:
    raise ValueError(f"invalid JSON constant {name}")


def js_parse(text: str) -> Any:
    """``JSON.parse``: like ``json.loads`` but NaN/Infinity are rejected, as in JS."""
    return json.loads(text, parse_constant=_reject_constant)


def json_clone(value: Any) -> Any:
    """Deep copy of JSON-like data (``structuredClone`` of plain objects)."""
    if isinstance(value, dict):
        return {k: json_clone(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_clone(v) for v in value]
    return value
