"""Section 19 recommendation routes (founder owner only).

Port of ``apps/server/src/http/routes/recommendations.ts``. Middleware order is kept:
role check, then the discovery search limiter, then request validation.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..auth.models import UserRecord
from ..core.deps import Ctr, require_role
from ..core.errors import AppError
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, StrictInput, is_object_id, new_id
from ..core.respond import send_data
from .models import RecommendationSearchResponse

router = APIRouter(tags=["recommendations"])

#: Name of the discovery search limiter in ``container.limits.extra`` (Section 23).
SEARCH_LIMITER = "discovery_search"


class EmptyBody(StrictInput):
    pass


def _brief_id(raw: str) -> str:
    # A malformed id is indistinguishable from an unknown one (anti-IDOR): 404, not 422.
    if not is_object_id(raw):
        raise AppError("NOT_FOUND", "The requested resource was not found.")
    return raw


def _no_query(request: Request) -> None:
    """``query: z.strictObject({})``: any query parameter is an unknown field."""
    keys = list(dict.fromkeys(request.query_params.keys()))
    if keys:
        raise AppError(
            "VALIDATION_FAILED",
            "Some fields are invalid.",
            field_errors={f"query.{k}": ["Unknown field."] for k in keys},
        )


def _search_limit(request: Request, c: Ctr, user=require_role("founder")) -> UserRecord:
    """Section 23: discovery searches, 10 per minute per founder (after the role check)."""
    c.limits.get(SEARCH_LIMITER).hit(f"discovery:{user.id}")
    return user


@router.post(
    "/startups/{id}/recommendations",
    status_code=201,
    response_model=Envelope[RecommendationSearchResponse],
)
async def run_search(
    request: Request, id: str, body: EmptyBody, c: Ctr, user=Depends(_search_limit)
):
    brief_id = _brief_id(id)

    async def execute(batch_id: str) -> Outcome[RecommendationSearchResponse]:
        return Outcome(201, await c.recommendations.generate(user, brief_id, batch_id))

    async def replay(batch_id: str) -> RecommendationSearchResponse:
        return await c.recommendations.by_id(user, brief_id, batch_id)

    outcome = await run_idempotent(
        store=c.idempotency,
        request=request,
        actor_id=user.id,
        route=f"POST /startups/{brief_id}/recommendations",
        body=body.model_dump(by_alias=True),
        resource_id=new_id(),
        execute=execute,
        replay=replay,
        now=c.now,
    )
    return send_data(request, outcome.data, outcome.status)


@router.get(
    "/startups/{id}/recommendations", response_model=Envelope[RecommendationSearchResponse]
)
async def latest(request: Request, id: str, c: Ctr, user=require_role("founder")):
    _no_query(request)
    return send_data(request, await c.recommendations.latest(user, _brief_id(id)))
