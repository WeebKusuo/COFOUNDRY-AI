"""Payment orders: Berry top-ups and plan purchases through Razorpay.

Lifecycle (``payment_orders.status``)::

    created ──(verified capture)──► paid ──(refund requested)──► refund_pending ──► refunded
       │                              ▲                                  └─(gateway refused)─► paid
       ├──(payment.failed)──► failed ─┘ (a later successful attempt on the same order still pays)
       └──(24 h, nothing captured)──► expired

Rules that keep balances honest:

* Berry is credited ONLY after the payment is verified server-side: the checkout signature
  (HMAC over order|payment with the key secret) AND a fetch of the payment from Razorpay showing
  ``captured`` for exactly the order's amount in INR — or a webhook whose HMAC signature over
  the raw body verifies. Client-reported amounts are never used.
* Fulfilment is one MongoDB transaction: compare-and-set the order to ``paid`` + the ledger
  entry keyed ``topup:<paymentId>`` (or the plan activation). Confirm and webhook racing each
  other, or a replayed webhook, credit exactly once.
* Webhook events are de-duplicated by ``X-Razorpay-Event-Id``. In test/live mode every webhook
  that moves Berry — a captured payment, a refund (``refund.failed`` gives Berry back), a dispute
  — is re-fetched from Razorpay and only Razorpay's answer is acted on (defence in depth: a
  leaked or guessable webhook secret alone cannot mint Berry).
* Money returned OUTSIDE a CoFoundry refund (a refund made in the Razorpay dashboard, a lost
  chargeback, a late refund of an attempt whose Berry was already given back) takes the Berry
  back, as much as is still there (``externalRefunds[]`` / ``disputes[]``); the rest becomes
  ``berryDebt``, collected from later funds. While a payment is disputed or Berry is owed the
  payer's wallet is on hold (``ensure_can_spend``: no escrow holds, withdrawals or refunds).
* A reconciliation job re-checks unpaid (and expired) orders with Razorpay, so a lost webhook or
  a closed browser tab never loses a payment; it also settles refunds whose outcome is unknown
  or still pending at Razorpay, and refunds duplicate payments.

Duplicate payments (``extraPayments``): a second payment on an order that is already paid is
NEVER credited. An authorised one is not captured (Razorpay refunds an uncaptured payment
automatically); a captured one is refunded automatically, with no ledger movement (it was never
credited) — ``not_captured | refund_due → refund_pending → refunded`` (``refund_failed`` waits
for an administrator: ``POST /admin/payments/orders/{id}/extra-payments/{paymentId}/refund``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..core.audit import AuditLog
from ..core.errors import AppError
from ..core.http import Metrics
from ..core.logs import get_logger
from ..core.models import ApiModel, UtcDateTime, utcnow
from ..db.mongo import Mongo
from ..db.transactions import TransactionRunner, Tx
from ..wallet.ledger import SYSTEM_GATEWAY, Ledger, Posting, funds_account
from .razorpay import GatewayError, verify_checkout_signature

log = get_logger("payments")

ORDERS = "payment_orders"
EVENTS = "payment_webhook_events"

Purpose = Literal["berry_topup", "subscription"]
OrderStatus = Literal["created", "paid", "failed", "expired", "refund_pending", "refunded"]
ExtraPaymentStatus = Literal["flagged", "not_captured", "refund_due", "refund_pending", "refunded",
                             "refund_failed"]
PAID_STATUSES = ("paid", "refund_pending", "refunded")
UNPAID_STATUSES = ("created", "failed", "expired")
#: A refund still ``pending`` at Razorpay this long after the request raises an alert.
REFUND_STUCK_AFTER = timedelta(days=3)
#: Automatic refund attempts for one duplicate payment before an administrator must act.
EXTRA_REFUND_MAX_AUTO_ATTEMPTS = 3
#: Orders re-checked per reconciliation run: created/failed, and (separately) expired ones.
RECONCILE_UNPAID_BATCH = 200
RECONCILE_EXPIRED_BATCH = 50
#: Re-fetch answers that really say "this payment is unknown or invalid" (a forged webhook).
WEBHOOK_UNVERIFIABLE_STATUSES = (400, 404)
#: Paid orders are re-checked for refunds made outside CoFoundry (the Razorpay dashboard, or a
#: refund whose webhook was lost or never subscribed) this long after payment, once a day each,
#: least recently checked first, this many per reconciliation run.
EXTERNAL_REFUND_WATCH = timedelta(days=180)
EXTERNAL_REFUND_RECHECK = timedelta(hours=24)
RECONCILE_PAID_BATCH = 25
#: Razorpay dispute status → ours. ``open`` puts the payer's wallet on hold.
DISPUTE_STATUSES = {"open": "open", "under_review": "open", "action_required": "open",
                    "won": "won", "lost": "lost", "closed": "closed"}
WALLET_ON_HOLD = ("Your Berry wallet is on hold while a returned or disputed payment is settled. "
                  "Contact support.")

#: purpose -> async fn(tx, order_doc, payment_id) run inside the fulfilment transaction
Fulfilment = Callable[[Tx, dict[str, Any], str], Awaitable[None]]


@dataclass(frozen=True)
class RefundHooks:
    """What a refund of one purpose takes back / gives back, inside the refund transaction.

    ``take_back(tx, order, attempt, actor_id)`` runs with ``paid → refund_pending`` and must fail
    (e.g. ``INSUFFICIENT_BALANCE``) when the purchase can no longer be returned;
    ``give_back(tx, order, attempt)`` undoes it after a DEFINITE refund failure. Both are keyed
    by the attempt so a retried refund never reuses an earlier attempt's movement."""

    take_back: Callable[[Tx, dict[str, Any], int, str | None], Awaitable[None]]
    give_back: Callable[[Tx, dict[str, Any], int], Awaitable[None]]


class _Unverifiable(Exception):
    """A signed webhook named a payment Razorpay does not confirm: nothing is credited."""


class DuplicatePaymentView(ApiModel):
    """A second payment on an already-paid order (never credited; refunded automatically)."""

    payment_id: str
    amount_inr: int
    status: ExtraPaymentStatus
    detected_at: UtcDateTime | None
    refunded_at: UtcDateTime | None


class PaymentOrderView(ApiModel):
    id: str
    purpose: Purpose
    status: OrderStatus
    amount_inr: int
    amount_paise: int
    berry: int | None
    description: str
    receipt_number: str
    provider_order_id: str | None
    provider_payment_id: str | None
    failure_reason: str | None
    created_at: UtcDateTime
    paid_at: UtcDateTime | None
    refunded_at: UtcDateTime | None
    refundable: bool
    #: Second payments on this order (normally empty): each is refunded, never credited.
    duplicate_payments: list[DuplicatePaymentView] = []


class CheckoutData(ApiModel):
    order_id: str
    provider: Literal["razorpay"] = "razorpay"
    key_id: str
    provider_order_id: str
    amount_paise: int
    currency: Literal["INR"] = "INR"
    name: str = "CoFoundry AI"
    description: str
    prefill_email: str
    prefill_name: str
    mock: bool


def receipt_number(order_id: str, created) -> str:
    return f"CF-{created.strftime('%Y%m')}-{order_id[-8:].upper()}"


class PaymentService:
    def __init__(self, *, mongo: Mongo, runner: TransactionRunner, ledger: Ledger, gateway: Any,
                 audit: AuditLog, metrics: Metrics, settings, now=utcnow):
        self.orders = mongo.db[ORDERS]
        self.events = mongo.db[EVENTS]
        self.runner = runner
        self.ledger = ledger
        self.gateway = gateway
        self.audit = audit
        self.metrics = metrics
        self.settings = settings
        self.config = settings.payments
        self._now = now
        self._fulfilments: dict[str, Fulfilment] = {"berry_topup": self._fulfil_topup}
        self._refund_hooks: dict[str, RefundHooks] = {
            "berry_topup": RefundHooks(self._take_back_topup, self._give_back_topup),
        }
        #: Test/live: re-fetch webhook-announced captures from Razorpay before crediting. The
        #: mock (tests, local demos) trusts the signed payload.
        self.verify_webhook_payments = self.config.mode in ("test", "live")

    def register_fulfilment(self, purpose: str, fn: Fulfilment) -> None:
        self._fulfilments[purpose] = fn

    def register_refund_hooks(self, purpose: str, take_back, give_back) -> None:
        """Lets administrators refund ``purpose`` orders (founders only refund top-ups)."""
        self._refund_hooks[purpose] = RefundHooks(take_back, give_back)

    # ------------------------------------------------------------------ views
    def view(self, d: dict[str, Any]) -> PaymentOrderView:
        return PaymentOrderView(
            id=str(d["_id"]), purpose=d["purpose"], status=d["status"],
            amount_inr=d["amountPaise"] // 100, amount_paise=d["amountPaise"], berry=d.get("berry"),
            description=d.get("description", ""), receipt_number=receipt_number(str(d["_id"]), d["createdAt"]),
            provider_order_id=d.get("providerOrderId"), provider_payment_id=d.get("providerPaymentId"),
            failure_reason=d.get("failureReason"), created_at=d["createdAt"], paid_at=d.get("paidAt"),
            refunded_at=d.get("refundedAt"), refundable=self._refundable(d),
            duplicate_payments=self.duplicate_views(d),
        )

    @staticmethod
    def duplicate_views(d: dict[str, Any]) -> list[DuplicatePaymentView]:
        entries = list(d.get("extraPayments") or [])
        known = {e["paymentId"] for e in entries}
        out = [DuplicatePaymentView(
            payment_id=e["paymentId"], amount_inr=int(e.get("amountPaise") or d["amountPaise"]) // 100,
            status=e["status"], detected_at=e.get("detectedAt"), refunded_at=e.get("refundedAt"),
        ) for e in entries]
        # Flagged before duplicate payments were tracked: an administrator must review them.
        out += [DuplicatePaymentView(payment_id=pid, amount_inr=d["amountPaise"] // 100,
                                     status="flagged", detected_at=None, refunded_at=None)
                for pid in d.get("extraPaymentIds") or [] if pid not in known]
        return out

    def _refundable(self, d: dict[str, Any]) -> bool:
        days = self.config.topup_refund_days
        return (
            d["purpose"] == "berry_topup" and d["status"] == "paid" and days > 0
            and d.get("paidAt") is not None and self._now() - d["paidAt"] <= timedelta(days=days)
            and not self._returned_paise(d) and not self._disputed(d)
        )

    @staticmethod
    def _returned_paise(d: dict[str, Any]) -> int:
        """Money of this order already back with the payer: all of it once ``refunded``,
        otherwise what refunds made outside CoFoundry and lost disputes returned."""
        if d["status"] == "refunded":
            return int(d["amountPaise"])
        total = sum(int(e.get("amountPaise") or 0) for e in d.get("externalRefunds") or [])
        total += sum(int(e.get("amountPaise") or 0) for e in d.get("disputes") or []
                     if e.get("status") == "lost")
        return min(total, int(d["amountPaise"]))

    @staticmethod
    def _disputed(d: dict[str, Any]) -> bool:
        return any(e.get("status") == "open" for e in d.get("disputes") or [])

    async def ensure_can_spend(self, user_id: str, tx: Tx | None = None) -> None:
        """Wallet hold: refuses to let Berry leave the user's wallet (escrow holds, withdrawals,
        top-up refunds) while one of their payments is disputed or they owe Berry for a payment
        returned outside CoFoundry. Lifted when the dispute closes or the debt is collected."""
        held = await self.orders.find_one(
            {"userId": ObjectId(user_id),
             "$or": [{"berryDebt": {"$gt": 0}}, {"disputes": {"$elemMatch": {"status": "open"}}}]},
            {"_id": 1}, **(tx.opt if tx else {}),
        )
        if held is not None:
            raise AppError("INVALID_STATE", WALLET_ON_HOLD)

    async def get_owned(self, user_id: str, order_id: str) -> dict[str, Any]:
        try:
            d = await self.orders.find_one({"_id": ObjectId(order_id), "userId": ObjectId(user_id)})
        except Exception:  # noqa: BLE001
            d = None
        if d is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        return d

    async def get_order(self, order_id: str) -> dict[str, Any]:
        """Any order by id (administration and support): NOT_FOUND when there is none."""
        try:
            d = await self.orders.find_one({"_id": ObjectId(order_id)})
        except Exception:  # noqa: BLE001
            d = None
        if d is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        return d

    async def list_for_user(self, user_id: str, *, limit: int, after=None) -> list[dict[str, Any]]:
        q: dict[str, Any] = {"userId": ObjectId(user_id)}
        if after is not None:
            q["$or"] = [{"createdAt": {"$lt": after.created_at}},
                        {"createdAt": after.created_at, "_id": {"$lt": ObjectId(after.id)}}]
        cur = self.orders.find(q).sort([("createdAt", -1), ("_id", -1)]).limit(limit + 1)
        return [d async for d in cur]

    # ------------------------------------------------------------------ create
    def _require_enabled(self) -> None:
        if not self.config.enabled:
            raise AppError("SERVICE_UNAVAILABLE", "Payments are not available right now.")

    async def create_order(self, *, order_id: str, user, purpose: Purpose, amount_inr: int,
                           berry: int | None, description: str,
                           metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        """Idempotent on ``order_id`` (callers pass the idempotency resource id)."""
        self._require_enabled()
        existing = await self.orders.find_one({"_id": ObjectId(order_id)})
        if existing is not None:
            return existing
        now = self._now()
        amount_paise = amount_inr * 100
        try:
            gw = await self.gateway.create_order(
                amount_paise=amount_paise, receipt=f"cf_{order_id}",
                notes={"purpose": purpose, "orderId": order_id, "userId": user.id},
            )
        except GatewayError as exc:
            log.warning("order creation failed at gateway", error=str(exc))
            raise AppError("UPSTREAM_FAILED", "The payment provider is unavailable. Try again.") from None
        if gw.get("amount") != amount_paise or gw.get("currency", "INR") != "INR":
            raise AppError("UPSTREAM_FAILED", "The payment provider returned an unexpected order.")
        doc = {
            "_id": ObjectId(order_id), "userId": ObjectId(user.id), "purpose": purpose,
            "amountPaise": amount_paise, "berry": berry, "description": description,
            "status": "created", "provider": "razorpay", "providerOrderId": gw["id"],
            "metadata": metadata or {}, "createdAt": now, "updatedAt": now, "paidAt": None,
            "refundedAt": None, "failureReason": None,
        }
        try:
            await self.orders.insert_one(doc)
        except DuplicateKeyError:
            return await self.orders.find_one({"_id": ObjectId(order_id)})  # type: ignore[return-value]
        await self.audit.record(actor_id=user.id, action="payment.order_created",
                                target_type="payment_order", target_id=order_id,
                                metadata={"purpose": purpose, "amountInr": amount_inr})
        return doc

    def checkout(self, d: dict[str, Any], user) -> CheckoutData:
        return CheckoutData(
            order_id=str(d["_id"]), key_id=self.gateway.key_id, provider_order_id=d["providerOrderId"],
            amount_paise=d["amountPaise"], description=d.get("description", ""),
            prefill_email=user.email_lower, prefill_name=user.display_name,
            mock=self.config.mode == "mock",
        )

    # ------------------------------------------------------------------ fulfil
    async def _fulfil_topup(self, tx: Tx, order: dict[str, Any], payment_id: str) -> None:
        user_id = str(order["userId"])
        await self.ledger.post_in(tx, Posting(
            key=f"topup:{payment_id}", kind="topup",
            lines=((SYSTEM_GATEWAY, -order["berry"]), (funds_account(user_id), order["berry"])),
            reference_type="payment_order", reference_id=str(order["_id"]),
            actor_user_id=user_id, memo="Berry added via Razorpay",
        ))

    async def _reload(self, order: dict[str, Any]) -> dict[str, Any] | None:
        return await self.orders.find_one({"_id": order["_id"]})

    async def _fulfil(self, order: dict[str, Any], payment: dict[str, Any], source: str) -> dict[str, Any]:
        """Marks the order paid and runs its purpose handler, once. Validates the payment."""
        pid = payment.get("id")
        if (
            payment.get("order_id") != order["providerOrderId"]
            or payment.get("amount") != order["amountPaise"]
            or payment.get("currency", "INR") != "INR"
            or payment.get("status") != "captured"
            or not isinstance(pid, str)
        ):
            log.critical("payment does not match its order; not credited",
                         orderId=str(order["_id"]), source=source)
            self.metrics.count("payments.mismatch")
            raise AppError("BAD_REQUEST", "The payment could not be verified.")
        if order["status"] in PAID_STATUSES:
            if order.get("providerPaymentId") != pid:
                # A second captured payment on an already-paid order: never credit twice;
                # refund it (no ledger movement: it was never credited).
                await self._extra_captured(order, payment, source)
                return await self._reload(order)  # type: ignore[return-value]
            return order
        handler = self._fulfilments[order["purpose"]]
        now = self._now()

        async def work(tx: Tx) -> dict[str, Any] | None:
            updated = await self.orders.find_one_and_update(
                {"_id": order["_id"], "status": {"$in": ["created", "failed", "expired"]}},
                {"$set": {"status": "paid", "providerPaymentId": pid, "paidAt": now,
                          "updatedAt": now, "failureReason": None, "paidVia": source}},
                return_document=ReturnDocument.AFTER, **tx.opt,
            )
            if updated is None:
                return None
            await handler(tx, updated, pid)
            await self.audit.record(actor_id=str(order["userId"]), action="payment.paid",
                                    target_type="payment_order", target_id=str(order["_id"]),
                                    metadata={"purpose": order["purpose"], "source": source,
                                              "amountInr": order["amountPaise"] // 100}, tx=tx)
            return updated

        result = await self.runner.run(work)
        if result is None:
            fresh = await self._reload(order)
            if fresh is not None and fresh["status"] in PAID_STATUSES and \
                    fresh.get("providerPaymentId") != pid:
                # Two different payments raced for one order and both were captured: the one
                # that lost is a duplicate charge — refund it.
                await self._extra_captured(fresh, payment, source)
                fresh = await self._reload(order)
            return fresh  # type: ignore[return-value]
        self.metrics.count(f"payments.paid.{order['purpose']}")
        log.info("payment fulfilled", orderId=str(order["_id"]), purpose=order["purpose"], source=source)
        return result

    async def _settle_from_gateway(self, order: dict[str, Any], payment_id: str, source: str):
        try:
            payment = await self.gateway.fetch_payment(payment_id)
            if payment.get("status") == "authorized" and payment.get("order_id") == order["providerOrderId"] \
                    and payment.get("amount") == order["amountPaise"]:
                current = await self._reload(order) or order
                if current["status"] in PAID_STATUSES and current.get("providerPaymentId") != payment_id:
                    # Already paid by another payment: do NOT capture this one. Razorpay refunds
                    # an authorised payment that is never captured, so nobody is charged twice.
                    await self._flag_extra(current, payment, source, captured=False)
                    return await self._reload(order)
                try:
                    payment = await self.gateway.capture_payment(payment_id, order["amountPaise"])
                except GatewayError:
                    # Captured meanwhile (auto-capture, a concurrent confirm)? Look again.
                    payment = await self.gateway.fetch_payment(payment_id)
                    if payment.get("status") != "captured":
                        raise
        except GatewayError as exc:
            if source == "webhook" and exc.status in WEBHOOK_UNVERIFIABLE_STATUSES:
                # Signed webhook, but Razorpay says this payment does not exist or is invalid:
                # never credit it. Any other refusal (401/403 from a rotated key secret, ...)
                # says nothing about the payment: fail below so Razorpay redelivers the event.
                log.critical("webhook payment could not be verified with Razorpay; not credited",
                             orderId=str(order["_id"]), status=exc.status)
                self.metrics.count("security.webhook_payment_unverified")
                raise _Unverifiable() from None
            if exc.definite:
                # e.g. 401/403: the key secret was rotated or is wrong. Nothing is known about
                # the payment, so nothing is decided; the event is redelivered once fixed.
                log.error("payment provider refused the payment lookup; check the Razorpay keys",
                          status=exc.status, orderId=str(order["_id"]), source=source)
                self.metrics.count("payments.lookup_refused")
            else:
                log.warning("payment lookup failed", error=str(exc), orderId=str(order["_id"]))
            raise AppError("UPSTREAM_FAILED", "We could not confirm the payment yet. "
                           "If money left your account it will be credited automatically.") from None
        status = payment.get("status")
        if status == "captured":
            return await self._fulfil(order, payment, source)
        if status == "failed" and order["status"] == "created":
            await self._mark_failed(order, payment)
        return await self.orders.find_one({"_id": order["_id"]})

    async def confirm(self, user, order_id: str, *, provider_order_id: str, payment_id: str,
                      signature: str) -> dict[str, Any]:
        order = await self.get_owned(user.id, order_id)
        if provider_order_id != order["providerOrderId"] or not verify_checkout_signature(
            self.config.key_secret or "", order["providerOrderId"], payment_id, signature
        ):
            self.metrics.count("security.payment_signature_invalid")
            await self.audit.record(actor_id=user.id, action="payment.signature_invalid",
                                    target_type="payment_order", target_id=order_id, level="warning")
            raise AppError("BAD_REQUEST", "The payment could not be verified.")
        if order["status"] in ("paid", "refund_pending", "refunded") and \
                order.get("providerPaymentId") == payment_id:
            return order
        return await self._settle_from_gateway(order, payment_id, "checkout")

    async def _mark_failed(self, order: dict[str, Any], payment: dict[str, Any]) -> None:
        reason = str(payment.get("error_description") or "The payment did not go through.")[:200]
        res = await self.orders.update_one(
            {"_id": order["_id"], "status": "created"},
            {"$set": {"status": "failed", "failureReason": reason, "updatedAt": self._now()}},
        )
        if res.modified_count:
            await self.audit.record(actor_id=str(order["userId"]), action="payment.failed",
                                    target_type="payment_order", target_id=str(order["_id"]))

    # ------------------------------------------------------------------ webhooks
    async def handle_webhook(self, event_id: str, event: dict[str, Any]) -> str:
        """Processes a VERIFIED webhook once. Returns a short outcome for the log."""
        try:
            await self.events.insert_one({"_id": event_id, "event": str(event.get("event"))[:60],
                                          "receivedAt": self._now(), "processedAt": None})
        except DuplicateKeyError:
            return "duplicate"
        try:
            outcome = await self._dispatch(event)
        except Exception:
            # Let Razorpay retry: forget the event so the redelivery is processed.
            await self.events.delete_one({"_id": event_id})
            raise
        await self.events.update_one({"_id": event_id},
                                     {"$set": {"processedAt": self._now(), "outcome": outcome}})
        return outcome

    async def _dispatch(self, event: dict[str, Any]) -> str:
        name = event.get("event")
        payload = event.get("payload") or {}
        payment = (payload.get("payment") or {}).get("entity") or {}
        if name in ("payment.captured", "order.paid", "payment.authorized", "payment.failed"):
            if not payment.get("order_id"):
                return "unknown_order"
            order = await self.orders.find_one({"providerOrderId": payment.get("order_id")})
            if order is None:
                return "unknown_order"
            if name == "payment.failed":
                if order["status"] == "created":
                    await self._mark_failed(order, payment)
                return "failed"
            pid = payment.get("id")
            if not isinstance(pid, str) or not pid:
                return "ignored"
            if order["status"] in PAID_STATUSES and order.get("providerPaymentId") == pid:
                return "paid"  # a replay for the payment that already paid this order
            if payment.get("status") == "captured" and not self.verify_webhook_payments:
                await self._fulfil(order, payment, "webhook")
                return "paid"
            # Authorized (capture through the API), or captured in test/live mode: confirm with
            # Razorpay rather than trusting the payload, even though its signature verified.
            try:
                doc = await self._settle_from_gateway(order, pid, "webhook")
            except _Unverifiable:
                return "unverified"
            paid = doc is not None and doc.get("status") in PAID_STATUSES
            return "paid" if paid and doc.get("providerPaymentId") == pid else "settled"
        if isinstance(name, str) and name.startswith("payment.dispute."):
            return await self._dispute_event(name, payload)
        refund = (payload.get("refund") or {}).get("entity") or {}
        if name in ("refund.processed", "refund.failed"):
            if not refund.get("id"):
                return "ignored"
            return await self._refund_event(name, refund)
        payout_handler = getattr(self, "payout_event_handler", None)
        if payout_handler is not None and isinstance(name, str) and (
            name.startswith("payout.") or name.startswith("fund_account.")
        ):
            return await payout_handler(name, payload)
        return "ignored"

    # ------------------------------------------------------------------ refunds
    async def _take_back_topup(self, tx: Tx, order: dict[str, Any], attempt: int,
                               actor_id: str | None) -> None:
        # Take the Berry back first: spent Berry cannot be refunded (INSUFFICIENT_BALANCE).
        order_id = str(order["_id"])
        await self.ledger.post_in(tx, Posting(
            key=f"topup_refund:{order_id}:{attempt}", kind="topup_refund",
            lines=((funds_account(str(order["userId"])), -order["berry"]), (SYSTEM_GATEWAY, order["berry"])),
            reference_type="payment_order", reference_id=order_id, actor_user_id=actor_id,
            memo="Top-up refunded",
        ))

    async def _give_back_topup(self, tx: Tx, order: dict[str, Any], attempt: int) -> None:
        order_id = str(order["_id"])
        await self.ledger.post_in(tx, Posting(
            key=f"topup_refund_reversal:{order_id}:{attempt}", kind="topup_refund_reversal",
            lines=((SYSTEM_GATEWAY, -order["berry"]), (funds_account(str(order["userId"])), order["berry"])),
            reference_type="payment_order", reference_id=order_id, memo="Refund did not go through",
        ))

    async def request_refund(self, actor, order_id: str, *, by_admin: bool, reason: str) -> dict[str, Any]:
        """Returns unspent top-up Berry to the original payment method. Administrators may also
        refund a plan payment, which ends the paid period it bought (``RefundHooks``) — never
        one of their own orders (403: another administrator must do it)."""
        q: dict[str, Any] = {"_id": ObjectId(order_id)}
        if not by_admin:
            q["userId"] = ObjectId(actor.id)
        order = await self.orders.find_one(q)
        if order is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        if by_admin and str(order["userId"]) == actor.id:
            # Separation of duties: the administrator route skips the owner's refund window and
            # also refunds plan payments, so it never applies to the administrator's own orders.
            raise AppError("FORBIDDEN", "Ask another administrator to refund your own payment.")
        if order["purpose"] != "berry_topup" and not by_admin:
            raise AppError("INVALID_STATE", "Only Berry top-ups can be refunded here.")
        hooks = self._refund_hooks.get(order["purpose"])
        if hooks is None:
            raise AppError("INVALID_STATE", "This payment cannot be refunded here.")
        if order["status"] != "paid" or self._returned_paise(order) or self._disputed(order):
            # Money already went back (a dashboard refund, a lost chargeback) or a dispute is
            # open: a refund now could return it twice. Support settles these with Razorpay.
            raise AppError("INVALID_STATE", "This payment cannot be refunded.")
        if not by_admin:
            # Berry owed for another returned payment is collected from these funds first.
            await self.ensure_can_spend(actor.id)
        if not by_admin and not self._refundable(order):
            raise AppError("INVALID_STATE", "The refund window for this top-up has passed.")
        now = self._now()
        # Every attempt has its OWN ledger keys: a reversed earlier attempt must never make a
        # later attempt's debit a no-op (that would refund money without taking Berry back).
        attempt = int(order.get("refundAttempts") or 0) + 1
        receipt = f"cfr_{order_id[-12:]}_{attempt}"

        async def reserve(tx: Tx):
            res = await self.orders.update_one(
                {"_id": order["_id"], "status": "paid",
                 "refundAttempts": order.get("refundAttempts"),
                 "externalRefunds.0": {"$exists": False},
                 "disputes": {"$not": {"$elemMatch": {"status": "open"}}}},
                {"$set": {"status": "refund_pending", "updatedAt": now, "refundAttempts": attempt,
                          "refund": {"requestedAt": now, "requestedBy": ObjectId(actor.id),
                                     "reason": reason[:200], "attempt": attempt,
                                     "receipt": receipt, "providerRefundId": None,
                                     "outcomeUnknown": False}}},
                **tx.opt,
            )
            if res.modified_count != 1:
                raise AppError("VERSION_CONFLICT", "This payment changed meanwhile. Reload.")
            await hooks.take_back(tx, order, attempt, actor.id)
            await self.audit.record(actor_id=actor.id, action="payment.refund_requested",
                                    target_type="payment_order", target_id=order_id,
                                    metadata={"byAdmin": by_admin, "attempt": attempt,
                                              "purpose": order["purpose"]}, tx=tx)

        await self.runner.run(reserve)
        try:
            refund = await self.gateway.refund_payment(
                order["providerPaymentId"], order["amountPaise"], receipt,
                {"orderId": order_id, "attempt": str(attempt)}, idempotency_key=receipt,
            )
        except GatewayError as exc:
            if exc.retryable or exc.status is None:
                # Timeout / 5xx / 409 in progress / unreachable: Razorpay may have processed it.
                # Keep the Berry debited and let reconciliation find out — never guess "failed".
                log.warning("refund outcome unknown; reconciliation will settle it",
                            orderId=order_id, error=str(exc))
                await self._mark_refund_unknown(order["_id"])
                return await self.orders.find_one({"_id": order["_id"]})  # type: ignore[return-value]
            # A definite refusal — but never undo what Razorpay DID refund for this attempt.
            if await self._refund_found_after_refusal(order, receipt):
                return await self.orders.find_one({"_id": order["_id"]})  # type: ignore[return-value]
            log.error("refund refused by gateway; restoring Berry", orderId=order_id, error=str(exc))
            await self._reverse_refund(order, "gateway_refused")
            raise AppError("UPSTREAM_FAILED", "The refund could not be started. Try again later.") from None
        except AppError:
            # The gateway is switched off (DisabledGateway): nothing was sent anywhere.
            await self._reverse_refund(order, "payments_unavailable")
            raise
        await self._apply_refund_result(order["_id"], refund, source="gateway")
        return await self.orders.find_one({"_id": order["_id"]})  # type: ignore[return-value]

    async def _mark_refund_unknown(self, order_oid) -> None:
        await self.orders.update_one(
            {"_id": order_oid, "status": "refund_pending"},
            {"$set": {"refund.outcomeUnknown": True, "updatedAt": self._now()}},
        )

    async def _refund_found_after_refusal(self, order: dict[str, Any], receipt: str) -> bool:
        """After a 4xx, checks Razorpay's refund list for this attempt (a duplicate-receipt or
        idempotency answer can be a 4xx although the refund exists). True when settled or when
        the list could not be read (then the outcome stays unknown for reconciliation)."""
        try:
            refunds = await self.gateway.fetch_payment_refunds(order["providerPaymentId"])
        except (GatewayError, AppError) as exc:
            log.warning("refund refused, refund list unavailable; outcome left to reconciliation",
                        orderId=str(order["_id"]), error=str(exc))
            await self._mark_refund_unknown(order["_id"])
            return True
        match = next((r for r in refunds if r.get("receipt") == receipt), None)
        if match is None:
            return False
        await self._apply_refund_result(order["_id"], match, source="gateway")
        return True

    async def _apply_refund_result(self, order_oid, refund: dict[str, Any], *,
                                   source: str = "gateway") -> None:
        now = self._now()
        update: dict[str, Any] = {"refund.providerRefundId": refund.get("id"),
                                  "refund.outcomeUnknown": False, "updatedAt": now}
        if refund.get("status") == "processed":
            update.update({"status": "refunded", "refundedAt": now})
        res = await self.orders.update_one({"_id": order_oid, "status": "refund_pending"},
                                           {"$set": update})
        if refund.get("status") == "processed" and res.modified_count == 1:
            done = await self.orders.find_one({"_id": order_oid}) or {}
            attempt = int((done.get("refund") or {}).get("attempt") or 1)
            self.metrics.count("payments.refunded")
            log.info("refund completed", orderId=str(order_oid), attempt=attempt, source=source)
            await self.audit.record(actor_id=None, action="payment.refunded",
                                    target_type="payment_order", target_id=str(order_oid),
                                    metadata={"attempt": attempt, "source": source,
                                              "purpose": done.get("purpose"),
                                              "amountInr": int(done.get("amountPaise") or 0) // 100})
        if refund.get("status") == "failed":
            fresh = await self.orders.find_one({"_id": order_oid})
            if fresh:
                await self._reverse_refund(fresh, "refund_failed")

    async def _reverse_refund(self, order: dict[str, Any], why: str) -> None:
        """Gives the Berry (or plan period) back for the CURRENT attempt after a definite
        refund failure."""
        order_id = str(order["_id"])
        hooks = self._refund_hooks.get(order["purpose"])

        async def work(tx: Tx):
            current = await self.orders.find_one({"_id": order["_id"]}, **tx.opt)
            if current is None or current["status"] != "refund_pending":
                return
            attempt = int((current.get("refund") or {}).get("attempt") or 1)
            res = await self.orders.update_one(
                {"_id": order["_id"], "status": "refund_pending", "refund.attempt": attempt},
                {"$set": {"status": "paid", "updatedAt": self._now(), "refund.failedReason": why}},
                **tx.opt,
            )
            if res.modified_count != 1:
                return
            if hooks is not None:
                await hooks.give_back(tx, current, attempt)
            await self.audit.record(actor_id=None, action="payment.refund_reversed",
                                    target_type="payment_order", target_id=order_id,
                                    metadata={"attempt": attempt, "why": why}, tx=tx)
            return True

        if await self.runner.run(work):
            self.metrics.count("payments.refund_reversed")

    def _reconcile_error(self, what: str, order: dict[str, Any], exc: Exception) -> None:
        """Razorpay could not be asked: visible in the log and metrics, retried next run."""
        self.metrics.count("payments.reconcile_errors")
        log.warning("reconciliation could not check with the payment provider", check=what,
                    orderId=str(order["_id"]), error=str(exc)[:200])

    async def reconcile_refunds(self) -> int:
        """Settles refunds that are not final yet by asking Razorpay for the payment's refunds:
        an unknown outcome (timeout) after 5 minutes, and a refund Razorpay reported as
        ``pending`` after 15 minutes (a lost ``refund.processed/failed`` webhook must not leave
        the order — and the founder's Berry — in limbo). Returns how many were settled."""
        now = self._now()
        settled = 0
        cursor = self.orders.find({
            "status": "refund_pending",
            "refund.requestedAt": {"$lt": now - timedelta(minutes=5)},
            "$or": [{"refund.lastCheckedAt": None},
                    {"refund.lastCheckedAt": {"$lt": now - timedelta(minutes=10)}}],
        }).limit(100)
        async for order in cursor:
            ref = order.get("refund") or {}
            known = ref.get("providerRefundId")
            if known and now - ref["requestedAt"] < timedelta(minutes=15):
                continue  # Razorpay accepted it as pending moments ago; the webhook may come
            try:
                refunds = await self.gateway.fetch_payment_refunds(order["providerPaymentId"])
            except (GatewayError, AppError) as exc:
                self._reconcile_error("refund", order, exc)
                continue
            await self.orders.update_one({"_id": order["_id"], "status": "refund_pending"},
                                         {"$set": {"refund.lastCheckedAt": now}})
            match = next((r for r in refunds if (known and r.get("id") == known)
                          or (r.get("receipt") and r.get("receipt") == ref.get("receipt"))), None)
            if match is not None and match.get("status") in ("processed", "failed"):
                await self._apply_refund_result(order["_id"], match, source="reconciliation")
                settled += 1
            elif match is not None:
                if not known:
                    await self._apply_refund_result(order["_id"], match, source="reconciliation")
                if now - ref["requestedAt"] > REFUND_STUCK_AFTER:
                    await self._alert_stuck_refund(order, now)
            elif not known and now - ref["requestedAt"] > timedelta(hours=1):
                # Razorpay has no record of the attempt after an hour: it never started.
                await self._reverse_refund(order, "refund_not_started")
                settled += 1
            elif known and now - ref["requestedAt"] > REFUND_STUCK_AFTER:
                await self._alert_stuck_refund(order, now)
        return settled

    async def _alert_stuck_refund(self, order: dict[str, Any], now) -> None:
        ref = order.get("refund") or {}
        last = ref.get("stuckAlertedAt")
        if last is not None and now - last < timedelta(hours=24):
            return
        await self.orders.update_one({"_id": order["_id"]}, {"$set": {"refund.stuckAlertedAt": now}})
        self.metrics.count("payments.refund_stuck")
        log.error("refund still not final at Razorpay; check it in the dashboard",
                  orderId=str(order["_id"]), days=(now - ref["requestedAt"]).days)

    def _webhook_unverified(self, what: str, **fields: Any) -> None:
        log.critical(f"webhook {what} could not be verified with Razorpay; nothing changed", **fields)
        self.metrics.count(f"security.webhook_{what}_unverified")

    async def _verified_from_gateway(self, fetch, ident: Any, what: str) -> Any:
        """Test/live: what Razorpay itself reports about an object a webhook announced. None
        when Razorpay does not know it (400/404: a forged event); any other failure raises
        ``UPSTREAM_FAILED`` so the event is forgotten and Razorpay redelivers it."""
        if not isinstance(ident, str) or not ident:
            self._webhook_unverified(what)
            return None
        try:
            return await fetch(ident)
        except GatewayError as exc:
            if exc.status in WEBHOOK_UNVERIFIABLE_STATUSES:
                self._webhook_unverified(what, status=exc.status)
                return None
            log.warning(f"webhook {what} lookup failed; Razorpay will redeliver", error=str(exc)[:200])
            raise AppError("UPSTREAM_FAILED", "The payment provider could not be reached.") from None

    async def _refund_event(self, name: str, refund: dict[str, Any]) -> str:
        status = "processed" if name == "refund.processed" else "failed"
        if self.verify_webhook_payments:
            # A refund event moves Berry (``refund.failed`` gives it back): act only on the
            # status Razorpay reports for this refund, never on the signed payload alone.
            listed = await self._verified_from_gateway(
                self.gateway.fetch_payment_refunds, refund.get("payment_id"), "refund")
            match = next((r for r in listed or [] if r.get("id") == refund.get("id")), None)
            if listed is not None and match is None:
                self._webhook_unverified("refund")
            if match is None:
                return "unverified"
            refund = {**match, "payment_id": match.get("payment_id") or refund.get("payment_id")}
            status = str(match.get("status"))
            if status not in ("processed", "failed"):
                return "refund_pending"  # not final at Razorpay: the webhook or reconciliation settles it
        pid = refund.get("payment_id")
        order = await self.orders.find_one({"refund.providerRefundId": refund.get("id")}) or \
            await self.orders.find_one({"providerPaymentId": pid, "status": "refund_pending"})
        if order is None and pid:
            extra = await self.orders.find_one({"extraPayments.paymentId": pid})
            if extra is not None:
                return await self._extra_refund_event(status, extra, refund)
            order = await self.orders.find_one({"providerPaymentId": pid})
        if order is None:
            return "unknown_refund"
        # Only the CURRENT attempt's refund may settle a pending order (a stale event for an
        # earlier, already-reversed attempt must not mark a new attempt refunded or reverse it).
        ref = order.get("refund") or {}
        current = order["status"] == "refund_pending" and \
            ref.get("providerRefundId") in (None, refund.get("id")) and \
            not (ref.get("receipt") and refund.get("receipt") not in (None, ref.get("receipt")))
        if current:
            await self._apply_refund_result(order["_id"], {**refund, "status": status}, source="webhook")
            return "refunded" if status == "processed" else "refund_reversed"
        if status == "processed":
            # Money went back that no pending CoFoundry refund accounts for: a refund made in the
            # Razorpay dashboard, or a late refund of an attempt whose Berry was given back.
            return await self._external_refund(order, refund, source="webhook")
        return "stale_refund_event"

    # ------------------------------------------------------------------ money returned outside CoFoundry
    @staticmethod
    def _refund_accounted(order: dict[str, Any], refund: dict[str, Any]) -> bool:
        """True when ``refund`` is already reflected in the Berry: recorded as returned outside
        CoFoundry, or the current CoFoundry attempt (pending: the refund flow settles it)."""
        rid = refund.get("id")
        if any(e.get("refundId") == rid for e in order.get("externalRefunds") or []):
            return True
        ref = order.get("refund") or {}
        ours = ref.get("providerRefundId") == rid or (
            ref.get("providerRefundId") is None and bool(ref.get("receipt"))
            and refund.get("receipt") == ref.get("receipt"))
        return ours and order["status"] in ("refund_pending", "refunded")

    async def _claw_back_in(self, tx: Tx, order: dict[str, Any], *, key: str, label: str,
                            amount_paise: int) -> tuple[int, int]:
        """Inside a transaction: ``amount_paise`` of ``order`` went back to the payer without a
        CoFoundry refund. A top-up loses the Berry it bought, as much as is still in the funds;
        returns ``(taken, shortfall)`` — the shortfall becomes ``berryDebt``. A plan payment
        returned in full loses the period it bought (the refund hook, labelled ``label``)."""
        amount_paise = min(max(amount_paise, 0), int(order["amountPaise"]) - self._returned_paise(order))
        if amount_paise <= 0:
            return 0, 0
        if order["purpose"] == "berry_topup":
            berry = int(order.get("berry") or 0)
            due = min(berry, -(-amount_paise * berry // int(order["amountPaise"])))  # ceil
            funds = funds_account(str(order["userId"]))
            take = min(due, await self.ledger.balance(funds, tx))
            if take > 0:
                await self.ledger.post_in(tx, Posting(
                    key=key, kind="topup_refund",
                    lines=((funds, -take), (SYSTEM_GATEWAY, take)),
                    reference_type="payment_order", reference_id=str(order["_id"]),
                    memo="Payment returned outside CoFoundry",
                ))
            return take, due - take
        hooks = self._refund_hooks.get(order["purpose"])
        if hooks is not None and amount_paise >= int(order["amountPaise"]):
            await hooks.take_back(tx, order, label, None)  # type: ignore[arg-type]
        return 0, 0

    def _returned_status(self, order: dict[str, Any], amount_paise: int, now) -> dict[str, Any]:
        """A paid order whose money is now all back with the payer becomes ``refunded``."""
        if order["status"] == "paid" and \
                self._returned_paise(order) + amount_paise >= int(order["amountPaise"]):
            return {"status": "refunded", "refundedAt": now}
        return {}

    async def _external_refund(self, order: dict[str, Any], refund: dict[str, Any], *,
                               source: str) -> str:
        """A processed refund CoFoundry did not account for: takes the Berry back (ledger key
        ``topup_external_refund:<refundId>``, once) and raises a critical alert."""
        rid = str(refund["id"])
        amount = int(refund.get("amount") or order["amountPaise"])
        now = self._now()

        async def work(tx: Tx):
            cur = await self.orders.find_one({"_id": order["_id"]}, **tx.opt)
            if cur is None or self._refund_accounted(cur, refund):
                return None
            taken, short = await self._claw_back_in(
                tx, cur, key=f"topup_external_refund:{rid}", label=f"external_refund:{rid}",
                amount_paise=amount)
            update: dict[str, Any] = {
                "$push": {"externalRefunds": {"refundId": rid, "amountPaise": amount,
                                              "berryTaken": taken, "berryShortfall": short,
                                              "source": source, "detectedAt": now}},
                "$set": {"updatedAt": now, **self._returned_status(cur, amount, now)},
            }
            if short:
                update["$inc"] = {"berryDebt": short}
            res = await self.orders.update_one(
                {"_id": cur["_id"], "status": cur["status"], "externalRefunds.refundId": {"$ne": rid}},
                update, **tx.opt)
            if res.modified_count != 1:
                raise AppError("VERSION_CONFLICT", "This payment changed meanwhile. Reload.")
            await self.audit.record(actor_id=None, action="payment.external_refund",
                                    target_type="payment_order", target_id=str(cur["_id"]),
                                    metadata={"refundId": rid, "amountInr": amount // 100,
                                              "berryTaken": taken, "berryShortfall": short,
                                              "source": source, "purpose": cur["purpose"]},
                                    tx=tx, level="critical")
            return taken, short

        result = await self.runner.run(work)
        if result is None:
            return "refund_already_settled"
        self.metrics.count("payments.external_refund")
        return "external_refund"

    async def _dispute_event(self, name: str, payload: dict[str, Any]) -> str:
        """``payment.dispute.*`` (subscribe to them, RUNBOOK §7): ``open`` puts the payer's wallet
        on hold, ``lost`` takes the Berry back like a refund made outside CoFoundry, ``won`` and
        ``closed`` lift the hold."""
        dispute = (payload.get("dispute") or {}).get("entity") or {}
        payment = (payload.get("payment") or {}).get("entity") or {}
        if self.verify_webhook_payments:
            fetched = await self._verified_from_gateway(self.gateway.fetch_dispute,
                                                        dispute.get("id"), "dispute")
            if fetched is None:
                return "unverified"
            dispute = fetched
            raw_status = fetched.get("status")
        else:
            raw_status = dispute.get("status") or name.rsplit(".", 1)[-1].replace("created", "open")
        did, pid = dispute.get("id"), dispute.get("payment_id") or payment.get("id")
        status = DISPUTE_STATUSES.get(str(raw_status))
        if not did or not pid or status is None:
            return "ignored"
        if status == "closed" and int(dispute.get("amount_deducted") or 0) > 0:
            status = "lost"  # closed with the money taken from the merchant
        order = await self.orders.find_one({"providerPaymentId": pid})
        if order is None:
            if await self.orders.find_one({"extraPayments.paymentId": pid}, {"_id": 1}) is not None:
                # A duplicate payment is never credited: no Berry to hold; support answers it.
                log.critical("dispute on a duplicate payment; answer it in the Razorpay dashboard",
                             disputeId=str(did))
                self.metrics.count("payments.dispute_duplicate_payment")
                return "dispute_duplicate_payment"
            return "unknown_dispute"
        return await self._apply_dispute(order, dispute, status)

    async def _apply_dispute(self, order: dict[str, Any], dispute: dict[str, Any], status: str) -> str:
        did = str(dispute["id"])
        amount = int(dispute.get("amount_deducted") or dispute.get("amount") or order["amountPaise"])
        now = self._now()

        async def work(tx: Tx):
            cur = await self.orders.find_one({"_id": order["_id"]}, **tx.opt)
            if cur is None:
                return None
            entry = next((e for e in cur.get("disputes") or [] if e.get("disputeId") == did), None)
            before = entry.get("status") if entry else None
            if before == "lost" or before == status or (status == "open" and before is not None):
                return None  # lost is final; replays and late "open" events change nothing
            fields: dict[str, Any] = {"status": status, "amountPaise": amount, "updatedAt": now}
            set_order: dict[str, Any] = {"updatedAt": now}
            inc: dict[str, int] = {}
            taken = short = 0
            if status == "lost":
                taken, short = await self._claw_back_in(
                    tx, cur, key=f"topup_chargeback:{did}", label=f"chargeback:{did}", amount_paise=amount)
                fields.update(berryTaken=taken, berryShortfall=short, settledAt=now)
                set_order.update(self._returned_status(cur, amount, now))
                if short:
                    inc["berryDebt"] = short
            elif status in ("won", "closed"):
                fields["settledAt"] = now
            if entry is None:
                q: dict[str, Any] = {"_id": cur["_id"], "disputes.disputeId": {"$ne": did}}
                update: dict[str, Any] = {"$push": {"disputes": {"disputeId": did, "openedAt": now, **fields}},
                                          "$set": set_order}
            else:
                q = {"_id": cur["_id"], "disputes": {"$elemMatch": {"disputeId": did, "status": before}}}
                update = {"$set": {**set_order, **{f"disputes.$.{k}": v for k, v in fields.items()}}}
            if inc:
                update["$inc"] = inc
            res = await self.orders.update_one(q, update, **tx.opt)
            if res.modified_count != 1:
                raise AppError("VERSION_CONFLICT", "This payment changed meanwhile. Reload.")
            await self.audit.record(actor_id=None, action=f"payment.dispute_{status}",
                                    target_type="payment_order", target_id=str(cur["_id"]),
                                    metadata={"disputeId": did, "amountInr": amount // 100,
                                              "berryTaken": taken, "berryShortfall": short,
                                              "purpose": cur["purpose"]},
                                    tx=tx, level="critical" if status in ("open", "lost") else "warning")
            return True

        if await self.runner.run(work) is None:
            return "dispute_unchanged"
        self.metrics.count(f"payments.dispute_{status}")
        return f"dispute_{status}"

    async def collect_debts(self, limit: int = 100) -> int:
        """Takes Berry owed for payments returned outside CoFoundry from the payer's funds once
        they hold Berry again (a reversed refund, a returned escrow, a new top-up — or an
        administrator's adjustment writing the debt off). Returns how many debts changed."""
        changed = 0
        async for order in self.orders.find({"berryDebt": {"$gt": 0}}, {"_id": 1}).limit(limit):
            async def work(tx: Tx, oid=order["_id"]):
                cur = await self.orders.find_one({"_id": oid}, **tx.opt)
                debt = int((cur or {}).get("berryDebt") or 0)
                if cur is None or debt <= 0:
                    return 0
                funds = funds_account(str(cur["userId"]))
                take = min(debt, await self.ledger.balance(funds, tx))
                if take <= 0:
                    return 0
                n = int(cur.get("debtCollections") or 0) + 1
                res = await self.orders.update_one(
                    {"_id": oid, "berryDebt": debt, "debtCollections": cur.get("debtCollections")},
                    {"$inc": {"berryDebt": -take},
                     "$set": {"debtCollections": n, "updatedAt": self._now()}}, **tx.opt)
                if res.modified_count != 1:
                    return 0
                await self.ledger.post_in(tx, Posting(
                    key=f"topup_debt:{oid}:{n}", kind="topup_refund",
                    lines=((funds, -take), (SYSTEM_GATEWAY, take)),
                    reference_type="payment_order", reference_id=str(oid),
                    memo="Berry owed for a returned payment",
                ))
                await self.audit.record(actor_id=None, action="payment.debt_collected",
                                        target_type="payment_order", target_id=str(oid),
                                        metadata={"berry": take, "remaining": debt - take},
                                        tx=tx, level="warning")
                return take

            try:
                if await self.runner.run(work):
                    changed += 1
            except AppError as exc:  # e.g. a write conflict that kept retrying: next run
                self._reconcile_error("debt", order, exc)
        return changed

    async def reconcile_external_refunds(self) -> int:
        """Asks Razorpay for the refunds of recently paid orders, so a refund made in the
        dashboard (or whose webhook was lost or never subscribed) still takes the Berry back.
        Returns how many new ones were found."""
        now = self._now()
        found = 0
        cursor = self.orders.find({
            "status": "paid", "paidAt": {"$gt": now - EXTERNAL_REFUND_WATCH},
            "$or": [{"externalCheckedAt": None},
                    {"externalCheckedAt": {"$lt": now - EXTERNAL_REFUND_RECHECK}}],
        }).sort([("externalCheckedAt", 1), ("paidAt", 1)]).limit(RECONCILE_PAID_BATCH)
        async for order in cursor:
            await self.orders.update_one({"_id": order["_id"]}, {"$set": {"externalCheckedAt": now}})
            try:
                refunds = await self.gateway.fetch_payment_refunds(order["providerPaymentId"])
            except (GatewayError, AppError) as exc:
                self._reconcile_error("external_refund", order, exc)
                continue
            for r in refunds:
                if r.get("status") != "processed" or not r.get("id"):
                    continue
                try:
                    if await self._external_refund(order, r, source="reconciliation") == "external_refund":
                        found += 1
                except AppError as exc:  # the order changed meanwhile: looked at again next run
                    self._reconcile_error("external_refund", order, exc)
        return found

    # ------------------------------------------------------------------ duplicate payments
    def extra_entry(self, order: dict[str, Any], pid: str) -> dict[str, Any] | None:
        """The duplicate-payment entry of ``pid`` on ``order`` (None if not tracked)."""
        return next((e for e in order.get("extraPayments") or [] if e.get("paymentId") == pid), None)

    _extra_entry = extra_entry

    async def _extra_captured(self, order: dict[str, Any], payment: dict[str, Any], source: str) -> None:
        await self._flag_extra(order, payment, source, captured=True)
        await self._refund_extra(order["_id"], payment["id"], actor_id=None, by_admin=False, reason="")

    async def _flag_extra(self, order: dict[str, Any], payment: dict[str, Any], source: str, *,
                          captured: bool) -> None:
        """Records a second payment on an already-paid order (once per payment id)."""
        pid = payment["id"]
        now = self._now()
        amount = int(payment.get("amount") or order["amountPaise"])
        entry = {"paymentId": pid, "amountPaise": amount, "captured": captured,
                 "status": "refund_due" if captured else "not_captured", "source": source,
                 "detectedAt": now, "updatedAt": now, "refundAttempts": 0, "refund": None,
                 "refundedAt": None, "failureReason": None}
        res = await self.orders.update_one(
            {"_id": order["_id"], "extraPayments.paymentId": {"$ne": pid}},
            {"$push": {"extraPayments": entry}, "$addToSet": {"extraPaymentIds": pid},
             "$set": {"updatedAt": now}},
        )
        if res.modified_count:
            log.critical("second payment on an already-paid order; never credited",
                         orderId=str(order["_id"]), captured=captured, source=source)
            self.metrics.count("payments.duplicate_capture" if captured
                               else "payments.duplicate_authorization")
            await self.audit.record(actor_id=None, action="payment.duplicate_payment",
                                    target_type="payment_order", target_id=str(order["_id"]),
                                    metadata={"paymentId": pid, "captured": captured,
                                              "source": source, "amountInr": amount // 100},
                                    level="warning")
        elif captured:
            # Seen earlier while only authorised; captured since (e.g. auto-capture): refund it.
            await self.orders.update_one(
                {"_id": order["_id"],
                 "extraPayments": {"$elemMatch": {"paymentId": pid, "status": "not_captured"}}},
                {"$set": {"extraPayments.$.status": "refund_due", "extraPayments.$.captured": True,
                          "extraPayments.$.updatedAt": now}},
            )

    async def _set_extra(self, order_oid, pid: str, attempt: int, fields: dict[str, Any]) -> bool:
        """Updates the CURRENT refund attempt of one duplicate payment (stale attempts lose)."""
        now = self._now()
        res = await self.orders.update_one(
            {"_id": order_oid, "extraPayments": {"$elemMatch": {
                "paymentId": pid, "status": "refund_pending", "refund.attempt": attempt}}},
            {"$set": {**{f"extraPayments.$.{k}": v for k, v in fields.items()},
                      "extraPayments.$.updatedAt": now, "updatedAt": now}},
        )
        return res.modified_count == 1

    async def _refund_extra(self, order_oid, pid: str, *, actor_id: str | None, by_admin: bool,
                            reason: str) -> None:
        """Refunds one duplicate payment in full. No ledger movement: it was never credited.
        Idempotent per attempt (claimed by compare-and-set, ``X-Refund-Idempotency``)."""
        order = await self.orders.find_one({"_id": order_oid})
        entry = self._extra_entry(order or {}, pid)
        allowed = ("refund_due", "refund_failed") if by_admin else ("refund_due",)
        if order is None or entry is None or entry["status"] not in allowed:
            return
        now = self._now()
        attempts = int(entry.get("refundAttempts") or 0)
        attempt = attempts + 1
        receipt = f"cfx_{str(order_oid)[-12:]}_{pid[-14:]}_{attempt}"
        res = await self.orders.update_one(
            {"_id": order_oid, "extraPayments": {"$elemMatch": {
                "paymentId": pid, "status": entry["status"], "refundAttempts": attempts}}},
            {"$set": {"extraPayments.$.status": "refund_pending",
                      "extraPayments.$.refundAttempts": attempt,
                      "extraPayments.$.refund": {
                          "requestedAt": now, "requestedBy": ObjectId(actor_id) if actor_id else None,
                          "reason": reason[:200], "attempt": attempt, "receipt": receipt,
                          "providerRefundId": None, "outcomeUnknown": False},
                      "extraPayments.$.failureReason": None,
                      "extraPayments.$.updatedAt": now, "updatedAt": now}},
        )
        if res.modified_count != 1:
            return  # claimed by a concurrent attempt
        await self.audit.record(actor_id=actor_id, action="payment.extra_refund_requested",
                                target_type="payment_order", target_id=str(order_oid),
                                metadata={"paymentId": pid, "attempt": attempt, "byAdmin": by_admin},
                                level="warning")
        try:
            refund = await self.gateway.refund_payment(
                pid, int(entry.get("amountPaise") or order["amountPaise"]), receipt,
                {"orderId": str(order_oid), "reason": "duplicate_payment"}, idempotency_key=receipt,
            )
        except GatewayError as exc:
            if exc.retryable or exc.status is None:
                log.warning("duplicate payment refund outcome unknown; reconciliation will settle it",
                            orderId=str(order_oid), error=str(exc))
                await self._set_extra(order_oid, pid, attempt, {"refund.outcomeUnknown": True})
                return
            try:
                refunds = await self.gateway.fetch_payment_refunds(pid)
            except (GatewayError, AppError):
                refunds = None
            if refunds is None:
                await self._set_extra(order_oid, pid, attempt, {"refund.outcomeUnknown": True})
                return
            match = next((r for r in refunds if r.get("receipt") == receipt), None)
            if match is not None:
                await self._apply_extra_refund(order_oid, pid, attempt, match, source="gateway")
                return
            await self._extra_refund_failed(order_oid, pid, attempt, "The payment provider refused the refund.")
            return
        except AppError:
            await self._extra_refund_failed(order_oid, pid, attempt, "Payments are not available right now.")
            return
        await self._apply_extra_refund(order_oid, pid, attempt, refund, source="gateway")

    async def _extra_refund_failed(self, order_oid, pid: str, attempt: int, why: str) -> None:
        if await self._set_extra(order_oid, pid, attempt, {"status": "refund_failed", "failureReason": why}):
            self.metrics.count("payments.extra_refund_failed")
            log.error("duplicate payment refund failed; an administrator must refund it",
                      orderId=str(order_oid), attempt=attempt)
            await self.audit.record(actor_id=None, action="payment.extra_refund_failed",
                                    target_type="payment_order", target_id=str(order_oid),
                                    metadata={"paymentId": pid, "attempt": attempt}, level="warning")

    async def _apply_extra_refund(self, order_oid, pid: str, attempt: int, refund: dict[str, Any], *,
                                  source: str) -> None:
        status = refund.get("status")
        if status == "failed":
            await self._set_extra(order_oid, pid, attempt, {"refund.providerRefundId": refund.get("id"),
                                                            "refund.outcomeUnknown": False})
            await self._extra_refund_failed(order_oid, pid, attempt, "The refund did not go through.")
            return
        fields: dict[str, Any] = {"refund.providerRefundId": refund.get("id"),
                                  "refund.outcomeUnknown": False}
        if status == "processed":
            fields.update({"status": "refunded", "refundedAt": self._now()})
        if await self._set_extra(order_oid, pid, attempt, fields) and status == "processed":
            self.metrics.count("payments.extra_refunded")
            log.info("duplicate payment refunded", orderId=str(order_oid), attempt=attempt, source=source)
            await self.audit.record(actor_id=None, action="payment.extra_refunded",
                                    target_type="payment_order", target_id=str(order_oid),
                                    metadata={"paymentId": pid, "attempt": attempt, "source": source})

    async def _extra_refund_event(self, status: str, order: dict[str, Any], refund: dict[str, Any]) -> str:
        """``status``: ``processed`` / ``failed`` (re-fetched from Razorpay in test/live)."""
        entry = self._extra_entry(order, refund["payment_id"]) or {}
        ref = entry.get("refund") or {}
        if entry.get("status") == "refund_pending":
            if ref.get("providerRefundId") not in (None, refund.get("id")) or (
                ref.get("receipt") and refund.get("receipt") not in (None, ref.get("receipt"))
            ):
                return "stale_refund_event"
            await self._apply_extra_refund(order["_id"], entry["paymentId"], int(ref.get("attempt") or 1),
                                           {**refund, "status": status}, source="webhook")
            return "extra_refunded" if status == "processed" else "extra_refund_failed"
        if status == "processed" and entry.get("status") in ("not_captured", "refund_due", "refund_failed"):
            # Refunded outside our own call (Razorpay's automatic refund of an uncaptured
            # payment, or the dashboard): record it so the trail is complete.
            now = self._now()
            res = await self.orders.update_one(
                {"_id": order["_id"], "extraPayments": {"$elemMatch": {
                    "paymentId": entry["paymentId"], "status": entry["status"]}}},
                {"$set": {"extraPayments.$.status": "refunded", "extraPayments.$.refundedAt": now,
                          "extraPayments.$.updatedAt": now, "extraPayments.$.externalRefundId": refund.get("id"),
                          "updatedAt": now}},
            )
            if res.modified_count:
                await self.audit.record(actor_id=None, action="payment.extra_refunded",
                                        target_type="payment_order", target_id=str(order["_id"]),
                                        metadata={"paymentId": entry["paymentId"], "source": "external"})
            return "extra_refunded"
        return "stale_refund_event"

    async def reconcile_extra_refunds(self) -> int:
        """Duplicate payments: starts refunds that are due (e.g. after a crash) and settles
        refunds whose outcome is unknown or still pending at Razorpay. Returns the number of
        duplicate payments whose state changed."""
        now = self._now()
        changed = 0
        cursor = self.orders.find({"extraPayments": {"$elemMatch": {
            "status": {"$in": ["refund_due", "refund_pending"]},
            "updatedAt": {"$lt": now - timedelta(minutes=5)}}}}).limit(100)
        async for order in cursor:
            for e in order.get("extraPayments") or []:
                if e.get("updatedAt") is None or e["updatedAt"] >= now - timedelta(minutes=5):
                    continue
                if e["status"] == "refund_due":
                    await self._refund_extra(order["_id"], e["paymentId"], actor_id=None,
                                             by_admin=False, reason="")
                    changed += 1
                elif e["status"] == "refund_pending":
                    changed += await self._reconcile_extra_refund(order, e, now)
        return changed

    async def _reconcile_extra_refund(self, order: dict[str, Any], e: dict[str, Any], now) -> int:
        ref = e.get("refund") or {}
        attempt = int(ref.get("attempt") or 1)
        try:
            refunds = await self.gateway.fetch_payment_refunds(e["paymentId"])
        except (GatewayError, AppError) as exc:
            self._reconcile_error("duplicate_refund", order, exc)
            return 0
        known = ref.get("providerRefundId")
        match = next((r for r in refunds if (known and r.get("id") == known)
                      or (r.get("receipt") and r.get("receipt") == ref.get("receipt"))), None)
        if match is not None and match.get("status") in ("processed", "failed"):
            await self._apply_extra_refund(order["_id"], e["paymentId"], attempt, match,
                                           source="reconciliation")
            return 1
        if match is None and not known and now - ref["requestedAt"] > timedelta(hours=1):
            # Razorpay has no record of the attempt: it never started. Try again (a refund can
            # never exceed the captured amount at Razorpay), up to a limit, then ask an admin.
            if attempt >= EXTRA_REFUND_MAX_AUTO_ATTEMPTS:
                await self._extra_refund_failed(order["_id"], e["paymentId"], attempt,
                                                "The refund could not be started.")
            else:
                await self._set_extra(order["_id"], e["paymentId"], attempt, {"status": "refund_due"})
            return 1
        if match is not None and not known:
            await self._apply_extra_refund(order["_id"], e["paymentId"], attempt, match,
                                           source="reconciliation")
        # Touch it so the sweep looks again in 5 minutes rather than at once.
        await self._set_extra(order["_id"], e["paymentId"], attempt, {})
        return 0

    async def admin_refund_extra(self, admin, order_id: str, payment_id: str, reason: str) -> dict[str, Any]:
        """Administrator: refunds one duplicate payment (also ones flagged before duplicate
        payments were tracked, or whose automatic refund failed). Never on the administrator's
        own order."""
        order = await self.orders.find_one({"_id": ObjectId(order_id)})
        not_found = AppError("NOT_FOUND", "The requested resource was not found.")
        if order is None or payment_id == order.get("providerPaymentId"):
            raise not_found
        if str(order["userId"]) == admin.id:
            raise AppError("FORBIDDEN", "Ask another administrator to refund your own payment.")
        entry = self._extra_entry(order, payment_id)
        if entry is None and payment_id not in (order.get("extraPaymentIds") or []):
            raise not_found
        if entry is not None and entry["status"] == "refunded":
            raise AppError("INVALID_STATE", "This payment was already refunded.")
        if entry is not None and entry["status"] == "refund_pending":
            raise AppError("INVALID_STATE", "A refund for this payment is already in progress.")
        if entry is None or entry["status"] == "not_captured":
            # Confirm with Razorpay what happened to the payment before moving any money.
            try:
                payment = await self.gateway.fetch_payment(payment_id)
            except GatewayError as exc:
                log.warning("duplicate payment lookup failed", orderId=order_id, error=str(exc))
                raise AppError("UPSTREAM_FAILED", "The payment provider is unavailable. Try again.") from None
            if payment.get("order_id") != order.get("providerOrderId"):
                raise AppError("INVALID_STATE", "This payment does not belong to this order.")
            if payment.get("status") != "captured":
                raise AppError("INVALID_STATE", "This payment was never captured, so Razorpay "
                                                "returns it to the customer automatically.")
            amount = int(payment.get("amount") or 0) - int(payment.get("amount_refunded") or 0)
            if amount <= 0:
                raise AppError("INVALID_STATE", "This payment was already refunded.")
            now = self._now()
            if entry is None:
                await self.orders.update_one(
                    {"_id": order["_id"], "extraPayments.paymentId": {"$ne": payment_id}},
                    {"$push": {"extraPayments": {
                        "paymentId": payment_id, "amountPaise": amount, "captured": True,
                        "status": "refund_due", "source": "admin", "detectedAt": now, "updatedAt": now,
                        "refundAttempts": 0, "refund": None, "refundedAt": None, "failureReason": None}}},
                )
            else:
                await self.orders.update_one(
                    {"_id": order["_id"], "extraPayments": {"$elemMatch": {
                        "paymentId": payment_id, "status": "not_captured"}}},
                    {"$set": {"extraPayments.$.status": "refund_due", "extraPayments.$.captured": True,
                              "extraPayments.$.amountPaise": amount, "extraPayments.$.updatedAt": now}},
                )
        await self._refund_extra(order["_id"], payment_id, actor_id=admin.id, by_admin=True, reason=reason)
        return await self._reload(order)  # type: ignore[return-value]

    async def list_extra_payment_orders(self, *, status: str | None, limit: int) -> list[dict[str, Any]]:
        """Orders with duplicate payments, newest first (``status`` filters one payment state;
        ``flagged`` = recorded before duplicate payments were tracked)."""
        if status == "flagged":
            q: dict[str, Any] = {"extraPaymentIds.0": {"$exists": True}}
        elif status:
            q = {"extraPayments.status": status}
        else:
            q = {"extraPaymentIds.0": {"$exists": True}}
        docs = [d async for d in self.orders.find(q).sort([("updatedAt", -1), ("_id", -1)]).limit(limit)]
        if status == "flagged":
            docs = [d for d in docs if any(v.status == "flagged" for v in self.duplicate_views(d))]
        return docs

    # ------------------------------------------------------------------ reconciliation
    async def reconcile(self) -> dict[str, int]:
        """Re-checks recent unpaid orders — including expired ones, which a late payment can
        still pay — with Razorpay; expires stale ones; settles refunds and duplicate payments."""
        now = self._now()
        counts = {"checked": 0, "paid": 0, "expired": 0, "errors": 0}
        window = {"$lt": now - timedelta(minutes=10), "$gt": now - timedelta(days=3)}
        # Least recently checked first (``reconciledAt``; never checked sorts first), so every
        # order gets its turn. Abandoned (expired) checkouts have their own small budget and can
        # never crowd out created/failed orders, which are far likelier to hold a lost payment.
        rotation = [("reconciledAt", 1), ("createdAt", 1)]
        batches = [
            self.orders.find({"status": {"$in": ["created", "failed"]}, "createdAt": window})
            .sort(rotation).limit(RECONCILE_UNPAID_BATCH),
            self.orders.find({"status": "expired", "createdAt": window})
            .sort(rotation).limit(RECONCILE_EXPIRED_BATCH),
        ]
        for cursor in batches:
            async for order in cursor:
                await self._reconcile_order(order, now, counts)
        counts["refundsSettled"] = await self.reconcile_refunds()
        counts["duplicatePayments"] = await self.reconcile_extra_refunds()
        counts["externalRefunds"] = await self.reconcile_external_refunds()
        counts["debtsCollected"] = await self.collect_debts()
        interesting = ("paid", "expired", "refundsSettled", "duplicatePayments", "externalRefunds",
                       "debtsCollected", "errors")
        return counts if any(counts[k] for k in interesting) else {}

    async def _reconcile_order(self, order: dict[str, Any], now, counts: dict[str, int]) -> None:
        counts["checked"] += 1
        await self.orders.update_one({"_id": order["_id"]}, {"$set": {"reconciledAt": now}})
        try:
            payments = await self.gateway.fetch_order_payments(order["providerOrderId"])
        except (GatewayError, AppError) as exc:
            counts["errors"] += 1
            self._reconcile_error("order", order, exc)
            return
        captured = [p for p in payments if p.get("status") == "captured"]
        authorized = next((p for p in payments if p.get("status") == "authorized"), None)
        if captured:
            # Every captured payment counts: the first valid one pays the order and any other
            # one is a duplicate charge, flagged and refunded by ``_fulfil`` (its confirm and
            # webhook may both have been lost, and a paid order leaves this sweep for good).
            current, paid = order, False
            for p in captured:
                try:
                    done = await self._fulfil(current, p, "reconciliation")
                except AppError as exc:
                    counts["errors"] += 1
                    self._reconcile_error("payment", order, exc)
                    continue
                if done:
                    current = done
                    paid = paid or done.get("status") in PAID_STATUSES
            if paid:
                counts["paid"] += 1
            return
        if authorized:
            try:
                await self._settle_from_gateway(order, authorized["id"], "reconciliation")
            except AppError as exc:
                counts["errors"] += 1
                self._reconcile_error("payment", order, exc)
            return
        if order["status"] == "created" and now - order["createdAt"] > timedelta(hours=24):
            res = await self.orders.update_one(
                {"_id": order["_id"], "status": "created"},
                {"$set": {"status": "expired", "updatedAt": now}},
            )
            if res.modified_count:
                counts["expired"] += 1
                await self.audit.record(actor_id=None, action="payment.expired",
                                        target_type="payment_order", target_id=str(order["_id"]),
                                        metadata={"purpose": order["purpose"],
                                                  "amountInr": order["amountPaise"] // 100})

    async def summary(self) -> dict[str, Any]:
        by_status: dict[str, dict[str, int]] = {}
        async for row in await self.orders.aggregate([
            {"$group": {"_id": {"purpose": "$purpose", "status": "$status"},
                        "count": {"$sum": 1}, "paise": {"$sum": "$amountPaise"}}},
        ]):
            key = f"{row['_id']['purpose']}:{row['_id']['status']}"
            by_status[key] = {"count": row["count"], "amountInr": row["paise"] // 100}
        anomalies = await self.orders.count_documents({"extraPaymentIds.0": {"$exists": True}})
        duplicates: dict[str, int] = {}
        async for row in await self.orders.aggregate([
            {"$match": {"extraPayments.0": {"$exists": True}}},
            {"$unwind": "$extraPayments"},
            {"$group": {"_id": "$extraPayments.status", "count": {"$sum": 1}}},
        ]):
            duplicates[str(row["_id"])] = row["count"]
        debt = 0
        async for row in await self.orders.aggregate([
            {"$match": {"berryDebt": {"$gt": 0}}},
            {"$group": {"_id": None, "berry": {"$sum": "$berryDebt"}}},
        ]):
            debt = int(row["berry"])
        return {"orders": by_status, "ordersWithExtraPayments": anomalies,
                "duplicatePayments": duplicates,
                # Money returned outside CoFoundry (dashboard refunds, chargebacks): never green
                # by accident — the ledger check alone cannot see these.
                "ordersWithExternalRefunds": await self.orders.count_documents(
                    {"externalRefunds.0": {"$exists": True}}),
                "openDisputes": await self.orders.count_documents(
                    {"disputes": {"$elemMatch": {"status": "open"}}}),
                "berryDebt": debt}
