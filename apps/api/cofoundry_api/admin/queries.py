"""Administration read model: the lookups and view assembly behind the admin router.

The router (``module.py``) keeps to validation, RBAC, audit and the response. Everything that
reads another module's records or assembles a cross-module view lives here, behind
``AdminQueries`` (``container.admin_queries``). Reads go through each module's own service
methods (``payments.get_order``, ``offers.get``, ``escrow.held_refs``, the sprint store...),
never through collection handles or names, so persistence details stay with their owners.

The ``ApiModel`` classes document the responses (``response_model``). The views themselves are
assembled from the owning modules' wire views (``OfferView``, ``PaymentOrderView``, the sprint
payment view), so fields those modules add reach administrators unchanged.

Administrators see more than participants do: the real reason a sprint ended (blocks and
suspensions included — participants only see "unavailable"), every acknowledgement note and the
open safety cases about it, because they settle Berry that a dispute or a suspension kept held.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from pydantic import ConfigDict

from ..auth.models import UserRecord
from ..auth.service import normalize_email
from ..billing.service import PlanView
from ..core.errors import AppError
from ..core.models import ApiModel, UtcDateTime, is_object_id
from ..offers.service import OfferView
from ..payments.service import PaymentOrderView
from ..shared import TERMINAL_SPRINT_STATUSES
from ..wallet.ledger import earnings_account, funds_account

#: Escrow reference type of trial sprints (``berry_escrows`` ``sprint:<id>``).
SPRINT_REF = "sprint"
#: At most this many held (or legacy running) sprints are listed (oldest first).
HELD_SPRINTS_LIMIT = 100
#: Recent payment orders shown with a user's wallet.
WALLET_ORDERS = 20

Actor = Literal["founder", "candidate", "system", "moderator"]
AuditScalar = str | int | float | bool | None


def not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


# ------------------------------------------------------------------ users and audit
class AdminUserView(ApiModel):
    id: str
    email: str
    display_name: str
    roles: list[str]
    status: str
    account_mode: str
    email_verified_at: UtcDateTime | None
    mfa_enabled: bool
    created_at: UtcDateTime | None
    last_login_at: UtcDateTime | None


class AuditView(ApiModel):
    id: str
    actor_id: str | None
    action: str
    target_type: str
    target_id: str
    request_id: str | None
    time: UtcDateTime
    metadata: dict[str, AuditScalar]


# ------------------------------------------------------------------ payments and wallets
class LedgerMismatch(ApiModel):
    account: str
    stored: int | None
    journal: int


class LedgerIntegrityView(ApiModel):
    """``Ledger.verify_integrity()``; the wallet module may add further checks."""

    model_config = ConfigDict(extra="allow")

    ok: bool
    mismatches: list[LedgerMismatch]
    sum_of_balances: int
    negative_user_accounts: int
    checked_at: UtcDateTime


class OrderTotals(ApiModel):
    count: int
    amount_inr: int


class PaymentsSummaryView(ApiModel):
    """``PaymentService.summary()``; the payments module may add further counters."""

    model_config = ConfigDict(extra="allow")

    #: Keyed ``purpose:status``, e.g. ``berry_topup:paid``.
    orders: dict[str, OrderTotals]
    orders_with_extra_payments: int
    #: Extra captured payments on one order (paid twice), counted by how they were handled.
    duplicate_payments: dict[str, int] = {}


class AdjustmentActivity(ApiModel):
    count: int
    #: Berry moved by these adjustments, in either direction (credits and debits added up).
    berry: int


class AdjustmentSummary(ApiModel):
    """Administrative adjustments recently posted (every administrator): reviewed with the
    ledger, since they are the one way Berry enters or leaves without a payment."""

    last_day: AdjustmentActivity
    last_week: AdjustmentActivity
    #: Most Berry one administrator may adjust in any 24 hours
    #: (``ADMIN_ADJUSTMENT_DAILY_MAX_BERRY``).
    daily_max_berry: int


class ReconciliationView(ApiModel):
    """GET /admin/payments/reconciliation."""

    ledger: LedgerIntegrityView
    payments: PaymentsSummaryView
    #: The largest ledger adjustment one administrator may post (``ADMIN_ADJUSTMENT_MAX_BERRY``).
    adjustment_max_berry: int
    adjustments: AdjustmentSummary


class ReconcileRunView(ApiModel):
    """POST /admin/payments/reconcile-now (counts of this run; the payments module may report
    further counters)."""

    model_config = ConfigDict(extra="allow")

    checked: int
    paid: int
    expired: int
    refunds_settled: int


class AdjustmentView(ApiModel):
    """POST /admin/wallet/adjustments."""

    entry_id: str | None
    amount_berry: int


class AdminPaymentOrderView(PaymentOrderView):
    """GET /admin/payments/orders/{id}: any user's order, with its owner."""

    user_id: str
    extra_payment_ids: list[str]


class AdminUserWalletView(ApiModel):
    """GET /admin/users/{id}/wallet: balances and the most recent payment orders."""

    user_id: str
    funds: int
    earnings: int
    held: int
    incoming: int
    orders: list[PaymentOrderView]


# ------------------------------------------------------------------ offers
class AdminOfferView(OfferView):
    """GET /admin/offers and /admin/offers/{id}: the agreement with full terms, the
    negotiation, the submission and the dispute reason."""

    #: Administrators read agreements; they are never a party.
    my_role: Literal["admin"]
    #: Berry currently held in escrow for this agreement (0 when nothing is held).
    held_berry: int


class OfferResolveView(ApiModel):
    """POST /admin/offers/{id}/resolve."""

    id: str
    status: str


# ------------------------------------------------------------------ trial sprints
class AdminParty(ApiModel):
    id: str
    display_name: str


class AdminSprintCriterion(ApiModel):
    id: str
    text: str


class AdminSprintTerms(ApiModel):
    """The agreed terms (exactly as stored and hashed)."""

    title: str
    scope: str
    deliverables: list[str]
    criteria: list[AdminSprintCriterion]
    expected_hours: int | float
    deadline: str
    compensation: dict[str, Any]
    ip_policy_version: str | None = None


class AdminSprintSubmission(ApiModel):
    #: Contributor-supplied HTTPS link (never fetched by the server): render as an external link.
    url: str
    note: str
    submitted_at: UtcDateTime


class AdminCriterionResult(ApiModel):
    criterion_id: str
    #: The criterion's text from the terms (null if the terms no longer list it).
    criterion_text: str | None
    outcome: Literal["met", "partially_met", "not_met"]
    reason: str


class AdminSprintReview(ApiModel):
    """The founder's review: one result per acceptance criterion (final once given)."""

    version: int
    criteria_results: list[AdminCriterionResult]
    overall_outcome: Literal["met", "partially_met", "not_met"]
    summary: str
    reviewed_at: UtcDateTime


class AdminSprintAcknowledgement(ApiModel):
    role: Literal["founder", "candidate"]
    review_version: int
    #: Empty when the participant acknowledged without disagreeing.
    disagreement_note: str
    at: UtcDateTime


class AdminTimelineEntry(ApiModel):
    at: UtcDateTime
    event: str
    actor: Actor


class AdminSprintPayment(ApiModel):
    """The sprint's escrow state (``SprintPayments.view``); the collaboration module may add
    fields, which reach administrators unchanged."""

    model_config = ConfigDict(extra="allow")

    amount_berry: int
    #: ``legacy_*``: an Express-era sprint that started without escrow.
    status: Literal["not_funded", "held", "released", "returned", "split", "legacy_unpaid",
                    "legacy_unfunded"]
    held_at: UtcDateTime | None
    settled_at: UtcDateTime | None
    released_berry: int
    returned_berry: int
    funds_available: bool | None
    resolution: str | None
    #: The founder ended a started sprint before submission: the contributor may claim payment
    #: for work done until then.
    claim_deadline: UtcDateTime | None = None
    claim_state: Literal["open", "claimed", "admin_review", "returned", "settled"] | None = None
    notice: str


class AdminSprintView(ApiModel):
    """GET /admin/sprints (Berry still held, oldest hold first) and GET /admin/sprints/{id}:
    everything an administrator needs before splitting held Berry."""

    id: str
    status: str
    match_id: str
    founder: AdminParty
    contributor: AdminParty
    title: str | None
    scope: str | None
    deadline: str | None
    version: int
    terms_hash: str
    terms: AdminSprintTerms
    started_at: UtcDateTime | None
    submitted_at: UtcDateTime | None
    reviewed_at: UtcDateTime | None
    completed_at: UtcDateTime | None
    cancelled_at: UtcDateTime | None
    submission: AdminSprintSubmission | None
    review: AdminSprintReview | None
    acknowledgements: list[AdminSprintAcknowledgement]
    #: The stored reason (``blocked`` and ``account_suspended`` included).
    terminal_reason: str | None
    #: The note given by whoever ended the sprint (cancel or reject reason).
    terminal_note: str | None
    #: Who ended it (``system`` for timeouts and completion); null while it runs.
    ended_by: Actor | None
    #: Open or in-review safety cases about this sprint (a dispute keeps its Berry held).
    open_case_ids: list[str]
    timeline: list[AdminTimelineEntry]
    #: Only an ended sprint can be settled; a running one settles itself when it ends (409).
    ended: bool
    payment: AdminSprintPayment


class SprintResolveView(ApiModel):
    """POST /admin/sprints/{id}/resolve."""

    id: str
    status: str
    resolution: str
    payment: AdminSprintPayment | None


# --- founder plans and duplicate payments (routes in ``admin/billing.py``) --------------------
class AdminUsageRow(ApiModel):
    interview_id: str
    #: free | subscription | backfill (interviews from before the founder plan existed)
    source: str
    at: UtcDateTime | None
    period_start: UtcDateTime | None


class AdminGrantView(ApiModel):
    id: str
    days: int
    by_user_id: str | None
    at: UtcDateTime
    reason: str
    period_end: UtcDateTime | None


class AdminPlanView(ApiModel):
    user_id: str
    display_name: str
    email: str
    plan: PlanView
    #: Razorpay orders that bought or renewed the plan (latest last).
    applied_order_ids: list[str]
    grants: list[AdminGrantView]
    #: Most recent interview requests charged (newest first).
    usage: list[AdminUsageRow]


class AdminDuplicateOrderView(PaymentOrderView):
    user_id: str
    extra_payment_ids: list[str]


#: Timeline events that end a sprint, as written by the collaboration module:
#: ``cancel_sprint_record`` ("Cancelled (<public reason>)", every cancellation path) and the
#: rejection of a proposal ("Proposal rejected"). Settlement events follow them.
_CANCELLED_PREFIX = "Cancelled ("
_REJECTED_EVENT = "Proposal rejected"


def ended_by(s: Any) -> str | None:
    """Who ended the sprint: the actor of its cancel/reject event (``system`` for timeouts);
    completion (both acknowledgements) is automatic. Events of one request share a timestamp,
    so the event is found by kind, not by time. None while the sprint runs, or if unknown."""
    if s.status not in TERMINAL_SPRINT_STATUSES:
        return None
    if s.status == "completed":
        return "system"
    for e in reversed(s.timeline):
        if e.event.startswith(_CANCELLED_PREFIX) or e.event == _REJECTED_EVENT:
            return e.actor
    return None


# ------------------------------------------------------------------ the read model
class AdminQueries:
    def __init__(self, container: Any):
        self.c = container

    # --- users ---------------------------------------------------------------------------
    async def find_user(self, q: str) -> UserRecord | None:
        """Exact lookup by id or email (no partial, enumeration-friendly search)."""
        identity = self.c.identity
        if is_object_id(q):
            return await identity.find_user_by_id(q)
        return await identity.find_user_by_email(normalize_email(q))

    async def user(self, user_id: str) -> UserRecord:
        u = await self.c.identity.find_user_by_id(user_id)
        if u is None:
            raise not_found()
        return u

    async def founder(self, user_id: str) -> UserRecord:
        u = await self.c.identity.find_user_by_id(user_id)
        if u is None or "founder" not in u.roles:
            raise not_found()
        return u

    # --- founder plans, duplicate payments and withdrawals (``admin/billing.py``) ----------
    async def plan_view(self, user: UserRecord) -> AdminPlanView:
        snap = await self.c.billing.admin_snapshot(user.id)
        doc: dict[str, Any] = snap["doc"]
        return AdminPlanView(
            user_id=user.id, display_name=user.display_name, email=user.email_lower,
            plan=snap["view"], applied_order_ids=list(doc.get("appliedOrderIds") or []),
            grants=[AdminGrantView(id=g["id"], days=g["days"],
                                   by_user_id=str(g["by"]) if g.get("by") else None,
                                   at=g["at"], reason=g.get("reason", ""),
                                   period_end=g.get("periodEnd"))
                    for g in reversed(doc.get("grants") or [])],
            usage=[AdminUsageRow(interview_id=str(r["_id"]), source=r.get("source", ""),
                                 at=r.get("at"), period_start=r.get("windowStart"))
                   for r in snap["usage"]],
        )

    async def charged_request(self, founder_id: str, interview_id: str) -> dict[str, Any]:
        """One interview request charged to the founder (NOT_FOUND otherwise)."""
        row = await self.c.billing.charged_request(founder_id, interview_id)
        if row is None:
            raise not_found()
        return row

    async def order(self, order_id: str) -> dict[str, Any]:
        return await self.c.payments.get_order(order_id)

    def duplicate_order_view(self, doc: dict[str, Any]) -> AdminDuplicateOrderView:
        return AdminDuplicateOrderView(**self.c.payments.view(doc).model_dump(),
                                       user_id=str(doc["userId"]),
                                       extra_payment_ids=list(doc.get("extraPaymentIds") or []))

    async def withdrawal(self, withdrawal_id: str) -> dict[str, Any]:
        return await self.c.payouts.get_withdrawal(withdrawal_id)

    @staticmethod
    def user_view(u: UserRecord) -> AdminUserView:
        return AdminUserView(
            id=u.id, email=u.email_lower, display_name=u.display_name, roles=list(u.roles),
            status=u.status, account_mode=u.account_mode, email_verified_at=u.email_verified_at,
            mfa_enabled=u.mfa_enabled, created_at=u.created_at, last_login_at=u.last_login_at,
        )

    # --- audit ---------------------------------------------------------------------------
    async def audit_events(self, *, action: str | None, target_type: str | None,
                           target_id: str | None, limit: int) -> list[AuditView]:
        audit = self.c.audit
        if target_type and target_id:
            rows = (await audit.list_for_target(target_type, target_id))[-limit:][::-1]
        else:
            rows = await audit.list_recent(limit=limit, action_prefix=action)
        return [AuditView.model_validate(r.model_dump()) for r in rows]

    # --- payments and wallets ------------------------------------------------------------
    async def reconciliation(self) -> dict[str, Any]:
        """Ledger integrity (every balance recomputed from the journal) and order totals."""
        ledger, now = self.c.ledger, self.c.now()
        return {
            "ledger": await ledger.verify_integrity(),
            "payments": await self.c.payments.summary(),
            "adjustmentMaxBerry": self.c.settings.payments.admin_adjustment_max,
            "adjustments": {
                "lastDay": await ledger.adjustments_since(now - timedelta(days=1)),
                "lastWeek": await ledger.adjustments_since(now - timedelta(days=7)),
                "dailyMaxBerry": self.c.settings.payments.admin_adjustment_daily_max,
            },
        }

    async def payment_order(self, order_id: str) -> dict[str, Any]:
        payments = self.c.payments
        doc = await payments.get_order(order_id)
        return {**payments.view(doc).to_wire(), "userId": str(doc["userId"]),
                "extraPaymentIds": list(doc.get("extraPaymentIds", []))}

    async def user_wallet(self, user: UserRecord) -> dict[str, Any]:
        c = self.c
        funds, earnings = funds_account(user.id), earnings_account(user.id)
        balances = await c.ledger.balances([funds, earnings])
        orders = await c.payments.list_for_user(user.id, limit=WALLET_ORDERS)
        return {
            "userId": user.id,
            "funds": balances[funds],
            "earnings": balances[earnings],
            "held": await c.escrow.held_by_payer(user.id),
            "incoming": await c.escrow.incoming_for_payee(user.id),
            "orders": [c.payments.view(d).to_wire() for d in orders[:WALLET_ORDERS]],
        }

    # --- offers --------------------------------------------------------------------------
    async def _offer_view(self, doc: dict[str, Any], admin_id: str) -> dict[str, Any]:
        view = await self.c.offers.view(doc, admin_id, as_admin=True)
        esc = await self.c.escrow.get("agreement", view.id)
        held = esc.amount if esc is not None and esc.status == "held" else 0
        return {**view.to_wire(), "heldBerry": held}

    async def offers(self, status: str, admin_id: str) -> list[dict[str, Any]]:
        """Agreements by status (open disputes by default), oldest change first."""
        docs = await self.c.offers.list_by_status(status)
        return [await self._offer_view(d, admin_id) for d in docs]

    async def offer(self, offer_id: str, admin_id: str) -> dict[str, Any]:
        return await self._offer_view(await self.c.offers.get(offer_id), admin_id)

    # --- trial sprints -------------------------------------------------------------------
    async def held_sprints(self, limit: int = HELD_SPRINTS_LIMIT) -> list[dict[str, Any]]:
        """Trial sprints whose Berry is still held in escrow, oldest hold first."""
        rows: list[dict[str, Any]] = []
        for ref_id in await self.c.escrow.held_refs(SPRINT_REF, limit):
            s = await self.c.sprint_store.find_by_id(ref_id)
            if s is not None:
                rows.append(await self.sprint_view(s))
        return rows

    async def legacy_sprints(self, limit: int = HELD_SPRINTS_LIMIT) -> list[dict[str, Any]]:
        """Running Express-era sprints that started without escrow
        (``SprintService.legacy_running``), oldest start first, as full administrator views."""
        rows: list[dict[str, Any]] = []
        for row in (await self.c.sprints.legacy_running())[:limit]:
            s = await self.c.sprint_store.find_by_id(row["id"])
            if s is not None:
                rows.append(await self.sprint_view(s))
        return rows

    async def sprint(self, sprint_id: str) -> dict[str, Any]:
        s = await self.c.sprint_store.find_by_id(sprint_id)
        if s is None:
            raise not_found()
        return await self.sprint_view(s)

    async def _open_case_ids(self, sprint_id: str) -> list[str]:
        cases = getattr(self.c, "safety_cases", None)
        if cases is None:
            return []
        from ..safety.store import OPEN_CASE_STATUSES

        return [r.id for r in await cases.find_for_target(SPRINT_REF, sprint_id)
                if r.status in OPEN_CASE_STATUSES]

    async def sprint_view(self, s: Any) -> dict[str, Any]:
        c = self.c
        users = {u.id: u for u in await c.identity.find_users_by_ids(
            [s.founder_user_id, s.candidate_user_id])}

        def party(uid: str) -> dict[str, str]:
            u = users.get(uid)
            return {"id": uid, "displayName": u.display_name if u else "Former member"}

        def role_of(uid: str) -> str:
            return "founder" if uid == s.founder_user_id else "candidate"

        terms: dict[str, Any] = s.terms or {}
        criteria = {cr.get("id"): cr.get("text") for cr in terms.get("criteria") or []
                    if isinstance(cr, dict)}
        sub, rev = s.submission, s.review
        return {
            "id": s.id,
            "status": s.status,
            "matchId": s.match_id,
            "founder": party(s.founder_user_id),
            "contributor": party(s.candidate_user_id),
            "title": terms.get("title"),
            "scope": terms.get("scope"),
            "deadline": terms.get("deadline"),
            "version": s.version,
            "termsHash": s.terms_hash,
            "terms": terms,
            "startedAt": s.started_at,
            "submittedAt": s.submitted_at,
            "reviewedAt": s.reviewed_at,
            "completedAt": s.completed_at,
            "cancelledAt": s.cancelled_at,
            "submission": {"url": sub.url, "note": sub.note, "submittedAt": sub.submitted_at}
            if sub else None,
            "review": {
                "version": rev.version,
                "criteriaResults": [
                    {"criterionId": r.criterion_id, "criterionText": criteria.get(r.criterion_id),
                     "outcome": r.outcome, "reason": r.reason}
                    for r in rev.criteria_results
                ],
                "overallOutcome": rev.overall_outcome,
                "summary": rev.summary,
                "reviewedAt": rev.reviewed_at,
            } if rev else None,
            "acknowledgements": [
                {"role": role_of(a.user_id), "reviewVersion": a.review_version,
                 "disagreementNote": a.disagreement_note, "at": a.at}
                for a in s.acknowledgements
            ],
            "terminalReason": s.terminal_reason,
            "terminalNote": s.terminal_note,
            "endedBy": ended_by(s),
            "openCaseIds": await self._open_case_ids(s.id),
            "timeline": [{"at": e.at, "event": e.event, "actor": e.actor} for e in s.timeline],
            "ended": s.status in TERMINAL_SPRINT_STATUSES,
            "payment": await c.sprint_payments.view(s, "admin"),
        }
