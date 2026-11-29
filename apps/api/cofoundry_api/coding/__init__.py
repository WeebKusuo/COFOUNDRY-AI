"""Coding round: task bank, sandboxed judge (Judge0) and deterministic grading (port of
apps/server/src/coding)."""

from __future__ import annotations

from ..config import CodeExecutionConfig
from .grading import (
    GradedTest,
    GradeResult,
    HarnessRun,
    build_harness,
    create_reference_mock_judge,
    grade_submission,
    parse_harness_output,
    run_visible_tests,
)
from .judge import (
    EXECUTION_DISABLED_MESSAGE,
    OUTPUT_LIMIT_BYTES,
    CodeJudge,
    DisabledJudge,
    ExecutionRequest,
    ExecutionResult,
    Judge0Judge,
    JudgeStatus,
    JudgeUnavailableError,
    MockJudge,
    bound,
    create_disabled_judge,
    create_judge0,
    create_mock_judge,
)
from .tasks import (
    CODING_TASKS,
    TASK_BANK_VERSION,
    CodingTask,
    PerformanceCheck,
    TestCase,
    find_task,
    rule_based_task,
)


def create_code_judge(config: CodeExecutionConfig) -> CodeJudge:
    if config.provider == "judge0":
        return create_judge0(
            config.judge0_url or "",
            config.judge0_auth_token,
            config.language_ids,
            config.timeout_ms,
        )
    # Test double (refused in production by config.py); never executes code.
    if config.provider == "mock":
        return create_reference_mock_judge()
    return create_disabled_judge()


__all__ = [
    "create_code_judge",
    "GradedTest",
    "GradeResult",
    "HarnessRun",
    "build_harness",
    "create_reference_mock_judge",
    "grade_submission",
    "parse_harness_output",
    "run_visible_tests",
    "EXECUTION_DISABLED_MESSAGE",
    "OUTPUT_LIMIT_BYTES",
    "CodeJudge",
    "DisabledJudge",
    "ExecutionRequest",
    "ExecutionResult",
    "Judge0Judge",
    "JudgeStatus",
    "JudgeUnavailableError",
    "MockJudge",
    "bound",
    "create_disabled_judge",
    "create_judge0",
    "create_mock_judge",
    "CODING_TASKS",
    "TASK_BANK_VERSION",
    "CodingTask",
    "PerformanceCheck",
    "TestCase",
    "find_task",
    "rule_based_task",
]
