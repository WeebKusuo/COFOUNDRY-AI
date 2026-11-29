"""Code execution port (Phase 9). Port of apps/server/src/coding/judge.ts.

Candidate code is NEVER executed inside the API process or on the API host: the only real
implementation sends it to a self-hosted Judge0 CE instance, which runs each submission in an
isolate sandbox (namespaces + cgroups) with CPU, wall-time, memory, process and file-size limits
and networking disabled per submission. The instance must run on a dedicated, isolated host
(see docs/architecture/CODE_EXECUTION.md).

When no sandbox is configured, execution is DISABLED: runs and hidden tests are reported as
unavailable and no coding score is produced. There is no local fallback.
"""

from __future__ import annotations

import base64
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

from ..ai._js import is_js_number, js_parse, js_stringify, js_trim, utf16_slice
from ..ai.abort import AbortSignal, race
from ..ai.transport.http_json import http_client, is_redirect, parse_url, read_capped
from ..core.logs import outbound_headers

JudgeStatus = Literal[
    "accepted", "compile_error", "runtime_error", "timeout", "memory_limit", "internal_error"
]


@dataclass(frozen=True)
class ExecutionRequest:
    language: str  # CodeLanguage
    source: str
    stdin: str
    cpu_seconds: int | float
    wall_seconds: int | float
    memory_kb: int


@dataclass(frozen=True)
class ExecutionResult:
    status: JudgeStatus
    stdout: str
    stderr: str
    time_sec: float | None
    memory_kb: float | None


class JudgeUnavailableError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class CodeJudge(Protocol):
    provider_id: str
    available: bool
    #: Shown to candidates and in reports when execution is unavailable.
    unavailable_reason: str | None

    async def execute(
        self, req: ExecutionRequest, signal: AbortSignal | None = None
    ) -> ExecutionResult: ...


EXECUTION_DISABLED_MESSAGE = (
    "Code execution is not available: no secure sandbox (Judge0) is configured on this server. "
    "Your code is still saved and reviewed, but tests cannot run and no coding score is produced."
)

OUTPUT_LIMIT_BYTES = 64 * 1024


class DisabledJudge:
    provider_id = "disabled"
    available = False
    unavailable_reason: str | None = EXECUTION_DISABLED_MESSAGE

    async def execute(
        self, req: ExecutionRequest, signal: AbortSignal | None = None  # noqa: ARG002
    ) -> ExecutionResult:
        raise JudgeUnavailableError(EXECUTION_DISABLED_MESSAGE)


def create_disabled_judge() -> DisabledJudge:
    return DisabledJudge()


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


_B64_JUNK = re.compile(r"[^A-Za-z0-9+/]")


def _unb64(s: Any) -> str:
    """``Buffer.from(s, 'base64').toString('utf8')`` (lenient, like Node)."""
    if not isinstance(s, str):
        return ""
    cleaned = s.replace("-", "+").replace("_", "/")
    cleaned = cleaned.split("=", 1)[0]
    cleaned = _B64_JUNK.sub("", cleaned)
    if len(cleaned) % 4 == 1:
        cleaned = cleaned[:-1]
    cleaned += "=" * (-len(cleaned) % 4)
    try:
        return base64.b64decode(cleaned).decode("utf-8", "replace")
    except ValueError:
        return ""


def bound(text: str, max_chars: int = 2_000) -> str:
    """Bounded text (code points), so stored diagnostics stay small."""
    return text if len(text) <= max_chars else f"{text[:max_chars]}\n… (output truncated)"


SYNTAX_ERROR = re.compile(r"\b(SyntaxError|IndentationError|TabError)\b", re.ASCII)
_MEMORY = re.compile(r"MemoryError|heap out of memory|Cannot allocate memory", re.IGNORECASE)
_JS_DECIMAL = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _js_number_of(v: Any) -> float | None:
    """``Number(v)`` for strings/numbers; None unless finite."""
    if isinstance(v, str):
        t = js_trim(v)
        if t == "":
            return 0
        if _JS_DECIMAL.fullmatch(t):
            n = float(t)
            return n if math.isfinite(n) else None
        if re.fullmatch(r"0[xX][0-9a-fA-F]+", t):
            return int(t, 16)
        return None
    if is_js_number(v):
        return v
    return None


class _Unreachable(Exception):
    pass


class Judge0Judge:
    """Judge0 CE adapter: POST /submissions?base64_encoded=true&wait=true. Requires Judge0 >=
    1.13.1 (fixes for CVE-2024-28185/28189) configured with ALLOW_ENABLE_NETWORK=false, an
    AUTHN_TOKEN and ENABLE_WAIT_RESULT=true."""

    provider_id = "judge0"
    available = True
    unavailable_reason: str | None = None

    def __init__(
        self,
        url: str,
        auth_token: str | None,
        language_ids: Mapping[str, int],
        timeout_ms: int,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        base = parse_url(url)
        path = base.pathname[:-1] if base.pathname.endswith("/") else base.pathname
        self._endpoint = f"{base.origin}{path}/submissions?base64_encoded=true&wait=true"
        self._auth_token = auth_token
        self._language_ids = dict(language_ids)
        self._timeout_ms = timeout_ms
        self._transport = transport

    async def execute(
        self, req: ExecutionRequest, signal: AbortSignal | None = None
    ) -> ExecutionResult:
        timeout = AbortSignal.timeout(self._timeout_ms)
        combined = AbortSignal.any([signal, timeout])
        # X-Request-Id correlates the sandbox's logs with the API request that ran the code.
        headers = {"content-type": "application/json", **outbound_headers()}
        if self._auth_token:
            headers["x-auth-token"] = self._auth_token
        body = {
            "source_code": _b64(req.source),
            "language_id": self._language_ids.get(req.language),
            "stdin": _b64(req.stdin),
            "cpu_time_limit": req.cpu_seconds,
            "cpu_extra_time": 0.5,
            "wall_time_limit": req.wall_seconds,
            "memory_limit": req.memory_kb,
            "stack_limit": 64_000,
            "max_processes_and_or_threads": 60,
            "max_file_size": 1_024,
            "enable_network": False,
            "number_of_runs": 1,
            "redirect_stderr_to_stdout": False,
        }
        content = js_stringify(body).encode("utf-8")

        async def do() -> Any:
            try:
                async with http_client(self._transport) as client:
                    async with client.stream(
                        "POST", self._endpoint, headers=headers, content=content
                    ) as res:
                        status = res.status_code
                        if is_redirect(status):
                            raise _Unreachable()
                        if status == 429 or status >= 500:
                            raise JudgeUnavailableError(
                                "The code execution sandbox is busy. Try again shortly."
                            )
                        if not 200 <= status < 300:
                            raise JudgeUnavailableError(
                                f"The code execution sandbox refused the run ({status})."
                            )
                        try:
                            return js_parse(await read_capped(res, 4 * OUTPUT_LIMIT_BYTES))
                        except (httpx.HTTPError, OSError):
                            raise
                        except Exception:  # noqa: BLE001
                            raise JudgeUnavailableError(
                                "The code execution sandbox returned an invalid response."
                            ) from None
            except (httpx.HTTPError, OSError) as exc:
                raise _Unreachable() from exc

        try:
            data = await race(do(), combined)
        except JudgeUnavailableError:
            raise
        except Exception:  # noqa: BLE001 - network failure, timeout or cancellation
            raise JudgeUnavailableError(
                "The code execution sandbox is unreachable. Try again shortly."
            ) from None

        if data is None:
            # JS: null.status throws inside execute (a TypeError, not JudgeUnavailableError).
            raise TypeError("Cannot read properties of null")
        d = data if isinstance(data, dict) else {}
        status_obj = d.get("status")
        sid = status_obj.get("id") if isinstance(status_obj, dict) else None
        id_ = sid if is_js_number(sid) else 13
        stdout = _unb64(d.get("stdout"))
        stderr = _unb64(d.get("stderr")) + _unb64(d.get("compile_output"))
        status: JudgeStatus
        if id_ == 3:
            status = "accepted"
        elif id_ == 5:
            status = "timeout"
        elif id_ == 6:
            status = "compile_error"
        elif 7 <= id_ <= 12:
            if SYNTAX_ERROR.search(stderr):
                status = "compile_error"
            elif _MEMORY.search(stderr):
                status = "memory_limit"
            else:
                status = "runtime_error"
        else:
            status = "internal_error"
        return ExecutionResult(
            status=status,
            stdout=utf16_slice(stdout, OUTPUT_LIMIT_BYTES),
            stderr=utf16_slice(stderr, OUTPUT_LIMIT_BYTES),
            time_sec=_js_number_of(d.get("time")),
            memory_kb=_js_number_of(d.get("memory")),
        )


def create_judge0(
    url: str,
    auth_token: str | None,
    language_ids: Mapping[str, int],
    timeout_ms: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Judge0Judge:
    return Judge0Judge(url, auth_token, language_ids, timeout_ms, transport=transport)


class MockJudge:
    """Deterministic test double — FOR AUTOMATED TESTS AND LOCAL E2E ONLY (refused in
    production). It NEVER executes code. It answers from markers: source containing
    "MOCK_COMPILE_ERROR" fails to compile, "MOCK_TIMEOUT" times out; otherwise it echoes the
    expected outputs it is given via ``answer`` (tests supply them) or reports every test as
    failed. Every request is recorded in ``requests``."""

    provider_id = "mock"
    available = True
    unavailable_reason: str | None = None

    def __init__(
        self, answer: Callable[[ExecutionRequest], ExecutionResult | None] | None = None
    ) -> None:
        self._answer = answer or (lambda req: None)
        self.requests: list[ExecutionRequest] = []

    async def execute(
        self, req: ExecutionRequest, signal: AbortSignal | None = None  # noqa: ARG002
    ) -> ExecutionResult:
        self.requests.append(req)
        if "MOCK_COMPILE_ERROR" in req.source:
            return ExecutionResult(
                status="compile_error",
                stdout="",
                stderr="SyntaxError: Unexpected token (mock)",
                time_sec=0,
                memory_kb=0,
            )
        if "MOCK_TIMEOUT" in req.source:
            return ExecutionResult(
                status="timeout", stdout="", stderr="", time_sec=req.cpu_seconds, memory_kb=0
            )
        result = self._answer(req)
        if hasattr(result, "__await__"):
            result = await result  # type: ignore[misc]
        return result or ExecutionResult(
            status="accepted", stdout="", stderr="", time_sec=0.01, memory_kb=1000
        )


def create_mock_judge(
    answer: Callable[[ExecutionRequest], ExecutionResult | None] | None = None,
) -> MockJudge:
    return MockJudge(answer)
