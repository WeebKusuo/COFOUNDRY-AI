"""Founder plan: free interview allowance and one paid subscription.

* Free: ``FREE_INTERVIEW_QUOTA`` (default 3) interview requests per founder, for good.
* Subscribed: pay ``SUBSCRIPTION_PRICE_INR`` through Razorpay for ``SUBSCRIPTION_PERIOD_DAYS``
  of access; ``SUBSCRIPTION_INTERVIEW_QUOTA`` requests per period (0 = unlimited). Paying again
  while active extends the period (renewal); there are no tiers.

The quota is enforced HERE, on the backend, at the moment an interview invitation is created
(``consume_interview_request`` is called by the interview service inside the same transaction).
One usage row per interview id makes the charge idempotent: retrying the same invitation never
consumes twice. The free allowance is used first.

Per-period allowance: the subscription is cut into consecutive periods of ``periodDays`` from
``periodStart`` (``periodWindowStart`` = start of the current one). Every paid period has its
own ``SUBSCRIPTION_INTERVIEW_QUOTA``: ``periodUsed`` counts the current period only and starts
from zero when the next period begins — so renewing early (which adds one more period after the
current end) never loses the requests the founder paid for.

Returning a request (``release_interview_request``) removes the usage row and lowers the
counter in ONE transaction, so it can never give the same request back twice. A request from a
period of the plan that is already over is not added to the current period.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from ..config import PlanConfig
from ..core.audit import AuditLog
from ..core.errors import AppError
from ..core.models import ApiModel, UtcDateTime, iso, utcnow
from ..db.mongo import Mongo
from ..db.transactions import TransactionRunner, Tx

PLANS = "founder_plans"
USAGE = "interview_quota_usage"
#: Usage sources that count against the free allowance ("backfill": pre-migration interviews).
FREE_SOURCES = ("free", "backfill")


def _day(d: datetime) -> str:
    return d.strftime("%d %b %Y")


class SubscriptionView(ApiModel):
    status: Literal["none", "active", "expired"]
    current_period_start: UtcDateTime | None
    current_period_end: UtcDateTime | None
    renews_manually: bool = True
    days_left: int


class PlanView(ApiModel):
    plan: Literal["free", "subscribed"]
    free_quota: int
    free_used: int
    free_remaining: int
    subscription: SubscriptionView
    period_quota: int | None
    #: Requests used in the CURRENT period of the plan (0 when not subscribed).
    period_used: int
    remaining_requests: int | None
    can_request_interview: bool
    #: False when this server takes no payments (``RAZORPAY_MODE=disabled``): the plan cannot be
    #: bought or renewed here (checkout answers 503 SERVICE_UNAVAILABLE), so the UI hides the
    #: purchase. Same value as ``GET /wallet`` ``paymentsEnabled``; the free allowance and an
    #: already active plan keep working either way.
    payments_enabled: bool
    price_inr: int
    period_days: int
    #: Only what the paid plan adds over the free allowance (derived from the configuration).
    benefits: list[str]
    #: Subscribed with a per-period cap: when the next period's allowance starts (null when
    #: unlimited, not subscribed, or the plan ends before another period begins).
    period_resets_at: UtcDateTime | None = None
    #: Why no request can be made: subscribe, or wait for / renew into the next period.
    blocked_reason: Literal["subscription_required", "period_quota_used"] | None = None


class BillingService:
    def __init__(self, mongo: Mongo, runner: TransactionRunner, audit: AuditLog, plan: PlanConfig,
                 now=utcnow, *, payments_enabled: bool = True):
        self.plans = mongo.db[PLANS]
        self.usage = mongo.db[USAGE]
        self.runner = runner
        self.audit = audit
        self.config = plan
        self._now = now
        #: ``PaymentsConfig.enabled``: whether a subscription can be bought on this server.
        self.payments_enabled = payments_enabled

    def benefits(self) -> list[str]:
        """Real differences from the free plan only (reports and human review are on every plan;
        there is no separate support tier)."""
        c = self.config
        q, days = c.subscription_interview_quota, c.subscription_period_days
        requests = ("Unlimited interview requests" if q == 0
                    else f"{q} interview request{'' if q == 1 else 's'} every {days} days")
        if c.free_interview_quota:
            free = c.free_interview_quota
            requests += f" after your {free} free request{'' if free == 1 else 's'}"
        return [requests, f"{days} days of access per payment, renewed manually (no automatic charges)"]

    # ------------------------------------------------------------------ periods
    def _period_days(self, sub: dict[str, Any]) -> int:
        return int(sub.get("periodDays") or self.config.subscription_period_days)

    def _window(self, sub: dict[str, Any], now: datetime) -> tuple[datetime, datetime]:
        """(start, end) of the period of the plan that contains ``now``."""
        span = timedelta(days=self._period_days(sub))
        start = sub["periodStart"]
        k = max(0, (now - start) // span)
        ws = start + k * span
        return ws, min(ws + span, sub["periodEnd"])

    @staticmethod
    def _stored_window(doc: dict[str, Any]) -> datetime | None:
        # Documents from before per-period counting counted from the activation.
        stored = doc.get("periodWindowStart")
        return stored if stored is not None else (doc.get("subscription") or {}).get("periodStart")

    def _used_in(self, doc: dict[str, Any], ws: datetime) -> int:
        return int(doc.get("periodUsed", 0)) if self._stored_window(doc) == ws else 0

    async def _plan_doc(self, founder_id: str, tx: Tx | None = None) -> dict[str, Any]:
        opt = tx.opt if tx else {}
        doc = await self.plans.find_one({"_id": ObjectId(founder_id)}, **opt)
        if doc is None:
            now = self._now()
            await self.plans.update_one(
                {"_id": ObjectId(founder_id)},
                {"$setOnInsert": {"freeUsed": 0, "periodUsed": 0, "subscription": None,
                                  "appliedOrderIds": [], "createdAt": now, "updatedAt": now}},
                upsert=True, **opt,
            )
            doc = await self.plans.find_one({"_id": ObjectId(founder_id)}, **opt)
        return doc  # type: ignore[return-value]

    def _active(self, doc: dict[str, Any], now: datetime) -> bool:
        sub = doc.get("subscription") or {}
        end = sub.get("periodEnd")
        return bool(end and end > now)

    def view_of(self, doc: dict[str, Any]) -> PlanView:
        now = self._now()
        c = self.config
        free_used = int(doc.get("freeUsed", 0))
        sub = doc.get("subscription") or {}
        active = self._active(doc, now)
        status = "active" if active else ("expired" if sub else "none")
        period_quota = (c.subscription_interview_quota or None) if active else None
        period_used = 0
        resets_at = None
        if active:
            ws, we = self._window(sub, now)
            period_used = self._used_in(doc, ws)
            if period_quota and we < sub["periodEnd"]:
                resets_at = we
        free_left = max(0, c.free_interview_quota - free_used)
        if active and period_quota is None:
            remaining = None  # unlimited
        else:
            remaining = free_left + (max(0, period_quota - period_used) if active and period_quota else 0)
        end = sub.get("periodEnd")
        can = remaining is None or remaining > 0
        return PlanView(
            plan="subscribed" if active else "free",
            free_quota=c.free_interview_quota, free_used=min(free_used, c.free_interview_quota),
            free_remaining=free_left,
            subscription=SubscriptionView(
                status=status, current_period_start=sub.get("periodStart"),
                current_period_end=end,
                days_left=max(0, (end - now).days + (1 if (end - now).seconds else 0)) if active else 0,
            ),
            period_quota=period_quota, period_used=period_used, remaining_requests=remaining,
            can_request_interview=can, payments_enabled=self.payments_enabled,
            price_inr=c.subscription_price_inr, period_days=c.subscription_period_days,
            benefits=self.benefits(), period_resets_at=resets_at,
            blocked_reason=None if can else ("period_quota_used" if active else "subscription_required"),
        )

    async def plan(self, founder_id: str) -> PlanView:
        return self.view_of(await self._plan_doc(founder_id))

    async def assert_can_request(self, founder_id: str) -> None:
        """Cheap pre-check for UIs and early failure; the authoritative check is consume."""
        doc = await self._plan_doc(founder_id)
        if not self.view_of(doc).can_request_interview:
            raise self._exhausted(doc)

    def _exhausted(self, doc: dict[str, Any] | None = None) -> AppError:
        now = self._now()
        q = self.config.subscription_interview_quota
        if doc is not None and q and self._active(doc, now):
            # Subscribed and this period's allowance is used up: say when more is available
            # (asking an active subscriber to "subscribe" again would be wrong).
            sub = doc["subscription"]
            _, we = self._window(sub, now)
            used = f"You have used the {q} interview request{'' if q == 1 else 's'} included in this period of your plan."
            if we < sub["periodEnd"]:
                return AppError("SUBSCRIPTION_REQUIRED", f"{used} More become available on {_day(we)}.")
            return AppError("SUBSCRIPTION_REQUIRED",
                            f"{used} Your plan runs until {_day(sub['periodEnd'])}; renew it for {q} more "
                            "in the next period.")
        n = self.config.free_interview_quota
        return AppError(
            "SUBSCRIPTION_REQUIRED",
            f"You have used your {n} free interview requests. Subscribe to request more interviews."
            if n else "Subscribe to request interviews.",
        )

    async def consume_in(self, tx: Tx, founder_id: str, interview_id: str) -> str:
        """Charges one interview request; returns 'free' | 'subscription' | 'already'."""
        if await self.usage.find_one({"_id": interview_id}, **tx.opt):
            return "already"
        doc = await self._plan_doc(founder_id, tx)
        now = self._now()
        oid = ObjectId(founder_id)
        source = None
        window = None
        res = await self.plans.update_one(
            {"_id": oid, "freeUsed": {"$lt": self.config.free_interview_quota}},
            {"$inc": {"freeUsed": 1}, "$set": {"updatedAt": now}}, **tx.opt,
        )
        if res.modified_count == 1:
            source = "free"
        elif self._active(doc, now):
            ws, _ = self._window(doc["subscription"], now)
            stored = doc.get("periodWindowStart")
            if self._stored_window(doc) != ws:
                # A new period of the plan began: its allowance starts from zero.
                await self.plans.update_one({"_id": oid, "periodWindowStart": stored},
                                            {"$set": {"periodWindowStart": ws, "periodUsed": 0}}, **tx.opt)
            elif stored is None:
                await self.plans.update_one({"_id": oid, "periodWindowStart": None},
                                            {"$set": {"periodWindowStart": ws}}, **tx.opt)
            q: dict[str, Any] = {"_id": oid, "subscription.periodEnd": {"$gt": now},
                                 "periodWindowStart": ws}
            if self.config.subscription_interview_quota:
                q["periodUsed"] = {"$lt": self.config.subscription_interview_quota}
            res = await self.plans.update_one(
                q, {"$inc": {"periodUsed": 1}, "$set": {"updatedAt": now}}, **tx.opt
            )
            if res.modified_count == 1:
                source, window = "subscription", ws
        if source is None:
            raise self._exhausted(doc)
        row: dict[str, Any] = {"_id": interview_id, "founderUserId": oid, "source": source, "at": now}
        if window is not None:
            row["windowStart"] = window
        await self.usage.insert_one(row, **tx.opt)
        await self.audit.record(actor_id=founder_id, action="billing.interview_request_used",
                                target_type="interview", target_id=interview_id,
                                metadata={"source": source}, tx=tx)
        return source

    async def consume_interview_request(self, founder_id: str, interview_id: str,
                                        tx: Tx | None = None) -> str:
        if tx is not None and tx.session is not None:
            return await self.consume_in(tx, founder_id, interview_id)
        try:
            return await self.runner.run(lambda t: self.consume_in(t, founder_id, interview_id))
        except DuplicateKeyError:
            return "already"

    async def charged_request(self, founder_id: str, interview_id: str) -> dict[str, Any] | None:
        """The usage row of one interview request charged to ``founder_id``, or None."""
        row = await self.usage.find_one({"_id": interview_id})
        return row if row is not None and str(row.get("founderUserId")) == founder_id else None

    async def release_interview_request(self, interview_id: str, tx: Tx | None = None, *,
                                        actor_id: str | None = None, cause: str = "released") -> bool:
        """Gives one interview request back (an invitation that could not be created, or — when
        ``REFUND_UNSTARTED_INTERVIEW_REQUESTS`` is on — one that ended without ever starting).

        Safe to call for ANY interview id, any number of times: the usage row is deleted in the
        same transaction that lowers the counter, so a request is returned at most once, and
        False means there was nothing (left) to return."""
        if tx is not None:
            return await self._release_in(tx, interview_id, actor_id, cause)
        return await self.runner.run(lambda t: self._release_in(t, interview_id, actor_id, cause))

    async def _release_in(self, tx: Tx, interview_id: str, actor_id: str | None, cause: str) -> bool:
        row = await self.usage.find_one_and_delete({"_id": interview_id}, **tx.opt)
        if row is None:
            return False
        founder = row["founderUserId"]
        now = self._now()
        if row["source"] in FREE_SOURCES:
            # freeUsed never rises here and never drops below the requests still charged (a
            # backfilled founder may hold more rows than the capped counter).
            remaining = await self.usage.count_documents(
                {"founderUserId": founder, "source": {"$in": list(FREE_SOURCES)}}, **tx.opt)
            await self.plans.update_one({"_id": founder, "freeUsed": {"$gt": remaining}},
                                        {"$set": {"freeUsed": remaining, "updatedAt": now}}, **tx.opt)
        else:
            plan = await self.plans.find_one({"_id": founder}, **tx.opt) or {}
            ws = row.get("windowStart")
            if ws is None or ws == self._stored_window(plan):
                await self.plans.update_one({"_id": founder, "periodUsed": {"$gt": 0}},
                                            {"$inc": {"periodUsed": -1}, "$set": {"updatedAt": now}},
                                            **tx.opt)
            # else: charged in a period of the plan that is over; nothing to add back to it.
        await self.audit.record(actor_id=actor_id, action="billing.interview_request_returned",
                                target_type="interview", target_id=interview_id,
                                metadata={"source": row["source"], "cause": cause[:40]}, tx=tx)
        return True

    # ------------------------------------------------------------------ subscription
    async def activate_in(self, tx: Tx, order: dict[str, Any], payment_id: str) -> None:
        """Payment fulfilment for purpose 'subscription' (inside the payment transaction)."""
        founder_id = str(order["userId"])
        order_id = str(order["_id"])
        doc = await self._plan_doc(founder_id, tx)
        if order_id in doc.get("appliedOrderIds", []):
            return
        now = self._now()
        days = int(order.get("metadata", {}).get("periodDays") or self.config.subscription_period_days)
        update: dict[str, Any]
        if self._active(doc, now):
            # Renewal while active adds one more paid period after the current end. The current
            # period's usage carries on; the next period has its own allowance.
            end = doc["subscription"]["periodEnd"] + timedelta(days=days)
            update = {"subscription.periodEnd": end, "subscription.lastOrderId": order_id}
        else:
            end = now + timedelta(days=days)
            update = {"subscription": {"periodStart": now, "periodEnd": end, "lastOrderId": order_id,
                                       "periodDays": days},
                      "periodUsed": 0, "periodWindowStart": now}
        update["updatedAt"] = now
        res = await self.plans.update_one(
            {"_id": ObjectId(founder_id), "appliedOrderIds": {"$ne": order_id}},
            {"$set": update, "$push": {"appliedOrderIds": {"$each": [order_id], "$slice": -50}}},
            **tx.opt,
        )
        if res.modified_count == 1:
            await self.audit.record(actor_id=founder_id, action="billing.subscription_activated",
                                    target_type="payment_order", target_id=order_id,
                                    metadata={"periodEnd": end.isoformat()}, tx=tx)

    # ------------------------------------------------------------------ plan refunds
    async def revoke_in(self, tx: Tx, order: dict[str, Any], attempt: int, actor_id: str | None) -> None:
        """Refund hook for a plan payment (administrators only): removes the period that order
        bought from the end of the subscription (access ends now if nothing else is left).
        Recorded per refund attempt so ``restore_in`` can give exactly that time back."""
        founder_id = str(order["userId"])
        order_id = str(order["_id"])
        doc = await self._plan_doc(founder_id, tx)
        now = self._now()
        removed_ms = 0
        update: dict[str, Any] = {"updatedAt": now}
        sub = doc.get("subscription") or {}
        end = sub.get("periodEnd")
        if order_id in (doc.get("appliedOrderIds") or []) and end is not None and end > now:
            days = int((order.get("metadata") or {}).get("periodDays") or self.config.subscription_period_days)
            new_end = max(now, end - timedelta(days=days))
            removed_ms = (end - new_end) // timedelta(milliseconds=1)
            update["subscription.periodEnd"] = new_end
        res = await self.plans.update_one(
            {"_id": ObjectId(founder_id),
             "revocations": {"$not": {"$elemMatch": {"orderId": order_id, "attempt": attempt}}}},
            {"$set": update, "$push": {"revocations": {"$each": [{
                "orderId": order_id, "attempt": attempt, "removedMs": removed_ms, "at": now,
                "by": ObjectId(actor_id) if actor_id else None, "restoredAt": None}], "$slice": -50}}},
            **tx.opt,
        )
        if res.modified_count == 1:
            await self.audit.record(actor_id=actor_id, action="billing.subscription_refunded",
                                    target_type="payment_order", target_id=order_id,
                                    metadata={"attempt": attempt, "removedHours": removed_ms // 3_600_000},
                                    tx=tx, level="warning")

    async def restore_in(self, tx: Tx, order: dict[str, Any], attempt: int) -> None:
        """The plan refund did not go through: gives the removed time back."""
        founder_id = str(order["userId"])
        order_id = str(order["_id"])
        doc = await self._plan_doc(founder_id, tx)
        rev = next((r for r in doc.get("revocations") or [] if r.get("orderId") == order_id
                    and r.get("attempt") == attempt and r.get("restoredAt") is None), None)
        if rev is None:
            return
        now = self._now()
        update: dict[str, Any] = {"revocations.$.restoredAt": now, "updatedAt": now}
        sub = doc.get("subscription") or {}
        if rev.get("removedMs") and sub.get("periodEnd") is not None:
            update["subscription.periodEnd"] = max(sub["periodEnd"], now) + \
                timedelta(milliseconds=int(rev["removedMs"]))
        res = await self.plans.update_one(
            {"_id": ObjectId(founder_id), "revocations": {"$elemMatch": {
                "orderId": order_id, "attempt": attempt, "restoredAt": None}}},
            {"$set": update}, **tx.opt,
        )
        if res.modified_count == 1:
            await self.audit.record(actor_id=None, action="billing.subscription_refund_reversed",
                                    target_type="payment_order", target_id=order_id,
                                    metadata={"attempt": attempt}, tx=tx)

    # ------------------------------------------------------------------ administrators
    async def admin_snapshot(self, founder_id: str, *, usage_limit: int = 50) -> dict[str, Any]:
        """Plan document, its view and the most recent usage rows of one founder."""
        doc = await self._plan_doc(founder_id)
        rows = [r async for r in self.usage.find({"founderUserId": ObjectId(founder_id)})
                .sort([("at", -1), ("_id", -1)]).limit(usage_limit)]
        return {"doc": doc, "view": self.view_of(doc), "usage": rows}

    async def grant_days(self, *, founder_id: str, days: int, grant_id: str, admin_id: str,
                         reason: str) -> tuple[dict[str, Any], bool]:
        """Extends (or starts) a founder's subscription by ``days`` without a payment, e.g. after
        a payment problem. Idempotent on ``grant_id``. Returns (plan doc, applied now)."""
        oid = ObjectId(founder_id)

        async def work(tx: Tx) -> bool:
            # One transaction: two grants (or a grant and a renewal) at the same moment
            # write-conflict and retry, so neither extension is lost.
            doc = await self._plan_doc(founder_id, tx)
            if any(g.get("id") == grant_id for g in doc.get("grants") or []):
                return False
            now = self._now()
            if self._active(doc, now):
                end = doc["subscription"]["periodEnd"] + timedelta(days=days)
                update: dict[str, Any] = {"subscription.periodEnd": end}
            else:
                end = now + timedelta(days=days)
                update = {"subscription": {"periodStart": now, "periodEnd": end, "lastOrderId": None,
                                           "periodDays": self.config.subscription_period_days},
                          "periodUsed": 0, "periodWindowStart": now}
            grant = {"id": grant_id, "days": days, "by": ObjectId(admin_id), "at": now,
                     "reason": reason[:300], "periodEnd": end}
            res = await self.plans.update_one(
                {"_id": oid, "grants.id": {"$ne": grant_id}},
                {"$set": {**update, "updatedAt": now},
                 "$push": {"grants": {"$each": [grant], "$slice": -50}}},
                **tx.opt,
            )
            if res.modified_count != 1:
                return False
            await self.audit.record(actor_id=admin_id, action="admin.subscription_extended",
                                    target_type="user", target_id=founder_id,
                                    metadata={"days": days, "periodEnd": iso(end)}, tx=tx,
                                    level="warning")
            return True

        applied = await self.runner.run(work)
        return await self._plan_doc(founder_id), applied
