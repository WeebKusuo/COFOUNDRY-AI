"""Collaboration routes (Phases 11-13; Contract Section 20). Port of
``apps/server/src/http/routes/collaboration.ts``.

POST creates and transitions take an Idempotency-Key; participation is checked in the services
(404 for anyone else, 403 for a participant whose role may not perform the action). Sprint
compensation is validated here (paid only, whole Berry) before the service rules run.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BeforeValidator, Field, StrictFloat, StrictInt, StringConstraints

from ..core.deps import Ctr, require_role
from ..core.errors import AppError
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, ListEnvelope, StrictInput, new_id
from ..core.pagination import PAGE_MAX, decode_cursor, encode_cursor, PageRequest
from ..core.respond import send_data, send_list
from ..core.validation import validate_model
from ..shared import (
    BRIEF_LIMITS,
    COLLABORATION_LIMITS as CL,
    CRITERION_OUTCOMES,
    CURRENCY,
    MATCH_REQUEST_STATUSES,
    MATCH_STATUSES,
    SPRINT_LIMITS as SL,
)
from ..shared._jscompat import js_trim
from .payments import PAID_ONLY_MESSAGE, WHOLE_BERRY_MESSAGE
from .views import AcceptRequestView, MatchRequestView, MatchView, SprintView

router = APIRouter(tags=["collaboration"])

_OBJECT_ID = re.compile(r"^[a-f0-9]{24}$")
#: zod ``z.iso.datetime({offset: true})``: RFC 3339 date-time with seconds and Z or ±HH:MM.
_DATE = (
    r"(?:(?:[0-9][0-9][2468][048]|[0-9][0-9][13579][26]|[0-9][0-9]0[48]|[02468][048]00|"
    r"[13579][26]00)-02-29|[0-9]{4}-(?:(?:0[13578]|1[02])-(?:0[1-9]|[12][0-9]|3[01])|"
    r"(?:0[469]|11)-(?:0[1-9]|[12][0-9]|30)|(?:02)-(?:0[1-9]|1[0-9]|2[0-8])))"
)
_TIME = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?"
ISO_DATETIME_OFFSET = re.compile(
    rf"^{_DATE}T(?:{_TIME}(?:Z|([+-](?:[01][0-9]|2[0-3]):[0-5][0-9])))$", re.ASCII
)
MAX_SAFE_INTEGER = 9_007_199_254_740_991

Founder = require_role("founder")
Participant = require_role("founder", "candidate")


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def valid_id(raw: str) -> str:
    if not _OBJECT_ID.match(raw):
        raise _not_found()
    return raw


def _trim(v: Any) -> Any:
    return js_trim(v) if isinstance(v, str) else v


def Required(min_len: int, max_len: int):  # noqa: N802
    """zod ``z.string().trim().min().max()``: the trimmed value is validated and kept."""
    return Annotated[str, BeforeValidator(_trim),
                     StringConstraints(min_length=min_len, max_length=max_len)]


def Text(max_len: int):  # noqa: N802
    return Annotated[str, StringConstraints(max_length=max_len)]


ObjectIdField = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{24}$")]
Version = Annotated[int, Field(ge=1, strict=True)]


# ---------------------------------------------------------------- bodies
class EmptyBody(StrictInput):
    pass


class ReasonBody(StrictInput):
    reason: Text(CL["reasonMax"]) | None = None  # type: ignore[valid-type]


class RequiredReason(StrictInput):
    reason: Required(1, CL["reasonMax"])  # type: ignore[valid-type]


class CreateRequestBody(StrictInput):
    brief_id: ObjectIdField
    interview_id: ObjectIdField
    candidate_user_id: ObjectIdField
    message: Text(CL["requestMessageMax"])  # type: ignore[valid-type]


ItemText = Annotated[str, StringConstraints(max_length=SL["itemMax"] * 2)]


class ProposalBody(StrictInput):
    title: Text(SL["titleMax"] * 4)  # type: ignore[valid-type]
    scope: Text(SL["scopeMax"] * 2)  # type: ignore[valid-type]
    deliverables: Annotated[list[ItemText], Field(max_length=SL["itemsMax"] * 2)]
    criteria: Annotated[list[ItemText], Field(max_length=SL["itemsMax"] * 2)]
    expected_hours: StrictInt | StrictFloat
    deadline: str
    compensation: dict[str, Any]


class ProposalChanges(StrictInput):
    title: Text(SL["titleMax"] * 4) | None = None  # type: ignore[valid-type]
    scope: Text(SL["scopeMax"] * 2) | None = None  # type: ignore[valid-type]
    deliverables: Annotated[list[ItemText], Field(max_length=SL["itemsMax"] * 2)] | None = None
    criteria: Annotated[list[ItemText], Field(max_length=SL["itemsMax"] * 2)] | None = None
    expected_hours: StrictInt | StrictFloat | None = None
    deadline: str | None = None
    compensation: dict[str, Any] | None = None


class PatchBody(StrictInput):
    expected_version: Version
    changes: ProposalChanges


class SendBody(StrictInput):
    expected_version: Version
    #: Kept for compatibility: trial sprints are always paid, so it must not be true.
    acknowledge_unpaid: bool | None = None


class ApproveBody(StrictInput):
    expected_version: Version
    terms_hash: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    acknowledge_unpaid: bool | None = None


class RejectBody(StrictInput):
    expected_version: Version
    reason: Required(1, CL["reasonMax"])  # type: ignore[valid-type]


class SubmitBody(StrictInput):
    url: Text(4096)  # type: ignore[valid-type]
    note: Text(SL["noteMax"]) | None = None  # type: ignore[valid-type]
    share_permission_acknowledged: Literal[True]


class CriterionResultBody(StrictInput):
    criterion_id: Text(40)  # type: ignore[valid-type]
    outcome: Literal[CRITERION_OUTCOMES]  # type: ignore[valid-type]
    reason: Required(1, SL["reviewReasonMax"])  # type: ignore[valid-type]


class ReviewBody(StrictInput):
    criteria_results: Annotated[list[CriterionResultBody], Field(min_length=1, max_length=SL["itemsMax"])]
    summary: Text(SL["reviewSummaryMax"]) | None = None  # type: ignore[valid-type]


class AcknowledgeBody(StrictInput):
    review_version: Version
    disagreement_note: Text(SL["disagreementMax"]) | None = None  # type: ignore[valid-type]


class PaidCompensationBody(StrictInput):
    type: Literal["paid"]
    amount_minor: Annotated[int, Field(ge=1, le=MAX_SAFE_INTEGER, strict=True)]
    currency: Literal[CURRENCY]  # type: ignore[valid-type]
    payer: Literal["founder"]
    payment_due_days: Annotated[int, Field(ge=BRIEF_LIMITS["paymentDueDaysMin"],
                                           le=BRIEF_LIMITS["paymentDueDaysMax"], strict=True)]
    method_note: Required(1, BRIEF_LIMITS["methodNoteMax"])  # type: ignore[valid-type]


def _dump(body: StrictInput) -> dict[str, Any]:
    return body.model_dump(by_alias=True, exclude_unset=True)


def _number(v: Any) -> Any:
    """A JSON number as JavaScript holds it (6.0 is the integer 6)."""
    return int(v) if isinstance(v, float) and v.is_integer() and abs(v) <= MAX_SAFE_INTEGER else v


def _compensation(raw: Any, prefix: str) -> dict[str, Any]:
    """Trial sprints are paid (no unpaid trial work): ``paid`` terms in whole Berry only."""
    if not isinstance(raw, dict) or raw.get("type") != "paid":
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={f"{prefix}.type": [PAID_ONLY_MESSAGE]})
    comp = validate_model(PaidCompensationBody, raw, prefix=prefix)
    if comp.amount_minor % 100 != 0:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={f"{prefix}.amountMinor": [WHOLE_BERRY_MESSAGE]})
    return comp.model_dump(by_alias=True)


def _deadline(value: str, field: str) -> str:
    if not ISO_DATETIME_OFFSET.match(value):
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={field: ["Enter a valid date and time."]})
    return value


def _proposal(body: ProposalBody) -> dict[str, Any]:
    data = _dump(body)
    data["expectedHours"] = _number(data["expectedHours"])
    data["deadline"] = _deadline(data["deadline"], "body.deadline")
    data["compensation"] = _compensation(data["compensation"], "body.compensation")
    return data


def _changes(body: PatchBody) -> dict[str, Any]:
    changes = _dump(body.changes)
    if "expectedHours" in changes:
        if changes["expectedHours"] is None:
            del changes["expectedHours"]
        else:
            changes["expectedHours"] = _number(changes["expectedHours"])
    # ``.partial()`` makes keys optional, not nullable: an explicit null is invalid.
    nulls = [k for k, v in changes.items() if v is None]
    if nulls:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={f"body.changes.{k}": ["Invalid value."] for k in nulls})
    if "deadline" in changes:
        changes["deadline"] = _deadline(changes["deadline"], "body.changes.deadline")
    if "compensation" in changes:
        changes["compensation"] = _compensation(changes["compensation"], "body.changes.compensation")
    return {"expectedVersion": body.expected_version, "changes": changes}


def _page(request: Request, allowed: set[str]) -> tuple[dict[str, str], PageRequest]:
    """Strict query (unknown keys are 422) with the shared cursor/limit rules."""
    q = request.query_params
    errors: dict[str, list[str]] = {}
    for k in q:
        if k not in allowed | {"cursor", "limit"}:
            errors[f"query.{k}"] = ["Unknown field."]
    limit = 20
    raw_limit = q.get("limit")
    if raw_limit is not None:
        if not re.fullmatch(r"\d{1,3}", raw_limit) or not 1 <= int(raw_limit) <= PAGE_MAX:
            errors["query.limit"] = [f"Use a whole number between 1 and {PAGE_MAX}."]
        else:
            limit = int(raw_limit)
    cursor = q.get("cursor")
    if cursor is not None and len(cursor) > 200:
        errors["query.cursor"] = ["Invalid cursor."]
    if errors:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
    return {k: v for k, v in q.items() if k in allowed}, PageRequest(after=decode_cursor(cursor),
                                                                      limit=limit)


def _enum(params: dict[str, str], key: str, values, errors: dict[str, list[str]],
          required: bool = False) -> str | None:
    v = params.get(key)
    if v is None:
        if required:
            errors[f"query.{key}"] = ["Required."]
        return None
    if v not in values:
        errors[f"query.{key}"] = [f"Expected one of: {', '.join(repr(x) for x in values)}."]
    return v


async def _idem(request: Request, c, user, route: str, body: Any, resource_id: str,
                execute: Callable[[str], Awaitable[Outcome[Any]]],
                replay: Callable[[str], Awaitable[Any]]):
    out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id, route=route,
                               body=body, resource_id=resource_id, execute=execute, replay=replay,
                               now=c.now)
    return send_data(request, out.data, out.status)


# ---------------------------------------------------------------- match requests
@router.post("/match-requests", status_code=201, response_model=Envelope[MatchRequestView])
async def create_request(request: Request, body: CreateRequestBody, c: Ctr, user=Founder):
    data = _dump(body)

    async def execute(rid: str):
        return Outcome(201, await c.collaboration.create_request(user, data, rid))

    return await _idem(request, c, user, "POST /match-requests", data, new_id(), execute,
                       lambda rid: c.collaboration.get_request(user, rid))


@router.get("/match-requests", response_model=ListEnvelope[MatchRequestView])
async def list_requests(request: Request, c: Ctr, user=Participant):
    params, page = _page(request, {"box", "status", "interviewId"})
    errors: dict[str, list[str]] = {}
    box = _enum(params, "box", ("inbox", "sent"), errors, required=True)
    status = _enum(params, "status", MATCH_REQUEST_STATUSES, errors)
    interview_id = params.get("interviewId")
    if interview_id is not None and not _OBJECT_ID.match(interview_id):
        errors["query.interviewId"] = ["Has an invalid format."]
    if errors:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
    items, nxt = await c.collaboration.list_requests(user, box or "", status=status,
                                                     interview_id=interview_id, page=page)
    return send_list(request, items, encode_cursor(nxt))


@router.get("/match-requests/{rid}", response_model=Envelope[MatchRequestView])
async def get_request(request: Request, rid: str, c: Ctr, user=Participant):
    return send_data(request, await c.collaboration.get_request(user, valid_id(rid)))


@router.post("/match-requests/{rid}/accept", response_model=Envelope[AcceptRequestView])
async def accept_request(request: Request, rid: str, body: EmptyBody, c: Ctr, user=Participant):
    rid = valid_id(rid)

    async def execute(_: str):
        return Outcome(200, await c.collaboration.accept(user, rid))

    return await _idem(request, c, user, f"POST /match-requests/{rid}/accept", _dump(body), rid,
                       execute, lambda _: c.collaboration.accept(user, rid))


def _respond_route(action: str):
    async def handler(request: Request, rid: str, body: ReasonBody, c: Ctr, user=Participant):
        rid = valid_id(rid)
        data = _dump(body)

        async def execute(_: str):
            fn = getattr(c.collaboration, action)
            return Outcome(200, await fn(user, rid, body.reason or ""))

        return await _idem(request, c, user, f"POST /match-requests/{rid}/{action}", data, rid,
                           execute, lambda _: c.collaboration.get_request(user, rid))

    handler.__name__ = f"{action}_request"
    return handler


router.post("/match-requests/{rid}/decline", response_model=Envelope[MatchRequestView])(
    _respond_route("decline"))
router.post("/match-requests/{rid}/withdraw", response_model=Envelope[MatchRequestView])(
    _respond_route("withdraw"))


# ---------------------------------------------------------------- matches
@router.get("/matches", response_model=ListEnvelope[MatchView])
async def list_matches(request: Request, c: Ctr, user=Participant):
    params, page = _page(request, {"role", "status"})
    errors: dict[str, list[str]] = {}
    role = _enum(params, "role", ("founder", "candidate"), errors, required=True)
    status = _enum(params, "status", MATCH_STATUSES, errors)
    if errors:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
    items, nxt = await c.collaboration.list_matches(user, role or "", status=status, page=page)
    return send_list(request, items, encode_cursor(nxt))


@router.get("/matches/{mid}", response_model=Envelope[MatchView])
async def get_match(request: Request, mid: str, c: Ctr, user=Participant):
    return send_data(request, await c.collaboration.get_match(user, valid_id(mid)))


@router.post("/matches/{mid}/end", response_model=Envelope[MatchView])
async def end_match(request: Request, mid: str, body: RequiredReason, c: Ctr, user=Participant):
    mid = valid_id(mid)

    async def execute(_: str):
        return Outcome(200, await c.collaboration.end_match(user, mid, body.reason))

    return await _idem(request, c, user, f"POST /matches/{mid}/end", _dump(body), mid, execute,
                       lambda _: c.collaboration.get_match(user, mid))


@router.post("/matches/{mid}/sprints", status_code=201, response_model=Envelope[SprintView])
async def create_sprint(request: Request, mid: str, body: ProposalBody, c: Ctr, user=Participant):
    """Body: a paid proposal — ``compensation`` must be ``{type: "paid", amountMinor, currency:
    "INR", payer: "founder", paymentDueDays, methodNote}`` with ``amountMinor`` a positive
    multiple of 100 (whole Berry); ``unpaid``/``credit_reference`` are 422."""
    mid = valid_id(mid)
    data = _proposal(body)

    async def execute(sid: str):
        return Outcome(201, await c.sprints.create(user, mid, data, sid))

    return await _idem(request, c, user, f"POST /matches/{mid}/sprints", data, new_id(), execute,
                       lambda sid: c.sprints.get(user, sid))


# ---------------------------------------------------------------- sprints
@router.get("/sprints/{sid}", response_model=Envelope[SprintView])
async def get_sprint(request: Request, sid: str, c: Ctr, user=Participant):
    return send_data(request, await c.sprints.get(user, valid_id(sid)))


@router.patch("/sprints/{sid}", response_model=Envelope[SprintView])
async def patch_sprint(request: Request, sid: str, body: PatchBody, c: Ctr, user=Participant):
    sid = valid_id(sid)
    return send_data(request, await c.sprints.patch(user, sid, _changes(body)))


def _transition(path: str, model: type[StrictInput], run: Callable[[Any, Any, str, Any], Awaitable[Any]]):
    async def handler(request: Request, sid: str, body: model, c: Ctr, user=Participant):  # type: ignore[valid-type]
        sid = valid_id(sid)
        data = _dump(body)

        async def execute(_: str):
            return Outcome(200, await run(c, user, sid, data))

        return await _idem(request, c, user, f"POST /sprints/{sid}/{path}", data, sid, execute,
                           lambda _: c.sprints.get(user, sid))

    handler.__name__ = f"sprint_{path}"
    handler.__annotations__["body"] = model
    router.post(f"/sprints/{{sid}}/{path}", response_model=Envelope[SprintView])(handler)


_transition("send", SendBody, lambda c, u, sid, b: c.sprints.send(u, sid, b))
_transition("approve", ApproveBody, lambda c, u, sid, b: c.sprints.approve(u, sid, b))
_transition("reject", RejectBody, lambda c, u, sid, b: c.sprints.reject(u, sid, b))
_transition("cancel", RequiredReason, lambda c, u, sid, b: c.sprints.cancel(u, sid, b["reason"]))
_transition("submit", SubmitBody, lambda c, u, sid, b: c.sprints.submit(u, sid, b))
_transition("review", ReviewBody, lambda c, u, sid, b: c.sprints.review(u, sid, b))
_transition("acknowledge", AcknowledgeBody, lambda c, u, sid, b: c.sprints.acknowledge(u, sid, b))
