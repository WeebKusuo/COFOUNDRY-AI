"""Collaboration contracts (Phases 11-13; Implementation Contract v3.0 Sections 11-13, 16, 20).

Port of ``packages/shared/src/collaboration.ts``.

One pair, one request, one match: a founder sends a collaboration request for an evaluated
interview; the candidate accepts (creating exactly one Match) or declines; the founder may
withdraw while pending; pending requests expire after 7 days. A match holds at most one
versioned TrialSprint whose terms both participants approve by version AND canonical hash.

Ported as ``TypedDict``: the shapes the pure rules read (``SprintProposalInput``,
``FieldIssue``, ``CriterionResult``, ``SubmissionUrlCheck``). The view DTOs (``MatchRequestView``,
``MatchView``, ``SprintView``, ...) and request bodies are API models owned by the collaboration
module.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict, TypeVar

from ._jscompat import compile_js_regex, epoch_ms, is_integer, is_safe_integer, js_date_parse, js_trim
from .brief import BRIEF_LIMITS, TRIAL_CAP_HOURS, CompensationTerms, CompensationType
from .constants import CURRENCY
from .text import text_length as _chars
from .url import HttpsUrlRejection, check_https_url

__all__ = [
    "COLLABORATION_CONTRACT_VERSION",
    "COLLABORATION_LIMITS",
    "MATCH_REQUEST_STATUSES",
    "MatchRequestStatus",
    "MATCH_REQUEST_STATUS_LABELS",
    "REQUEST_WITHDRAW_REASONS",
    "RequestWithdrawReason",
    "MATCH_REQUEST_ACTIONS",
    "MatchRequestAction",
    "MATCH_STATUSES",
    "MatchStatus",
    "MATCH_STATUS_LABELS",
    "MATCH_END_REASONS",
    "MatchEndReason",
    "MATCH_END_REASON_LABELS",
    "MATCH_ACTIONS",
    "MatchAction",
    "SPRINT_LIMITS",
    "SPRINT_STATUSES",
    "SprintStatus",
    "TERMINAL_SPRINT_STATUSES",
    "SPRINT_STATUS_LABELS",
    "SPRINT_TERMINAL_REASONS",
    "SprintTerminalReason",
    "SPRINT_TERMINAL_REASON_LABELS",
    "public_reason",
    "SPRINT_ACTIONS",
    "SprintAction",
    "CRITERION_OUTCOMES",
    "CriterionOutcome",
    "CRITERION_OUTCOME_LABELS",
    "SPRINT_HOUR_CAP_NOTICE",
    "ACKNOWLEDGEMENT_NOTICE",
    "SUBMISSION_ATTESTATION",
    "MATCH_NOT_EMPLOYMENT_NOTICE",
    "SprintProposalInput",
    "CriterionResult",
    "FieldIssue",
    "overall_outcome",
    "is_non_monetary",
    "compensation_issues",
    "deadline_issue",
    "sprint_proposal_issues",
    "SubmissionUrlOk",
    "SubmissionUrlRejected",
    "SubmissionUrlCheck",
    "check_submission_url",
]

COLLABORATION_CONTRACT_VERSION: Final = "collaboration-v1"

COLLABORATION_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "requestTtlMs": 7 * 24 * 3600_000,
        "requestMessageMax": 1_000,
        "reasonMax": 500,
        "endReasonMin": 1,
        "requestsPerFounderPerDay": 20,
        # Active match with no sprint after 30 days ends (reason inactivity).
        "dormantMatchMs": 30 * 24 * 3600_000,
    }
)

# --- Requests -------------------------------------------------------------------------------

MATCH_REQUEST_STATUSES: Final = ("pending", "accepted", "declined", "withdrawn", "expired")
MatchRequestStatus = Literal["pending", "accepted", "declined", "withdrawn", "expired"]

MATCH_REQUEST_STATUS_LABELS: Final[Mapping[MatchRequestStatus, str]] = MappingProxyType(
    {
        "pending": "Waiting for the candidate",
        "accepted": "Accepted — matched",
        "declined": "Declined",
        "withdrawn": "Withdrawn",
        "expired": "Expired",
    }
)

# Why a request was withdrawn: by the founder, or automatically (Section 11).
REQUEST_WITHDRAW_REASONS: Final = (
    "founder_withdrew",
    "brief_closed",
    "blocked",
    "account_suspended",
    # View-only: blocks and suspensions are never named to the other person (Section 21).
    "unavailable",
)
RequestWithdrawReason = Literal[
    "founder_withdrew", "brief_closed", "blocked", "account_suspended", "unavailable"
]

MATCH_REQUEST_ACTIONS: Final = ("accept", "decline", "withdraw", "view_match")
MatchRequestAction = Literal["accept", "decline", "withdraw", "view_match"]

# --- Matches --------------------------------------------------------------------------------

MATCH_STATUSES: Final = ("active", "completed", "ended")
MatchStatus = Literal["active", "completed", "ended"]

MATCH_STATUS_LABELS: Final[Mapping[MatchStatus, str]] = MappingProxyType(
    {
        "active": "Active",
        "completed": "Completed",
        "ended": "Ended",
    }
)

MATCH_END_REASONS: Final = (
    "participant_ended",
    "sprint_rejected",
    "sprint_cancelled",
    "inactivity",
    # The brief closed while the request was being accepted (race; Section 25).
    "brief_closed",
    "blocked",
    "account_suspended",
    # View-only: blocks and suspensions are never named to the other person (Section 21).
    "unavailable",
)
MatchEndReason = Literal[
    "participant_ended",
    "sprint_rejected",
    "sprint_cancelled",
    "inactivity",
    "brief_closed",
    "blocked",
    "account_suspended",
    "unavailable",
]

MATCH_END_REASON_LABELS: Final[Mapping[MatchEndReason, str]] = MappingProxyType(
    {
        "participant_ended": "Ended by a participant",
        "sprint_rejected": "The trial sprint proposal was rejected",
        "sprint_cancelled": "The trial sprint was cancelled",
        "inactivity": "No trial sprint was agreed within 30 days",
        "brief_closed": "The brief closed while the request was being accepted",
        "blocked": "This collaboration is no longer available",
        "account_suspended": "This collaboration is no longer available",
        "unavailable": "This collaboration is no longer available",
    }
)

MATCH_ACTIONS: Final = ("end", "propose_sprint")
MatchAction = Literal["end", "propose_sprint"]

# --- Sprints --------------------------------------------------------------------------------

SPRINT_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "titleMax": 100,
        "scopeMin": 50,
        "scopeMax": 2_000,
        "itemsMin": 1,
        "itemsMax": 5,
        "itemMax": 300,
        "hoursMin": 1,
        "hoursMax": TRIAL_CAP_HOURS,
        # Deadline must be after now and at most 14 days ahead at send and approve.
        "deadlineMaxMs": 14 * 24 * 3600_000,
        "reviewWindowMs": 7 * 24 * 3600_000,
        "acknowledgementWindowMs": 7 * 24 * 3600_000,
        "noteMax": 2_000,
        "reviewReasonMax": 500,
        "reviewSummaryMax": 2_000,
        "disagreementMax": 500,
    }
)

SPRINT_STATUSES: Final = (
    "proposed",
    "awaiting_approval",
    "active",
    "submitted",
    "reviewed",
    "completed",
    "rejected",
    "cancelled",
)
SprintStatus = Literal[
    "proposed",
    "awaiting_approval",
    "active",
    "submitted",
    "reviewed",
    "completed",
    "rejected",
    "cancelled",
]

TERMINAL_SPRINT_STATUSES: Final[tuple[SprintStatus, ...]] = ("completed", "rejected", "cancelled")

SPRINT_STATUS_LABELS: Final[Mapping[SprintStatus, str]] = MappingProxyType(
    {
        "proposed": "Draft proposal",
        "awaiting_approval": "Waiting for approval",
        "active": "Active — work in progress",
        "submitted": "Submitted — waiting for review",
        "reviewed": "Reviewed — waiting for acknowledgements",
        "completed": "Completed trial",
        "rejected": "Proposal rejected",
        "cancelled": "Cancelled",
    }
)

SPRINT_TERMINAL_REASONS: Final = (
    "rejected",
    "participant_cancelled",
    "proposal_expired",
    "deadline_missed",
    "review_timeout",
    "acknowledgement_timeout",
    "match_ended",
    "blocked",
    "account_suspended",
    "completed",
    # View-only: blocks and suspensions are never named to the other person (Section 21).
    "unavailable",
)
SprintTerminalReason = Literal[
    "rejected",
    "participant_cancelled",
    "proposal_expired",
    "deadline_missed",
    "review_timeout",
    "acknowledgement_timeout",
    "match_ended",
    "blocked",
    "account_suspended",
    "completed",
    "unavailable",
]

SPRINT_TERMINAL_REASON_LABELS: Final[Mapping[SprintTerminalReason, str]] = MappingProxyType(
    {
        "rejected": "The proposal was rejected",
        "participant_cancelled": "Cancelled by a participant",
        "proposal_expired": "The deadline passed before both approved",
        "deadline_missed": "The deadline passed without a submission",
        "review_timeout": "The founder did not review within 7 days",
        "acknowledgement_timeout": "The outcome was not acknowledged by both within 7 days",
        "match_ended": "The match ended",
        "blocked": "This collaboration is no longer available",
        "account_suspended": "This collaboration is no longer available",
        "completed": "Completed",
        "unavailable": "This collaboration is no longer available",
    }
)

_R = TypeVar("_R", bound=str)


def public_reason(reason: _R) -> _R | Literal["unavailable"]:
    """Blocks and suspensions are shown to participants only as "no longer available"."""
    return "unavailable" if reason in ("blocked", "account_suspended") else reason


SPRINT_ACTIONS: Final = (
    "edit",
    "send",
    "approve",
    "reject",
    "cancel",
    "submit",
    "review",
    "acknowledge",
)
SprintAction = Literal[
    "edit", "send", "approve", "reject", "cancel", "submit", "review", "acknowledge"
]

CRITERION_OUTCOMES: Final = ("met", "partially_met", "not_met")
CriterionOutcome = Literal["met", "partially_met", "not_met"]
CRITERION_OUTCOME_LABELS: Final[Mapping[CriterionOutcome, str]] = MappingProxyType(
    {
        "met": "Met",
        "partially_met": "Partially met",
        "not_met": "Not met",
    }
)

# Section 13 fixed notices.
SPRINT_HOUR_CAP_NOTICE: Final = (
    "Stop at the agreed hour cap and discuss any unfinished work; do not silently extend the trial."
)
ACKNOWLEDGEMENT_NOTICE: Final = (
    "Acknowledging records that you received the outcome. It is not agreement; add a note if you "
    "disagree."
)
SUBMISSION_ATTESTATION: Final = (
    "The founder may view this link, and it contains no third-party secrets."
)
MATCH_NOT_EMPLOYMENT_NOTICE: Final = (
    "A match is consent to collaborate on the displayed terms, not agreement to employment or "
    "equity."
)


class SprintProposalInput(TypedDict):
    """Proposal fields as entered (create / PATCH changes). Criteria ids are server-generated."""

    title: str
    scope: str
    deliverables: list[str]
    criteria: list[str]
    expectedHours: int
    #: ISO 8601 UTC.
    deadline: str
    compensation: CompensationTerms


class CriterionResult(TypedDict):
    criterionId: str
    outcome: CriterionOutcome
    reason: str


# --- Pure rules (shared by server validation and the UI) ------------------------------------


class FieldIssue(TypedDict):
    field: str
    message: str


def overall_outcome(results: Sequence[Mapping[str, Any]]) -> CriterionOutcome:
    """Section 13: overall outcome is met only if every criterion is met, not_met if all are
    not_met."""
    if len(results) > 0 and all(r["outcome"] == "met" for r in results):
        return "met"
    if len(results) > 0 and all(r["outcome"] == "not_met" for r in results):
        return "not_met"
    return "partially_met"


def is_non_monetary(c: CompensationTerms | Mapping[str, Any]) -> bool:
    return c["type"] != "paid"


_COMP_RANK: Final[Mapping[CompensationType, int]] = MappingProxyType(
    {"unpaid": 0, "credit_reference": 1, "paid": 2}
)


def _or_empty(value: Any) -> Any:
    """``value ?? ''``."""
    return "" if value is None else value


def compensation_issues(
    minimum: CompensationTerms | Mapping[str, Any],
    proposed: CompensationTerms | Mapping[str, Any],
) -> list[FieldIssue]:
    """Section 13 brief-versus-sprint rule: keep the same type and details, or improve
    credit_reference/unpaid to paid.

    For paid briefs the amount cannot decrease and paymentDueDays cannot increase; currency
    stays INR. Returns the problems (empty = allowed).
    """
    lim = BRIEF_LIMITS
    issues: list[FieldIssue] = []
    if proposed["type"] == "paid":
        amount = proposed.get("amountMinor")
        if not is_safe_integer(amount) or amount < 1:
            issues.append({"field": "compensation.amountMinor", "message": "Enter the amount in INR."})
        if proposed.get("currency") != CURRENCY:
            issues.append({"field": "compensation.currency", "message": "Currency must be INR."})
        due = proposed.get("paymentDueDays")
        if (
            not is_integer(due)
            or due < lim["paymentDueDaysMin"]
            or due > lim["paymentDueDaysMax"]
        ):
            issues.append(
                {
                    "field": "compensation.paymentDueDays",
                    "message": (
                        f"Set payment due {lim['paymentDueDaysMin']}-{lim['paymentDueDaysMax']} "
                        "days after submission."
                    ),
                }
            )
        note = _chars(_or_empty(proposed.get("methodNote")))
        if note < 1 or note > lim["methodNoteMax"]:
            issues.append({"field": "compensation.methodNote", "message": "Describe how you will pay."})
    elif proposed["type"] == "credit_reference":
        n = _chars(_or_empty(proposed.get("benefitDescription")))
        if n < lim["benefitDescriptionMin"] or n > lim["benefitDescriptionMax"]:
            issues.append(
                {
                    "field": "compensation.benefitDescription",
                    "message": (
                        "Describe the credit or reference in "
                        f"{lim['benefitDescriptionMin']}-{lim['benefitDescriptionMax']} characters."
                    ),
                }
            )
    if len(issues) > 0:
        return issues

    if proposed["type"] != minimum["type"] and proposed["type"] != "paid":
        # Only "same type" or an improvement to paid is allowed (Section 13).
        return [
            {
                "field": "compensation.type",
                "message": (
                    "The sprint cannot offer less than the brief promised."
                    if _COMP_RANK[proposed["type"]] < _COMP_RANK[minimum["type"]]
                    else "Keep the brief’s compensation type, or offer payment instead."
                ),
            }
        ]
    if minimum["type"] == "paid" and proposed["type"] == "paid":
        if proposed["amountMinor"] < minimum["amountMinor"]:
            issues.append(
                {
                    "field": "compensation.amountMinor",
                    "message": "The amount cannot be lower than the brief’s.",
                }
            )
        if proposed["paymentDueDays"] > minimum["paymentDueDays"]:
            issues.append(
                {
                    "field": "compensation.paymentDueDays",
                    "message": "Payment cannot be due later than the brief promised.",
                }
            )
        # Other paid-term changes need a new brief (Section 13).
        if js_trim(proposed["methodNote"]) != js_trim(minimum["methodNote"]):
            issues.append(
                {
                    "field": "compensation.methodNote",
                    "message": (
                        "Keep the brief’s payment method; other paid-term changes need a new brief."
                    ),
                }
            )
    if (
        minimum["type"] == "credit_reference"
        and proposed["type"] == "credit_reference"
        and proposed["benefitDescription"] != minimum["benefitDescription"]
    ):
        issues.append(
            {
                "field": "compensation.benefitDescription",
                "message": "Keep the brief’s credit/reference terms, or offer payment instead.",
            }
        )
    return issues


_EXPLICIT_OFFSET: Final = compile_js_regex(r"Z$|[+-]\d{2}:\d{2}$")


def deadline_issue(deadline_iso: str, now: datetime) -> FieldIssue | None:
    """Section 13 deadline rule at send and approve: after now and at most 14 days ahead.

    Returns an issue or None. ``now`` must be a timezone-aware ``datetime``; the deadline is
    parsed like JS ``Date.parse`` (see ``_jscompat.js_date_parse``) and must carry an explicit
    ``Z`` or ``+HH:MM`` offset.
    """
    t = js_date_parse(deadline_iso)
    if not math.isfinite(t) or _EXPLICIT_OFFSET.search(deadline_iso) is None:
        return {"field": "deadline", "message": "Enter a valid date and time."}
    now_ms = epoch_ms(now)
    if t <= now_ms:
        return {"field": "deadline", "message": "The deadline must be in the future."}
    if t > now_ms + SPRINT_LIMITS["deadlineMaxMs"]:
        return {"field": "deadline", "message": "The deadline must be within 14 days."}
    return None


def sprint_proposal_issues(
    input: SprintProposalInput | Mapping[str, Any],  # noqa: A002
    minimum: CompensationTerms | Mapping[str, Any],
    now: datetime,
) -> list[FieldIssue]:
    """Validates proposal fields (lengths, counts, hours, compensation floor, deadline window)."""
    lim = SPRINT_LIMITS
    issues: list[FieldIssue] = []
    title = _chars(js_trim(input["title"]))
    if title < 1 or title > lim["titleMax"]:
        issues.append({"field": "title", "message": f"Use 1-{lim['titleMax']} characters."})
    scope = _chars(js_trim(input["scope"]))
    if scope < lim["scopeMin"] or scope > lim["scopeMax"]:
        issues.append(
            {
                "field": "scope",
                "message": f"Describe the scope in {lim['scopeMin']}-{lim['scopeMax']} characters.",
            }
        )
    for key in ("deliverables", "criteria"):
        items = input[key]
        if len(items) < lim["itemsMin"] or len(items) > lim["itemsMax"]:
            issues.append(
                {"field": key, "message": f"List {lim['itemsMin']}-{lim['itemsMax']} items."}
            )
        for i, item in enumerate(items):
            n = _chars(js_trim(item))
            if n < 1 or n > lim["itemMax"]:
                issues.append(
                    {"field": f"{key}.{i}", "message": f"Use 1-{lim['itemMax']} characters."}
                )
    hours = input["expectedHours"]
    if not is_integer(hours) or hours < lim["hoursMin"] or hours > lim["hoursMax"]:
        issues.append(
            {
                "field": "expectedHours",
                "message": (
                    "Expected effort is a whole number of total hours, "
                    f"{lim['hoursMin']}-{lim['hoursMax']}."
                ),
            }
        )
    d = deadline_issue(input["deadline"], now)
    if d:
        issues.append(d)
    issues.extend(compensation_issues(minimum, input["compensation"]))
    return issues


class SubmissionUrlOk(TypedDict):
    ok: Literal[True]
    url: str


class SubmissionUrlRejected(TypedDict):
    ok: Literal[False]
    message: str


SubmissionUrlCheck = SubmissionUrlOk | SubmissionUrlRejected

_SUBMISSION_URL_MESSAGES: Final[Mapping[HttpsUrlRejection, str]] = MappingProxyType(
    {
        "too_long": "Use at most 2,048 characters.",
        "invalid": "Enter a full link starting with https://.",
        "not_https": "Only https:// links are accepted.",
        "credentials": "Remove the username or password from the link.",
        "fragment": "Remove the #fragment from the link.",
        "port": "Links with a custom port are not accepted.",
        "local_host": "Use a public host name (no localhost or .local).",
        "ip_literal": "Use a host name, not an IP address.",
    }
)


def check_submission_url(raw: str) -> SubmissionUrlCheck:
    """Section 23 rules for the single sprint deliverable link (never fetched by the server)."""
    r = check_https_url(js_trim(raw))
    if r["ok"]:
        return r  # type: ignore[return-value]
    return {"ok": False, "message": _SUBMISSION_URL_MESSAGES[r["reason"]]}  # type: ignore[typeddict-item]
