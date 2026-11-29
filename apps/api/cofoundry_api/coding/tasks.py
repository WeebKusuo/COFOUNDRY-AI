"""Versioned coding task bank ``coding-tasks-v1`` (Phase 9). Port of apps/server/src/coding/tasks.ts
(task definitions, starter code and test cases copied verbatim).

The interviewer model SELECTS one task from this bank (it does not invent tests): hidden tests
must be trustworthy, so every expected value here is fixed and checked against a reference
implementation in tests/coding. Hidden tests and reference solutions never leave the server.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..ai._js import js_stringify

TASK_BANK_VERSION = "coding-tasks-v1"


@dataclass(frozen=True)
class TestCase:
    __test__ = False  # not a pytest class

    name: str
    #: Positional arguments, JSON-serialisable.
    args: list[Any]
    expected: Any


@dataclass(frozen=True)
class PerformanceCheck:
    name: str
    #: Trusted harness code that defines ``__cf_args`` (an argument array) for a large input.
    setup: Mapping[str, str]
    #: Trusted harness code: an expression over ``__cf_r`` producing a small JSON summary.
    summarize: Mapping[str, str]
    expected: Any
    #: CPU seconds allowed for the performance run (functional runs get more).
    cpu_seconds: int | float


@dataclass(frozen=True)
class CodingTask:
    id: str
    version: str
    title: str
    kind: str
    skills: list[str]
    difficulty: int
    prompt: str
    function_name: Mapping[str, str]
    starter_code: Mapping[str, str]
    visible_tests: list[TestCase]
    hidden_tests: list[TestCase]
    performance: PerformanceCheck | None
    #: Trusted reference solution. Used by tests to verify every expected value and by the mock
    #: judge (tests/E2E only) — never sent to candidates or models.
    reference: Callable[..., Any]


# --- Reference solutions ---------------------------------------------------------------------


def _same_value_zero_key(v: Any) -> Any:
    """Key with JS ``Set`` semantics: 1 and "1" differ, 1 and 1.0 are equal, objects by identity."""
    if isinstance(v, bool):
        return ("boolean", v)
    if isinstance(v, (int, float)):
        return ("number", float(v))
    if isinstance(v, str):
        return ("string", v)
    if v is None:
        return ("null", None)
    return ("object", id(v))


def _dedupe_reference(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[Any] = set()
    out = []
    for e in events:
        key = _same_value_zero_key(e.get("id"))
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out


class _UriError(Exception):
    pass


_HEX = re.compile(r"[0-9a-fA-F]{2}")


def js_decode_uri_component(s: str) -> str:
    """``decodeURIComponent``; raises ``ValueError`` (URIError) on a malformed escape."""
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch != "%":
            out.append(ch)
            i += 1
            continue
        buf = bytearray()
        while i < n and s[i] == "%":
            hx = s[i + 1 : i + 3]
            if not _HEX.fullmatch(hx):
                raise ValueError("URI malformed")
            buf.append(int(hx, 16))
            i += 3
            # Stop collecting at a complete sequence boundary handled by strict decoding below.
        try:
            out.append(buf.decode("utf-8", "strict"))
        except UnicodeDecodeError as exc:
            raise ValueError("URI malformed") from exc
    return "".join(out)


def _parse_query_reference(query: str) -> dict[str, Any]:
    def decode(s: str) -> str:
        spaced = s.replace("+", " ")
        try:
            return js_decode_uri_component(spaced)
        except ValueError:
            return spaced

    out: dict[str, Any] = {}
    q = query[1:] if query.startswith("?") else query
    for part in q.split("&"):
        if part == "":
            continue
        at = part.find("=")
        key = decode(part if at == -1 else part[:at])
        value = "" if at == -1 else decode(part[at + 1 :])
        prev = out.get(key)
        if key not in out:
            out[key] = value
        elif isinstance(prev, list):
            out[key] = [*prev, value]
        else:
            out[key] = [prev, value]
    return out


def _allow_requests_reference(timestamps: list[int], limit: int, window_ms: int) -> list[bool]:
    allowed: list[int] = []
    head = 0
    out = []
    for t in timestamps:
        while head < len(allowed) and allowed[head] <= t - window_ms:
            head += 1
        if len(allowed) - head < limit:
            allowed.append(t)
            out.append(True)
        else:
            out.append(False)
    return out


def _merge_bookings_reference(intervals: list[list[int]]) -> list[list[int]]:
    ordered = sorted(([a, b] for a, b in intervals), key=lambda x: x[0])
    out: list[list[int]] = []
    for a, b in ordered:
        last = out[-1] if out else None
        if last is not None and a <= last[1]:
            last[1] = max(last[1], b)
        else:
            out.append([a, b])
    return out


def _is_num(v: Any) -> bool:
    """A JSON number (JS ``typeof v === 'number'``): booleans are not numbers."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _js_strict_equal(a: Any, b: Any) -> bool:
    """``a === b`` for JSON primitives (objects and arrays never equal a primitive here)."""
    if _is_num(a) and _is_num(b):
        return a == b
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return False
    return type(a) is type(b) and a == b


def _paginate_reference(items: list[dict[str, Any]], limit: int,
                        cursor: str | None) -> dict[str, Any]:
    ordered = sorted(items, key=lambda x: (x["createdAt"], x["id"]), reverse=True)
    if cursor is not None:
        at, _, cid = cursor.partition(":")
        c_at = float(at)
        ordered = [x for x in ordered
                   if x["createdAt"] < c_at or (x["createdAt"] == c_at and x["id"] < cid)]
    page = ordered[:limit]
    nxt = None
    if len(ordered) > limit and page:
        last = page[-1]
        nxt = f"{js_stringify(last['createdAt'])}:{last['id']}"
    return {"items": [x["id"] for x in page], "nextCursor": nxt}


_B64TOKEN = re.compile(r"[A-Za-z0-9\-._~+/]+=*")


def _authorize_reference(headers: list[str | None], sessions: list[dict[str, Any]], now: int,
                         scope: str) -> list[dict[str, Any]]:
    by_token = {s["token"]: s for s in sessions}
    out: list[dict[str, Any]] = []
    for h in headers:
        if h is None or h.strip(" \t") == "":
            out.append({"ok": False, "error": "missing"})
            continue
        sp = h.find(" ")
        token = h[sp + 1:] if sp != -1 else ""
        if sp == -1 or h[:sp].lower() != "bearer" or not _B64TOKEN.fullmatch(token):
            out.append({"ok": False, "error": "malformed"})
            continue
        s = by_token.get(token)
        if s is None:
            out.append({"ok": False, "error": "invalid"})
        elif s["revoked"]:
            out.append({"ok": False, "error": "revoked"})
        elif now >= s["expiresAt"]:
            out.append({"ok": False, "error": "expired"})
        elif scope not in s["scopes"]:
            out.append({"ok": False, "error": "forbidden"})
        else:
            out.append({"ok": True, "userId": s["userId"]})
    return out


_MISSING = object()


def _lookup(doc: Any, path: str) -> Any:
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _values(v: Any) -> list[Any]:
    return v if isinstance(v, list) else [v]


def _eq(v: Any, target: Any) -> bool:
    if v is _MISSING:
        return target is None
    return any(_js_strict_equal(x, target) for x in _values(v))


def _cmp(v: Any, target: Any, op: str) -> bool:
    if v is _MISSING:
        return False
    for x in _values(v):
        if (_is_num(x) and _is_num(target)) or (isinstance(x, str) and isinstance(target, str)):
            if (op == "$gt" and x > target) or (op == "$gte" and x >= target) \
                    or (op == "$lt" and x < target) or (op == "$lte" and x <= target):
                return True
    return False


def _condition(v: Any, cond: Any) -> bool:
    if isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond):
        for op, target in cond.items():
            if op == "$eq":
                ok = _eq(v, target)
            elif op == "$ne":
                ok = not _eq(v, target)
            elif op in ("$gt", "$gte", "$lt", "$lte"):
                ok = _cmp(v, target, op)
            elif op == "$in":
                ok = any(_eq(v, t) for t in target)
            elif op == "$nin":
                ok = not any(_eq(v, t) for t in target)
            elif op == "$exists":
                ok = (v is not _MISSING) == bool(target)
            else:
                ok = False
            if not ok:
                return False
        return True
    return _eq(v, cond)


def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, cond in query.items():
        if key == "$and":
            if not all(_matches(doc, q) for q in cond):
                return False
        elif key == "$or":
            if not any(_matches(doc, q) for q in cond):
                return False
        elif not _condition(_lookup(doc, key), cond):
            return False
    return True


def _filter_documents_reference(docs: list[dict[str, Any]],
                                query: dict[str, Any]) -> list[dict[str, Any]]:
    return [d for d in docs if _matches(d, query)]


def _revenue_reference(orders: list[dict[str, Any]], min_total: int) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for o in orders:
        if o["status"] not in ("paid", "refunded"):
            continue
        row = rows.get(o["customerId"])
        if row is None:
            row = rows[o["customerId"]] = {"customerId": o["customerId"], "total": 0, "orders": 0}
        row["total"] += o["amount"]
        row["orders"] += 1
    kept = [r for r in rows.values() if r["total"] >= min_total]
    return sorted(kept, key=lambda r: (-r["total"], r["customerId"]))


# --- Tasks -------------------------------------------------------------------------------------

_dedupe = CodingTask(
    id="dedupe-events",
    version="1",
    title="Fix duplicate event removal",
    kind="fix_bug",
    skills=["javascript", "debugging", "testing"],
    difficulty=2,
    prompt=(
        "A webhook consumer receives events that may be delivered more than once. "
        "`dedupeEvents(events)` must return the events with duplicates removed by `id`, keeping the "
        "FIRST occurrence of each id and preserving the original order. Ids may be numbers or "
        'strings, and the number 1 and the string "1" are different ids. The current implementation '
        "has bugs. Fix it so it is correct and runs in linear time."
    ),
    function_name={"javascript": "dedupeEvents", "python": "dedupe_events"},
    starter_code={
        "javascript": """function dedupeEvents(events) {
  const seen = {};
  for (const event of events) {
    seen[event.id] = event;
  }
  return Object.values(seen);
}
""",
        "python": """def dedupe_events(events):
    seen = {}
    for event in events:
        seen[str(event["id"])] = event
    return list(seen.values())
""",
    },
    visible_tests=[
        TestCase(
            "keeps the first occurrence",
            [[{"id": "a", "v": 1}, {"id": "b", "v": 2}, {"id": "a", "v": 3}]],
            [{"id": "a", "v": 1}, {"id": "b", "v": 2}],
        ),
        TestCase("empty input", [[]], []),
    ],
    hidden_tests=[
        TestCase(
            "numeric ids keep arrival order",
            [[{"id": 3, "v": "x"}, {"id": 1, "v": "y"}, {"id": 3, "v": "z"}]],
            [{"id": 3, "v": "x"}, {"id": 1, "v": "y"}],
        ),
        TestCase(
            "all duplicates",
            [[{"id": "k", "v": 1}, {"id": "k", "v": 2}, {"id": "k", "v": 3}]],
            [{"id": "k", "v": 1}],
        ),
        TestCase(
            "number and string ids are distinct",
            [[{"id": 1, "v": "num"}, {"id": "1", "v": "str"}, {"id": 1, "v": "again"}]],
            [{"id": 1, "v": "num"}, {"id": "1", "v": "str"}],
        ),
    ],
    performance=PerformanceCheck(
        name="200,000 events with 20,000 distinct ids",
        setup={
            "javascript": (
                "const __cf_args = [Array.from({ length: 200000 }, (_, i) => ({ id: i % 20000, v: i }))];"
            ),
            "python": '__cf_args = [[{"id": i % 20000, "v": i} for i in range(200000)]]',
        },
        summarize={
            "javascript": "[__cf_r.length, __cf_r[0].v, __cf_r[__cf_r.length - 1].v]",
            "python": '[len(__cf_r), __cf_r[0]["v"], __cf_r[-1]["v"]]',
        },
        expected=[20000, 0, 19999],
        cpu_seconds=3,
    ),
    reference=_dedupe_reference,
)

_parse_query = CodingTask(
    id="parse-query",
    version="1",
    title="Parse a query string safely",
    kind="handle_edge_cases",
    skills=["rest-api", "javascript", "testing"],
    difficulty=2,
    prompt=(
        '`parseQuery(query)` turns a URL query string into an object. Rules: a leading "?" is '
        'ignored; empty segments (e.g. "a=1&&b=2") are skipped; a key without "=" maps to ""; only '
        'the first "=" separates key and value ("a=b=c" gives "b=c"); "+" means a space; keys and '
        "values are percent-decoded, but a malformed escape is kept exactly as written; a key that "
        "appears more than once maps to an array of its values in order. The starter only handles "
        "the simplest case — make it handle every rule."
    ),
    function_name={"javascript": "parseQuery", "python": "parse_query"},
    starter_code={
        "javascript": """function parseQuery(query) {
  const result = {};
  for (const pair of query.split('&')) {
    const [key, value] = pair.split('=');
    result[key] = value;
  }
  return result;
}
""",
        "python": """def parse_query(query):
    result = {}
    for pair in query.split("&"):
        key, value = pair.split("=")
        result[key] = value
    return result
""",
    },
    visible_tests=[
        TestCase("simple pairs", ["a=1&b=two"], {"a": "1", "b": "two"}),
        TestCase("empty string", [""], {}),
    ],
    hidden_tests=[
        TestCase("leading question mark", ["?x=1"], {"x": "1"}),
        TestCase("key without value", ["flag"], {"flag": ""}),
        TestCase("repeated keys", ["tag=a&tag=b&tag=c"], {"tag": ["a", "b", "c"]}),
        TestCase("plus and percent decoding", ["q=hello+world%21"], {"q": "hello world!"}),
        TestCase("empty segments", ["a=1&&b=2&"], {"a": "1", "b": "2"}),
        TestCase("value containing =", ["eq=b=c"], {"eq": "b=c"}),
        TestCase("malformed escape kept", ["bad=%E0%A4%A"], {"bad": "%E0%A4%A"}),
    ],
    performance=None,
    reference=_parse_query_reference,
)

_rate_limit = CodingTask(
    id="sliding-window-limit",
    version="1",
    title="Sliding-window rate limiter",
    kind="complete_function",
    skills=["rest-api", "system-design", "nodejs"],
    difficulty=3,
    prompt=(
        "`allowRequests(timestamps, limit, windowMs)` receives request times in milliseconds, sorted "
        "ascending. A request at time t is allowed when fewer than `limit` previously ALLOWED "
        "requests fall in the window (t - windowMs, t]. Rejected requests do not count. Return one "
        "boolean per request. It must handle 200,000 requests quickly."
    ),
    function_name={"javascript": "allowRequests", "python": "allow_requests"},
    starter_code={
        "javascript": """function allowRequests(timestamps, limit, windowMs) {
  // Return an array with one boolean per request.
  return [];
}
""",
        "python": """def allow_requests(timestamps, limit, window_ms):
    # Return a list with one boolean per request.
    return []
""",
    },
    visible_tests=[
        TestCase("limit reached", [[0, 100, 200, 300], 3, 1000], [True, True, True, False]),
        TestCase("window boundary is exclusive", [[0, 1000, 2000], 1, 1000], [True, True, True]),
    ],
    hidden_tests=[
        TestCase("no requests", [[], 5, 1000], []),
        TestCase("simultaneous requests", [[5, 5, 5], 2, 10], [True, True, False]),
        TestCase(
            "rejected requests do not count",
            [[0, 500, 999, 1000, 1001], 2, 1000],
            [True, True, False, True, False],
        ),
        TestCase("zero limit", [[0, 10, 20], 0, 100], [False, False, False]),
    ],
    performance=PerformanceCheck(
        name="200,000 requests",
        setup={
            "javascript": "const __cf_args = [Array.from({ length: 200000 }, (_, i) => i * 3), 50, 1000];",
            "python": "__cf_args = [[i * 3 for i in range(200000)], 50, 1000]",
        },
        summarize={
            "javascript": "__cf_r.filter(Boolean).length",
            "python": "sum(1 for x in __cf_r if x)",
        },
        # Verified against the reference implementation in tests/coding.
        expected=29950,
        cpu_seconds=3,
    ),
    reference=_allow_requests_reference,
)

_merge_bookings = CodingTask(
    id="merge-bookings",
    version="1",
    title="Speed up booking merges",
    kind="improve_efficiency",
    skills=["debugging", "system-design", "javascript"],
    difficulty=3,
    prompt=(
        "`mergeBookings(intervals)` merges half-open booking intervals [start, end) that overlap or "
        "touch (end equals the next start) and returns the merged intervals sorted by start. The "
        "input is unsorted and must not be modified. The current implementation is correct but far "
        "too slow for 100,000 bookings. Make it efficient without changing its results."
    ),
    function_name={"javascript": "mergeBookings", "python": "merge_bookings"},
    starter_code={
        "javascript": """function mergeBookings(intervals) {
  let result = intervals.map(([s, e]) => [s, e]);
  let merged = true;
  while (merged) {
    merged = false;
    outer: for (let i = 0; i < result.length; i++) {
      for (let j = i + 1; j < result.length; j++) {
        const a = result[i];
        const b = result[j];
        if (a[0] <= b[1] && b[0] <= a[1]) {
          result[i] = [Math.min(a[0], b[0]), Math.max(a[1], b[1])];
          result.splice(j, 1);
          merged = true;
          break outer;
        }
      }
    }
  }
  return result.sort((x, y) => x[0] - y[0]);
}
""",
        "python": """def merge_bookings(intervals):
    result = [list(i) for i in intervals]
    merged = True
    while merged:
        merged = False
        for i in range(len(result)):
            for j in range(i + 1, len(result)):
                a, b = result[i], result[j]
                if a[0] <= b[1] and b[0] <= a[1]:
                    result[i] = [min(a[0], b[0]), max(a[1], b[1])]
                    del result[j]
                    merged = True
                    break
            if merged:
                break
    return sorted(result, key=lambda x: x[0])
""",
    },
    visible_tests=[
        TestCase("overlapping pair", [[[1, 3], [2, 6], [8, 10]]], [[1, 6], [8, 10]]),
        TestCase("unsorted input", [[[5, 7], [1, 2]]], [[1, 2], [5, 7]]),
    ],
    hidden_tests=[
        TestCase("empty input", [[]], []),
        TestCase("touching intervals merge", [[[1, 4], [4, 5]]], [[1, 5]]),
        TestCase("contained intervals", [[[1, 10], [2, 3], [4, 5]]], [[1, 10]]),
        TestCase("zero-length interval", [[[3, 3]]], [[3, 3]]),
        TestCase("chain of overlaps", [[[6, 8], [1, 9], [2, 4], [4, 7]]], [[1, 9]]),
    ],
    performance=PerformanceCheck(
        name="100,000 bookings",
        setup={
            "javascript": (
                "const __cf_args = [Array.from({ length: 100000 }, (_, i) => { const s = (i * 7919) % 1000003; return [s, s + 3]; })];"
            ),
            "python": (
                "__cf_args = [[[(i * 7919) % 1000003, (i * 7919) % 1000003 + 3] for i in range(100000)]]"
            ),
        },
        summarize={
            "javascript": "[__cf_r.length, __cf_r[0][0], __cf_r[__cf_r.length - 1][1]]",
            "python": "[len(__cf_r), __cf_r[0][0], __cf_r[-1][1]]",
        },
        # Verified against the reference implementation in tests/coding.
        expected=[23994, 0, 1000003],
        cpu_seconds=3,
    ),
    reference=_merge_bookings_reference,
)

# --- Tasks for further role skills (audit gap L43): REST/keyset pagination, authentication,
# MongoDB-style querying and SQL-style aggregation. Expected values are checked against the
# reference implementations in tests/coding; ids sort after "dedupe-events" so the rule-based
# fallback for a role without matching skills is unchanged.

_keyset_pagination = CodingTask(
    id="keyset-pagination",
    version="1",
    title="Replace offset paging with keyset pagination",
    kind="fix_bug",
    skills=["rest-api", "mongodb", "sql"],
    difficulty=2,
    prompt=(
        "`paginate(items, limit, cursor)` returns one page of a REST collection, newest first. "
        "Each item is `{ id, createdAt }` (`id` a string, `createdAt` a whole number); the input "
        "is unsorted and must not be modified. Order by `createdAt` descending and break ties by "
        "`id` descending (plain string comparison). `cursor` is null for the first page, "
        "otherwise the `nextCursor` of the previous page: the string `\"<createdAt>:<id>\"` of "
        "that page's last item (split it at the first \":\"). A page holds the next `limit` items "
        "strictly after the cursor position in that order, even when the item the cursor names "
        "has been deleted since. Return an object (a dict in Python) `{ items, nextCursor }`: the "
        "ids of the page and the cursor of its last item, or null when no items follow it. The "
        "current offset-based version skips or repeats items when the collection changes between "
        "requests — fix it."
    ),
    function_name={"javascript": "paginate", "python": "paginate"},
    starter_code={
        "javascript": """function paginate(items, limit, cursor) {
  // Offset paging: skips or repeats items when the collection changes between requests.
  const sorted = items.slice().sort((a, b) => b.createdAt - a.createdAt);
  const offset = cursor ? Number(cursor) : 0;
  const page = sorted.slice(offset, offset + limit);
  return { items: page.map((item) => item.id), nextCursor: String(offset + limit) };
}
""",
        "python": """def paginate(items, limit, cursor):
    # Offset paging: skips or repeats items when the collection changes between requests.
    ordered = sorted(items, key=lambda item: item["createdAt"], reverse=True)
    offset = int(cursor) if cursor else 0
    page = ordered[offset:offset + limit]
    return {"items": [item["id"] for item in page], "nextCursor": str(offset + limit)}
""",
    },
    visible_tests=[
        TestCase(
            "first page",
            [[{"id": "a", "createdAt": 1}, {"id": "b", "createdAt": 3}, {"id": "c", "createdAt": 2}], 2, None],
            {"items": ["b", "c"], "nextCursor": "2:c"},
        ),
        TestCase(
            "next page from the cursor",
            [[{"id": "a", "createdAt": 1}, {"id": "b", "createdAt": 3}, {"id": "c", "createdAt": 2}], 2, "2:c"],
            {"items": ["a"], "nextCursor": None},
        ),
    ],
    hidden_tests=[
        TestCase(
            "ties broken by id",
            [[{"id": "x1", "createdAt": 5}, {"id": "x3", "createdAt": 5}, {"id": "x2", "createdAt": 5}], 2, None],
            {"items": ["x3", "x2"], "nextCursor": "5:x2"},
        ),
        TestCase(
            "continues inside a tie",
            [[{"id": "x1", "createdAt": 5}, {"id": "x3", "createdAt": 5}, {"id": "x2", "createdAt": 5}], 2, "5:x2"],
            {"items": ["x1"], "nextCursor": None},
        ),
        TestCase(
            "cursor item was deleted",
            [[{"id": "a", "createdAt": 10}, {"id": "c", "createdAt": 30}, {"id": "d", "createdAt": 20}], 5, "20:b"],
            {"items": ["a"], "nextCursor": None},
        ),
        TestCase(
            "exactly one full last page",
            [[{"id": "p", "createdAt": 7}, {"id": "q", "createdAt": 8}, {"id": "r", "createdAt": 9}], 3, None],
            {"items": ["r", "q", "p"], "nextCursor": None},
        ),
        TestCase("empty collection", [[], 10, None], {"items": [], "nextCursor": None}),
        TestCase(
            "an item added before the cursor is not repeated",
            [[{"id": "new", "createdAt": 99}, {"id": "a", "createdAt": 1}, {"id": "b", "createdAt": 3},
              {"id": "c", "createdAt": 2}], 1, "3:b"],
            {"items": ["c"], "nextCursor": "2:c"},
        ),
    ],
    performance=PerformanceCheck(
        name="200,000 items, one page from the middle",
        setup={
            "javascript": (
                "const __cf_args = [Array.from({ length: 200000 }, (_, i) => ({ id: 'id' + String(i).padStart(6, '0'), createdAt: (i * 7919) % 100003 })), 100, '50000:id100000'];"
            ),
            "python": (
                '__cf_args = [[{"id": "id" + str(i).zfill(6), "createdAt": (i * 7919) % 100003} for i in range(200000)], 100, "50000:id100000"]'
            ),
        },
        summarize={
            "javascript": "[__cf_r.items.length, __cf_r.items[0], __cf_r.items[__cf_r.items.length - 1], __cf_r.nextCursor]",
            "python": '[len(__cf_r["items"]), __cf_r["items"][0], __cf_r["items"][-1], __cf_r["nextCursor"]]',
        },
        # Verified against the reference implementation in tests/coding.
        expected=[100, "id029026", "id163201", "49950:id163201"],
        cpu_seconds=3,
    ),
    reference=_paginate_reference,
)

_session = {"token": "t1", "userId": "u1", "expiresAt": 2000, "revoked": False, "scopes": ["read"]}

_token_authorization = CodingTask(
    id="token-authorization",
    version="1",
    title="Authorize API requests by bearer token",
    kind="handle_edge_cases",
    skills=["authentication", "rest-api", "javascript"],
    difficulty=3,
    prompt=(
        "`authorizeRequests(headers, sessions, now, scope)` checks the `Authorization` header of "
        "each request against the server's sessions and returns one result per header, in order. "
        "A session is `{ token, userId, expiresAt, revoked, scopes }` (times in milliseconds; "
        "tokens are unique). Check in this order: a null, empty or spaces-only header is "
        "`missing`; anything but the scheme `Bearer` (any letter case), exactly one space and a "
        "token made of letters, digits and `-._~+/` optionally followed by `=` padding, with "
        "nothing else around it, is `malformed`; a token without a session (tokens are "
        "case-sensitive) is `invalid`; a revoked session is `revoked`; a session with `now >= "
        "expiresAt` is `expired`; a session without the required `scope` is `forbidden`. Return "
        "`{ ok: true, userId }` for an authorized request and `{ ok: false, error }` otherwise "
        "(dicts in Python). It must handle 100,000 requests against 100,000 sessions quickly."
    ),
    function_name={"javascript": "authorizeRequests", "python": "authorize_requests"},
    starter_code={
        "javascript": """function authorizeRequests(headers, sessions, now, scope) {
  return headers.map((header) => {
    const token = header.replace('Bearer ', '');
    const session = sessions.find((s) => s.token === token);
    if (!session) return { ok: false, error: 'invalid' };
    if (session.expiresAt < now) return { ok: false, error: 'expired' };
    return { ok: true, userId: session.userId };
  });
}
""",
        "python": """def authorize_requests(headers, sessions, now, scope):
    results = []
    for header in headers:
        token = header.replace("Bearer ", "")
        session = next((s for s in sessions if s["token"] == token), None)
        if session is None:
            results.append({"ok": False, "error": "invalid"})
        elif session["expiresAt"] < now:
            results.append({"ok": False, "error": "expired"})
        else:
            results.append({"ok": True, "userId": session["userId"]})
    return results
""",
    },
    visible_tests=[
        TestCase("a valid token", [["Bearer t1"], [_session], 1000, "read"],
                 [{"ok": True, "userId": "u1"}]),
        TestCase("missing headers", [[None, ""], [_session], 1000, "read"],
                 [{"ok": False, "error": "missing"}, {"ok": False, "error": "missing"}]),
    ],
    hidden_tests=[
        TestCase("the scheme is case-insensitive", [["bearer t1", "BEARER t1"], [_session], 1000, "read"],
                 [{"ok": True, "userId": "u1"}, {"ok": True, "userId": "u1"}]),
        TestCase(
            "malformed headers",
            [["Basic dXNlcjpwYXNz", "Bearer", "Bearer ", "Bearer  t1", "Bearer t1 extra", " Bearer t1",
              "   "], [_session], 1000, "read"],
            [{"ok": False, "error": "malformed"}] * 6 + [{"ok": False, "error": "missing"}],
        ),
        TestCase("unknown and differently cased tokens are invalid",
                 [["Bearer nope", "Bearer T1"], [_session], 1000, "read"],
                 [{"ok": False, "error": "invalid"}, {"ok": False, "error": "invalid"}]),
        TestCase(
            "revoked wins over expired",
            [["Bearer t2"], [{"token": "t2", "userId": "u2", "expiresAt": 10, "revoked": True,
                              "scopes": ["read"]}], 1000, "read"],
            [{"ok": False, "error": "revoked"}],
        ),
        TestCase("expiry is exclusive", [["Bearer t1", "Bearer t1"], [_session], 2000, "read"],
                 [{"ok": False, "error": "expired"}, {"ok": False, "error": "expired"}]),
        TestCase("valid until the last millisecond", [["Bearer t1"], [_session], 1999, "read"],
                 [{"ok": True, "userId": "u1"}]),
        TestCase("a missing scope is forbidden", [["Bearer t1"], [_session], 1000, "write"],
                 [{"ok": False, "error": "forbidden"}]),
        TestCase(
            "tokens may contain symbols and padding",
            [["Bearer a-b.c_d~e+f/g=="], [{"token": "a-b.c_d~e+f/g==", "userId": "u9",
                                            "expiresAt": 5000, "revoked": False,
                                            "scopes": ["write", "read"]}], 1000, "write"],
            [{"ok": True, "userId": "u9"}],
        ),
    ],
    performance=PerformanceCheck(
        name="100,000 requests against 100,000 sessions",
        setup={
            "javascript": (
                "const __cf_args = [Array.from({ length: 100000 }, (_, i) => 'Bearer tok' + ((i * 7) % 150000)), Array.from({ length: 100000 }, (_, i) => ({ token: 'tok' + i, userId: 'u' + i, expiresAt: i % 3 === 0 ? 500 : 5000, revoked: i % 11 === 0, scopes: i % 5 === 0 ? ['read'] : ['read', 'write'] })), 1000, 'write'];"
            ),
            "python": (
                '__cf_args = [["Bearer tok" + str((i * 7) % 150000) for i in range(100000)], [{"token": "tok" + str(i), "userId": "u" + str(i), "expiresAt": 500 if i % 3 == 0 else 5000, "revoked": i % 11 == 0, "scopes": ["read"] if i % 5 == 0 else ["read", "write"]} for i in range(100000)], 1000, "write"]'
            ),
        },
        summarize={
            "javascript": "['ok', 'missing', 'malformed', 'invalid', 'revoked', 'expired', 'forbidden'].map((k) => __cf_r.filter((r) => (r.ok ? 'ok' : r.error) === k).length)",
            "python": '[sum(1 for r in __cf_r if ("ok" if r["ok"] else r["error"]) == k) for k in ("ok", "missing", "malformed", "invalid", "revoked", "expired", "forbidden")]',
        },
        # Verified against the reference implementation in tests/coding.
        expected=[34633, 0, 0, 28572, 6493, 21645, 8657],
        cpu_seconds=3,
    ),
    reference=_authorize_reference,
)

_orders = [{"id": 1, "status": "paid", "total": 50}, {"id": 2, "status": "paid", "total": 150},
           {"id": 3, "status": "new", "total": 300}]

_mongo_query_filter = CodingTask(
    id="mongo-query-filter",
    version="1",
    title="Match documents against a MongoDB-style filter",
    kind="complete_function",
    skills=["mongodb", "javascript", "testing"],
    difficulty=3,
    prompt=(
        "`filterDocuments(docs, query)` returns the documents (unchanged, in input order) that "
        "match a MongoDB-style filter. A document matches when every key of the query matches "
        "(an empty query matches everything). `$and` / `$or` take a non-empty list of queries "
        "(all / at least one must match). Any other key is a field path: dots address nested "
        "objects (`\"address.city\"`); a path through a missing field or a non-object is "
        "missing. A condition that is an object whose keys all start with `$` is a set of "
        "operators that must all match; any other condition means `$eq`. Operators: `$eq`, "
        "`$ne`, `$gt`, `$gte`, `$lt`, `$lte`, `$in`, `$nin` (lists) and `$exists` (boolean). "
        "Values are strings, numbers, booleans or null, compared strictly (\"5\" is not 5). "
        "Equality with null also matches a missing field; `$ne` and `$nin` are the exact "
        "negations of `$eq` and `$in`. `$gt`/`$gte`/`$lt`/`$lte` compare only a number with a "
        "number or a string with a string (plain string comparison); anything else, including "
        "null and missing, does not match. When the document's value is a list, a condition "
        "matches if it matches any element. `$exists: true` matches a present field even when "
        "it is null."
    ),
    function_name={"javascript": "filterDocuments", "python": "filter_documents"},
    starter_code={
        "javascript": """function filterDocuments(docs, query) {
  // Only handles top-level equality so far.
  return docs.filter((doc) => Object.keys(query).every((key) => doc[key] === query[key]));
}
""",
        "python": """def filter_documents(docs, query):
    # Only handles top-level equality so far.
    return [doc for doc in docs if all(doc.get(key) == value for key, value in query.items())]
""",
    },
    visible_tests=[
        TestCase("equality and a range", [_orders, {"status": "paid", "total": {"$gte": 100}}],
                 [_orders[1]]),
        TestCase("an empty query matches everything", [[{"id": 1}, {"id": 2}], {}],
                 [{"id": 1}, {"id": 2}]),
    ],
    hidden_tests=[
        TestCase(
            "nested paths",
            [[{"id": 1, "address": {"city": "Pune"}}, {"id": 2, "address": {"city": "Delhi"}},
              {"id": 3, "address": "n/a"}], {"address.city": "Pune"}],
            [{"id": 1, "address": {"city": "Pune"}}],
        ),
        TestCase(
            "null matches a missing field",
            [[{"id": 1, "email": None}, {"id": 2}, {"id": 3, "email": "a@b.test"}], {"email": None}],
            [{"id": 1, "email": None}, {"id": 2}],
        ),
        TestCase(
            "$ne matches a missing field",
            [[{"id": 1, "role": "admin"}, {"id": 2, "role": "user"}, {"id": 3}],
             {"role": {"$ne": "admin"}}],
            [{"id": 2, "role": "user"}, {"id": 3}],
        ),
        TestCase(
            "lists match any element",
            [[{"id": 1, "tags": ["a", "b"], "scores": [40, 95]}, {"id": 2, "tags": ["c"], "scores": [70]},
              {"id": 3, "tags": [], "scores": []}], {"tags": "b", "scores": {"$gt": 90}}],
            [{"id": 1, "tags": ["a", "b"], "scores": [40, 95]}],
        ),
        TestCase(
            "$in and $nin",
            [[{"id": 1, "s": "a"}, {"id": 2, "s": "b"}, {"id": 3}],
             {"$or": [{"s": {"$in": ["a", "x"]}}, {"s": {"$nin": ["a", "b"]}}]}],
            [{"id": 1, "s": "a"}, {"id": 3}],
        ),
        TestCase(
            "$and, $or and $exists",
            [[{"id": 1, "a": 1, "c": None}, {"id": 2, "b": 2, "c": 0}, {"id": 3, "a": 1}, {"id": 4, "b": 3, "c": 1}],
             {"$or": [{"a": 1}, {"b": 2}], "$and": [{"c": {"$exists": True}}]}],
            [{"id": 1, "a": 1, "c": None}, {"id": 2, "b": 2, "c": 0}],
        ),
        TestCase(
            "comparisons never mix types",
            [[{"id": 1, "v": 5}, {"id": 2, "v": "5"}, {"id": 3, "v": None}, {"id": 4}],
             {"$or": [{"v": {"$lt": 10}}, {"v": {"$gte": "4", "$lte": "6"}}]}],
            [{"id": 1, "v": 5}, {"id": 2, "v": "5"}],
        ),
        TestCase(
            "$exists false and several operators",
            [[{"id": 1, "n": 0}, {"id": 2, "n": 2}, {"id": 3, "n": 4}, {"id": 4, "n": 6}, {"id": 5}],
             {"$or": [{"n": {"$gt": 1, "$lt": 5}}, {"n": {"$exists": False}}]}],
            [{"id": 2, "n": 2}, {"id": 3, "n": 4}, {"id": 5}],
        ),
    ],
    performance=PerformanceCheck(
        name="50,000 documents",
        setup={
            "javascript": (
                "const __cf_args = [Array.from({ length: 50000 }, (_, i) => ({ id: i, status: ['new', 'paid', 'refunded'][i % 3], total: (i * 37) % 1000, tags: i % 2 ? ['vip'] : [], address: { city: i % 4 ? 'Pune' : 'Delhi' } })), { status: { $in: ['paid', 'refunded'] }, total: { $gte: 500 }, 'address.city': 'Pune', $or: [{ tags: 'vip' }, { total: { $lt: 600 } }] }];"
            ),
            "python": (
                '__cf_args = [[{"id": i, "status": ["new", "paid", "refunded"][i % 3], "total": (i * 37) % 1000, "tags": ["vip"] if i % 2 else [], "address": {"city": "Pune" if i % 4 else "Delhi"}} for i in range(50000)], {"status": {"$in": ["paid", "refunded"]}, "total": {"$gte": 500}, "address.city": "Pune", "$or": [{"tags": "vip"}, {"total": {"$lt": 600}}]}]'
            ),
        },
        summarize={
            "javascript": "[__cf_r.length, __cf_r[0].id, __cf_r[__cf_r.length - 1].id]",
            "python": '[len(__cf_r), __cf_r[0]["id"], __cf_r[-1]["id"]]',
        },
        # Verified against the reference implementation in tests/coding.
        expected=[9158, 14, 49999],
        cpu_seconds=3,
    ),
    reference=_filter_documents_reference,
)

_sql_revenue_report = CodingTask(
    id="sql-revenue-report",
    version="1",
    title="Fix a revenue report query",
    kind="fix_bug",
    skills=["sql", "debugging", "javascript"],
    difficulty=2,
    prompt=(
        "`revenueByCustomer(orders, minTotal)` computes this report in code: `SELECT customerId, "
        "SUM(amount) AS total, COUNT(*) AS orders FROM orders WHERE status IN ('paid', "
        "'refunded') GROUP BY customerId HAVING SUM(amount) >= minTotal ORDER BY total DESC, "
        "customerId ASC`. Each order is `{ customerId, amount, status }`; amounts are whole "
        "numbers (paise) and refunds are negative amounts with status `refunded`. Return a list "
        "of `{ customerId, total, orders }` (dicts in Python). The current implementation has "
        "bugs and is too slow for 200,000 orders — fix it so it returns exactly what the query "
        "returns."
    ),
    function_name={"javascript": "revenueByCustomer", "python": "revenue_by_customer"},
    starter_code={
        "javascript": """function revenueByCustomer(orders, minTotal) {
  const totals = [];
  for (const order of orders) {
    if (order.status !== 'paid') continue;
    let row = totals.find((t) => t.customerId === order.customerId);
    if (!row) {
      row = { customerId: order.customerId, total: 0, orders: 0 };
      totals.push(row);
    }
    row.total += order.amount;
    row.orders += 1;
  }
  return totals.filter((t) => t.total > minTotal).sort((a, b) => b.total - a.total);
}
""",
        "python": """def revenue_by_customer(orders, min_total):
    totals = []
    for order in orders:
        if order["status"] != "paid":
            continue
        row = next((t for t in totals if t["customerId"] == order["customerId"]), None)
        if row is None:
            row = {"customerId": order["customerId"], "total": 0, "orders": 0}
            totals.append(row)
        row["total"] += order["amount"]
        row["orders"] += 1
    return sorted([t for t in totals if t["total"] > min_total], key=lambda t: -t["total"])
""",
    },
    visible_tests=[
        TestCase(
            "groups paid orders by customer",
            [[{"customerId": "c1", "amount": 500, "status": "paid"},
              {"customerId": "c2", "amount": 300, "status": "paid"},
              {"customerId": "c1", "amount": 200, "status": "paid"}], 0],
            [{"customerId": "c1", "total": 700, "orders": 2}, {"customerId": "c2", "total": 300, "orders": 1}],
        ),
        TestCase("no orders", [[], 0], []),
    ],
    hidden_tests=[
        TestCase(
            "refunds reduce the total and count as rows",
            [[{"customerId": "c1", "amount": 500, "status": "paid"},
              {"customerId": "c1", "amount": -200, "status": "refunded"}], 0],
            [{"customerId": "c1", "total": 300, "orders": 2}],
        ),
        TestCase(
            "other statuses are ignored",
            [[{"customerId": "c1", "amount": 500, "status": "pending"},
              {"customerId": "c2", "amount": 100, "status": "cancelled"},
              {"customerId": "c3", "amount": 50, "status": "paid"}], 0],
            [{"customerId": "c3", "total": 50, "orders": 1}],
        ),
        TestCase(
            "HAVING is inclusive",
            [[{"customerId": "c1", "amount": 300, "status": "paid"},
              {"customerId": "c2", "amount": 299, "status": "paid"}], 300],
            [{"customerId": "c1", "total": 300, "orders": 1}],
        ),
        TestCase(
            "ties are ordered by customer id",
            [[{"customerId": "c2", "amount": 300, "status": "paid"},
              {"customerId": "c10", "amount": 300, "status": "paid"},
              {"customerId": "c1", "amount": 300, "status": "paid"}], 0],
            [{"customerId": "c1", "total": 300, "orders": 1}, {"customerId": "c10", "total": 300, "orders": 1},
             {"customerId": "c2", "total": 300, "orders": 1}],
        ),
        TestCase(
            "a negative threshold keeps negative totals",
            [[{"customerId": "c1", "amount": -100, "status": "refunded"},
              {"customerId": "c2", "amount": -300, "status": "refunded"}], -200],
            [{"customerId": "c1", "total": -100, "orders": 1}],
        ),
    ],
    performance=PerformanceCheck(
        name="200,000 orders for 20,000 customers",
        setup={
            "javascript": (
                "const __cf_args = [Array.from({ length: 200000 }, (_, i) => ({ customerId: 'c' + ((i * 31) % 20000), amount: (i % 7) * 100 - 100, status: ['paid', 'refunded', 'pending', 'cancelled'][i % 4] })), 1000];"
            ),
            "python": (
                '__cf_args = [[{"customerId": "c" + str((i * 31) % 20000), "amount": (i % 7) * 100 - 100, "status": ["paid", "refunded", "pending", "cancelled"][i % 4]} for i in range(200000)], 1000]'
            ),
        },
        summarize={
            "javascript": "[__cf_r.length, __cf_r[0].customerId, __cf_r[0].total, __cf_r[__cf_r.length - 1].customerId]",
            "python": '[len(__cf_r), __cf_r[0]["customerId"], __cf_r[0]["total"], __cf_r[-1]["customerId"]]',
        },
        # Verified against the reference implementation in tests/coding.
        expected=[10000, "c10000", 2600, "c9987"],
        cpu_seconds=3,
    ),
    reference=_revenue_reference,
)

CODING_TASKS: tuple[CodingTask, ...] = (
    _dedupe, _parse_query, _rate_limit, _merge_bookings,
    _keyset_pagination, _token_authorization, _mongo_query_filter, _sql_revenue_report,
)


def find_task(task_id: str) -> CodingTask | None:
    return next((t for t in CODING_TASKS if t.id == task_id), None)


def _js_compare(a: str, b: str) -> int:
    # ``localeCompare`` on the bank's lower-case ASCII ids (code-unit order is identical here).
    return (a > b) - (a < b)


def _overlap(task: CodingTask, role: set[str]) -> int:
    return sum(1 for s in task.skills if s in role)


def rule_based_task(role_skills: Sequence[str]) -> CodingTask:
    """Deterministic fallback when the selection model is unavailable: the task sharing the most
    skills with the role (ties by id). Recorded as "rule-based selection" in the report."""
    role = set(role_skills)
    return sorted(
        CODING_TASKS,
        key=functools.cmp_to_key(
            lambda a, b: (_overlap(b, role) - _overlap(a, role)) or _js_compare(a.id, b.id)
        ),
    )[0]


def reference_output_json(task: CodingTask, args: Sequence[Any]) -> str:
    """``JSON.stringify(task.reference(...args))`` (used by the reference mock judge)."""
    return js_stringify(task.reference(*args))
