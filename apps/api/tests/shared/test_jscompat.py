"""Extra tests for the places where a naive Python translation would differ from the TS/V8
behaviour (rounding, number formatting, regex classes, NFKC/trim, UTF-16 lengths, URLs, dates).

Expected values were taken from Node 24 running the original TS sources.
"""

from __future__ import annotations

import math
import typing
from datetime import UTC, datetime, timedelta, timezone

import pytest

import cofoundry_api.shared as shared
from cofoundry_api.shared import _jscompat as js
from cofoundry_api.shared import (
    check_https_url,
    deadline_issue,
    format_bytes,
    format_inr,
    format_match_score,
    format_score,
    looks_like_prompt_injection,
    normalize_text,
    redact_contact_details,
    redact_for_ai,
    resolve_skill_id,
    sanitize_resume_filename,
    weighted_level_score,
)

# --- Math.round / toFixed / number formatting ------------------------------------------------


@pytest.mark.parametrize(
    ("x", "expected"),
    [
        (0.5, 1),
        (1.5, 2),
        (2.5, 3),  # Python round(2.5) == 2
        (-0.5, 0),
        (-1.5, -1),
        (-2.5, -2),
        (0.49999999999999994, 0),  # floor(x + 0.5) would give 1
        (4503599627370495.5, 4503599627370496),
        (333333.3333333333, 333333),
    ],
)
def test_js_round_ties_toward_positive_infinity(x: float, expected: int) -> None:
    assert js.js_round(x) == expected


def test_js_round_passes_through_non_finite() -> None:
    assert math.isnan(js.js_round(math.nan))
    assert js.js_round(math.inf) == math.inf


@pytest.mark.parametrize(
    ("x", "digits", "expected"),
    [
        (0.125, 2, "0.13"),  # exact binary tie: away from zero (Python's format gives 0.12)
        (2.5, 0, "3"),
        (1.005, 2, "1.00"),  # binary value is below 1.005
        (-0.0, 2, "0.00"),
        (-1.5, 0, "-2"),
        (1e21, 2, "1e+21"),
        (123.456, 1, "123.5"),
    ],
)
def test_js_to_fixed(x: float, digits: int, expected: str) -> None:
    assert js.js_to_fixed(x, digits) == expected


@pytest.mark.parametrize(
    ("x", "expected"),
    [
        (5.0, "5"),
        (1e21, "1e+21"),
        (1e-7, "1e-7"),
        (0.000001, "0.000001"),
        (123.456, "123.456"),
        (-0.0, "0"),
        (2**53, "9007199254740992"),
        (True, "true"),
    ],
)
def test_js_number_to_string(x: float, expected: str) -> None:
    assert js.js_number_to_string(x) == expected


@pytest.mark.parametrize(
    ("x", "expected"),
    [(0.125, "0.13"), (66.665, "66.67"), (81.75, "81.75"), (-0.001, "0.00"), (99.995, "100.00")],
)
def test_score_formatting_uses_math_round(x: float, expected: str) -> None:
    assert format_match_score(x) == expected
    assert format_score(x) == expected


def test_format_score_none() -> None:
    assert format_score(None) == "—"


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (200_000, "₹2,000"),
        (12_345_678, "₹1,23,456.78"),
        (100_000_000_000, "₹1,00,00,00,000"),  # Indian grouping
        (-50, "₹-0.50"),
        (1234.5, "₹12.35"),  # Intl rounds the shortest decimal 12.345 half-expand
        (0.5, "₹0.01"),
        (0, "₹0"),
    ],
)
def test_format_inr_matches_intl_en_in(amount: float, expected: str) -> None:
    assert format_inr(amount) == expected


def test_locale_formatting_in_publish_messages() -> None:
    gaps = shared.brief_publish_gaps({**shared.empty_brief_draft("T"), "problem": "short"})
    message = next(g["message"] for g in gaps if g["field"] == "problem")
    assert message == "Use 50-3,000 characters."


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1536, "2 KB"),
        (2560, "3 KB"),  # 2.5 -> "3" with toFixed; Python's "%.0f" gives "2"
        (int(2.25 * 1024 * 1024), "2.3 MB"),  # exact tie 2.25 -> "2.3"
    ],
)
def test_format_bytes_uses_to_fixed_rounding(size: int, expected: str) -> None:
    assert format_bytes(size) == expected


# --- Integer checks ---------------------------------------------------------------------------


def test_number_is_integer_rejects_booleans_and_accepts_integral_floats() -> None:
    assert js.is_integer(3) and js.is_integer(3.0)
    assert not js.is_integer(True)
    assert not js.is_integer(3.5)
    assert not js.is_integer(math.inf)
    assert js.is_safe_integer(2**53 - 1)
    assert not js.is_safe_integer(2**53)


def test_rubric_levels_reject_bool_and_accept_integral_float() -> None:
    rubric = shared.CODE_REVIEW_RUBRIC
    assert weighted_level_score({"readability": 4.0, "approach": None, "edge_case_handling": None}, rubric) == 100
    with pytest.raises(ValueError, match="got true"):
        weighted_level_score({"readability": True, "approach": 1, "edge_case_handling": 1}, rubric)
    with pytest.raises(ValueError, match="got 2.5"):
        weighted_level_score({"readability": 2.5, "approach": 1, "edge_case_handling": 1}, rubric)
    # A missing dimension is JS `undefined`, which is not null and therefore invalid.
    with pytest.raises(ValueError, match="got undefined"):
        weighted_level_score({"readability": 1}, rubric)


def test_rubric_micro_units_and_left_fold() -> None:
    # 1/3 weights become 333333 micro-units each; sums are exact integers.
    assert js.js_round((1 / 3) * 1_000_000) == 333333
    assert shared.coding_aggregate(
        {
            "functional": {"passed": 1, "total": 3},
            "efficiency": {"passed": 2, "total": 3},
            "compileError": False,
            "review": {"readability": 1, "approach": 2, "edge_case_handling": 3},
            "noSubmission": False,
        }
    )["score"] == 42.5  # value produced by the TS implementation


# --- Whitespace, NFKC and UTF-16 --------------------------------------------------------------


def test_trim_uses_the_ecmascript_whitespace_set() -> None:
    # U+FEFF is JS whitespace (str.strip keeps it); U+001C and U+0085 are not (str.strip drops them).
    assert normalize_text("\ufeffabc\ufeff") == "abc"
    assert normalize_text("\x1cabc\x85") == "\x1cabc\x85"
    assert resolve_skill_id("\ufeffjs") == "javascript"
    assert resolve_skill_id("\x85js") is None


def test_nfkc_then_trim() -> None:
    assert normalize_text("\u3000ＮＯＤＥ\u2003") == "NODE"  # ideographic / em space become spaces
    assert resolve_skill_id("ＮＯＤＥ") == "nodejs"


def test_utf16_length_helpers() -> None:
    assert js.utf16_len("a😀") == 3
    assert js.utf16_slice("ab😀", 3) == "ab\ud83d"  # JS slice can leave a lone surrogate


def test_url_length_limit_counts_utf16_units() -> None:
    # 20 + 1014 * 2 = 2048 UTF-16 units is accepted; one more astral character is too long.
    assert check_https_url("https://example.com/" + "😀" * 1014)["ok"] is True
    assert check_https_url("https://example.com/" + "😀" * 1015) == {"ok": False, "reason": "too_long"}


def test_sanitize_filename_uses_js_whitespace_and_trims() -> None:
    assert sanitize_resume_filename("\ufeff cv \u2028 final .pdf") == "cv final .pdf"


# --- Regular expressions ---------------------------------------------------------------------


def test_js_regex_dollar_never_matches_before_a_trailing_newline() -> None:
    pattern = js.compile_js_regex(r"\.pdf$", "i")
    assert pattern.search("x.pdf\n") is None
    assert pattern.search("x.PDF") is not None


def test_js_regex_multiline_uses_js_line_terminators() -> None:
    pattern = js.compile_js_regex(r"^name:", "im")
    assert pattern.search("a\rName: x") is not None  # CR starts a line in JS
    assert pattern.search("a\u2028name: x") is not None
    assert pattern.search("a name: x") is None


def test_js_regex_word_boundary_and_digits_are_ascii() -> None:
    assert js.compile_js_regex(r"\b\d{4}\b").search("\u0661\u0662\u0663\u0664") is None  # Arabic-Indic digits
    assert js.compile_js_regex(r"\bfoo\b").search("éfooé") is not None  # é is not a JS \w
    # Case-insensitive matching never folds a non-ASCII letter onto ASCII (Kelvin sign, long s).
    assert js.compile_js_regex(r"kelvin", "i").search("\u212aelvin") is None
    assert js.compile_js_regex(r"system", "i").search("\u017fystem") is None


def test_js_regex_whitespace_class() -> None:
    ws = js.compile_js_regex(r"\s")
    assert ws.search("\ufeff") is not None
    assert ws.search("\x1c") is None and ws.search("\x85") is None


def test_redaction_is_not_fooled_by_unicode_digits_or_whitespace() -> None:
    # Arabic-Indic digits are not \d in JS, so they are not phone numbers.
    text = "Call \u0669\u0668\u0667\u0666\u0665\u0664\u0663\u0662\u0661\u0660 now"
    assert redact_contact_details(text)["text"] == text
    assert looks_like_prompt_injection("system\ufeffprompt") is True
    assert looks_like_prompt_injection("system\x85prompt") is False


def test_labelled_fields_respect_js_line_terminators() -> None:
    result = redact_for_ai("x\u2028Name: Asha\u2029y")
    # "^" matches after U+2028; the greedy "[^LF]{1,300}" then runs through U+2029 to the end.
    assert result["text"] == "x\u2028Name: [removed]"
    assert result["counts"]["labelledPersonalFields"] == 1


def test_known_name_boundaries_use_unicode_letters_and_numbers() -> None:
    result = redact_for_ai("Ana2 Ana _Ana_ Ana\u0301 ÉAna", known_names=["Ana Ba"])
    # Digits and letters are boundaries-breaking; "_" and combining marks are not \p{L}/\p{N}.
    assert result["text"] == "Ana2 [name] _[name]_ [name]\u0301 ÉAna"
    assert redact_for_ai("Élodie ÉLODIE", known_names=["Élodie Ñúñez"])["text"] == "[name] ÉLODIE"


def test_prompt_injection_inspects_only_the_first_20000_utf16_units() -> None:
    assert looks_like_prompt_injection("😀" * 10_000 + "jailbreak") is False
    assert looks_like_prompt_injection("😀" * 9_995 + "jailbreak") is True


# --- URLs (WHATWG parser) --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://example.com", "https://example.com/"),
        ("HTTPS://EXAMPLE.com:443/a/../b/./c?q=a b'", "https://example.com/b/c?q=a%20b%27"),
        ("https:example.com/x y", "https://example.com/x%20y"),
        ("https://ex%41mple.com/", "https://example.com/"),
        ("https://exämple.com/ü", "https://xn--exmple-cua.com/%C3%BC"),
        ("https://faß.de/", "https://xn--fa-hia.de/"),  # non-transitional IDNA
        ("https://ＥＸＡＭＰＬＥ.com/", "https://example.com/"),
        ("https://@example.com/", "https://example.com/"),
        ("https://example.com:0443/", "https://example.com/"),
        ("https://ex\tample.com/", "https://example.com/"),
        ("  https://example.com/  ", "https://example.com/"),
        ("https://e.com/%2e%2E/a/.%2e/b", "https://e.com/b"),
        ("https://e.com/{}|^`", "https://e.com/%7B%7D|%5E%60"),
    ],
)
def test_https_url_serialisation_matches_whatwg(raw: str, expected: str) -> None:
    assert check_https_url(raw) == {"ok": True, "url": expected}


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("https://0177.0.0.1/", "ip_literal"),  # octal IPv4
        ("https://[::ffff:1.2.3.4]/", "ip_literal"),
        ("https://1.2.3.256/", "invalid"),
        ("https://example.0x/", "invalid"),  # ends in a number but is not IPv4
        ("https://[1::2::3]/", "invalid"),
        ("https://ex%00ample.com/", "invalid"),
        ("https://xn--a.com/", "invalid"),
        ("https://e.com:65536/", "invalid"),
        ("ftp://exa mple.com", "invalid"),
        ("https://LOCALHOST./", "local_host"),
        ("https://printer.LOCAL./", "local_host"),
        ("https://e.com/#", "fragment"),
        ("https://:@example.com/", None),  # empty credentials are not credentials
    ],
)
def test_https_url_rejections_match_whatwg(raw: str, reason: str | None) -> None:
    result = check_https_url(raw)
    if reason is None:
        assert result["ok"] is True
    else:
        assert result == {"ok": False, "reason": reason}


# --- Dates -----------------------------------------------------------------------------------

NOW = datetime(2025, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-01-01T00:00:00Z", 1704067200000),
        ("2024-01-01T00:00:00.123456Z", 1704067200123),  # truncated to ms
        ("2024-01-01T00:00:00.1Z", 1704067200100),
        ("2024-02-31T00:00:00Z", 1709337600000),  # day overflow like V8
        ("2024-01-01T24:00:00Z", 1704153600000),
        ("+002024-01-01T00:00:00Z", 1704067200000),
        ("-000001-01-01T00:00:00Z", -62198755200000),
        ("2024-01-01T00:00:00+0530", 1704047400000),
        ("2024-01-01t00:00:00z", 1704067200000),
        ("2024-01-01", 1704067200000),  # date-only forms are UTC
    ],
)
def test_js_date_parse(value: str, expected: int) -> None:
    assert js.js_date_parse(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "2024-01-32T00:00:00Z",
        "2024-01-01T24:00:01Z",
        "2024-01-01T00:00:60Z",
        "2024-01-01T00:00:00+24:00",
        "-000000-01-01T00:00:00Z",
        "+275760-09-13T00:00:00.001Z",
        "2024-1-1T00:00:00Z",
    ],
)
def test_js_date_parse_rejects(value: str) -> None:
    assert math.isnan(js.js_date_parse(value))


def test_deadline_issue_window() -> None:
    assert deadline_issue("2025-01-05T00:00:00Z", NOW) is None
    assert deadline_issue("2025-01-01T00:00:00Z", NOW) == {
        "field": "deadline",
        "message": "The deadline must be in the future.",
    }
    assert deadline_issue("2025-01-15T00:00:00.001Z", NOW) == {
        "field": "deadline",
        "message": "The deadline must be within 14 days.",
    }
    assert deadline_issue("2025-01-15T00:00:00Z", NOW) is None
    # A local date-time without an explicit offset is rejected, whatever Date.parse thinks.
    assert deadline_issue("2025-01-05T00:00:00", NOW) == {
        "field": "deadline",
        "message": "Enter a valid date and time.",
    }
    # Offsets are honoured and `now` may use any timezone.
    ist = timezone(timedelta(hours=5, minutes=30))
    assert deadline_issue("2025-01-01T05:30:00.001+05:30", NOW.astimezone(ist)) is None


def test_deadline_issue_requires_an_aware_now() -> None:
    with pytest.raises(ValueError):
        deadline_issue("2025-01-05T00:00:00Z", datetime(2025, 1, 1))  # noqa: DTZ001


# --- Literal aliases mirror the constant tuples ----------------------------------------------

TUPLE_LITERAL_PAIRS = [
    ("USER_ROLES", "UserRole"),
    ("SKILL_IDS", "SkillId"),
    ("INDUSTRY_TAGS", "IndustryTag"),
    ("MISSION_TAGS", "MissionTag"),
    ("ERROR_CODES", "ErrorCode"),
    ("ACCOUNT_STATUSES", "AccountStatus"),
    ("ACCOUNT_MODES", "AccountMode"),
    ("BRIEF_STATUSES", "BriefStatus"),
    ("COMPENSATION_TYPES", "CompensationType"),
    ("RESUME_EXTRACTION_STATUSES", "ResumeExtractionStatus"),
    ("INTERVIEW_STATUSES", "InterviewStatus"),
    ("EVALUATION_STATUSES", "EvaluationStatus"),
    ("INTERVIEW_ACTIONS", "InterviewAction"),
    ("CANCELLATION_REASONS", "CancellationReason"),
    ("INTERVIEW_CONSENT_ITEMS", "InterviewConsentItem"),
    ("QUESTION_TYPES", "QuestionType"),
    ("ANSWER_SIGNALS", "AnswerSignal"),
    ("TURN_INTENTS", "TurnIntent"),
    ("QUESTION_PREPARATION_STATUSES", "QuestionPreparationStatus"),
    ("CODE_LANGUAGES", "CodeLanguage"),
    ("CODING_TASK_KINDS", "CodingTaskKind"),
    ("GATE_CODES", "GateCode"),
    ("MATCH_GROUPS", "MatchGroup"),
    ("TECHNICAL_DIMENSIONS", "TechnicalDimension"),
    ("COMMUNICATION_DIMENSIONS", "CommunicationDimension"),
    ("CODE_REVIEW_DIMENSIONS", "CodeReviewDimension"),
    ("EVIDENCE_LEVELS", "EvidenceLevel"),
    ("MATCH_REQUEST_STATUSES", "MatchRequestStatus"),
    ("REQUEST_WITHDRAW_REASONS", "RequestWithdrawReason"),
    ("MATCH_REQUEST_ACTIONS", "MatchRequestAction"),
    ("MATCH_STATUSES", "MatchStatus"),
    ("MATCH_END_REASONS", "MatchEndReason"),
    ("MATCH_ACTIONS", "MatchAction"),
    ("SPRINT_STATUSES", "SprintStatus"),
    ("SPRINT_TERMINAL_REASONS", "SprintTerminalReason"),
    ("SPRINT_ACTIONS", "SprintAction"),
    ("CRITERION_OUTCOMES", "CriterionOutcome"),
    ("CASE_KINDS", "CaseKind"),
    ("REPORT_TARGET_TYPES", "ReportTargetType"),
    ("CORRECTION_TARGET_TYPES", "CorrectionTargetType"),
    ("REPORT_CATEGORIES", "ReportCategory"),
    ("CASE_STATUSES", "CaseStatus"),
]


@pytest.mark.parametrize(("constant", "alias"), TUPLE_LITERAL_PAIRS)
def test_literal_alias_matches_tuple(constant: str, alias: str) -> None:
    assert typing.get_args(getattr(shared, alias)) == getattr(shared, constant)


def test_label_maps_cover_their_enumerations() -> None:
    pairs = [
        (shared.COMPENSATION_TYPE_LABELS, shared.COMPENSATION_TYPES),
        (shared.QUESTION_TYPE_LABELS, shared.QUESTION_TYPES),
        (shared.TURN_INTENT_LABELS, shared.TURN_INTENTS),
        (shared.CODE_LANGUAGE_LABELS, shared.CODE_LANGUAGES),
        (shared.CODING_TASK_KIND_LABELS, shared.CODING_TASK_KINDS),
        (shared.GATE_LABELS, shared.GATE_CODES),
        (shared.EVIDENCE_LEVEL_LABELS, shared.EVIDENCE_LEVELS),
        (shared.MATCH_REQUEST_STATUS_LABELS, shared.MATCH_REQUEST_STATUSES),
        (shared.MATCH_STATUS_LABELS, shared.MATCH_STATUSES),
        (shared.MATCH_END_REASON_LABELS, shared.MATCH_END_REASONS),
        (shared.SPRINT_STATUS_LABELS, shared.SPRINT_STATUSES),
        (shared.SPRINT_TERMINAL_REASON_LABELS, shared.SPRINT_TERMINAL_REASONS),
        (shared.CRITERION_OUTCOME_LABELS, shared.CRITERION_OUTCOMES),
        (shared.CASE_TARGET_TYPE_LABELS, shared.REPORT_TARGET_TYPES),
        (shared.REPORT_CATEGORY_LABELS, shared.REPORT_CATEGORIES),
        (shared.CASE_STATUS_LABELS, shared.CASE_STATUSES),
        (shared.ERROR_STATUS, shared.ERROR_CODES),
    ]
    for labels, values in pairs:
        assert tuple(labels) == values


def test_constants_are_read_only() -> None:
    with pytest.raises(TypeError):
        shared.LIMITS["urlMaxChars"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        shared.TECHNICAL_RUBRIC["correctness"]["weight"] = 1  # type: ignore[index]


def test_empty_brief_draft_returns_a_fresh_mutable_compensation() -> None:
    draft = shared.empty_brief_draft()
    draft["compensation"]["amountMinor"] = 5
    assert shared.DEFAULT_COMPENSATION["amountMinor"] is None
    assert shared.empty_brief_draft()["compensation"]["amountMinor"] is None


def test_resolve_skill_id_ignores_object_prototype_keys() -> None:
    # Deliberate divergence: in TS SKILL_ALIASES['constructor'] hits Object.prototype.
    assert resolve_skill_id("constructor") is None
    assert resolve_skill_id("__proto__") is None
