"""Administration of founder plans, duplicate payments, withdrawals and payout details.

Every route needs the ``admin`` role (and a TOTP-verified session when
``MFA_REQUIRED_FOR_PRIVILEGED`` is on), and every route, reads included, records one ``admin.*``
audit event at warning level (ids, counts and filters only). Actions that move money or access
take a ``reason``; administrators cannot act on their own plan, payments or withdrawals (same
rule as wallet adjustments). Founders are emailed when their plan changes.

Like ``module.py``, the router keeps to validation, RBAC, audit and the response: lookups and
views live in the read model (``queries.py``) and the owning services.

    GET  /admin/billing/founders/{userId}/plan
    POST /admin/billing/founders/{userId}/subscription/extend          (Idempotency-Key)
    POST /admin/billing/founders/{userId}/interview-requests/{interviewId}/return
    GET  /admin/payments/duplicates
    POST /admin/payments/orders/{orderId}/extra-payments/{paymentId}/refund
    GET  /admin/payouts/withdrawals
    POST /admin/payouts/withdrawals/{withdrawalId}/recheck
    POST /admin/payouts/withdrawals/{withdrawalId}/fail
    GET  /admin/payouts/accounts
    GET  /admin/payouts/accounts/{userId}
    POST /admin/payouts/accounts/{userId}/recheck
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request
from pydantic import Field

from ..auth.models import UserRecord
from ..core.deps import Ctr, require_role
from ..core.email import OutgoingEmail
from ..core.errors import AppError
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, StrictInput, new_id
from ..core.respond import send_data
from ..core.validation import ObjectIdPath
from ..payments.payouts import AdminPayoutAccountView, AdminWithdrawalView
from .queries import AdminDuplicateOrderView, AdminPlanView, AdminQueries

router = APIRouter(prefix="/admin", tags=["admin"])
Admin = require_role("admin")

PaymentIdPath = Annotated[str, Path(pattern=r"^pay_[A-Za-z0-9]{6,40}$")]


def setup(container) -> None:  # noqa: ARG001 — services live in billing/ and payments/
    return None


def _q(c) -> AdminQueries:
    return c.admin_queries


async def _audit(c, admin: UserRecord, action: str, target_type: str, target_id: str,
                 metadata: dict[str, Any] | None = None) -> None:
    """Every administrator action, reads included, at warning level (the central log)."""
    await c.audit.record(actor_id=admin.id, action=action, target_type=target_type,
                         target_id=target_id, metadata=metadata, level="warning")


# ------------------------------------------------------------------ wire models
class ReasonBody(StrictInput):
    reason: Annotated[str, Field(min_length=5, max_length=300)]


class ExtendBody(StrictInput):
    days: Annotated[int, Field(ge=1, le=366)]
    reason: Annotated[str, Field(min_length=5, max_length=300)]


def _not_self(admin, user_id: str, what: str) -> None:
    if admin.id == user_id:
        raise AppError("FORBIDDEN", f"Ask another administrator to {what}.")


# ------------------------------------------------------------------ founder plans
@router.get("/billing/founders/{user_id}/plan", response_model=Envelope[AdminPlanView])
async def founder_plan(request: Request, user_id: ObjectIdPath, c: Ctr, admin=Admin):
    """A founder's plan: allowance, subscription period, grants and recent charged requests."""
    user = await _q(c).founder(user_id)
    await _audit(c, admin, "admin.plan_viewed", "user", user.id)
    return send_data(request, await _q(c).plan_view(user))


@router.post("/billing/founders/{user_id}/subscription/extend", response_model=Envelope[AdminPlanView])
async def extend_subscription(request: Request, user_id: ObjectIdPath, body: ExtendBody, c: Ctr,
                              admin=Admin):
    """Adds ``days`` to the founder's plan (starts one from today when none is active), e.g.
    after a payment problem. Idempotency-Key required; audited; the founder is emailed."""
    _not_self(admin, user_id, "extend your own plan")
    user = await _q(c).founder(user_id)

    async def execute(grant_id: str):
        doc, applied = await c.billing.grant_days(founder_id=user.id, days=body.days, grant_id=grant_id,
                                                  admin_id=admin.id, reason=body.reason)
        if applied:
            end = (doc.get("subscription") or {}).get("periodEnd")
            c.email.dispatch(OutgoingEmail(
                to=user.email_lower, subject="Your CoFoundry AI founder plan was extended",
                text=(f"Hi {user.display_name},\n\nYour founder plan was extended by {body.days} "
                      f"day{'' if body.days == 1 else 's'}"
                      + (f" and now runs until {end.strftime('%d %b %Y')}." if end else ".")
                      + "\n\nNo payment was taken for this extension."),
                kind="billing_notice",
            ))
        return Outcome(200, await _q(c).plan_view(user))

    async def replay(_grant_id: str):
        return await _q(c).plan_view(user)

    out = await run_idempotent(store=c.idempotency, request=request, actor_id=admin.id,
                               route="POST /admin/billing/founders/{id}/subscription/extend",
                               body={"userId": user.id, **body.to_wire()}, resource_id=new_id(),
                               execute=execute, replay=replay, now=c.now)
    return send_data(request, out.data, out.status)


@router.post("/billing/founders/{user_id}/interview-requests/{interview_id}/return",
             response_model=Envelope[AdminPlanView])
async def return_interview_request(request: Request, user_id: ObjectIdPath, interview_id: ObjectIdPath,
                                   body: ReasonBody, c: Ctr, admin=Admin):
    """Gives back one interview request charged in error (e.g. an invitation the platform could
    not run). Idempotent: a request already returned answers 409."""
    _not_self(admin, user_id, "change your own plan")
    user = await _q(c).founder(user_id)
    await _q(c).charged_request(user.id, interview_id)
    if not await c.billing.release_interview_request(interview_id, actor_id=admin.id, cause="admin"):
        raise AppError("INVALID_STATE", "This interview request was already returned.")
    await _audit(c, admin, "admin.interview_request_returned", "user", user.id,
                 {"interviewId": interview_id})
    c.email.dispatch(OutgoingEmail(
        to=user.email_lower, subject="An interview request was returned to your plan",
        text=(f"Hi {user.display_name},\n\nAn interview request that was charged in error has "
              "been returned to your CoFoundry AI founder plan."),
        kind="billing_notice",
    ))
    return send_data(request, await _q(c).plan_view(user))


# ------------------------------------------------------------------ duplicate payments
@router.get("/payments/duplicates", response_model=Envelope[list[AdminDuplicateOrderView]])
async def duplicate_payments(
    request: Request, c: Ctr, admin=Admin,
    status: Annotated[Literal["flagged", "not_captured", "refund_due", "refund_pending", "refunded",
                              "refund_failed"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Orders that received a second payment (never credited), newest first. ``status`` filters
    one duplicate state; ``refund_failed`` and ``flagged`` need an administrator."""
    docs = await c.payments.list_extra_payment_orders(status=status, limit=limit)
    await _audit(c, admin, "admin.duplicate_payments_listed", "payment_order", "all",
                 {"status": status, "results": len(docs)})
    return send_data(request, [_q(c).duplicate_order_view(d) for d in docs])


@router.post("/payments/orders/{order_id}/extra-payments/{payment_id}/refund",
             response_model=Envelope[AdminDuplicateOrderView])
async def refund_duplicate(request: Request, order_id: ObjectIdPath, payment_id: PaymentIdPath,
                           body: ReasonBody, c: Ctr, admin=Admin):
    """Refunds a duplicate payment in full through Razorpay. No Berry moves (it was never
    credited). The answer shows the payment ``refund_pending`` or ``refunded``."""
    order = await _q(c).order(order_id)
    _not_self(admin, str(order["userId"]), "refund your own payment")
    c.limits.payments.hit(f"user:{admin.id}")
    doc = await c.payments.admin_refund_extra(admin, order_id, payment_id, body.reason)
    entry = c.payments.extra_entry(doc or {}, payment_id) or {}
    status = entry.get("status")
    await _audit(c, admin, "admin.duplicate_payment_refund", "payment_order", order_id,
                 {"paymentId": payment_id, "outcome": status})
    if status == "refund_failed":
        # Razorpay refused (or payments are switched off): nothing is under way, so the
        # founder is not told otherwise and the administrator gets an error, not a 200.
        raise AppError("UPSTREAM_FAILED", "Razorpay refused the refund. Check the payment in the "
                                          "Razorpay dashboard and try again later.")
    owner = await c.identity.find_user_by_id(str(order["userId"]))
    if owner is not None and status in ("refund_pending", "refunded"):
        c.email.dispatch(OutgoingEmail(
            to=owner.email_lower, subject="A duplicate payment is being refunded",
            text=(f"Hi {owner.display_name},\n\nA second payment of ₹{order['amountPaise'] // 100} "
                  "was made for one CoFoundry AI order that was already paid. It is being refunded "
                  "to the original payment method; refunds usually take 5-7 working days."),
            kind="payment_notice",
        ))
    return send_data(request, _q(c).duplicate_order_view(doc))


# ------------------------------------------------------------------ withdrawals and payouts
@router.get("/payouts/withdrawals", response_model=Envelope[list[AdminWithdrawalView]])
async def withdrawals(
    request: Request, c: Ctr, admin=Admin,
    status: Annotated[Literal["processing", "processed", "failed", "reversed"] | None, Query()] = None,
    needs_review: Annotated[bool | None, Query(alias="needsReview")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Withdrawals by status (``processing`` oldest first). ``needsReview``: a payout call was
    refused after an earlier call's outcome was unknown — check RazorpayX by ``referenceId``."""
    docs = await c.payouts.admin_list_withdrawals(status=status, needs_review=needs_review, limit=limit)
    await _audit(c, admin, "admin.withdrawals_listed", "withdrawal", "all",
                 {"status": status, "needsReview": needs_review, "results": len(docs)})
    return send_data(request, [c.payouts.admin_withdrawal_view(d) for d in docs])


@router.post("/payouts/withdrawals/{withdrawal_id}/recheck", response_model=Envelope[AdminWithdrawalView])
async def recheck_withdrawal(request: Request, withdrawal_id: ObjectIdPath, body: ReasonBody, c: Ctr,
                             admin=Admin):
    """Re-polls the payout at RazorpayX, or re-sends one that never reached it (same idempotency
    key: RazorpayX answers with the existing payout if an earlier call did land)."""
    d = await c.payouts.admin_recheck_withdrawal(withdrawal_id)
    await _audit(c, admin, "admin.withdrawal_rechecked", "withdrawal", withdrawal_id,
                 {"status": d["status"]})
    return send_data(request, c.payouts.admin_withdrawal_view(d))


@router.post("/payouts/withdrawals/{withdrawal_id}/fail", response_model=Envelope[AdminWithdrawalView])
async def fail_withdrawal(request: Request, withdrawal_id: ObjectIdPath, body: ReasonBody, c: Ctr,
                          admin=Admin):
    """Only for a withdrawal flagged ``needsReview`` that never got a payout id, after checking
    in the RazorpayX dashboard (reference ``cfw_<id>``) that no payout exists: returns the Berry."""
    d = await _q(c).withdrawal(withdrawal_id)
    _not_self(admin, str(d["userId"]), "settle your own withdrawal")
    d = await c.payouts.admin_fail_withdrawal(admin, withdrawal_id)
    await _audit(c, admin, "admin.withdrawal_failed", "withdrawal", withdrawal_id)
    return send_data(request, c.payouts.admin_withdrawal_view(d))


@router.get("/payouts/accounts", response_model=Envelope[list[AdminPayoutAccountView]])
async def payout_accounts(
    request: Request, c: Ctr, admin=Admin,
    status: Annotated[Literal["pending_verification", "verified", "failed"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Active payout details by verification status (oldest first). Only masked details."""
    docs = await c.payouts.admin_list_accounts(status=status, limit=limit)
    await _audit(c, admin, "admin.payout_accounts_listed", "payout_account", "all",
                 {"status": status, "results": len(docs)})
    return send_data(request, [c.payouts.admin_view(d) for d in docs])


@router.get("/payouts/accounts/{user_id}", response_model=Envelope[list[AdminPayoutAccountView]])
async def user_payout_accounts(request: Request, user_id: ObjectIdPath, c: Ctr, admin=Admin):
    """One user's payout details, current and replaced (newest first)."""
    target = await _q(c).user(user_id)
    await _audit(c, admin, "admin.payout_accounts_viewed", "user", target.id)
    return send_data(request, [c.payouts.admin_view(d) for d in await c.payouts.admin_accounts_of(user_id)])


@router.post("/payouts/accounts/{user_id}/recheck", response_model=Envelope[AdminPayoutAccountView])
async def recheck_payout_account(request: Request, user_id: ObjectIdPath, body: ReasonBody, c: Ctr,
                                 admin=Admin):
    """Asks RazorpayX again about details still being verified (or starts the validation)."""
    d = await c.payouts.admin_recheck_account(user_id)
    await _audit(c, admin, "admin.payout_account_rechecked", "user", user_id,
                 {"status": d["status"]})
    return send_data(request, c.payouts.admin_view(d))
