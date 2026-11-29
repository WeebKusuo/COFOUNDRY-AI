"""Razorpay payments: Berry top-ups, plan purchases, receipts, refunds, payout details,
withdrawals and the signed webhook endpoint ``POST /api/webhooks/razorpay``."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from bson import ObjectId
from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from ..auth.reauth import reauth_ticket, wrong_password
from ..core.canonical import sha256_hex
from ..core.deps import Ctr, CurrentUser, require_role
from ..core.errors import AppError
from ..core.http import client_ip, ip_key
from ..core.idempotency import Outcome, run_idempotent
from ..core.logs import get_logger
from ..core.models import ApiModel, Envelope, ListEnvelope, StrictInput, new_id
from ..core.pagination import CursorParam, LimitParam, PagePosition, encode_cursor, page_request
from ..core.respond import no_content, send_data, send_error, send_list
from ..core.validation import ObjectIdPath
from .payouts import PayoutAccountView, PayoutService, WithdrawalView
from .razorpay import MockGateway, build_gateway, verify_webhook_signature
from .service import CheckoutData, PaymentOrderView, PaymentService

log = get_logger("payments")
router = APIRouter(tags=["payments"])
webhook_router = APIRouter(tags=["webhooks"])
WEBHOOK_BODY_LIMIT = 256 * 1024


def setup(container) -> None:
    gateway = container.overrides.get("payment_gateway") or build_gateway(container.settings.payments)
    container.payment_gateway = gateway
    container.payments = PaymentService(
        mongo=container.mongo, runner=container.tx, ledger=container.ledger, gateway=gateway,
        audit=container.audit, metrics=container.metrics, settings=container.settings,
        now=container.now,
    )
    container.payouts = PayoutService(
        mongo=container.mongo, runner=container.tx, ledger=container.ledger, gateway=gateway,
        audit=container.audit, email=container.email, settings=container.settings,
        now=container.now, identity=container.identity, metrics=container.metrics,
    )
    container.payments.payout_event_handler = container.payouts.handle_event
    # A disputed payment, or Berry owed for one returned outside CoFoundry, puts the payer's
    # wallet on hold: no escrow holds (offers, sprints) and no withdrawals until it is settled.
    container.escrow.spend_guard = container.payments.ensure_can_spend
    container.payouts.spend_guard = container.payments.ensure_can_spend
    container.payments.register_fulfilment("subscription", container.billing.activate_in)
    # Administrators may refund a plan payment: it ends the paid period it bought.
    container.payments.register_refund_hooks("subscription", container.billing.revoke_in,
                                             container.billing.restore_in)
    if container.settings.payments.enabled:
        container.add_periodic("payments_reconcile", 600, container.payments.reconcile)
        # Re-sends payouts that never reached RazorpayX, polls payouts whose webhook was lost
        # and re-checks fund-account validations still pending.
        container.add_periodic("payouts_retry", 300, container.payouts.sweep)


# ------------------------------------------------------------------ wire models
class MockPaymentView(ApiModel):
    """What Razorpay Checkout would post back (mock mode only)."""

    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


class WebhookAck(ApiModel):
    received: bool = True


class TopupBody(StrictInput):
    amount_berry: Annotated[int, Field(ge=1, le=10_000_000)]


class ConfirmBody(StrictInput):
    razorpay_order_id: Annotated[str, Field(min_length=6, max_length=64)]
    razorpay_payment_id: Annotated[str, Field(min_length=6, max_length=64)]
    razorpay_signature: Annotated[str, Field(min_length=16, max_length=128)]


class RefundBody(StrictInput):
    reason: Annotated[str, Field(max_length=200)] = ""


class EmptyBody(StrictInput):
    pass


class PayoutAccountBody(StrictInput):
    type: Literal["bank_account", "vpa"]
    holder_name: Annotated[str, Field(min_length=2, max_length=80)]
    account_number: Annotated[str | None, Field(max_length=24)] = None
    ifsc: Annotated[str | None, Field(max_length=11)] = None
    vpa: Annotated[str | None, Field(max_length=100)] = None
    password: Annotated[str, Field(min_length=1, max_length=256)]

    @model_validator(mode="after")
    def _shape(self):
        if self.type == "bank_account" and (not self.account_number or not self.ifsc):
            raise ValueError("Bank accounts need accountNumber and ifsc.")
        if self.type == "vpa" and not self.vpa:
            raise ValueError("UPI needs vpa.")
        return self


class WithdrawBody(StrictInput):
    amount_berry: Annotated[int, Field(ge=1, le=10_000_000)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


# ------------------------------------------------------------------ top-ups and orders
@router.post("/wallet/topups", status_code=201, response_model=Envelope[CheckoutData])
async def create_topup(request: Request, body: TopupBody, c: Ctr, user=require_role("founder")):
    """Starts a Berry top-up: creates a Razorpay order for ``amountBerry`` × ₹1."""
    p = c.settings.payments
    if not p.topup_min <= body.amount_berry <= p.topup_max:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors={
            "body.amountBerry": [f"Add between {p.topup_min} and {p.topup_max} Berry."]})
    c.limits.payments.hit(f"user:{user.id}")

    async def execute(order_id: str):
        doc = await c.payments.create_order(
            order_id=order_id, user=user, purpose="berry_topup", amount_inr=body.amount_berry,
            berry=body.amount_berry, description=f"{body.amount_berry} Berry for CoFoundry AI",
        )
        return Outcome(201, c.payments.checkout(doc, user))

    async def replay(order_id: str):
        return c.payments.checkout(await c.payments.get_owned(user.id, order_id), user)

    out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id,
                               route="POST /wallet/topups", body=body.to_wire(),
                               resource_id=new_id(), execute=execute, replay=replay, now=c.now)
    return send_data(request, out.data, out.status)


@router.post("/payments/orders/{order_id}/confirm", response_model=Envelope[PaymentOrderView])
async def confirm(request: Request, order_id: ObjectIdPath, body: ConfirmBody, user: CurrentUser,
                  c: Ctr):
    """Checkout success callback. Verifies the signature AND the payment with Razorpay."""
    c.limits.payments.hit(f"user:{user.id}")
    doc = await c.payments.confirm(user, order_id, provider_order_id=body.razorpay_order_id,
                                   payment_id=body.razorpay_payment_id,
                                   signature=body.razorpay_signature)
    return send_data(request, c.payments.view(doc))


@router.post("/payments/orders/{order_id}/mock-pay", response_model=Envelope[MockPaymentView])
async def mock_pay(request: Request, order_id: ObjectIdPath, body: EmptyBody, user: CurrentUser,
                   c: Ctr):
    """Development/demo only (RAZORPAY_MODE=mock): plays the customer completing Checkout."""
    gw = c.payment_gateway
    if not isinstance(gw, MockGateway) or c.settings.is_production:
        raise AppError("NOT_FOUND", "The requested resource was not found.")
    doc = await c.payments.get_owned(user.id, order_id)
    return send_data(request, gw.simulate_payment(doc["providerOrderId"]))


@router.get("/payments/orders", response_model=ListEnvelope[PaymentOrderView])
async def list_orders(request: Request, user: CurrentUser, c: Ctr, cursor: CursorParam = None,
                      limit: LimitParam = None):
    page = page_request(cursor, limit)
    rows = await c.payments.list_for_user(user.id, limit=page.limit, after=page.after)
    nxt = None
    if len(rows) > page.limit:
        last = rows[page.limit - 1]
        nxt = encode_cursor(PagePosition(last["createdAt"], str(last["_id"])))
    return send_list(request, [c.payments.view(d) for d in rows[: page.limit]], nxt)


@router.get("/payments/orders/{order_id}", response_model=Envelope[PaymentOrderView])
async def get_order(request: Request, order_id: ObjectIdPath, user: CurrentUser, c: Ctr):
    """Order status and receipt details (owner only)."""
    return send_data(request, c.payments.view(await c.payments.get_owned(user.id, order_id)))


@router.post("/payments/orders/{order_id}/refund", response_model=Envelope[PaymentOrderView])
async def refund(request: Request, order_id: ObjectIdPath, body: RefundBody, c: Ctr,
                 user=require_role("founder")):
    """Refunds an unspent top-up to the original payment method (within the refund window)."""
    c.limits.payments.hit(f"user:{user.id}")
    doc = await c.payments.request_refund(user, order_id, by_admin=False, reason=body.reason)
    return send_data(request, c.payments.view(doc))


# ------------------------------------------------------------------ payouts
@router.get("/payouts/account", response_model=Envelope[PayoutAccountView | None])
async def get_payout_account(request: Request, user: CurrentUser, c: Ctr):
    d = await c.payouts.get(user.id)
    return send_data(request, c.payouts.view(d) if d else None)


@router.put("/payouts/account", response_model=Envelope[PayoutAccountView])
async def set_payout_account(request: Request, body: PayoutAccountBody, user: CurrentUser, c: Ctr):
    """Adds or replaces verified payout details (password required; details never stored raw).
    The password re-check draws from the account's one re-authentication budget (5 failures
    per 15 minutes, shared with password change, withdrawals and two-step verification)."""
    ticket = await reauth_ticket(c, request, user, "payout_account")
    try:
        d = await c.payouts.set_account(user, password=body.password, kind=body.type,
                                        holder_name=body.holder_name,
                                        account_number=body.account_number, ifsc=body.ifsc,
                                        vpa=body.vpa)
    except AppError as err:
        if not wrong_password(err):
            ticket.refund()  # not a password guess (invalid IFSC, RazorpayX refused...)
        raise
    ticket.refund()
    return send_data(request, c.payouts.view(d))


@router.delete("/payouts/account", status_code=204)
async def remove_payout_account(request: Request, body: EmptyBody, user: CurrentUser, c: Ctr):
    await c.payouts.remove(user)
    return no_content()


@router.post("/payouts/account/recheck", response_model=Envelope[PayoutAccountView])
async def recheck_payout_account(request: Request, body: EmptyBody, user: CurrentUser, c: Ctr):
    """Asks RazorpayX again about details still being verified (lost webhook, or a validation
    that could not start). Settled details are returned unchanged."""
    c.limits.payments.hit(f"user:{user.id}")
    return send_data(request, c.payouts.view(await c.payouts.recheck(user)))


@router.post("/wallet/withdrawals", status_code=201, response_model=Envelope[WithdrawalView])
async def withdraw(request: Request, body: WithdrawBody, user: CurrentUser, c: Ctr):
    """Withdraws earnings to the verified payout account (password required, checked after
    every other precondition). A wrong password counts against the account's re-authentication
    budget (5 per 15 minutes, shared with password change, payout details and two-step
    verification), so a stolen session cannot use withdrawals as a password oracle."""
    c.limits.payments.hit(f"user:{user.id}")
    ticket = await reauth_ticket(c, request, user, "withdrawal")

    async def execute(wid: str):
        d = await c.payouts.withdraw(user, withdrawal_id=wid, amount=body.amount_berry,
                                     password=body.password)
        return Outcome(201, c.payouts.withdrawal_view(d))

    async def replay(wid: str):
        d = await c.payouts.withdrawals.find_one({"_id": ObjectId(wid)})
        return c.payouts.withdrawal_view(d)

    try:
        out = await run_idempotent(store=c.idempotency, request=request, actor_id=user.id,
                                   route="POST /wallet/withdrawals",
                                   body={"amountBerry": body.amount_berry}, resource_id=new_id(),
                                   execute=execute, replay=replay, now=c.now)
    except AppError as err:
        if not wrong_password(err):
            ticket.refund()  # refused before the password was checked: not a guess
        raise
    ticket.refund()
    return send_data(request, out.data, out.status)


@router.get("/wallet/withdrawals", response_model=Envelope[list[WithdrawalView]])
async def list_withdrawals(request: Request, user: CurrentUser, c: Ctr):
    return send_data(request, [c.payouts.withdrawal_view(d) for d in await c.payouts.list_withdrawals(user.id)])


# ------------------------------------------------------------------ webhook
@webhook_router.post("/razorpay", include_in_schema=True, response_model=Envelope[WebhookAck])
async def razorpay_webhook(request: Request, c: Ctr):
    """Razorpay webhook. Authenticated ONLY by the HMAC signature over the raw body; unsigned or
    mis-signed calls change nothing. Duplicate deliveries are ignored by event id."""
    rid = request.state.request_id
    c.limits.webhook_ip.hit(ip_key(client_ip(request.scope, c.settings.trust_proxy_hops)))
    if not c.settings.payments.enabled:
        return send_error(rid, "NOT_FOUND", "The requested resource was not found.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > WEBHOOK_BODY_LIMIT:
            return send_error(rid, "BODY_TOO_LARGE", "The request body is too large.")
    signature = request.headers.get("x-razorpay-signature")
    if not verify_webhook_signature(c.settings.payments.webhook_secret or "", body, signature):
        # Counted (metrics/alerting) but not written to the audit trail: unauthenticated
        # callers must not be able to grow the database or flood the log.
        c.metrics.count("security.webhook_signature_invalid")
        log.debug("webhook signature invalid; ignored")
        return send_error(rid, "BAD_REQUEST", "Invalid signature.")
    try:
        event = json.loads(body)
    except ValueError:
        return send_error(rid, "BAD_REQUEST", "The request body is not valid JSON.")
    # Razorpay sends X-Razorpay-Event-Id; fall back to a digest of the signed body.
    event_id = request.headers.get("x-razorpay-event-id") or f"body:{sha256_hex(body)}"
    outcome = await c.payments.handle_webhook(event_id[:100], event)
    log.info("webhook processed", event=str(event.get("event"))[:60], outcome=outcome)
    return send_data(request, {"received": True})
