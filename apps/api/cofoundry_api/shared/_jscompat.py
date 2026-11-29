"""Internal helpers that reproduce JavaScript built-in semantics exactly.

Not part of the TypeScript package: these exist so the ported helpers in this package behave
byte-for-byte like ``packages/shared/src/*.ts`` running on V8. Everything here is private to
``cofoundry_api.shared``; module authors should use the public helpers instead.

Covered differences between JavaScript and Python:

* ``Math.round`` rounds .5 toward +infinity; Python's ``round`` is banker's rounding.
* ``Number.prototype.toFixed`` rounds the exact binary value half away from zero; Python's
  ``format(x, ".2f")`` rounds half to even.
* ``String(number)`` / template-literal number formatting (``1e+21``, ``5`` for ``5.0``).
* ``toLocaleString('en-IN')`` (Indian digit grouping, ICU half-expand rounding).
* ``String.prototype.trim`` and RegExp ``\\s`` use the ECMAScript WhiteSpace + LineTerminator set,
  which differs from ``str.strip()`` / Python ``\\s`` (e.g. U+FEFF vs U+001C-U+001F, U+0085).
* ``String.prototype.length`` / ``slice`` count UTF-16 code units, not code points.
* RegExp ``\\b``, ``\\d``, ``\\w`` are ASCII-only (without the ``u`` flag), ``$`` without ``m``
  matches only at the very end (Python ``$`` also matches before a trailing newline), and the
  ``m`` flag treats CR, LF, U+2028 and U+2029 as line terminators (Python: LF only).
* ``Number.isInteger`` / ``Number.isSafeInteger`` (``True`` is not a number in JS).
* ``Date.parse`` for the ISO-8601 forms V8 accepts.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

# --- Whitespace -----------------------------------------------------------------------------

#: ECMAScript WhiteSpace + LineTerminator code points (the set matched by ``\s`` and removed by
#: ``String.prototype.trim``).
JS_WHITESPACE_CHARS = (
    "\t\n\v\f\r \xa0\u1680"
    + "".join(chr(c) for c in range(0x2000, 0x200B))
    + "\u2028\u2029\u202f\u205f\u3000\ufeff"
)
#: The same set as the body of a regex character class.
JS_WS_CLASS = r"\t\n\x0b\x0c\r \xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_JS_LINE_TERMINATORS = r"\n\r\u2028\u2029"


def js_trim(value: str) -> str:
    """``String.prototype.trim``."""
    return value.strip(JS_WHITESPACE_CHARS)


# --- UTF-16 ---------------------------------------------------------------------------------


def utf16_len(value: str) -> int:
    """``String.prototype.length``: UTF-16 code units (astral code points count 2)."""
    return len(value) + sum(1 for ch in value if ord(ch) > 0xFFFF)


def utf16_slice(value: str, end: int) -> str:
    """``value.slice(0, end)`` in UTF-16 code units; may leave a lone high surrogate like JS."""
    if utf16_len(value) <= end:
        return value
    units = value.encode("utf-16-le", "surrogatepass")[: 2 * end]
    return units.decode("utf-16-le", "surrogatepass")


# --- Numbers --------------------------------------------------------------------------------

MAX_SAFE_INTEGER = 2**53 - 1


def is_js_number(value: Any) -> bool:
    """``typeof value === 'number'`` (bool is not a number in JS)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_integer(value: Any) -> bool:
    """``Number.isInteger``."""
    if not is_js_number(value):
        return False
    if isinstance(value, int):
        return True
    return math.isfinite(value) and value.is_integer()


def is_safe_integer(value: Any) -> bool:
    """``Number.isSafeInteger``."""
    return is_integer(value) and abs(value) <= MAX_SAFE_INTEGER


def js_round(x: float) -> float:
    """``Math.round``: nearest integer, ties toward +infinity (``-2.5 -> -2``, ``2.5 -> 3``).

    Returns an ``int`` for finite input (the value is integral anyway) and ``x`` unchanged for
    NaN / +-Infinity. ``x + 0.5`` is deliberately not used: it misrounds 0.49999999999999994.
    """
    if isinstance(x, int):
        return x
    if not math.isfinite(x):
        return x
    floor = math.floor(x)
    return floor + 1 if x - floor >= 0.5 else floor


def _shortest_digits(x: float) -> tuple[str, int]:
    """Shortest round-trip digits and exponent n with ``x == 0.<digits> * 10**n`` (x > 0)."""
    _, digit_tuple, exponent = Decimal(repr(x)).as_tuple()
    all_digits = "".join(map(str, digit_tuple))
    text = all_digits.rstrip("0")
    n = int(exponent) + len(all_digits)
    return text, n


def js_number_to_string(x: Any) -> str:
    """``String(x)`` for numbers (``Number.prototype.toString()``), as used in template literals."""
    if isinstance(x, bool):
        return "true" if x else "false"
    if not is_js_number(x):
        return str(x)
    x = float(x)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    if x < 0:
        return "-" + js_number_to_string(-x)
    digits, n = _shortest_digits(x)
    k = len(digits)
    if k <= n <= 21:
        return digits + "0" * (n - k)
    if 0 < n <= 21:
        return digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return "0." + "0" * (-n) + digits
    e = n - 1
    exp = ("+" if e >= 0 else "-") + str(abs(e))
    if k == 1:
        return f"{digits}e{exp}"
    return f"{digits[0]}.{digits[1:]}e{exp}"


def js_to_fixed(x: float, fraction_digits: int) -> str:
    """``Number.prototype.toFixed``: exact binary value, ties rounded away from zero."""
    x = float(x)
    if math.isnan(x):
        return "NaN"
    if abs(x) >= 1e21:
        return js_number_to_string(x)
    negative = x < 0  # -0 is not < 0, so -0 formats as "0.00" like JS
    quantum = Decimal(1).scaleb(-fraction_digits)
    text = format(Decimal(abs(x)).quantize(quantum, rounding=ROUND_HALF_UP), "f")
    return ("-" if negative else "") + text


def _group_en_in(integer_digits: str) -> str:
    """Indian digit grouping: last three digits, then groups of two (1,23,45,678)."""
    if len(integer_digits) <= 3:
        return integer_digits
    head, tail = integer_digits[:-3], integer_digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def format_en_in(x: float, minimum_fraction_digits: int = 0, maximum_fraction_digits: int = 3) -> str:
    """``x.toLocaleString('en-IN', {minimumFractionDigits, maximumFractionDigits})``.

    ICU formats the shortest round-trip decimal of the double and rounds it half away from zero
    ("halfExpand", the Intl default), so ``12.345 -> "12.35"`` even though the binary value is
    slightly below 12.345. Negative zero keeps its sign, as in Intl (``"-0"``).
    """
    if isinstance(x, bool):
        raise TypeError("expected a number")
    xf = float(x)
    if math.isnan(xf):
        return "NaN"
    negative = xf < 0 or (xf == 0 and math.copysign(1.0, xf) < 0)
    if math.isinf(xf):
        return ("-" if negative else "") + "∞"
    value = Decimal(repr(abs(xf)))
    quantum = Decimal(1).scaleb(-maximum_fraction_digits)
    text = format(value.quantize(quantum, rounding=ROUND_HALF_UP), "f")
    integer, _, fraction = text.partition(".")
    fraction = fraction.rstrip("0")
    if len(fraction) < minimum_fraction_digits:
        fraction = fraction + "0" * (minimum_fraction_digits - len(fraction))
    out = _group_en_in(integer)
    if fraction:
        out += "." + fraction
    return ("-" if negative else "") + out


# --- RegExp ---------------------------------------------------------------------------------

_JS_FLAG_MAP = {"i": re.IGNORECASE, "g": 0, "y": 0}


def compile_js_regex(source: str, flags: str = "") -> re.Pattern[str]:
    """Compile a JavaScript RegExp *source* (non-``u`` mode) to an equivalent Python pattern.

    The TS patterns are kept verbatim at the call sites; this translates the constructs whose
    meaning differs between the two engines:

    * ``\\s`` / ``\\S`` -> the ECMAScript whitespace set (inside and outside classes);
    * ``\\b``, ``\\d``, ``\\w`` -> ASCII-only via ``re.ASCII`` (which also limits ``i`` case folding
      to ASCII letters, as non-``u`` JS never folds a non-ASCII character onto an ASCII one);
    * ``$`` without ``m`` -> ``\\Z`` (Python's ``$`` also matches before a final ``\\n``);
    * ``^`` / ``$`` with ``m`` -> lookarounds over the JS line terminators (CR, LF, U+2028, U+2029);
    * ``.`` -> any character except the JS line terminators.

    The ``g`` flag is accepted and ignored (callers use ``sub`` / ``finditer`` for global
    behaviour). The ``u`` and ``s`` flags are not supported.
    """
    py_flags = re.ASCII
    multiline = False
    for flag in flags:
        if flag == "m":
            multiline = True
        elif flag in _JS_FLAG_MAP:
            py_flags |= _JS_FLAG_MAP[flag]
        else:
            raise ValueError(f"unsupported JS regex flag {flag!r}")

    out: list[str] = []
    i = 0
    in_class = False
    n = len(source)
    while i < n:
        ch = source[i]
        if ch == "\\" and i + 1 < n:
            nxt = source[i + 1]
            if nxt == "s":
                out.append(JS_WS_CLASS if in_class else f"[{JS_WS_CLASS}]")
            elif nxt == "S":
                if in_class:
                    # Only the universal class [\s\S] occurs in the TS sources; Python's
                    # [\s\S] is universal too, whatever \s means.
                    out.append(r"\S")
                else:
                    out.append(f"[^{JS_WS_CLASS}]")
            else:
                out.append(source[i : i + 2])
            i += 2
            continue
        if in_class:
            # In JS an unescaped "]" always closes the class ("[]" is the empty class), whereas
            # Python treats a leading "]" as a literal; the TS sources never use that form.
            if ch == "]":
                if out[-1] == "[" or (out[-1] == "^" and out[-2] == "["):
                    raise ValueError("empty JS character classes are not supported")
                in_class = False
            out.append(ch)
            i += 1
            continue
        if ch == "[":
            in_class = True
            out.append(ch)
        elif ch == "^":
            out.append(f"(?<![^{_JS_LINE_TERMINATORS}])" if multiline else r"\A")
        elif ch == "$":
            out.append(f"(?=[{_JS_LINE_TERMINATORS}]|\\Z)" if multiline else r"\Z")
        elif ch == ".":
            out.append(f"[^{_JS_LINE_TERMINATORS}]")
        else:
            out.append(ch)
        i += 1
    return re.compile("".join(out), py_flags)


# --- Dates ----------------------------------------------------------------------------------

_MS_PER_DAY = 86_400_000
_MAX_TIME_MS = 8.64e15
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# The ISO-8601 grammar of V8's ES5 date-time path (DateParser::ParseES5DateTime): the ES "Date
# Time String Format" incl. expanded years and the date-only / year-month / year-only forms, with
# V8's extensions: lowercase "t"/"z", fractions of any length (at least one digit) and "+HHMM"
# offsets. Each numeric field is a complete digit run, as in V8's tokenizer.
_ISO_DATE = re.compile(
    r"(?:(?P<eyear>[+-]\d{6})|(?P<year>\d{4}))"
    r"(?:-(?P<month>\d{2})(?:-(?P<day>\d{2}))?)?"
    r"(?:[Tt](?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.(?P<fraction>\d+))?)?"
    r"(?P<tz>[Zz]|[+-]\d{4}|[+-]\d{2}:\d{2})?)?",
    re.ASCII,
)


def _days_from_civil(year: int, month: int, day: int) -> int:
    """Days since 1970-01-01 of a proleptic Gregorian date (any integer year)."""
    year -= month <= 2
    era = year // 400  # floor division (the C original truncates, hence its "- 399")
    yoe = year - era * 400
    mp = (month + 9) % 12
    doy = (153 * mp + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146_097 + doe - 719_468


def _read_milliseconds(digits: str) -> int:
    """V8 ReadUnsignedNumeral + ReadMilliseconds: the first 9 significant digits, scaled by the
    token length (including leading zeros, capped at 9) to three digits; truncates."""
    length = len(digits)
    significant = digits.lstrip("0")[:9]
    n = int(significant) if significant else 0
    if length == 1:
        return n * 100
    if length == 2:
        return n * 10
    if length > 3:
        return n // 10 ** (min(length, 9) - 3)
    return n


def js_date_parse(value: str) -> float:
    """``Date.parse`` for ISO-8601 strings; returns epoch milliseconds or ``math.nan``.

    Reproduces V8's ES5 ISO path exactly: month 01-12 and day 01-31 (overflowing into the next
    month, so 2024-02-31 is 2024-03-02), hour 24 only as 24:00[:00[.0...]], minute/second
    00-59, offset hour 00-23, fractions truncated to milliseconds, date-only forms as UTC,
    date-time forms without an offset as local time, and the +-8.64e15 ms time-value range.

    Not reproduced: V8's implementation-specific *legacy* fallback, which also accepts strings
    such as "2024-01-01 10:00Z" (space separator), "2024-01-01Z", "2025-1-31 10:00+05:30" or
    RFC 2822 dates. Those return NaN here.
    """
    m = _ISO_DATE.fullmatch(value)
    if m is None:
        return math.nan
    if m["eyear"] is not None:
        if m["eyear"] == "-000000":
            return math.nan
        year = int(m["eyear"])
    else:
        year = int(m["year"])
    month = int(m["month"]) if m["month"] else 1
    day = int(m["day"]) if m["day"] else 1
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return math.nan
    hour = minute = second = ms = 0
    offset_ms: int | None = 0  # None = local time
    if m["hour"] is not None:
        hour, minute = int(m["hour"]), int(m["minute"])
        second = int(m["second"]) if m["second"] else 0
        fraction = m["fraction"] or ""
        if hour > 24 or minute > 59 or second > 59:
            return math.nan
        if hour == 24 and (minute or second or fraction.strip("0")):
            return math.nan
        ms = _read_milliseconds(fraction) if fraction else 0
        tz = m["tz"]
        if tz is None:
            offset_ms = None
        elif tz not in ("Z", "z"):
            digits = tz[1:].replace(":", "")
            tz_hour, tz_minute = int(digits[:2]), int(digits[2:])
            if tz_hour > 23 or tz_minute > 59:
                return math.nan
            offset_ms = (tz_hour * 60 + tz_minute) * 60_000 * (1 if tz[0] == "+" else -1)
    days = _days_from_civil(year, month, 1) + day - 1
    local = days * _MS_PER_DAY + ((hour * 60 + minute) * 60 + second) * 1000 + ms
    if offset_ms is None:
        try:
            # Deliberately naive: JS Date.parse reads a date-time without an offset as
            # LOCAL wall-clock time, and astimezone() interprets a naive value exactly so.
            naive = datetime(1970, 1, 1) + timedelta(milliseconds=local)  # noqa: DTZ001
            t = epoch_ms(naive.astimezone())
        except (OverflowError, ValueError, OSError):
            return math.nan
    else:
        t = local - offset_ms
    if abs(t) > _MAX_TIME_MS:
        return math.nan
    return float(t)


def epoch_ms(moment: datetime) -> int:
    """``Date.prototype.getTime`` for an aware ``datetime`` (truncated to whole milliseconds)."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware (use datetime.now(UTC))")
    return (moment - _EPOCH) // timedelta(milliseconds=1)
