"""Administration: users and roles, two-step verification resets, audit log, payment
reconciliation, refunds, ledger adjustments and dispute resolution.

Every route needs the ``admin`` role (and a TOTP-verified session when
``MFA_REQUIRED_FOR_PRIVILEGED`` is on, the production default). Every route, reads included,
records an ``admin.*`` audit event at warning level so it is visible in the central log (the
events carry ids, counts and support ticket references only, never the free-text reasons: every
audit metadata field is also written to the central log). Admins cannot change their own
roles, suspend themselves, reset their own two-step verification, adjust their own wallet or
refund their own payments (no accidental lock-out, and no silent self-escalation trail), and
cannot suspend someone they have open business with (a suspension settles the pair's escrow).

The router keeps to validation, RBAC, audit and the response; lookups and view assembly live in
the read model (``queries.py``, ``container.admin_queries``).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import AfterValidator, Field
from pymongo.errors import DuplicateKeyError

from ..auth.models import USER_ROLES, UserRecord, UserRole
from ..core.deps import Ctr, require_role
from ..core.email import OutgoingEmail
from ..core.errors import AppError
from ..core.idempotency import Outcome, run_idempotent
from ..core.models import Envelope, ObjectIdStr, StrictInput, new_id
from ..core.respond import send_data
from ..core.validation import ObjectIdPath
from ..payments.service import PaymentOrderView
from ..shared import ADMIN_LIMITS
from ..wallet.ledger import MAX_ENTRY_BERRY, SYSTEM_ADJUSTMENTS, Posting, funds_account
from .queries import (
    AdjustmentView,
    AdminOfferView,
    AdminPaymentOrderView,
    AdminQueries,
    AdminSprintView,
    AdminUserView,
    AdminUserWalletView,
    AuditView,
    OfferResolveView,
    ReconciliationView,
    ReconcileRunView,
    SprintResolveView,
)

router = APIRouter(prefix="/admin", tags=["admin"])
Admin = require_role("admin")
L = ADMIN_LIMITS
#: The rolling window of ADMIN_ADJUSTMENT_DAILY_MAX_BERRY.
ADJUSTMENT_WINDOW = timedelta(hours=24)


def setup(container) -> None:
    container.admin_queries = AdminQueries(container)


def _q(c) -> AdminQueries:
    return c.admin_queries


async def _audit(c, admin: UserRecord, action: str, target_type: str, target_id: str,
                 metadata: dict[str, Any] | None = None, tx=None) -> None:
    await c.audit.record(actor_id=admin.id, action=action, target_type=target_type,
                         target_id=target_id, metadata=metadata, tx=tx, level="warning")


class RolesBody(StrictInput):
    roles: Annotated[list[UserRole], Field(min_length=1, max_length=len(USER_ROLES))]


def _not_blank(minimum: int) -> AfterValidator:
    """The length bounds count the text an administrator typed, not padding: ``"   "`` is no
    reason. The value is stored and passed on stripped."""

    def check(value: str) -> str:
        value = value.strip()
        if len(value) < minimum:
            raise ValueError(f"Write at least {minimum} characters (spaces do not count).")
        return value

    return AfterValidator(check)


class AdminReasonBody(StrictInput):
    reason: Annotated[str, Field(min_length=L["reasonMin"], max_length=L["reasonMax"]),
                      _not_blank(L["reasonMin"])]


#: A support system ticket id such as ``TICKET-123`` or ``ZD_88412``: letters, digits, ``-`` and
#: ``_`` only, so it can sit in the audit row (and the central log) without carrying free text.
SUPPORT_REFERENCE_PATTERN = r"^[A-Za-z0-9_-]{1,40}$"


class MfaResetBody(AdminReasonBody):
    #: Identifies the account-recovery request and its identity check in the support system; it
    #: is what the ``admin.mfa_reset`` audit row keeps (the free-text reason stays out of it).
    support_reference: Annotated[str, Field(min_length=1, max_length=40,
                                            pattern=SUPPORT_REFERENCE_PATTERN)]


class AdjustmentBody(StrictInput):
    user_id: ObjectIdStr
    #: Signed, never 0; the deployment cap (ADMIN_ADJUSTMENT_MAX_BERRY) is checked in the route.
    amount_berry: Annotated[int, Field(ge=-L["adjustmentMax"], le=L["adjustmentMax"])]
    reason: Annotated[str, Field(min_length=L["adjustmentReasonMin"],
                                 max_length=L["adjustmentReasonMax"]),
                      _not_blank(L["adjustmentReasonMin"])]


class ResolveBody(StrictInput):
    release_berry: Annotated[int, Field(ge=0, le=MAX_ENTRY_BERRY)]
    resolution: Annotated[str, Field(min_length=L["resolutionMin"], max_length=L["resolutionMax"]),
                          _not_blank(L["resolutionMin"])]


# ------------------------------------------------------------------ users
@router.get("/users", response_model=Envelope[list[AdminUserView]])
async def find_users(request: Request, c: Ctr, admin=Admin,
                     q: Annotated[str, Query(min_length=3, max_length=254)] = ...):  # type: ignore[assignment]
    """Exact lookup by email or id (no enumeration-friendly partial search)."""
    u = await _q(c).find_user(q)
    await _audit(c, admin, "admin.user_lookup", "user", u.id if u else "none")
    return send_data(request, [_q(c).user_view(u)] if u else [])


@router.put("/users/{user_id}/roles", response_model=Envelope[AdminUserView])
async def set_roles(request: Request, user_id: ObjectIdPath, body: RolesBody, c: Ctr, admin=Admin):
    if user_id == admin.id:
        raise AppError("FORBIDDEN", "Ask another administrator to change your own roles.")
    target = await _q(c).user(user_id)
    roles = sorted(set(body.roles))
    updated = await c.identity.set_roles(target.id, roles)  # bumps authVersion: sessions end
    await c.identity.delete_sessions_for_user(target.id)
    await _audit(c, admin, "admin.roles_changed", "user", target.id,
                 {"from": ",".join(target.roles), "to": ",".join(roles)})
    return send_data(request, _q(c).user_view(updated))


@router.post("/users/{user_id}/suspend", response_model=Envelope[AdminUserView])
async def suspend(request: Request, user_id: ObjectIdPath, body: AdminReasonBody, c: Ctr,
                  admin=Admin):
    if user_id == admin.id:
        raise AppError("FORBIDDEN", "You cannot suspend your own account.")
    target = await _q(c).user(user_id)
    safety = getattr(c, "safety", None)
    # Conflict of interest: suspending a counterparty settles the pair's open work and escrow
    # (funded work back to the founder without the claim window, submitted work paid without
    # the founder's review), so an administrator with open business with the target never does
    # it — like settling their own dispute (offers.resolve, sprints.admin_resolve).
    if safety is not None and await safety.open_stake(admin.id, target.id):
        raise AppError("FORBIDDEN", "Ask another administrator to suspend someone you have an "
                                    "open request, match, sprint or offer with.")
    cascade = getattr(safety, "suspend_user_cascade", None)
    if cascade is not None:
        await cascade(target.id, actor_id=admin.id)  # ends requests/matches/sprints/interviews
    else:
        await c.identity.suspend_user(target.id)
        await c.identity.delete_sessions_for_user(target.id)
    await _audit(c, admin, "admin.user_suspended", "user", target.id)
    return send_data(request, _q(c).user_view(await _q(c).user(user_id)))


@router.post("/users/{user_id}/reactivate", response_model=Envelope[AdminUserView])
async def reactivate(request: Request, user_id: ObjectIdPath, body: AdminReasonBody, c: Ctr,
                     admin=Admin):
    target = await _q(c).user(user_id)
    if target.status != "suspended":
        raise AppError("INVALID_STATE", "Only suspended accounts can be reactivated.")
    await c.identity.reactivate_user(target.id)
    await _audit(c, admin, "admin.user_reactivated", "user", target.id)
    return send_data(request, _q(c).user_view(await _q(c).user(user_id)))


@router.post("/users/{user_id}/mfa/reset", response_model=Envelope[AdminUserView])
async def reset_mfa(request: Request, user_id: ObjectIdPath, body: MfaResetBody, c: Ctr,
                    admin=Admin):
    """Account recovery for a person who lost both the authenticator and every recovery code.

    Only after the identity check of the support procedure (SECURITY.md). Turns two-step
    verification off (the authVersion bump ends every session; the sessions are also deleted),
    records ``admin.mfa_reset`` with the support ticket reference that holds the request and its
    identity check, and emails the person a security notice (without the reason or the ticket).
    Never for the administrator's own account: another administrator (or the operator CLI) must
    do it."""
    if user_id == admin.id:
        raise AppError("FORBIDDEN",
                       "Ask another administrator to reset your own two-step verification.")
    target = await _q(c).user(user_id)
    if not target.mfa_enabled:
        raise AppError("INVALID_STATE", "Two-step verification is not on for this account.")
    await c.identity.disable_totp(target.id)  # clears TOTP + lock state, bumps authVersion
    ended = await c.identity.delete_sessions_for_user(target.id)
    await c.auth.retire_reset_links(target.id)  # a link that leaked before cannot outlive it
    await _audit(c, admin, "admin.mfa_reset", "user", target.id,
                 {"sessionsEnded": ended, "supportReference": body.support_reference})
    c.email.dispatch(OutgoingEmail(
        to=target.email_lower,
        subject="Two-step verification was reset on your CoFoundry AI account",
        text=(
            f"Hi {target.display_name},\n\nA CoFoundry administrator turned off two-step "
            "verification on your account after an account-recovery request and signed you out "
            "on every device. Sign in with your password and turn two-step verification on "
            "again under Account security.\n\nIf you did not ask for this, reset your password "
            f"now at {c.settings.app_origin}/forgot-password and contact support."
        ),
        kind="security_notice",
    ))
    return send_data(request, _q(c).user_view(await _q(c).user(user_id)))


# ------------------------------------------------------------------ audit log
@router.get("/audit", response_model=Envelope[list[AuditView]])
async def audit(request: Request, c: Ctr, admin=Admin,
                action: Annotated[str | None, Query(max_length=60, pattern=r"^[a-z_.]+$")] = None,
                target_type: Annotated[str | None, Query(alias="targetType", max_length=40)] = None,
                target_id: Annotated[str | None, Query(alias="targetId", max_length=64)] = None,
                limit: Annotated[int, Query(ge=1, le=200)] = 50):
    rows = await _q(c).audit_events(action=action, target_type=target_type, target_id=target_id,
                                    limit=limit)
    by_target = bool(target_type and target_id)
    await _audit(c, admin, "admin.audit_viewed", "audit",
                 f"{target_type}:{target_id}" if by_target else "recent",
                 {"action": None if by_target else action, "results": len(rows)})
    return send_data(request, rows)


# ------------------------------------------------------------------ payments and wallets
@router.get("/payments/reconciliation", response_model=Envelope[ReconciliationView])
async def reconciliation(request: Request, c: Ctr, admin=Admin):
    """Ledger integrity (every balance recomputed from the journal) and payment order totals."""
    data = await _q(c).reconciliation()
    await _audit(c, admin, "admin.reconciliation_viewed", "ledger", "all",
                 {"ok": bool(data["ledger"].get("ok"))})
    return send_data(request, data)


@router.post("/payments/reconcile-now", response_model=Envelope[ReconcileRunView])
async def reconcile_now(request: Request, c: Ctr, admin=Admin):
    result = {"checked": 0, "paid": 0, "expired": 0, "refundsSettled": 0,
              **(await c.payments.reconcile() or {})}
    await _audit(c, admin, "admin.reconcile_run", "ledger", "all", result)
    return send_data(request, result)


@router.get("/payments/orders/{order_id}", response_model=Envelope[AdminPaymentOrderView])
async def get_order(request: Request, order_id: ObjectIdPath, c: Ctr, admin=Admin):
    view = await _q(c).payment_order(order_id)
    await _audit(c, admin, "admin.payment_order_viewed", "payment_order", order_id)
    return send_data(request, view)


@router.post("/payments/orders/{order_id}/refund", response_model=Envelope[PaymentOrderView])
async def admin_refund(request: Request, order_id: ObjectIdPath, body: AdminReasonBody, c: Ctr,
                       admin=Admin):
    doc = await c.payments.request_refund(admin, order_id, by_admin=True, reason=body.reason)
    await _audit(c, admin, "admin.refund_requested", "payment_order", order_id,
                 {"status": doc["status"]})
    return send_data(request, c.payments.view(doc))


@router.get("/users/{user_id}/wallet", response_model=Envelope[AdminUserWalletView])
async def user_wallet(request: Request, user_id: ObjectIdPath, c: Ctr, admin=Admin):
    """Balances and recent payment orders of one user (support and refunds)."""
    target = await _q(c).user(user_id)
    view = await _q(c).user_wallet(target)
    await _audit(c, admin, "admin.wallet_viewed", "user", target.id)
    return send_data(request, view)


def _adjustment_notice(c, user: UserRecord, amount: int) -> None:
    """Every adjustment is announced to the person whose wallet changed (never the reason:
    that is the administrators' internal note)."""
    change = f"added {amount} Berry to" if amount > 0 else f"removed {-amount} Berry from"
    c.email.dispatch(OutgoingEmail(
        to=user.email_lower,
        subject="Your CoFoundry AI Berry balance was adjusted",
        text=(
            f"Hi {user.display_name},\n\nCoFoundry {change} your wallet funds. The entry is "
            "listed as \"Adjustment by CoFoundry\" in your wallet history.\n\nIf you did not "
            f"expect this change, contact support. Sign in at {c.settings.app_origin} to see "
            "your balance."
        ),
        kind="wallet_adjustment",
    ))


@router.post("/wallet/adjustments", status_code=201, response_model=Envelope[AdjustmentView])
async def adjustment(request: Request, body: AdjustmentBody, c: Ctr, admin=Admin):
    """Audited correction of a user's Berry funds (e.g. a goodwill credit or fixing an error).
    Never a way to create unbacked balances silently: it posts against ``system:adjustments``,
    at most ``ADMIN_ADJUSTMENT_MAX_BERRY`` per adjustment and ``ADMIN_ADJUSTMENT_DAILY_MAX_BERRY``
    per administrator in any 24 hours (409 beyond it: another administrator must post it),
    records ``admin.wallet_adjusted`` in the same transaction and emails the affected user.
    The reconciliation summary lists the adjustments of the last day and week."""
    cap = c.settings.payments.admin_adjustment_max
    daily = c.settings.payments.admin_adjustment_daily_max
    if body.amount_berry == 0:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={"body.amountBerry": ["Must not be 0."]})
    if abs(body.amount_berry) > cap:
        raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                       field_errors={"body.amountBerry": [
                           f"Use at most {cap} Berry per adjustment (in either direction)."]})
    if body.user_id == admin.id:
        raise AppError("FORBIDDEN", "Ask another administrator to adjust your own wallet.")
    target = await _q(c).user(body.user_id)

    async def execute(aid: str):
        posting = Posting(
            key=f"adjustment:{aid}", kind="adjustment",
            lines=((SYSTEM_ADJUSTMENTS, -body.amount_berry),
                   (funds_account(target.id), body.amount_berry)),
            reference_type="adjustment", reference_id=aid, actor_user_id=admin.id,
            memo=body.reason,
        )

        async def work(tx):
            if await c.ledger.find_entry(posting.key, tx) is None:
                # Inside the posting transaction: concurrent adjustments all write the
                # ``system:adjustments`` balance, so they conflict and re-check on retry.
                done = await c.ledger.adjustments_since(
                    c.now() - ADJUSTMENT_WINDOW, actor_user_id=admin.id, tx=tx)
                if done["berry"] + abs(body.amount_berry) > daily:
                    raise AppError(
                        "INVALID_STATE",
                        f"You have adjusted {done['berry']} Berry in the last 24 hours; one "
                        f"administrator may adjust at most {daily}. Ask another administrator.")
            entry, created = await c.ledger.post_in(tx, posting)
            if created:
                await _audit(c, admin, "admin.wallet_adjusted", "user", target.id,
                             {"amount": body.amount_berry, "entryId": entry.id}, tx=tx)
            return entry, created

        try:
            entry, created = await c.tx.run(work)
        except DuplicateKeyError:
            # A concurrent request committed the same key first: the movement happened once.
            entry, created = await c.ledger.find_entry(posting.key), False
            if entry is None:
                raise
        if created:
            _adjustment_notice(c, target, body.amount_berry)
        return Outcome(201, {"entryId": entry.id, "amountBerry": body.amount_berry})

    async def replay(aid: str):
        e = await c.ledger.find_entry(f"adjustment:{aid}")
        return {"entryId": e.id if e else None, "amountBerry": body.amount_berry}

    out = await run_idempotent(store=c.idempotency, request=request, actor_id=admin.id,
                               route="POST /admin/wallet/adjustments", body=body.to_wire(),
                               resource_id=new_id(), execute=execute, replay=replay, now=c.now)
    return send_data(request, out.data, out.status)


# ------------------------------------------------------------------ offer disputes
#: Offer statuses an administrator can list: every status in which Berry is (or may still be)
#: held in escrow. ``cancellation_pending``: the founder cancelled funded work and the Berry stays
#: held for the contributor's claim window (until ``claimDeadline``).
AdminOfferStatus = Literal["disputed", "submitted", "funded", "cancellation_pending"]


@router.get("/offers", response_model=Envelope[list[AdminOfferView]])
async def list_disputes(request: Request, c: Ctr, admin=Admin,
                        status: Annotated[AdminOfferStatus, Query()] = "disputed"):
    """Agreements by status (default: open disputes; ``cancellation_pending`` lists the claim
    windows still holding Berry), oldest change first, with full terms, the negotiation, the
    submission, the dispute reason and ``heldBerry``."""
    views = await _q(c).offers(status, admin.id)
    await _audit(c, admin, "admin.offers_listed", "offer", "all",
                 {"status": status, "results": len(views)})
    return send_data(request, views)


@router.get("/offers/{offer_id}", response_model=Envelope[AdminOfferView])
async def get_offer(request: Request, offer_id: ObjectIdPath, c: Ctr, admin=Admin):
    view = await _q(c).offer(offer_id, admin.id)
    await _audit(c, admin, "admin.offer_viewed", "offer", offer_id)
    return send_data(request, view)


@router.post("/offers/{offer_id}/resolve", response_model=Envelope[OfferResolveView])
async def resolve(request: Request, offer_id: ObjectIdPath, body: ResolveBody, c: Ctr, admin=Admin):
    doc = await c.offers.resolve(admin, offer_id, release=body.release_berry,
                                 resolution=body.resolution)
    await _audit(c, admin, "admin.offer_resolved", "offer", offer_id,
                 {"released": body.release_berry, "status": doc["status"]})
    return send_data(request, {"id": str(doc["_id"]), "status": doc["status"]})


# ------------------------------------------------------------------ trial sprints
@router.get("/sprints", response_model=Envelope[list[AdminSprintView]])
async def held_sprints(request: Request, c: Ctr, admin=Admin,
                       legacy: Annotated[bool, Query()] = False):
    """Trial sprints whose Berry is still held in escrow (running, or ended and waiting for an
    administrator because a dispute or a suspension kept the payment), oldest hold first, with
    the terms, submission, review, acknowledgements and why and by whom each one ended.

    ``?legacy=true`` lists instead the RUNNING Express-era sprints that started without escrow
    (``payment.status`` ``legacy_unpaid`` / ``legacy_unfunded``; nothing is held, so there is
    nothing to resolve), oldest start first: operators contact the pair or end the sprint with
    them (COLLABORATION_AND_SAFETY.md, "Express-era (legacy) sprints")."""
    rows = await (_q(c).legacy_sprints() if legacy else _q(c).held_sprints())
    await _audit(c, admin, "admin.sprints_listed", "sprint", "legacy" if legacy else "held",
                 {"results": len(rows)})
    return send_data(request, rows)


@router.get("/sprints/{sprint_id}", response_model=Envelope[AdminSprintView])
async def get_sprint(request: Request, sprint_id: ObjectIdPath, c: Ctr, admin=Admin):
    view = await _q(c).sprint(sprint_id)
    await _audit(c, admin, "admin.sprint_viewed", "sprint", sprint_id)
    return send_data(request, view)


@router.post("/sprints/{sprint_id}/resolve", response_model=Envelope[SprintResolveView])
async def resolve_sprint(request: Request, sprint_id: ObjectIdPath, body: ResolveBody, c: Ctr,
                         admin=Admin):
    """Paid trial sprints: settles Berry still held in escrow for an ENDED sprint (an open
    sprint dispute or a suspended contributor kept it) — ``releaseBerry`` to the contributor,
    the rest back to the founder (409 while the sprint runs or when nothing is held). The
    sprint service records ``admin.sprint_payment_resolved`` in the settling transaction."""
    out = await c.sprints.admin_resolve(admin, sprint_id, release=body.release_berry,
                                        resolution=body.resolution)
    return send_data(request, out)
