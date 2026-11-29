"""Parity with the TypeScript implementation on recorded inputs.

``data/js_parity_cases.json`` was produced by running the original ``packages/shared/src/*.ts``
on Node 24 (V8) over hand-written edge cases plus randomised inputs (URLs, redaction texts,
filenames, number formatting, ISO dates, rubric aggregation, brief/sprint validation). Each case
is ``[tsFunctionName, args, expectedResult]``. Excluded by construction: date strings that only
V8's implementation-specific legacy parser accepts, and Object.prototype keys passed to
``resolveSkillId`` (both documented divergences, see ``test_jscompat.py``).
"""

from __future__ import annotations

import json
import re
import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import cofoundry_api.shared as shared
from cofoundry_api.shared import _jscompat as js

_DATA = Path(__file__).parent / "data" / "js_parity_cases.json"


def _at(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


# js_parity_cases.json was generated on a machine in Asia/Kolkata (UTC+05:30, no DST). JS reads a
# date-time without an offset as LOCAL time, so those expectations hold only in that zone. Rebase
# such inputs onto the fixture's zone so the test gives the same answer on any machine (CI is UTC).
_FIXTURE_UTC_OFFSET_MS = (5 * 60 + 30) * 60_000
_HAS_OFFSET = re.compile(r"(?:[Zz]|[+-]\d\d:?\d\d)$")


def _date_parse(value: str) -> int | None:
    t = js.js_date_parse(value)
    if math.isnan(t):
        return None
    if "T" in value and not _HAS_OFFSET.search(value):
        as_utc = js.js_date_parse(value + "Z")
        if not math.isnan(as_utc):
            return int(as_utc) - _FIXTURE_UTC_OFFSET_MS
    return int(t)


PORTS: dict[str, Callable[..., Any]] = {
    "checkHttpsUrl": shared.check_https_url,
    "checkSubmissionUrl": shared.check_submission_url,
    "redactContactDetails": shared.redact_contact_details,
    "redactForAi": lambda text, options=None: shared.redact_for_ai(
        text, known_names=(options or {}).get("knownNames")
    ),
    "looksLikePromptInjection": shared.looks_like_prompt_injection,
    "sanitizeResumeFilename": shared.sanitize_resume_filename,
    "normalizeText": shared.normalize_text,
    "normalizeEmail": shared.normalize_email,
    "resolveSkillId": shared.resolve_skill_id,
    "formatInr": shared.format_inr,
    "formatBytes": shared.format_bytes,
    "formatMatchScore": shared.format_match_score,
    "formatScore": shared.format_score,
    "baseContentType": shared.base_content_type,
    "isSupportedAudioType": shared.is_supported_audio_type,
    "dateParse": _date_parse,
    "deadlineIssue": lambda iso, now_ms: shared.deadline_issue(iso, _at(now_ms)),
    "numToString": js.js_number_to_string,
    "toFixed": js.js_to_fixed,
    "mathRound": js.js_round,
    "technicalAggregate": shared.technical_aggregate,
    "codingAggregate": shared.coding_aggregate,
    "overallAggregate": shared.overall_aggregate,
    "communicationScore": shared.communication_score,
    "briefPublishGaps": shared.brief_publish_gaps,
    "compensationIssues": shared.compensation_issues,
    "sprintProposalIssues": lambda i, m, now_ms: shared.sprint_proposal_issues(i, m, _at(now_ms)),
    "hasSkillGap": shared.has_skill_gap,
    "toCompensationTerms": shared.to_compensation_terms,
    "compensationSummary": shared.compensation_summary,
    "isApiErrorBody": shared.is_api_error_body,
    "missingInterviewConsents": shared.missing_interview_consents,
    "overallOutcome": shared.overall_outcome,
    "publicReason": shared.public_reason,
}


def _jsonable(value: Any) -> Any:
    """What JSON.stringify would produce: mappings -> dicts, tuples -> lists, NaN -> null."""
    if isinstance(value, Mapping):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _load() -> list[tuple[str, list[Any], Any]]:
    data = json.loads(_DATA.read_text(encoding="utf-8"))
    return [tuple(c) for c in data["cases"]]  # type: ignore[misc]


CASES = _load()


@pytest.mark.parametrize("function", sorted({c[0] for c in CASES}))
def test_matches_typescript(function: str) -> None:
    port = PORTS[function]
    failures = []
    for name, args, expected in CASES:
        if name != function:
            continue
        actual = _jsonable(port(*args))
        # Number equality as in JSON (1 == 1.0); bool is never a number in the expectations.
        if actual != expected or type(actual) is bool and type(expected) is not bool:
            failures.append((args, expected, actual))
    assert not failures, f"{len(failures)} mismatches, first: {failures[:3]!r}"
