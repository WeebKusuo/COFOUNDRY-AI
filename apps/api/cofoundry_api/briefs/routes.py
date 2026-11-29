"""Section 18 brief routes (port of apps/server/src/http/routes/briefs.ts).

All require a signed-in session (deny-by-default in v1). Creates and transitions need an
Idempotency-Key; the body hash covers the validated (normalised) body, like the zod output.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field

from ..core.deps import Ctr, CurrentUser, require_role
from ..core.errors import AppError
from ..core.idempotency import Outcome, run_idempotent
from ..core.logs import get_logger
from ..core.models import Envelope, ListEnvelope, new_id
from ..core.pagination import CursorParam, LimitParam, encode_cursor, page_request
from ..core.respond import send_data, send_list
from ..shared import empty_brief_draft
from .models import (
    BriefDraftFields,
    BriefOwnerSummary,
    BriefPreview,
    BriefView,
    CloseBody,
    CreateBriefBody,
    EmptyBody,
    PatchBriefBody,
    PublishBody,
    StartupBriefData,
)

router = APIRouter(tags=["briefs"])
log = get_logger("briefs")

_OBJECT_ID = re.compile(r"^[a-f0-9]{24}$")
_LIST_QUERY_KEYS = {"scope", "cursor", "limit"}


class BriefViewEnvelope(Envelope[Annotated[BriefView, Field(discriminator="access")]]):
    """GET /startups/{id}: the owner's full brief, or the teaser preview (``access``)."""


class BriefListEnvelope(ListEnvelope[BriefOwnerSummary | BriefPreview]):
    """GET /startups: ``scope=mine`` lists the founder's own briefs (summaries),
    ``scope=discover`` lists open briefs as teaser previews for contributors."""


def brief_id(raw: str) -> str:
    """A malformed id is indistinguishable from an unknown one (no existence probing)."""
    if not _OBJECT_ID.match(raw):
        raise AppError("NOT_FOUND", "The requested resource was not found.")
    return raw


async def on_brief_closed(c, closed_id: str) -> None:
    """v3.0 Section 06: closing cancels the brief's pre-submit interviews and pending requests.
    Both cascades run even if the first fails (each is retried by its own sweep paths).
    Acceptance and start also re-check the brief, so a failed hook cannot leak."""
    try:
        interviews = getattr(c, "interviews", None)
        if interviews is not None:
            await interviews.on_brief_closed(closed_id)
    finally:
        collaboration = getattr(c, "collaboration", None)
        if collaboration is not None:
            await collaboration.on_brief_closed(closed_id)


@router.get("/startups", response_model=BriefListEnvelope)
async def list_startups(
    request: Request, user: CurrentUser, c: Ctr, scope: str | None = None,
    cursor: CursorParam = None, limit: LimitParam = None,
):
    errors: dict[str, list[str]] = {}
    for key in request.query_params:
        if key not in _LIST_QUERY_KEYS:
            errors[f"query.{key}"] = ["Unknown field."]
    if scope not in ("mine", "discover"):
        errors["query.scope"] = ["Use scope=mine or scope=discover."]
    if errors:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
    page = page_request(cursor, limit)
    needed = "founder" if scope == "mine" else "candidate"
    if needed not in user.roles:
        raise AppError("FORBIDDEN", "Your account does not have access to this area.")
    if scope == "mine":
        result = await c.briefs.list_mine(user, page)
    else:
        result = await c.briefs.discover(user, page)
    return send_list(request, result.items, encode_cursor(result.next))


@router.post("/startups", status_code=201, response_model=Envelope[StartupBriefData])
async def create_startup(request: Request, body: CreateBriefBody, c: Ctr,
                         user=require_role("founder")):
    provided = body.provided()

    async def execute(rid: str) -> Outcome[Any]:
        fields = BriefDraftFields.model_validate({**empty_brief_draft(), **provided})
        return Outcome(201, await c.briefs.create(user, rid, fields))

    outcome = await run_idempotent(
        store=c.idempotency, request=request, actor_id=user.id, route="POST /startups",
        body=provided, resource_id=new_id(), execute=execute,
        replay=lambda rid: c.briefs.get_owned(user, rid), now=c.now,
    )
    return send_data(request, outcome.data, outcome.status)


@router.get("/startups/{id}", response_model=BriefViewEnvelope)
async def get_startup(request: Request, id: str, user: CurrentUser, c: Ctr):  # noqa: A002
    return send_data(request, await c.briefs.get(user, brief_id(id)))


@router.patch("/startups/{id}", response_model=Envelope[StartupBriefData])
async def patch_startup(request: Request, id: str, body: PatchBriefBody, c: Ctr,  # noqa: A002
                        user=require_role("founder")):
    bid = brief_id(id)
    return send_data(
        request, await c.briefs.patch(user, bid, body.expected_version, body.changes.provided())
    )


async def _transition(request: Request, c, user, raw_id: str, action: str, body: dict[str, Any],
                      run) -> Any:
    bid = brief_id(raw_id)
    resource_id = new_id() if action == "clone" else bid
    outcome = await run_idempotent(
        store=c.idempotency, request=request, actor_id=user.id,
        route=f"POST /startups/{bid}/{action}", body=body, resource_id=resource_id,
        execute=lambda rid: run(bid, rid), replay=lambda rid: c.briefs.get_owned(user, rid),
        now=c.now,
    )
    return send_data(request, outcome.data, outcome.status)


@router.post("/startups/{id}/publish", response_model=Envelope[StartupBriefData])
async def publish_startup(request: Request, id: str, body: PublishBody, c: Ctr,  # noqa: A002
                          user=require_role("founder")):
    async def run(bid: str, _rid: str) -> Outcome[Any]:
        return Outcome(200, await c.briefs.publish(user, bid, body.expected_version))

    return await _transition(request, c, user, id, "publish",
                             body.model_dump(by_alias=True, mode="json"), run)


@router.post("/startups/{id}/close", response_model=Envelope[StartupBriefData])
async def close_startup(request: Request, id: str, body: CloseBody, c: Ctr,  # noqa: A002
                        user=require_role("founder")):
    async def run(bid: str, _rid: str) -> Outcome[Any]:
        data = await c.briefs.close(user, bid, body.reason)
        await on_brief_closed(c, bid)
        return Outcome(200, data)

    return await _transition(request, c, user, id, "close",
                             body.model_dump(by_alias=True, mode="json"), run)


@router.post("/startups/{id}/clone", status_code=201,
             response_model=Envelope[StartupBriefData])
async def clone_startup(request: Request, id: str, body: EmptyBody, c: Ctr,  # noqa: A002
                        user=require_role("founder")):
    async def run(bid: str, rid: str) -> Outcome[Any]:
        return Outcome(201, await c.briefs.clone(user, bid, rid))

    return await _transition(request, c, user, id, "clone", {}, run)
