"""Port of apps/server/test/coding.test.ts."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from dataclasses import replace
from typing import Any

import httpx
import pytest

from cofoundry_api.coding import (
    CODING_TASKS,
    CodeJudge,
    ExecutionRequest,
    ExecutionResult,
    JudgeUnavailableError,
    build_harness,
    create_code_judge,
    create_disabled_judge,
    create_judge0,
    create_mock_judge,
    create_reference_mock_judge,
    find_task,
    grade_submission,
    parse_harness_output,
    rule_based_task,
    run_visible_tests,
)
from cofoundry_api.coding.tasks import TestCase
from cofoundry_api.config import CodeExecutionConfig
from cofoundry_api.shared import CODING_TASK_KINDS, SKILL_IDS

#: Trusted reference solutions written for these tests (NOT candidate code).
SOLUTIONS: dict[str, dict[str, str]] = {
    "dedupe-events": {
        "javascript": """function dedupeEvents(events) {
  const seen = new Set();
  return events.filter((e) => (seen.has(e.id) ? false : (seen.add(e.id), true)));
}""",
        "python": """def dedupe_events(events):
    seen = set()
    out = []
    for e in events:
        key = (type(e["id"]).__name__, e["id"])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out""",
    },
    "parse-query": {
        "javascript": r"""function parseQuery(query) {
  const decode = (s) => { const v = s.replace(/\+/g, ' '); try { return decodeURIComponent(v); } catch { return v; } };
  const out = {};
  for (const part of query.replace(/^\?/, '').split('&')) {
    if (part === '') continue;
    const at = part.indexOf('=');
    const key = decode(at === -1 ? part : part.slice(0, at));
    const value = at === -1 ? '' : decode(part.slice(at + 1));
    if (!(key in out)) out[key] = value;
    else out[key] = Array.isArray(out[key]) ? [...out[key], value] : [out[key], value];
  }
  return out;
}""",
        "python": """from urllib.parse import unquote_to_bytes


def parse_query(query):
    def decode(s):
        s = s.replace("+", " ")
        if "%" not in s:
            return s
        try:
            return unquote_to_bytes(s).decode("utf-8")
        except UnicodeDecodeError:
            return s
    out = {}
    q = query[1:] if query.startswith("?") else query
    for part in q.split("&"):
        if part == "":
            continue
        key, sep, value = part.partition("=")
        key, value = decode(key), decode(value) if sep else ""
        if key not in out:
            out[key] = value
        elif isinstance(out[key], list):
            out[key].append(value)
        else:
            out[key] = [out[key], value]
    return out""",
    },
    "sliding-window-limit": {
        "javascript": """function allowRequests(timestamps, limit, windowMs) {
  const allowed = []; let head = 0;
  return timestamps.map((t) => {
    while (head < allowed.length && allowed[head] <= t - windowMs) head++;
    if (allowed.length - head < limit) { allowed.push(t); return true; }
    return false;
  });
}""",
        "python": """from collections import deque


def allow_requests(timestamps, limit, window_ms):
    q = deque()
    out = []
    for t in timestamps:
        while q and q[0] <= t - window_ms:
            q.popleft()
        if len(q) < limit:
            q.append(t)
            out.append(True)
        else:
            out.append(False)
    return out""",
    },
    "merge-bookings": {
        "javascript": """function mergeBookings(intervals) {
  const s = intervals.map(([a, b]) => [a, b]).sort((x, y) => x[0] - y[0]);
  const out = [];
  for (const [a, b] of s) { const l = out[out.length - 1]; if (l && a <= l[1]) l[1] = Math.max(l[1], b); else out.push([a, b]); }
  return out;
}""",
        "python": """def merge_bookings(intervals):
    out = []
    for a, b in sorted(([s, e] for s, e in intervals), key=lambda x: x[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out""",
    },
    "keyset-pagination": {
        "javascript": """function paginate(items, limit, cursor) {
  const order = (a, b) => (b.createdAt - a.createdAt) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0);
  let rows = items.slice().sort(order);
  if (cursor !== null && cursor !== undefined) {
    const at = cursor.indexOf(':');
    const cAt = Number(cursor.slice(0, at));
    const cId = cursor.slice(at + 1);
    rows = rows.filter((r) => r.createdAt < cAt || (r.createdAt === cAt && r.id < cId));
  }
  const page = rows.slice(0, limit);
  const last = page[page.length - 1];
  return { items: page.map((r) => r.id), nextCursor: rows.length > limit && last ? `${last.createdAt}:${last.id}` : null };
}""",
        "python": """def paginate(items, limit, cursor):
    rows = sorted(items, key=lambda r: (r["createdAt"], r["id"]), reverse=True)
    if cursor is not None:
        at, _, cid = cursor.partition(":")
        c_at = int(at)
        rows = [r for r in rows if r["createdAt"] < c_at or (r["createdAt"] == c_at and r["id"] < cid)]
    page = rows[:limit]
    nxt = f'{page[-1]["createdAt"]}:{page[-1]["id"]}' if len(rows) > limit and page else None
    return {"items": [r["id"] for r in page], "nextCursor": nxt}""",
    },
    "token-authorization": {
        "javascript": r"""function authorizeRequests(headers, sessions, now, scope) {
  const byToken = new Map(sessions.map((s) => [s.token, s]));
  const shape = /^[A-Za-z0-9\-._~+/]+=*$/;
  return headers.map((h) => {
    if (h === null || h === undefined || h.trim() === '') return { ok: false, error: 'missing' };
    const sp = h.indexOf(' ');
    const token = sp === -1 ? '' : h.slice(sp + 1);
    if (sp === -1 || h.slice(0, sp).toLowerCase() !== 'bearer' || !shape.test(token)) {
      return { ok: false, error: 'malformed' };
    }
    const s = byToken.get(token);
    if (!s) return { ok: false, error: 'invalid' };
    if (s.revoked) return { ok: false, error: 'revoked' };
    if (now >= s.expiresAt) return { ok: false, error: 'expired' };
    if (!s.scopes.includes(scope)) return { ok: false, error: 'forbidden' };
    return { ok: true, userId: s.userId };
  });
}""",
        "python": r"""import re

SHAPE = re.compile(r"[A-Za-z0-9\-._~+/]+=*")


def authorize_requests(headers, sessions, now, scope):
    by_token = {s["token"]: s for s in sessions}
    out = []
    for h in headers:
        if h is None or h.strip() == "":
            out.append({"ok": False, "error": "missing"})
            continue
        sp = h.find(" ")
        token = h[sp + 1:] if sp != -1 else ""
        if sp == -1 or h[:sp].lower() != "bearer" or not SHAPE.fullmatch(token):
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
    return out""",
    },
    "mongo-query-filter": {
        "javascript": """function filterDocuments(docs, query) {
  const MISSING = Symbol('missing');
  const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const lookup = (doc, path) => {
    let cur = doc;
    for (const part of path.split('.')) {
      if (cur === null || typeof cur !== 'object' || Array.isArray(cur) || !own(cur, part)) return MISSING;
      cur = cur[part];
    }
    return cur;
  };
  const values = (v) => (Array.isArray(v) ? v : [v]);
  const eq = (v, t) => (v === MISSING ? t === null : values(v).some((x) => x === t));
  const cmp = (v, t, op) => v !== MISSING && values(v).some((x) => {
    const same = (typeof x === 'number' && typeof t === 'number') || (typeof x === 'string' && typeof t === 'string');
    if (!same) return false;
    return op === '$gt' ? x > t : op === '$gte' ? x >= t : op === '$lt' ? x < t : x <= t;
  });
  const isOps = (c) => c !== null && typeof c === 'object' && !Array.isArray(c)
    && Object.keys(c).length > 0 && Object.keys(c).every((k) => k.startsWith('$'));
  const condition = (v, c) => {
    if (!isOps(c)) return eq(v, c);
    return Object.entries(c).every(([op, t]) => {
      switch (op) {
        case '$eq': return eq(v, t);
        case '$ne': return !eq(v, t);
        case '$gt': case '$gte': case '$lt': case '$lte': return cmp(v, t, op);
        case '$in': return t.some((x) => eq(v, x));
        case '$nin': return !t.some((x) => eq(v, x));
        case '$exists': return (v !== MISSING) === Boolean(t);
        default: return false;
      }
    });
  };
  const matches = (doc, q) => Object.entries(q).every(([k, c]) => {
    if (k === '$and') return c.every((sub) => matches(doc, sub));
    if (k === '$or') return c.some((sub) => matches(doc, sub));
    return condition(lookup(doc, k), c);
  });
  return docs.filter((d) => matches(d, query));
}""",
        "python": """MISSING = object()


def lookup(doc, path):
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def same(a, b):
    if is_num(a) and is_num(b):
        return a == b
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return type(a) is type(b) and not isinstance(a, (dict, list)) and a == b


def eq(v, t):
    if v is MISSING:
        return t is None
    return any(same(x, t) for x in (v if isinstance(v, list) else [v]))


def cmp(v, t, op):
    if v is MISSING:
        return False
    for x in v if isinstance(v, list) else [v]:
        if (is_num(x) and is_num(t)) or (isinstance(x, str) and isinstance(t, str)):
            if {"$gt": x > t, "$gte": x >= t, "$lt": x < t, "$lte": x <= t}[op]:
                return True
    return False


def condition(v, c):
    if not (isinstance(c, dict) and c and all(k.startswith("$") for k in c)):
        return eq(v, c)
    for op, t in c.items():
        if op == "$eq":
            ok = eq(v, t)
        elif op == "$ne":
            ok = not eq(v, t)
        elif op in ("$gt", "$gte", "$lt", "$lte"):
            ok = cmp(v, t, op)
        elif op == "$in":
            ok = any(eq(v, x) for x in t)
        elif op == "$nin":
            ok = not any(eq(v, x) for x in t)
        elif op == "$exists":
            ok = (v is not MISSING) == bool(t)
        else:
            ok = False
        if not ok:
            return False
    return True


def matches(doc, q):
    for k, c in q.items():
        if k == "$and":
            if not all(matches(doc, s) for s in c):
                return False
        elif k == "$or":
            if not any(matches(doc, s) for s in c):
                return False
        elif not condition(lookup(doc, k), c):
            return False
    return True


def filter_documents(docs, query):
    return [d for d in docs if matches(d, query)]""",
    },
    "sql-revenue-report": {
        "javascript": """function revenueByCustomer(orders, minTotal) {
  const rows = new Map();
  for (const o of orders) {
    if (o.status !== 'paid' && o.status !== 'refunded') continue;
    let row = rows.get(o.customerId);
    if (!row) { row = { customerId: o.customerId, total: 0, orders: 0 }; rows.set(o.customerId, row); }
    row.total += o.amount;
    row.orders += 1;
  }
  return [...rows.values()].filter((r) => r.total >= minTotal).sort((a, b) =>
    (b.total - a.total) || (a.customerId < b.customerId ? -1 : a.customerId > b.customerId ? 1 : 0));
}""",
        "python": """def revenue_by_customer(orders, min_total):
    rows = {}
    for o in orders:
        if o["status"] not in ("paid", "refunded"):
            continue
        row = rows.setdefault(o["customerId"], {"customerId": o["customerId"], "total": 0, "orders": 0})
        row["total"] += o["amount"]
        row["orders"] += 1
    kept = [r for r in rows.values() if r["total"] >= min_total]
    return sorted(kept, key=lambda r: (-r["total"], r["customerId"]))""",
    },
}

TASK_IDS = [t.id for t in CODING_TASKS]


class TestCodingTaskBank:
    @pytest.mark.parametrize("task_id", TASK_IDS)
    def test_every_expected_value_matches_the_trusted_reference(self, task_id):
        task = find_task(task_id)
        for t in [*task.visible_tests, *task.hidden_tests]:
            assert task.reference(*json.loads(json.dumps(t.args))) == t.expected, t.name

    @pytest.mark.parametrize("task_id", [t.id for t in CODING_TASKS if t.performance])
    def test_performance_expectations_match_the_reference(self, task_id):
        """Runs the task's own trusted Python setup and summary code around the reference."""
        task = find_task(task_id)
        ns: dict[str, Any] = {}
        exec(task.performance.setup["python"], ns)  # noqa: S102 - trusted task-bank code
        ns["__cf_r"] = task.reference(*ns["__cf_args"])
        summary = eval(task.performance.summarize["python"], ns)  # noqa: S307 - trusted
        assert summary == task.performance.expected

    def test_has_hidden_edge_cases_and_performance_checks_where_efficiency_matters(self):
        for t in CODING_TASKS:
            assert len(t.hidden_tests) >= 3
            assert len(t.visible_tests) >= 2
            assert list(t.starter_code) == ["javascript", "python"]
            assert list(t.function_name) == ["javascript", "python"]
            assert set(t.skills) <= set(SKILL_IDS), t.id
            assert t.kind in CODING_TASK_KINDS and 1 <= t.difficulty <= 5
            # A "bad" mock run returns null for every test, so no expected value may be null.
            assert all(c.expected is not None for c in [*t.visible_tests, *t.hidden_tests])
        assert len({t.id for t in CODING_TASKS}) == len(CODING_TASKS)
        assert find_task("merge-bookings").kind == "improve_efficiency"
        assert find_task("merge-bookings").performance is not None
        assert find_task("nope") is None

    def test_the_bank_covers_more_role_skills(self):
        """L43: tasks for REST pagination, authentication, MongoDB-style queries and SQL, each
        with a performance check, in both languages."""
        covered = {s for t in CODING_TASKS for s in t.skills}
        assert {"rest-api", "authentication", "mongodb", "sql", "testing", "debugging"} <= covered
        for task_id in ("keyset-pagination", "token-authorization", "mongo-query-filter",
                        "sql-revenue-report"):
            t = find_task(task_id)
            assert t is not None and t.performance is not None, task_id
            assert set(t.performance.setup) == set(t.performance.summarize) == {"javascript", "python"}
        assert len(CODING_TASKS) >= 7

    def test_falls_back_to_a_deterministic_rule_based_choice(self):
        assert rule_based_task(["rest-api", "system-design", "nodejs"]).id == "sliding-window-limit"
        assert rule_based_task([]).id == "dedupe-events"  # ties by id
        # Roles needing skills the original bank did not test now get a task sharing one
        # (before L43 these all fell back to a task with no overlap at all).
        for role in (["mongodb", "authentication"], ["authentication"], ["sql"], ["mongodb"],
                     ["sql", "debugging"]):
            assert set(rule_based_task(role).skills) & set(role), role
        assert rule_based_task(["authentication"]).id == "token-authorization"
        assert rule_based_task(["mongodb", "authentication"]).id == "keyset-pagination"  # ties by id


# --- Harness verification ---------------------------------------------------------------------
# These run ONLY trusted code from this repository — the reference solutions above and the task
# starters — through the real harness with local node/python, to prove the generated harness
# programs are correct. Candidate code is never executed on the host: in the product, code only
# runs inside the configured Judge0 sandbox.

NODE = shutil.which("node")


def run_trusted(req: ExecutionRequest) -> str:
    if req.language == "javascript":
        cmd = [NODE, "-e", req.source]
    else:
        cmd = [sys.executable, "-I", "-c", req.source]
    try:
        done = subprocess.run(
            cmd, input=req.stdin, capture_output=True, text=True, encoding="utf-8", timeout=20,
            check=False,
        )
        return done.stdout
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        return out.decode() if isinstance(out, bytes) else out


def trusted_judge() -> CodeJudge:
    return create_mock_judge(
        lambda req: ExecutionResult(
            status="accepted", stdout=run_trusted(req), stderr="", time_sec=0.1, memory_kb=1
        )
    )


LANGUAGES = ["python", *(["javascript"] if NODE else [])]


class TestHarnessPrograms:
    @pytest.mark.parametrize("language", LANGUAGES)
    @pytest.mark.parametrize("task_id", TASK_IDS)
    async def test_reference_solution_passes_every_test(self, language, task_id):
        task = find_task(task_id)
        graded = await grade_submission(trusted_judge(), task, language, SOLUTIONS[task_id][language])
        failed = [t for t in graded.tests if t.outcome != "passed"]
        assert failed == [], failed
        assert graded.status == "completed"
        expected_count = len(task.visible_tests) + len(task.hidden_tests) + (1 if task.performance else 0)
        assert len(graded.tests) == expected_count

    @pytest.mark.parametrize("language", LANGUAGES)
    @pytest.mark.parametrize("task_id", ["dedupe-events", "keyset-pagination", "token-authorization",
                                         "mongo-query-filter", "sql-revenue-report"])
    async def test_starter_code_fails_the_hidden_cases(self, language, task_id):
        # Functional tests only: the slow starters would just run into the perf time limit.
        task = replace(find_task(task_id), performance=None)
        graded = await grade_submission(trusted_judge(), task, language, task.starter_code[language])
        assert any(t.category == "hidden" and t.outcome != "passed" for t in graded.tests)

    @pytest.mark.skipif(NODE is None, reason="node is not installed")
    async def test_reports_a_missing_function_clearly(self):
        task = find_task("parse-query")
        graded = await run_visible_tests(trusted_judge(), task, "javascript", "function wrongName() {}")
        assert graded.tests[0].message == "Define a function named parseQuery."
        assert graded.status == "runtime_error"

    async def test_reports_a_missing_python_function_and_raised_errors(self):
        task = find_task("parse-query")
        graded = await run_visible_tests(trusted_judge(), task, "python", "def wrong(): pass")
        assert graded.tests[0].message == "Define a function named parse_query."
        boom = await run_visible_tests(
            trusted_judge(), task, "python", "def parse_query(q):\n    raise ValueError('bad input')"
        )
        assert [t.outcome for t in boom.tests] == ["error", "error"]
        assert boom.tests[0].message == "ValueError: bad input"
        assert boom.tests[0].expected == '{"a":"1","b":"two"}'


class TestResultIntegrity:
    def test_ignores_forged_output_printed_by_candidate_code(self):
        run = build_harness(
            find_task("dedupe-events"),
            "javascript",
            "function dedupeEvents(e){return e}",
            [TestCase("x", [[]], [])],
        )
        forged = f'{run.marker}[{{"ok":true,"v":"[]"}}]\n'
        real = f'{run.marker}[{{"ok":true,"v":"[1]"}}]\n'
        parsed = parse_harness_output(f"{forged}noise\n{real}", run.marker)
        assert parsed == {"entries": [{"ok": True, "v": "[1]"}]}
        assert "expected" not in run.source
        assert run.stdin == "[[[]]]"

    def test_never_sends_hidden_expected_values_into_the_sandbox(self):
        task = find_task("parse-query")
        run = build_harness(task, "python", "def parse_query(q): return {}", task.hidden_tests)
        for t in task.hidden_tests:
            assert json.dumps(t.expected, separators=(",", ":")) not in run.source + run.stdin

    def test_markers_are_random_per_run(self):
        task = find_task("parse-query")
        a = build_harness(task, "python", "", task.visible_tests)
        b = build_harness(task, "python", "", task.visible_tests)
        assert a.marker != b.marker
        assert a.marker.startswith("<<CF_RESULT:") and a.marker.endswith(">>")


class TestGradingOutcomes:
    async def test_reference_mock_judge_passes_or_fails_everything(self):
        judge = create_reference_mock_judge()
        for task in CODING_TASKS:
            good = await grade_submission(judge, task, "python", "MOCK_REFERENCE")
            assert {t.outcome for t in good.tests} == {"passed"}
            bad = await grade_submission(judge, task, "javascript", "anything")
            assert {t.outcome for t in bad.tests} == {"failed"}
            hidden = [t for t in bad.tests if t.category == "hidden"]
            assert all(t.expected is None and t.actual is None for t in hidden)
            visible = [t for t in bad.tests if t.category == "visible"]
            assert all(t.expected is not None and t.actual == "null" for t in visible)

    async def test_compile_errors_skip_the_performance_run(self):
        judge = create_reference_mock_judge()
        task = find_task("dedupe-events")
        graded = await grade_submission(judge, task, "python", "MOCK_COMPILE_ERROR")
        assert graded.status == "compile_error"
        assert graded.compile_error is True
        assert graded.diagnostics == "SyntaxError: Unexpected token (mock)"
        assert graded.tests[-1].category == "performance"
        assert graded.tests[-1].message == "Not run: the code did not compile."
        assert all(t.message == "The code did not compile." for t in graded.tests[:-1])
        assert len(judge.requests) == 1

    async def test_timeouts(self):
        judge = create_reference_mock_judge()
        task = find_task("sliding-window-limit")
        graded = await grade_submission(judge, task, "javascript", "MOCK_TIMEOUT")
        assert graded.status == "timeout"
        assert [t.outcome for t in graded.tests] == ["timeout"] * 6 + ["timeout"]
        assert graded.tests[-1].message == "Did not finish within 3 CPU seconds."
        assert judge.requests[-1].cpu_seconds == 3 and judge.requests[-1].wall_seconds == 8
        assert judge.requests[0].cpu_seconds == 5 and judge.requests[0].memory_kb == 256_000

    async def test_performance_internal_error_is_not_the_candidates_failure(self):
        calls = 0
        ref = create_reference_mock_judge()

        async def answer(req: ExecutionRequest):
            nonlocal calls
            calls += 1
            if calls == 2:
                return ExecutionResult("internal_error", "", "", None, None)
            return await ref.execute(req)

        judge = create_mock_judge(answer)
        graded = await grade_submission(judge, find_task("dedupe-events"), "python", "MOCK_REFERENCE")
        assert graded.status == "internal_error"
        assert len(graded.tests) == 5  # no performance entry

    async def test_missing_results_and_large_outputs(self):
        task = find_task("parse-query")
        run_marker: dict[str, str] = {}

        def answer(req: ExecutionRequest):
            marker = req.source.split("process.stdout.write('\\n", 1)[1].split("'", 1)[0]
            run_marker["m"] = marker
            payload = [{"ok": True, "v": json.dumps("y" * 600)}]
            return ExecutionResult("accepted", f"{marker}{json.dumps(payload)}\n", "  warn \n", 0, 0)

        graded = await run_visible_tests(create_mock_judge(answer), task, "javascript", "x")
        assert graded.tests[0].outcome == "failed"
        assert graded.tests[0].actual.endswith("…") and len(graded.tests[0].actual) == 501
        assert graded.tests[1].message == "No result."
        assert graded.diagnostics == "warn"

    async def test_program_that_stops_before_reporting(self):
        judge = create_mock_judge(lambda req: ExecutionResult("runtime_error", "", "Boom", 0, 0))
        graded = await run_visible_tests(judge, find_task("parse-query"), "python", "x")
        assert graded.status == "runtime_error"
        assert graded.tests[0].message == "The program stopped before reporting results."
        judge = create_mock_judge(lambda req: ExecutionResult("accepted", "no marker", "", 0, 0))
        graded = await run_visible_tests(judge, find_task("parse-query"), "python", "x")
        assert graded.status == "runtime_error"


# --- Sandbox adapters ---------------------------------------------------------------------------

JUDGE_URL = "http://127.0.0.1:8126"
judge_seen: list[dict[str, Any]] = []
reply: dict[str, Any] = {"status": 201, "body": {}}


async def judge_handler(request: httpx.Request) -> httpx.Response:
    judge_seen.append(
        {
            "url": request.url.raw_path.decode(),
            "token": request.headers.get("x-auth-token"),
            "body": json.loads(await request.aread()),
        }
    )
    return httpx.Response(reply["status"], json=reply["body"])


def b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


def judge():
    return create_judge0(
        JUDGE_URL, "judge-token", {"javascript": 63, "python": 71}, 5000,
        transport=httpx.MockTransport(judge_handler),
    )


REQ = ExecutionRequest(
    language="python", source="print(1)", stdin="[]", cpu_seconds=5, wall_seconds=10, memory_kb=256000
)


class TestSandboxAdapters:
    async def test_submits_with_network_disabled_strict_limits_base64_and_the_auth_token(self):
        reply.update(
            status=201,
            body={"stdout": b64("1\n"), "stderr": None, "compile_output": None,
                  "status": {"id": 3}, "time": "0.02", "memory": 3000},
        )
        r = await judge().execute(REQ)
        assert (r.status, r.stdout, r.time_sec, r.memory_kb) == ("accepted", "1\n", 0.02, 3000)
        sent = judge_seen[-1]
        assert sent["url"] == "/submissions?base64_encoded=true&wait=true"
        assert sent["token"] == "judge-token"
        body = sent["body"]
        assert body["language_id"] == 71
        assert body["source_code"] == b64("print(1)")
        assert body["enable_network"] is False
        assert (body["cpu_time_limit"], body["wall_time_limit"], body["memory_limit"]) == (5, 10, 256000)
        assert body["max_file_size"] == 1024
        assert body["max_processes_and_or_threads"] == 60

    @pytest.mark.parametrize(
        ("sid", "stderr", "status"),
        [
            (5, "", "timeout"),
            (6, "", "compile_error"),
            (11, "SyntaxError: invalid syntax", "compile_error"),
            (11, "MemoryError", "memory_limit"),
            (12, "boom", "runtime_error"),
            (13, "", "internal_error"),
        ],
    )
    async def test_maps_judge0_status(self, sid, stderr, status):
        reply.update(status=201, body={"stdout": None, "stderr": b64(stderr), "status": {"id": sid}})
        assert (await judge().execute(REQ)).status == status

    async def test_missing_status_is_an_internal_error(self):
        reply.update(status=201, body={"stdout": b64("x"), "time": None, "memory": "n/a"})
        r = await judge().execute(REQ)
        assert (r.status, r.stdout, r.time_sec, r.memory_kb) == ("internal_error", "x", None, None)

    async def test_treats_sandbox_outages_as_unavailable_never_as_a_result(self):
        reply.update(status=503, body={})
        with pytest.raises(JudgeUnavailableError, match="busy"):
            await judge().execute(REQ)
        reply.update(status=401, body={})
        with pytest.raises(JudgeUnavailableError, match=r"refused the run \(401\)"):
            await judge().execute(REQ)

        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        down = create_judge0(JUDGE_URL, None, {"javascript": 63, "python": 71}, 500,
                             transport=httpx.MockTransport(refuse))
        with pytest.raises(JudgeUnavailableError, match="unreachable"):
            await down.execute(REQ)

    async def test_the_disabled_judge_refuses_to_run_anything(self):
        d = create_disabled_judge()
        assert d.available is False
        with pytest.raises(JudgeUnavailableError, match="no secure sandbox"):
            await d.execute(REQ)

    def test_factory(self):
        ids = {"javascript": 63, "python": 71}
        assert create_code_judge(CodeExecutionConfig("disabled", None, None, ids, 1000)).available is False
        assert create_code_judge(CodeExecutionConfig("mock", None, None, ids, 1000)).provider_id == "mock"
        j = create_code_judge(CodeExecutionConfig("judge0", "https://judge.example/base/", "t", ids, 1000))
        assert j.provider_id == "judge0"
        assert j._endpoint == "https://judge.example/base/submissions?base64_encoded=true&wait=true"
