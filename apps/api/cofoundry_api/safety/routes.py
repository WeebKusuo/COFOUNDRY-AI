"""Safety and moderation routes (Phase 14; Contract Section 21). Port of
``apps/server/src/http/routes/safety.ts``.

Any signed-in member may block, report and request corrections within their legitimate
visibility; ``/admin/cases`` routes need the moderator role and, for evidence, an assigned case.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BeforeValidator, StringConstraints

from ..core.deps import Ctr, require_role, require_user
from ..core.errors import AppError
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, ListEnvelope, StrictInput, new_id
from ..core.pagination import PAGE_MAX, PageRequest, decode_cursor, encode_cursor
from ..core.respond import no_content, send_data, send_list
from ..shared import (
    CASE_STATUSES,
    CORRECTION_TARGET_TYPES,
    REPORT_CATEGORIES,
    REPORT_TARGET_TYPES,
    SAFETY_LIMITS as L,
)
from ..shared._jscompat import js_trim
from .views import BlockView, CaseContextView, CaseSummaryView, ReporterCaseView

router = APIRouter(tags=["safety"])

_OBJECT_ID = re.compile(r"^[a-f0-9]{24}$")
Member = require_role("founder", "candidate")
Moderator = require_role("moderator")

#: Per-user limiters (60-second windows) on top of the 10-cases-per-day rule.
SAFETY_LIMITERS: dict[str, tuple[str, int]] = {
    "safety_blocks": ("safety-blocks", 30),
    "safety_reports": ("safety-reports", 30),
}


def _limit(request: Request, name: str) -> None:
    user = require_user(request)
    request.app.state.container.limits.get(name).hit(f"{SAFETY_LIMITERS[name][0]}:{user.id}")


def _not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def valid_id(raw: str) -> str:
    if not _OBJECT_ID.match(raw):
        raise _not_found()
    return raw


def _trim(v: Any) -> Any:
    return js_trim(v) if isinstance(v, str) else v


def Trimmed(min_len: int, max_len: int):  # noqa: N802
    return Annotated[str, BeforeValidator(_trim),
                     StringConstraints(min_length=min_len, max_length=max_len)]


ObjectIdField = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{24}$")]


class EmptyBody(StrictInput):
    pass


class BlockBody(StrictInput):
    target_user_id: ObjectIdField


class ReportBody(StrictInput):
    target_type: Literal[REPORT_TARGET_TYPES]  # type: ignore[valid-type]
    target_id: ObjectIdField
    category: Literal[REPORT_CATEGORIES]  # type: ignore[valid-type]
    text: Trimmed(L["textMin"], L["textMax"])  # type: ignore[valid-type]


class CorrectionBody(StrictInput):
    target_type: Literal[CORRECTION_TARGET_TYPES]  # type: ignore[valid-type]
    target_id: ObjectIdField
    text: Trimmed(L["textMin"], L["textMax"])  # type: ignore[valid-type]


class NoteBody(StrictInput):
    text: Trimmed(1, L["noteMax"])  # type: ignore[valid-type]


class ResolveCaseBody(StrictInput):
    decision: Literal["resolved", "dismissed"]
    resolution_text: Trimmed(L["resolutionMin"], L["resolutionMax"])  # type: ignore[valid-type]
    display_correction: Trimmed(1, L["correctionMax"]) | None = None  # type: ignore[valid-type]
    quarantine_report: bool
    suspend_target: bool


def _dump(body: StrictInput) -> dict[str, Any]:
    return body.model_dump(by_alias=True, exclude_unset=True)


def _page(request: Request, allowed: set[str]) -> tuple[dict[str, str], PageRequest]:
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
    status = q.get("status")
    if "status" in allowed and status is not None and status not in CASE_STATUSES:
        errors["query.status"] = [f"Expected one of: {', '.join(repr(s) for s in CASE_STATUSES)}."]
    if errors:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
    return {k: v for k, v in q.items() if k in allowed}, PageRequest(after=decode_cursor(cursor),
                                                                      limit=limit)


async def _idem(request: Request, c, user, route: str, body: Any, resource_id: str, execute,
                replay):
    out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id, route=route,
                               body=body, resource_id=resource_id, execute=execute, replay=replay,
                               now=c.now)
    return send_data(request, out.data, out.status)


#: A repeat report or correction about the same target links to the open case (200).
_LINKED: dict[int | str, dict[str, Any]] = {200: {
    "model": Envelope[ReporterCaseView],
    "description": "Linked to the reporter's open case about the same target (linked: true).",
}}


# ---------------------------------------------------------------- blocks
@router.post("/blocks", status_code=201, response_model=Envelope[BlockView])
async def create_block(request: Request, body: BlockBody, c: Ctr, user=Member):
    _limit(request, "safety_blocks")
    data = _dump(body)

    async def execute(_: str):
        return Outcome(201, await c.safety.block(user, body.target_user_id))

    async def replay(target: str):
        found = next((b for b in await c.safety.list_blocks(user) if b["targetUserId"] == target),
                     None)
        if found is None:
            raise _not_found()
        return found

    return await _idem(request, c, user, "POST /blocks", data, body.target_user_id, execute, replay)


@router.get("/blocks", response_model=Envelope[list[BlockView]])
async def list_blocks(request: Request, c: Ctr, user=Member):
    return send_data(request, await c.safety.list_blocks(user))


@router.delete("/blocks/{target_user_id}", status_code=204, response_class=Response)
async def delete_block(request: Request, target_user_id: str, body: EmptyBody, c: Ctr, user=Member):
    await c.safety.unblock(user, valid_id(target_user_id))
    return no_content()


# ---------------------------------------------------------------- reports, corrections, own cases
@router.post("/reports", status_code=201, response_model=Envelope[ReporterCaseView],
             responses=_LINKED)
async def create_report(request: Request, body: ReportBody, c: Ctr, user=Member):
    _limit(request, "safety_reports")
    data = _dump(body)

    async def execute(cid: str):
        status, view = await c.safety.report(user, data, cid)
        return Outcome(status, view)

    return await _idem(request, c, user, "POST /reports", data, new_id(), execute,
                       lambda cid: c.safety.get_my_case(user, cid))


@router.post("/corrections", status_code=201, response_model=Envelope[ReporterCaseView],
             responses=_LINKED)
async def create_correction(request: Request, body: CorrectionBody, c: Ctr, user=Member):
    _limit(request, "safety_reports")
    data = _dump(body)

    async def execute(cid: str):
        status, view = await c.safety.correction(user, data, cid)
        return Outcome(status, view)

    return await _idem(request, c, user, "POST /corrections", data, new_id(), execute,
                       lambda cid: c.safety.get_my_case(user, cid))


@router.get("/cases", response_model=ListEnvelope[ReporterCaseView])
async def my_cases(request: Request, c: Ctr, user=Member):
    _, page = _page(request, set())
    items, nxt = await c.safety.my_cases(user, page)
    return send_list(request, items, encode_cursor(nxt))


@router.get("/cases/{cid}", response_model=Envelope[ReporterCaseView])
async def my_case(request: Request, cid: str, c: Ctr, user=Member):
    return send_data(request, await c.safety.get_my_case(user, cid))


# ---------------------------------------------------------------- moderation
@router.get("/admin/cases", response_model=ListEnvelope[CaseSummaryView])
async def list_cases(request: Request, c: Ctr, user=Moderator):
    params, page = _page(request, {"status"})
    items, nxt = await c.safety.list_cases(user, params.get("status"), page)
    return send_list(request, items, encode_cursor(nxt))


@router.get("/admin/cases/{cid}", response_model=Envelope[CaseSummaryView])
async def case_summary(request: Request, cid: str, c: Ctr, user=Moderator):
    return send_data(request, await c.safety.case_summary(user, valid_id(cid)))


@router.post("/admin/cases/{cid}/claim", response_model=Envelope[CaseSummaryView])
async def claim_case(request: Request, cid: str, body: EmptyBody, c: Ctr, user=Moderator):
    return send_data(request, await c.safety.claim(user, valid_id(cid)))


@router.get("/admin/cases/{cid}/context", response_model=Envelope[CaseContextView])
async def case_context(request: Request, cid: str, c: Ctr, user=Moderator):
    return send_data(request, await c.safety.context(user, valid_id(cid)))


@router.post("/admin/cases/{cid}/notes", response_model=Envelope[CaseContextView])
async def add_note(request: Request, cid: str, body: NoteBody, c: Ctr, user=Moderator):
    return send_data(request, await c.safety.add_note(user, valid_id(cid), body.text))


@router.post("/admin/cases/{cid}/resolve", response_model=Envelope[CaseContextView])
async def resolve_case(request: Request, cid: str, body: ResolveCaseBody, c: Ctr, user=Moderator):
    cid = valid_id(cid)
    data = _dump(body)

    async def execute(_: str):
        return Outcome(200, await c.safety.resolve(user, cid, data))

    return await _idem(request, c, user, f"POST /admin/cases/{cid}/resolve", data, cid, execute,
                       lambda _: c.safety.context(user, cid))
