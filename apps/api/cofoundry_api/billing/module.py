"""Founder plan routes: interview allowance, subscription status and checkout."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..core.deps import Ctr, require_role
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, StrictInput, new_id
from ..core.respond import send_data
from ..payments.service import CheckoutData
from .service import BillingService, PlanView

router = APIRouter(tags=["billing"])


def setup(container) -> None:
    container.billing = BillingService(container.mongo, container.tx, container.audit,
                                       container.settings.plan, now=container.now,
                                       payments_enabled=container.settings.payments.enabled)


class EmptyBody(StrictInput):
    pass


@router.get("/billing/plan", response_model=Envelope[PlanView])
async def plan(request: Request, c: Ctr, user=require_role("founder")):
    return send_data(request, await c.billing.plan(user.id))


@router.post("/billing/subscription/checkout", status_code=201, response_model=Envelope[CheckoutData])
async def subscription_checkout(request: Request, body: EmptyBody, c: Ctr,
                                user=require_role("founder")):
    """Creates a Razorpay order for one subscription period (Idempotency-Key required)."""
    cfg = c.settings.plan
    c.limits.payments.hit(f"user:{user.id}")

    async def execute(order_id: str):
        doc = await c.payments.create_order(
            order_id=order_id, user=user, purpose="subscription",
            amount_inr=cfg.subscription_price_inr, berry=None,
            description=f"CoFoundry AI founder plan · {cfg.subscription_period_days} days",
            metadata={"periodDays": cfg.subscription_period_days},
        )
        return Outcome(201, c.payments.checkout(doc, user))

    async def replay(order_id: str):
        return c.payments.checkout(await c.payments.get_owned(user.id, order_id), user)

    out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id,
                               route="POST /billing/subscription/checkout", body={},
                               resource_id=new_id(), execute=execute, replay=replay, now=c.now)
    return send_data(request, out.data, out.status)
