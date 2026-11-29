"""Offer / negotiation routes (see ``service.py`` for the rules)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field

from ..core.deps import Ctr, CurrentUser, require_role
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, ObjectIdStr, StrictInput, UtcDateTime, new_id
from ..core.respond import send_data
from ..core.validation import ObjectIdPath
from ..shared import check_https_url
from .service import OfferService
from .views import EligibleContributorView, OfferSummaryView, OfferView

router = APIRouter(tags=["offers"])


def setup(container) -> None:
    container.offers = OfferService(
        mongo=container.mongo, runner=container.tx, escrow=container.escrow, audit=container.audit,
        identity=container.identity, settings=container.settings, container=container,
        now=container.now, email=container.email,
    )
    container.add_periodic("offers", 60, container.offers.sweep)


Text500 = Annotated[str, Field(max_length=500)]


class CreateOfferBody(StrictInput):
    contributor_user_id: ObjectIdStr
    brief_id: ObjectIdStr | None = None
    title: Annotated[str, Field(min_length=3, max_length=120)]
    description: Annotated[str, Field(min_length=10, max_length=4000)]
    deliverables: Annotated[list[Annotated[str, Field(min_length=2, max_length=200)]],
                            Field(min_length=1, max_length=10)]
    due_date: UtcDateTime | None = None
    amount_berry: Annotated[int, Field(ge=1, le=10_000_000)]
    message: Text500 = ""


class RespondBody(StrictInput):
    action: Literal["accept", "reject", "counter"]
    expected_round: Annotated[int, Field(ge=1, le=100)]
    amount_berry: Annotated[int | None, Field(ge=1, le=10_000_000)] = None
    message: Text500 = ""


class SubmitBody(StrictInput):
    note: Annotated[str, Field(min_length=1, max_length=2000)]
    link: Annotated[str | None, Field(max_length=2048)] = None


class ReasonBody(StrictInput):
    reason: Annotated[str, Field(min_length=1, max_length=1000)]


class OptionalReasonBody(StrictInput):
    reason: Annotated[str, Field(max_length=1000)] = ""


class EmptyBody(StrictInput):
    pass


async def _view(c, request: Request, doc, user, status: int = 200):
    return send_data(request, await c.offers.view(doc, user.id), status)


@router.post("/offers", status_code=201, response_model=Envelope[OfferView])
async def create_offer(request: Request, body: CreateOfferBody, c: Ctr, user=require_role("founder")):
    async def execute(oid: str):
        doc = await c.offers.create(
            user, offer_id=oid, contributor_id=body.contributor_user_id, brief_id=body.brief_id,
            title=body.title.strip(), description=body.description.strip(),
            deliverables=[d.strip() for d in body.deliverables], due_date=body.due_date,
            amount=body.amount_berry, message=body.message.strip(),
        )
        return Outcome(201, await c.offers.view(doc, user.id))

    async def replay(oid: str):
        doc, _ = await c.offers.get_for(user.id, oid)
        return await c.offers.view(doc, user.id)

    out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id,
                               route="POST /offers", body=body.to_wire(), resource_id=new_id(),
                               execute=execute, replay=replay, now=c.now)
    return send_data(request, out.data, out.status)


@router.get("/offers", response_model=Envelope[list[OfferView]])
async def list_offers(request: Request, user: CurrentUser, c: Ctr,
                      role: Annotated[Literal["founder", "contributor"] | None, Query()] = None,
                      status: Annotated[str | None, Query(max_length=30)] = None):
    docs = await c.offers.list_for(user.id, role, status)
    return send_data(request, [await c.offers.view(d, user.id) for d in docs])


@router.get("/offers/summary", response_model=Envelope[OfferSummaryView])
async def offers_summary(request: Request, user: CurrentUser, c: Ctr):
    """Counts of the viewer's offers that wait for them (navigation badge, overview)."""
    return send_data(request, await c.offers.summary(user.id))


@router.get("/offers/eligible-contributors", response_model=Envelope[list[EligibleContributorView]])
async def eligible_contributors(request: Request, c: Ctr, user=require_role("founder"),
                                brief_id: Annotated[ObjectIdStr | None, Query(alias="briefId")] = None):
    """Contributors this founder may make an offer to (interviewed, matched or recently
    recommended; active; never across a block), strongest relationship first. ``briefId``
    limits the list to one of the founder's briefs (404 for anyone else's)."""
    return send_data(request, await c.offers.eligible_contributors(user, brief_id))


@router.get("/offers/{offer_id}", response_model=Envelope[OfferView])
async def get_offer(request: Request, offer_id: ObjectIdPath, user: CurrentUser, c: Ctr):
    doc, _ = await c.offers.get_for(user.id, offer_id)
    return await _view(c, request, doc, user)


@router.post("/offers/{offer_id}/respond", response_model=Envelope[OfferView])
async def respond(request: Request, offer_id: ObjectIdPath, body: RespondBody, user: CurrentUser, c: Ctr):
    doc = await c.offers.respond(user, offer_id, action=body.action, expected_round=body.expected_round,
                                 amount=body.amount_berry, message=body.message.strip())
    return await _view(c, request, doc, user)


@router.post("/offers/{offer_id}/withdraw", response_model=Envelope[OfferView])
async def withdraw(request: Request, offer_id: ObjectIdPath, body: EmptyBody, user: CurrentUser, c: Ctr):
    return await _view(c, request, await c.offers.withdraw(user, offer_id), user)


@router.post("/offers/{offer_id}/fund", response_model=Envelope[OfferView])
async def fund(request: Request, offer_id: ObjectIdPath, body: EmptyBody, user: CurrentUser, c: Ctr):
    return await _view(c, request, await c.offers.fund(user, offer_id), user)


@router.post("/offers/{offer_id}/submit", response_model=Envelope[OfferView])
async def submit(request: Request, offer_id: ObjectIdPath, body: SubmitBody, user: CurrentUser, c: Ctr):
    link = None
    if body.link:
        check = check_https_url(body.link)
        if not check.get("ok"):
            from ..core.errors import AppError

            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.link": ["Use an https:// link."]})
        link = check.get("url", body.link)
    return await _view(c, request, await c.offers.submit(user, offer_id, note=body.note.strip(), link=link), user)


@router.post("/offers/{offer_id}/complete", response_model=Envelope[OfferView])
async def complete(request: Request, offer_id: ObjectIdPath, body: EmptyBody, user: CurrentUser, c: Ctr):
    return await _view(c, request, await c.offers.complete(user, offer_id), user)


@router.post("/offers/{offer_id}/cancel", response_model=Envelope[OfferView])
async def cancel(request: Request, offer_id: ObjectIdPath, body: OptionalReasonBody, user: CurrentUser, c: Ctr):
    """Before funding: closes the agreement. Funded work: the contributor's cancel returns the
    Berry; the founder's opens the claim window (``cancellation_pending``, Berry still held)."""
    return await _view(c, request, await c.offers.cancel(user, offer_id, reason=body.reason.strip()), user)


@router.post("/offers/{offer_id}/accept-cancellation", response_model=Envelope[OfferView])
async def accept_cancellation(request: Request, offer_id: ObjectIdPath, body: EmptyBody,
                              user: CurrentUser, c: Ctr):
    """Contributor: agree to the founder's cancellation; the held Berry returns to the founder."""
    return await _view(c, request, await c.offers.accept_cancellation(user, offer_id), user)


@router.post("/offers/{offer_id}/dispute", response_model=Envelope[OfferView])
async def dispute(request: Request, offer_id: ObjectIdPath, body: ReasonBody, user: CurrentUser, c: Ctr):
    """Submitted work: either party. Funded work or a pending cancellation (before
    ``claimDeadline``): the contributor, claiming payment for the work done. An administrator
    splits the held Berry."""
    return await _view(c, request, await c.offers.dispute(user, offer_id, reason=body.reason.strip()), user)
