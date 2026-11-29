"""Deterministic test grading (Phase 9). Port of apps/server/src/coding/grading.ts.

Candidate code is wrapped in a small trusted harness that calls the task function for each
test's arguments and prints the JSON-encoded results after a per-run random marker. The harness
NEVER receives expected values: outputs are compared on the server, so printing fake results
cannot pass a test without producing the right value.

Score aggregation (rubric micro-units, rounding) is NOT done here: grading only produces the
per-test outcomes; ``cofoundry_api.shared.rubric.coding_aggregate`` turns them into scores.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from ..ai._js import js_parse, js_stringify, js_trim, utf16_len, utf16_slice
from ..ai.abort import AbortSignal
from .judge import (
    CodeJudge,
    ExecutionRequest,
    ExecutionResult,
    JudgeUnavailableError,
    MockJudge,
    bound,
    create_mock_judge,
)
from .tasks import CODING_TASKS, CodingTask, TestCase

__all__ = [
    "HarnessRun",
    "build_harness",
    "parse_harness_output",
    "HarnessEntry",
    "GradedTest",
    "GradeResult",
    "run_visible_tests",
    "grade_submission",
    "create_reference_mock_judge",
    "JudgeUnavailableError",
    "same_json",
]

MARK_PREFIX = "<<CF_RESULT:"

TestCategory = Literal["visible", "hidden", "performance"]


@dataclass(frozen=True)
class HarnessRun:
    source: str
    stdin: str
    marker: str


def _js_harness(task: CodingTask, code: str, marker: str, perf: bool) -> str:
    fn = task.function_name["javascript"]
    if perf:
        p = task.performance
        assert p is not None
        body = f"""{p.setup["javascript"]}
    let __cf_r;
    try {{ __cf_r = __cf_fn(...__cf_args); __cf_out.push({{ ok: true, v: JSON.stringify({p.summarize["javascript"]}) ?? null }}); }}
    catch (e) {{ __cf_out.push({{ ok: false, e: String(e && e.name || 'Error') + ': ' + String(e && e.message || e).slice(0, 300) }}); }}"""
    else:
        body = """const __cf_input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
    for (const __cf_args of __cf_input) {
      try { const __cf_v = __cf_fn(...__cf_args); const __cf_s = JSON.stringify(__cf_v); __cf_out.push(__cf_s === undefined ? { ok: false, e: 'TypeError: function returned undefined' } : { ok: true, v: __cf_s }); }
      catch (e) { __cf_out.push({ ok: false, e: String(e && e.name || 'Error') + ': ' + String(e && e.message || e).slice(0, 300) }); }
    }"""
    return f"""// cf-task: {task.id}@{task.version}
{code}
;(() => {{
  const __cf_out = [];
  let __cf_fn;
  try {{ __cf_fn = {fn}; }} catch (e) {{ __cf_fn = undefined; }}
  if (typeof __cf_fn !== 'function') {{
    process.stdout.write('\\n{marker}' + JSON.stringify({{ missing: '{fn}' }}) + '\\n');
    return;
  }}
  {body}
  process.stdout.write('\\n{marker}' + JSON.stringify(__cf_out) + '\\n');
}})();
"""


def _py_harness(task: CodingTask, code: str, marker: str, perf: bool) -> str:
    fn = task.function_name["python"]
    if perf:
        p = task.performance
        assert p is not None
        body = f"""    {p.setup["python"]}
    try:
        __cf_r = __cf_fn(*__cf_args)
        __cf_out.append({{"ok": True, "v": __cf_json.dumps({p.summarize["python"]})}})
    except BaseException as __cf_e:
        __cf_out.append({{"ok": False, "e": (type(__cf_e).__name__ + ": " + str(__cf_e))[:300]}})"""
    else:
        body = """    __cf_input = __cf_json.loads(__cf_sys.stdin.read())
    for __cf_args in __cf_input:
        try:
            __cf_out.append({"ok": True, "v": __cf_json.dumps(__cf_fn(*__cf_args))})
        except BaseException as __cf_e:
            __cf_out.append({"ok": False, "e": (type(__cf_e).__name__ + ": " + str(__cf_e))[:300]})"""
    return f"""# cf-task: {task.id}@{task.version}
{code}


def __cf_main():
    import json as __cf_json
    import sys as __cf_sys
    __cf_fn = globals().get("{fn}")
    if not callable(__cf_fn):
        __cf_sys.stdout.write("\\n{marker}" + __cf_json.dumps({{"missing": "{fn}"}}) + "\\n")
        return
    __cf_out = []
{body}
    __cf_sys.stdout.write("\\n{marker}" + __cf_json.dumps(__cf_out) + "\\n")


__cf_main()
"""


def build_harness(
    task: CodingTask,
    language: str,
    code: str,
    tests: Sequence[TestCase] | Literal["performance"],
) -> HarnessRun:
    marker = f"{MARK_PREFIX}{secrets.token_hex(12)}>>"
    perf = tests == "performance"
    source = (
        _js_harness(task, code, marker, perf)
        if language == "javascript"
        else _py_harness(task, code, marker, perf)
    )
    stdin = "[]" if perf else js_stringify([t.args for t in tests])  # type: ignore[union-attr]
    return HarnessRun(source=source, stdin=stdin, marker=marker)


#: ``{"ok": True, "v": str | None}`` or ``{"ok": False, "e": str}``.
HarnessEntry = dict[str, Any]


def parse_harness_output(stdout: str, marker: str) -> dict[str, Any] | None:
    """The LAST marker line wins; anything the candidate printed before it is ignored.

    Returns ``{"entries": [...]}``, ``{"missing": name}`` or None."""
    at = stdout.rfind(marker)
    if at == -1:
        return None
    line = stdout[at + len(marker) :].split("\n")[0]
    try:
        parsed = js_parse(line)
    except ValueError:
        return None
    if isinstance(parsed, list):
        entries: list[HarnessEntry] = []
        for e in parsed:
            if isinstance(e, dict) and e.get("ok") is True:
                v = e.get("v")
                entries.append({"ok": True, "v": v if isinstance(v, str) else None})
            else:
                msg = e.get("e") if isinstance(e, dict) else None
                entries.append(
                    {"ok": False, "e": utf16_slice(msg, 300) if isinstance(msg, str) else "Error"}
                )
        return {"entries": entries}
    if isinstance(parsed, dict) and "missing" in parsed:
        return {"missing": _js_string_of(parsed["missing"])}
    return None


def _js_string_of(v: Any) -> str:
    """``String(v)`` for JSON values."""
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return js_stringify(v)
    if isinstance(v, list):
        return ",".join("" if x is None else _js_string_of(x) for x in v)
    return "[object Object]"


def _deep_equal(a: Any, b: Any) -> bool:
    """``isDeepStrictEqual`` on JSON-parsed values (numbers compare by value, bool is not 1)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_deep_equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_deep_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def same_json(actual_json: str | None, expected: Any) -> bool:
    if actual_json is None:
        return False
    try:
        return _deep_equal(js_parse(actual_json), js_parse(js_stringify(expected)))
    except (ValueError, TypeError):
        return False


@dataclass(frozen=True)
class GradedTest:
    name: str
    category: TestCategory
    outcome: str  # TestOutcome: passed | failed | error | timeout
    #: Only for visible tests (never hidden expected values).
    expected: str | None
    actual: str | None
    message: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "outcome": self.outcome,
            "expected": self.expected,
            "actual": self.actual,
            "message": self.message,
        }


@dataclass(frozen=True)
class GradeResult:
    status: str  # ExecutionStatus
    tests: list[GradedTest]
    diagnostics: str | None
    compile_error: bool

    def to_dict(self) -> dict[str, Any]:
        """camelCase form of the TS ``GradeResult``."""
        return {
            "status": self.status,
            "tests": [t.to_dict() for t in self.tests],
            "diagnostics": self.diagnostics,
            "compileError": self.compile_error,
        }


def _compact(v: Any) -> str:
    s = js_stringify(v)
    return f"{utf16_slice(s, 500)}…" if utf16_len(s) > 500 else s


def _map_status(r: ExecutionResult) -> str:
    return {
        "accepted": "completed",
        "compile_error": "compile_error",
        "timeout": "timeout",
        "memory_limit": "memory_limit",
        "runtime_error": "runtime_error",
    }.get(r.status, "internal_error")


@dataclass(frozen=True)
class _Case:
    name: str
    args: list[Any]
    expected: Any
    category: Literal["visible", "hidden"]


async def _run_cases(
    judge: CodeJudge,
    task: CodingTask,
    language: str,
    code: str,
    cases: list[_Case],
    signal: AbortSignal | None,
) -> GradeResult:
    run = build_harness(
        task, language, code, [TestCase(c.name, c.args, c.expected) for c in cases]
    )
    result = await judge.execute(
        ExecutionRequest(
            language=language,
            source=run.source,
            stdin=run.stdin,
            cpu_seconds=5,
            wall_seconds=10,
            memory_kb=256_000,
        ),
        signal,
    )
    status = _map_status(result)
    stderr = js_trim(result.stderr)
    diagnostics = bound(stderr) if stderr else None
    parsed = (
        parse_harness_output(result.stdout, run.marker)
        if result.status in ("accepted", "runtime_error")
        else None
    )

    def fail_all(outcome: str, message: str) -> list[GradedTest]:
        return [
            GradedTest(
                name=c.name,
                category=c.category,
                outcome=outcome,
                expected=_compact(c.expected) if c.category == "visible" else None,
                actual=None,
                message=message,
            )
            for c in cases
        ]

    if not parsed:
        message = (
            "The code did not compile."
            if status == "compile_error"
            else "Time limit exceeded."
            if status == "timeout"
            else "Memory limit exceeded."
            if status == "memory_limit"
            else "The sandbox reported an internal error."
            if status == "internal_error"
            else "The program stopped before reporting results."
        )
        return GradeResult(
            status="runtime_error" if status == "completed" else status,
            tests=fail_all("timeout" if status == "timeout" else "error", message),
            diagnostics=diagnostics,
            compile_error=status == "compile_error",
        )
    if "missing" in parsed:
        return GradeResult(
            status="runtime_error",
            tests=fail_all("error", f"Define a function named {parsed['missing']}."),
            diagnostics=diagnostics,
            compile_error=False,
        )
    entries = parsed["entries"]
    tests: list[GradedTest] = []
    for i, c in enumerate(cases):
        entry = entries[i] if i < len(entries) else None
        visible = c.category == "visible"
        expected = _compact(c.expected) if visible else None
        if entry is None:
            tests.append(GradedTest(c.name, c.category, "error", expected, None, "No result."))
            continue
        if not entry["ok"]:
            tests.append(
                GradedTest(
                    c.name, c.category, "error", expected, None,
                    entry["e"] if visible else "Raised an error.",
                )
            )
            continue
        v = entry["v"]
        passed = same_json(v, c.expected)
        actual = (
            (f"{utf16_slice(v, 500)}…" if utf16_len(v) > 500 else v)
            if visible and v is not None
            else None
        )
        tests.append(
            GradedTest(c.name, c.category, "passed" if passed else "failed", expected, actual, None)
        )
    return GradeResult(status="completed", tests=tests, diagnostics=diagnostics, compile_error=False)




async def run_visible_tests(
    judge: CodeJudge,
    task: CodingTask,
    language: str,
    code: str,
    signal: AbortSignal | None = None,
) -> GradeResult:
    """Candidate "Run": visible tests only."""
    return await _run_cases(
        judge,
        task,
        language,
        code,
        [_Case(t.name, t.args, t.expected, "visible") for t in task.visible_tests],
        signal,
    )


async def grade_submission(
    judge: CodeJudge,
    task: CodingTask,
    language: str,
    code: str,
    signal: AbortSignal | None = None,
) -> GradeResult:
    """Final grading: visible + hidden functional tests, then the performance check."""
    functional = await _run_cases(
        judge,
        task,
        language,
        code,
        [
            *(_Case(t.name, t.args, t.expected, "visible") for t in task.visible_tests),
            *(_Case(t.name, t.args, t.expected, "hidden") for t in task.hidden_tests),
        ],
        signal,
    )
    perf = task.performance
    if perf is None:
        return functional
    outcome = "error"
    message: str | None = None
    if functional.compile_error:
        message = "Not run: the code did not compile."
    else:
        run = build_harness(task, language, code, "performance")
        result = await judge.execute(
            ExecutionRequest(
                language=language,
                source=run.source,
                stdin=run.stdin,
                cpu_seconds=perf.cpu_seconds,
                wall_seconds=perf.cpu_seconds * 2 + 2,
                memory_kb=256_000,
            ),
            signal,
        )
        # A sandbox fault on the performance run is not the candidate's failure.
        if result.status == "internal_error":
            return replace(functional, status="internal_error")
        if result.status == "timeout":
            outcome = "timeout"
            message = f"Did not finish within {js_stringify(perf.cpu_seconds)} CPU seconds."
        else:
            parsed = parse_harness_output(result.stdout, run.marker)
            entries = parsed.get("entries") if parsed and "entries" in parsed else None
            entry = entries[0] if entries else None
            if entry is not None and entry["ok"]:
                outcome = "passed" if same_json(entry["v"], perf.expected) else "failed"
            else:
                message = (
                    "Memory limit exceeded."
                    if result.status == "memory_limit"
                    else "Raised an error on the large input."
                )
    return replace(
        functional,
        tests=[
            *functional.tests,
            GradedTest(perf.name, "performance", outcome, None, None, message),
        ],
    )


_HEADER = re.compile(r"cf-task: ([a-z0-9-]+)@")
_MARKER = re.compile(r"(<<CF_RESULT:[0-9a-f]+>>)")


def create_reference_mock_judge() -> MockJudge:
    """Mock judge for tests and local E2E only: NEVER executes code. Source containing
    "MOCK_REFERENCE" is answered with the outputs of the trusted reference solution (so a full
    pass can be demonstrated end to end); anything else gets the reference outputs of an
    always-wrong function (every test fails), plus the compile-error/timeout markers of
    create_mock_judge."""

    def answer(req: ExecutionRequest) -> ExecutionResult | None:
        header = _HEADER.search(req.source)
        task = next((t for t in CODING_TASKS if header and t.id == header.group(1)), None)
        marker_match = _MARKER.search(req.source)
        if task is None or marker_match is None:
            return None
        marker = marker_match.group(1)
        passed = "MOCK_REFERENCE" in req.source
        if req.stdin == "[]" and task.performance:
            payload: Any = [
                {"ok": True, "v": js_stringify(task.performance.expected if passed else None)}
            ]
        else:
            args_list = js_parse(req.stdin)
            payload = [
                {"ok": True, "v": js_stringify(task.reference(*args) if passed else None)}
                for args in args_list
            ]
        return ExecutionResult(
            status="accepted",
            stdout=f"mock\n{marker}{js_stringify(payload)}\n",
            stderr="",
            time_sec=0.01,
            memory_kb=1000,
        )

    return create_mock_judge(answer)
