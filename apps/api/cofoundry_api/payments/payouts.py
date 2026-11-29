"""Contributor payout details (RazorpayX fund accounts) and Berry withdrawals.

Why RazorpayX payouts rather than Razorpay Route: Route needs every contributor onboarded as a
KYC'd *linked account* and splits individual payments, while CoFoundry pays contributors from
Berry earned across many agreements. RazorpayX only needs a verified fund account (bank account
+ IFSC, or UPI VPA) per contributor and an idempotent payout call. Before enabling withdrawals in
production, confirm the settlement model with Razorpay/legal (holding funds for third parties can
fall under RBI payment-aggregator rules) — which is why ``BERRY_WITHDRAWALS_ENABLED`` is off by
default and Berry stays an internal unit until then.

Security:
* the account number / VPA is sent to RazorpayX and NEVER stored or logged; we keep the fund
  account id, the last 4 digits / masked VPA, the IFSC and the verification state;
* adding or replacing payout details needs the account password and sends a security email
  (payout redirection is the classic account-takeover goal);
* a fund account must pass RazorpayX validation (penny drop / VPA check) before any payout;
* withdrawals draw only from EARNINGS (Berry received for work), never from topped-up funds, and
  move Berry into ``system:payouts_pending`` before the payout call (idempotency key = withdrawal
  id), so a crash or retry can never pay twice; failed/reversed payouts return the Berry;
* a payout call is made only under a short lease (``claimedUntil``), so the request and the
  retry sweep never call RazorpayX for the same withdrawal at the same time;
* a refusal (4xx) is a definite failure ONLY on the first call: once an earlier call's outcome
  was unknown, RazorpayX may have created the payout, so the withdrawal is flagged
  ``needsReview`` for an administrator instead of returning the Berry.

Withdrawal lifecycle::

    processing ──(payout.processed)──► processed ──(payout.reversed: bank returned it)──► reversed
        ├──(payout.failed / rejected / cancelled)──► failed      (Berry back to earnings)
        └──(payout.reversed)──► reversed                         (Berry back to earnings)

Lost webhooks: ``sweep()`` (every 5 minutes) re-sends payouts that never reached RazorpayX,
polls payouts still processing (and processed ones for 7 days, since a bank can return a
processed payout) and re-checks fund-account validations still pending. RazorpayX account
validation is NOT available in test mode: there, details stay "being verified".
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Literal

from bson import ObjectId
from pymongo import ReturnDocument

from ..core.audit import AuditLog
from ..core.crypto import verify_password
from ..core.email import EmailSender, OutgoingEmail
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import ApiModel, UtcDateTime, new_id, utcnow
from ..db.mongo import Mongo
from ..db.transactions import TransactionRunner, Tx
from ..wallet.ledger import SYSTEM_PAYOUTS, SYSTEM_PAYOUTS_PENDING, Ledger, Posting, earnings_account
from .razorpay import GatewayError

log = get_logger("payouts")

PAYOUT_ACCOUNTS = "payout_accounts"
WITHDRAWALS = "withdrawals"

IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
ACCOUNT_RE = re.compile(r"^[0-9]{9,18}$")
VPA_RE = re.compile(r"^[a-zA-Z0-9.\-_]{2,256}@[a-zA-Z][a-zA-Z0-9]{2,64}$")

#: A payout call holds the withdrawal this long (the HTTP timeout is ~20 s).
PAYOUT_LEASE = timedelta(minutes=2)
#: How often a payout still processing at RazorpayX is polled (webhooks normally settle it).
PAYOUT_RECHECK = timedelta(minutes=30)
#: Processed payouts are polled for a later reversal for this long, every PROCESSED_RECHECK.
PROCESSED_WATCH = timedelta(days=7)
PROCESSED_RECHECK = timedelta(hours=6)
#: Pending fund-account validations are re-checked this often, this many times automatically.
VALIDATION_RECHECK = timedelta(minutes=15)
VALIDATION_MAX_AUTO_CHECKS = 8

WithdrawalStatus = Literal["processing", "processed", "failed", "reversed"]
AccountStatus = Literal["pending_verification", "verified", "failed"]


class PayoutAccountView(ApiModel):
    type: Literal["bank_account", "vpa"]
    status: AccountStatus
    display: str
    ifsc: str | None
    holder_name: str
    registered_name: str | None
    created_at: UtcDateTime
    verified_at: UtcDateTime | None
    #: When the verification was last checked with RazorpayX (null: not yet).
    verification_checked_at: UtcDateTime | None = None
    #: ``POST /payouts/account/recheck`` is useful (verification still pending).
    can_recheck: bool = False


class WithdrawalView(ApiModel):
    id: str
    amount_berry: int
    status: WithdrawalStatus
    created_at: UtcDateTime
    updated_at: UtcDateTime
    failure_reason: str | None


class AdminWithdrawalView(WithdrawalView):
    user_id: str
    account_type: str | None
    payout_id: str | None
    #: RazorpayX ``reference_id`` (search the RazorpayX dashboard with it).
    reference_id: str
    payout_attempts: int
    needs_review: bool
    checked_at: UtcDateTime | None
    processed_at: UtcDateTime | None


class AdminPayoutAccountView(PayoutAccountView):
    id: str
    user_id: str
    active: bool
    fund_account_id: str
    validation_id: str | None
    validation_error: str | None
    validation_checks: int
    replaced_at: UtcDateTime | None
    removed_at: UtcDateTime | None


def mask_vpa(vpa: str) -> str:
    user, _, host = vpa.partition("@")
    return (user[:2] + "•" * max(1, len(user) - 2)) + "@" + host


class PayoutService:
    def __init__(self, *, mongo: Mongo, runner: TransactionRunner, ledger: Ledger, gateway: Any,
                 audit: AuditLog, email: EmailSender, settings, now=utcnow, identity=None,
                 metrics=None):
        self.accounts = mongo.db[PAYOUT_ACCOUNTS]
        self.withdrawals = mongo.db[WITHDRAWALS]
        self.runner = runner
        self.ledger = ledger
        self.gateway = gateway
        self.audit = audit
        self.email = email
        self.settings = settings
        self.config = settings.payments
        self._now = now
        self.identity = identity
        self.metrics = metrics
        #: Test/live: ``payout.*`` and ``fund_account.validation.*`` webhooks are hints only —
        #: the payout / validation is re-fetched and only RazorpayX's answer is applied, so a
        #: leaked webhook secret cannot return a paid-out withdrawal's Berry (or verify details).
        self.verify_webhooks = self.config.mode in ("test", "live")
        #: ``async (user_id)`` raising while the user's wallet is on hold (payments module).
        self.spend_guard: Any = None

    def _count(self, event: str) -> None:
        if self.metrics is not None:
            self.metrics.count(event)

    @staticmethod
    def view(d: dict[str, Any]) -> PayoutAccountView:
        return PayoutAccountView(
            type=d["type"], status=d["status"], display=d["display"], ifsc=d.get("ifsc"),
            holder_name=d["holderName"], registered_name=d.get("registeredName"),
            created_at=d["createdAt"], verified_at=d.get("verifiedAt"),
            verification_checked_at=d.get("validationCheckedAt"),
            can_recheck=d["status"] == "pending_verification" and bool(d.get("active", True)),
        )

    @staticmethod
    def admin_view(d: dict[str, Any]) -> AdminPayoutAccountView:
        base = PayoutService.view(d).model_dump()
        return AdminPayoutAccountView(
            **base, id=str(d["_id"]), user_id=str(d["userId"]), active=bool(d.get("active")),
            fund_account_id=d["fundAccountId"], validation_id=d.get("validationId"),
            validation_error=d.get("validationError"), validation_checks=int(d.get("validationChecks") or 0),
            replaced_at=d.get("replacedAt"), removed_at=d.get("removedAt"),
        )

    async def get(self, user_id: str) -> dict[str, Any] | None:
        return await self.accounts.find_one({"userId": ObjectId(user_id), "active": True})

    async def set_account(self, user, *, password: str, kind: str, holder_name: str,
                          account_number: str | None, ifsc: str | None, vpa: str | None) -> dict[str, Any]:
        if not self.config.enabled:
            raise AppError("SERVICE_UNAVAILABLE", "Payouts are not available right now.")
        if not await verify_password(user.password_hash, password):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.password": ["The password is incorrect."]})
        errors: dict[str, list[str]] = {}
        if kind == "bank_account":
            ifsc = (ifsc or "").strip().upper()
            account_number = (account_number or "").replace(" ", "")
            if not IFSC_RE.match(ifsc):
                errors["body.ifsc"] = ["Enter a valid 11-character IFSC."]
            if not ACCOUNT_RE.match(account_number):
                errors["body.accountNumber"] = ["Enter 9-18 digits."]
            details = {"account_type": "bank_account",
                       "bank_account": {"name": holder_name, "ifsc": ifsc, "account_number": account_number}}
            display = "Bank account ••••" + account_number[-4:]
        else:
            vpa = (vpa or "").strip()
            if not VPA_RE.match(vpa):
                errors["body.vpa"] = ["Enter a valid UPI ID, e.g. name@bank."]
            details = {"account_type": "vpa", "vpa": {"address": vpa}}
            display = "UPI " + mask_vpa(vpa)
        if errors:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=errors)
        try:
            current = await self.accounts.find_one({"userId": ObjectId(user.id)},
                                                   sort=[("createdAt", -1)])
            contact_id = current.get("contactId") if current else None
            if not contact_id:
                contact = await self.gateway.create_contact(name=holder_name, email=user.email_lower,
                                                            reference_id=f"cf_{user.id}")
                contact_id = contact["id"]
            fund = await self.gateway.create_fund_account(contact_id=contact_id, details=details)
        except GatewayError as exc:
            log.warning("fund account creation failed", error=str(exc))
            raise AppError("UPSTREAM_FAILED", "We could not add these details. Check them and try again.") from None
        finally:
            account_number = None  # drop the raw value as early as possible
            details = None  # noqa: F841
        now = self._now()
        doc = {"_id": ObjectId(), "userId": ObjectId(user.id), "type": kind, "contactId": contact_id,
               "fundAccountId": fund["id"], "display": display,
               "ifsc": ifsc if kind == "bank_account" else None, "holderName": holder_name[:80],
               "status": "pending_verification", "active": True, "createdAt": now,
               "verifiedAt": None, "registeredName": None}
        await self.accounts.update_many({"userId": ObjectId(user.id), "active": True},
                                        {"$set": {"active": False, "replacedAt": now}})
        await self.accounts.insert_one(doc)
        await self.audit.record(actor_id=user.id, action="payout.account_added", target_type="user",
                                target_id=user.id, metadata={"type": kind}, level="warning")
        self.email.dispatch(OutgoingEmail(
            to=user.email_lower, subject="Your CoFoundry AI payout details changed",
            text=(f"Hi {user.display_name},\n\nNew payout details were added to your account "
                  f"({display}). If this was not you, reset your password now and contact support."),
            kind="security_notice",
        ))
        await self._validate(doc)
        return await self.accounts.find_one({"_id": doc["_id"]})  # type: ignore[return-value]

    async def _validate(self, doc: dict[str, Any]) -> None:
        now = self._now()
        try:
            result = await self.gateway.validate_fund_account(
                fund_account_id=doc["fundAccountId"], reference=str(doc["_id"]),
                account_type=doc.get("type") or "bank_account",
            )
        except (GatewayError, AppError) as exc:
            # Lost here (e.g. RazorpayX test mode has no account validation): the sweep, the
            # contributor's "Re-check" and administrators can start it again.
            log.warning("fund account validation could not start", error=str(exc))
            await self.accounts.update_one({"_id": doc["_id"]}, {
                "$set": {"validationCheckedAt": now, "validationError": "could_not_start"},
                "$inc": {"validationChecks": 1}})
            return
        await self.accounts.update_one({"_id": doc["_id"]}, {
            "$set": {"validationCheckedAt": now, "validationError": None,
                     **({"validationId": result["id"]} if result.get("id") else {})},
            "$inc": {"validationChecks": 1}})
        await self._apply_validation(doc["fundAccountId"], result)

    async def _apply_validation(self, fund_account_id: str, result: dict[str, Any]) -> None:
        if result.get("status") not in ("completed", "failed"):
            return  # created: still running at RazorpayX (webhook or the sweep finishes it)
        # Razorpay documents both names for the result object.
        results = result.get("validation_results") or result.get("results") or {}
        ok = result.get("status") == "completed" and results.get("account_status") == "active"
        fields: dict[str, Any] = {"status": "verified" if ok else "failed",
                                  "verifiedAt": self._now() if ok else None,
                                  "registeredName": results.get("registered_name") or None,
                                  "validationCheckedAt": self._now(), "validationError": None}
        if result.get("id"):
            fields["validationId"] = result["id"]
        await self.accounts.update_one(
            {"fundAccountId": fund_account_id, "status": "pending_verification"}, {"$set": fields},
        )

    async def _recheck_validation(self, acct: dict[str, Any]) -> None:
        """Asks RazorpayX again about a pending validation (or starts it if it never started)."""
        vid = acct.get("validationId")
        if not vid:
            await self._validate(acct)
            return
        await self.accounts.update_one({"_id": acct["_id"]}, {
            "$set": {"validationCheckedAt": self._now()}, "$inc": {"validationChecks": 1}})
        try:
            result = await self.gateway.fetch_validation(vid)
        except (GatewayError, AppError) as exc:
            log.warning("fund account validation status unavailable", error=str(exc))
            return
        await self._apply_validation(acct["fundAccountId"], result)

    async def recheck(self, user) -> dict[str, Any]:
        """The contributor's "Re-check" for details still being verified."""
        acct = await self.get(user.id)
        if acct is None:
            raise AppError("NOT_FOUND", "Add payout details first.")
        if acct["status"] == "pending_verification":
            if not self.config.enabled:
                raise AppError("SERVICE_UNAVAILABLE", "Payouts are not available right now.")
            await self._recheck_validation(acct)
        return await self.accounts.find_one({"_id": acct["_id"]})  # type: ignore[return-value]

    async def recheck_pending_validations(self, limit: int = 50) -> int:
        now = self._now()
        n = 0
        async for acct in self.accounts.find({
            "status": "pending_verification", "active": True,
            "createdAt": {"$lt": now - timedelta(minutes=5)},
            "$and": [
                {"$or": [{"validationCheckedAt": None},
                         {"validationCheckedAt": {"$lt": now - VALIDATION_RECHECK}}]},
                {"$or": [{"validationChecks": None},
                         {"validationChecks": {"$lt": VALIDATION_MAX_AUTO_CHECKS}}]},
            ],
        }).limit(limit):
            await self._recheck_validation(acct)
            n += 1
        return n

    async def remove(self, user) -> None:
        await self.accounts.update_many({"userId": ObjectId(user.id), "active": True},
                                        {"$set": {"active": False, "removedAt": self._now()}})
        await self.audit.record(actor_id=user.id, action="payout.account_removed", target_type="user",
                                target_id=user.id)

    # ------------------------------------------------------------------ withdrawals
    @staticmethod
    def withdrawal_view(d: dict[str, Any]) -> WithdrawalView:
        return WithdrawalView(id=str(d["_id"]), amount_berry=d["amount"], status=d["status"],
                              created_at=d["createdAt"], updated_at=d["updatedAt"],
                              failure_reason=d.get("failureReason"))

    def payouts_available(self) -> bool:
        """Payments on and (outside the mock) a RazorpayX source account to pay from."""
        if not self.config.enabled:
            return False
        return self.config.mode == "mock" or bool(self.config.payout_account_number)

    async def withdraw(self, user, *, withdrawal_id: str, amount: int, password: str) -> dict[str, Any]:
        if not self.config.withdrawals_enabled:
            raise AppError("FORBIDDEN", "Withdrawals are not available yet. Your Berry stays in your wallet.")
        if not self.payouts_available():
            # Refuse BEFORE reserving: otherwise the Berry would leave the earnings for a
            # payout that cannot be sent (and no retry job runs while payments are off).
            raise AppError("SERVICE_UNAVAILABLE",
                           "Withdrawals are not available right now. Your Berry stays in your wallet.")
        if amount < self.config.withdrawal_min:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors={
                "body.amountBerry": [f"The minimum withdrawal is {self.config.withdrawal_min} Berry."]})
        existing = await self.withdrawals.find_one({"_id": ObjectId(withdrawal_id),
                                                    "userId": ObjectId(user.id)})
        if existing is not None:
            return existing
        # Every precondition is checked BEFORE the password, so the answer to a wrong password
        # never differs from the answer to a right one by anything but the password error
        # itself (no oracle: a session without payout details sees 409 either way). The
        # route counts each wrong password against the account's re-authentication budget.
        account = await self.get(user.id)
        if account is None or account["status"] != "verified":
            raise AppError("INVALID_STATE", "Add verified payout details first.")
        if self.spend_guard is not None:
            await self.spend_guard(user.id)  # a disputed payment / Berry owed: wallet on hold
        if await self.ledger.balance(earnings_account(user.id)) < amount:
            raise AppError("INSUFFICIENT_BALANCE",
                           "Not enough Berry for this. Add Berry to your wallet and try again.")
        if not await verify_password(user.password_hash, password):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.password": ["The password is incorrect."]})
        now = self._now()
        doc = {"_id": ObjectId(withdrawal_id), "userId": ObjectId(user.id), "amount": amount,
               "fundAccountId": account["fundAccountId"], "accountType": account["type"],
               "status": "processing",
               "createdAt": now, "updatedAt": now, "payoutId": None, "failureReason": None,
               "payoutAttempts": 0, "claimedUntil": None, "needsReview": False, "checkedAt": None}

        async def reserve(tx: Tx):
            await self.ledger.post_in(tx, Posting(
                key=f"withdrawal:{withdrawal_id}", kind="withdrawal",
                lines=((earnings_account(user.id), -amount), (SYSTEM_PAYOUTS_PENDING, amount)),
                reference_type="withdrawal", reference_id=withdrawal_id, actor_user_id=user.id,
                memo="Withdrawal to payout account",
            ))
            await self.withdrawals.insert_one(doc, **tx.opt)
            await self.audit.record(actor_id=user.id, action="payout.withdrawal_requested",
                                    target_type="withdrawal", target_id=withdrawal_id,
                                    metadata={"amount": amount}, tx=tx, level="warning")

        await self.runner.run(reserve)
        await self._send_payout(doc)
        return await self.withdrawals.find_one({"_id": doc["_id"]})  # type: ignore[return-value]

    async def _claim(self, oid: ObjectId) -> dict[str, Any] | None:
        """Takes the payout-call lease for a withdrawal that has no payout id yet."""
        now = self._now()
        return await self.withdrawals.find_one_and_update(
            {"_id": oid, "status": "processing", "payoutId": None,
             "$or": [{"claimedUntil": None}, {"claimedUntil": {"$lte": now}}]},
            {"$set": {"claimedUntil": now + PAYOUT_LEASE}, "$inc": {"payoutAttempts": 1}},
            return_document=ReturnDocument.AFTER,
        )

    async def _release(self, oid: ObjectId, **fields: Any) -> None:
        await self.withdrawals.update_one({"_id": oid, "status": "processing"},
                                          {"$set": {"claimedUntil": None, "updatedAt": self._now(), **fields}})

    async def _send_payout(self, doc: dict[str, Any]) -> None:
        claimed = await self._claim(doc["_id"])
        if claimed is None:
            return  # another worker is calling RazorpayX for it, or it has a payout already
        attempts = int(claimed.get("payoutAttempts") or 1)
        wid = str(doc["_id"])
        try:
            payout = await self.gateway.create_payout(
                fund_account_id=claimed["fundAccountId"], amount_paise=claimed["amount"] * 100,
                mode="UPI" if claimed.get("accountType") == "vpa" else "IMPS",
                reference_id=f"cfw_{wid}",
                idempotency_key=wid, narration="CoFoundry payout",
            )
        except AppError:
            # Payments switched off (DisabledGateway): nothing was sent; retried later.
            log.warning("payout not sent: payments unavailable; will retry", withdrawalId=wid)
            await self._release(doc["_id"])
            return
        except GatewayError as exc:
            if exc.retryable:
                log.warning("payout call failed; will retry", withdrawalId=wid)
                await self._release(doc["_id"])
                return  # retried by the sweep with the same idempotency key
            if attempts > 1 or claimed.get("needsReview"):
                # An earlier call's outcome was unknown, so RazorpayX may hold a payout for it:
                # a refusal now proves nothing. Never return the Berry on a guess.
                await self._release(doc["_id"], needsReview=True)
                self._count("payouts.needs_review")
                log.error("payout refused after an earlier unknown attempt; needs review",
                          withdrawalId=wid, attempts=attempts)
                await self.audit.record(actor_id=None, action="payout.withdrawal_needs_review",
                                        target_type="withdrawal", target_id=wid,
                                        metadata={"attempts": attempts}, level="warning")
                return
            await self._finish(wid, "failed", reason="The payout was refused. Your Berry is back.")
            return
        now = self._now()
        await self.withdrawals.update_one(
            {"_id": doc["_id"]},
            {"$set": {"payoutId": payout.get("id"), "updatedAt": now, "checkedAt": now,
                      "claimedUntil": None, "needsReview": False}},
        )
        await self._apply_payout_status(wid, payout)

    async def _apply_payout_status(self, withdrawal_id: str, payout: dict[str, Any]) -> None:
        status = payout.get("status")
        if status == "processed":
            await self._finish(withdrawal_id, "processed")
        elif status == "reversed":
            await self._finish(withdrawal_id, "reversed",
                               reason="The bank returned the payout. Your Berry is back.")
        elif status in ("failed", "rejected", "cancelled"):
            await self._finish(withdrawal_id, "failed",
                               reason="The bank did not accept the payout. Your Berry is back.")
        # queued / pending / scheduled / processing: still in flight

    async def _finish(self, withdrawal_id: str, outcome: str, reason: str | None = None,
                      actor_id: str | None = None) -> bool:
        """Settles a withdrawal once. ``reversed`` is also allowed from ``processed``: a bank
        or clearing house can return a payout after it was processed — the Berry then comes
        back from ``system:payouts`` under its own ledger key."""
        allowed = {"processed": ("processing",), "failed": ("processing",),
                   "reversed": ("processing", "processed")}[outcome]
        now = self._now()

        async def work(tx: Tx):
            current = await self.withdrawals.find_one({"_id": ObjectId(withdrawal_id)}, **tx.opt)
            if current is None or current["status"] not in allowed:
                return None
            before = current["status"]
            fields: dict[str, Any] = {"status": outcome, "updatedAt": now, "failureReason": reason,
                                      "claimedUntil": None}
            fields["processedAt" if outcome == "processed" else "settledAt"] = now
            d = await self.withdrawals.find_one_and_update(
                {"_id": ObjectId(withdrawal_id), "status": before}, {"$set": fields},
                return_document=ReturnDocument.AFTER, **tx.opt,
            )
            if d is None:
                return None
            user_id = str(d["userId"])
            if outcome == "processed":
                lines = ((SYSTEM_PAYOUTS_PENDING, -d["amount"]), (SYSTEM_PAYOUTS, d["amount"]))
                kind, key = "withdrawal_settle", f"withdrawal_settle:{withdrawal_id}"
            elif before == "processing":
                lines = ((SYSTEM_PAYOUTS_PENDING, -d["amount"]), (earnings_account(user_id), d["amount"]))
                kind, key = "withdrawal_reversal", f"withdrawal_reversal:{withdrawal_id}"
            else:
                # processed → reversed: the money came back to RazorpayX after the payout.
                lines = ((SYSTEM_PAYOUTS, -d["amount"]), (earnings_account(user_id), d["amount"]))
                kind, key = "withdrawal_reversal", f"withdrawal_returned:{withdrawal_id}"
            await self.ledger.post_in(tx, Posting(key=key, kind=kind, lines=lines,  # type: ignore[arg-type]
                                                  reference_type="withdrawal", reference_id=withdrawal_id,
                                                  actor_user_id=actor_id))
            await self.audit.record(actor_id=actor_id, action=f"payout.withdrawal_{outcome}",
                                    target_type="withdrawal", target_id=withdrawal_id,
                                    metadata={"from": before, "amount": d["amount"]}, tx=tx,
                                    level="info" if outcome == "processed" else "warning")
            return d

        d = await self.runner.run(work)
        if d is None:
            return False
        self._count(f"payouts.{outcome}")
        if outcome != "processed":
            await self._notify_returned(d)
        return True

    async def _notify_returned(self, d: dict[str, Any]) -> None:
        user = await self.identity.find_user_by_id(str(d["userId"])) if self.identity else None
        if user is None:
            return
        self.email.dispatch(OutgoingEmail(
            to=user.email_lower, subject="Your CoFoundry AI withdrawal was returned",
            text=(f"Hi {user.display_name},\n\nYour withdrawal of {d['amount']} Berry could not be "
                  "paid out, so the Berry is back in your CoFoundry AI wallet. Check your payout "
                  "details before withdrawing again."),
            kind="payout_notice",
        ))

    def _unverified(self, what: str, **fields: Any) -> None:
        log.critical(f"webhook {what} could not be verified with RazorpayX; nothing changed", **fields)
        self._count(f"security.webhook_{what}_unverified")

    async def _fetch_verified(self, fetch, ident: Any, what: str) -> dict[str, Any] | None:
        """What RazorpayX reports about an object a webhook announced. None when RazorpayX does
        not know it (400/404: forged); other failures raise so RazorpayX redelivers the event."""
        if not isinstance(ident, str) or not ident:
            self._unverified(what)
            return None
        try:
            return await fetch(ident)
        except GatewayError as exc:
            if exc.status in (400, 404):
                self._unverified(what, status=exc.status)
                return None
            log.warning(f"webhook {what} lookup failed; RazorpayX will redeliver", error=str(exc)[:200])
            raise AppError("UPSTREAM_FAILED", "RazorpayX could not be reached. Try again.") from None

    async def _alert_processed_after_failure(self, d: dict[str, Any]) -> None:
        # The Berry was already returned (e.g. an administrator marked it failed), yet
        # RazorpayX paid it out: someone must recover it with an adjustment.
        self._count("payouts.processed_after_failure")
        log.critical("payout processed for a withdrawal already marked failed", withdrawalId=str(d["_id"]))
        await self.audit.record(actor_id=None, action="payout.processed_after_failure",
                                target_type="withdrawal", target_id=str(d["_id"]), level="error")

    async def handle_event(self, name: str, payload: dict[str, Any]) -> str:
        if name.startswith("fund_account.validation"):
            entity = (payload.get("fund_account.validation") or payload.get("fund_account_validation")
                      or {}).get("entity") or {}
            if self.verify_webhooks:
                entity = await self._fetch_verified(self.gateway.fetch_validation, entity.get("id"),
                                                    "validation")
                if entity is None:
                    return "unverified"
            fa = (entity.get("fund_account") or {}).get("id")
            if fa:
                await self._apply_validation(fa, entity)
            return "validation"
        entity = (payload.get("payout") or {}).get("entity") or {}
        d = await self.withdrawals.find_one({"payoutId": entity.get("id")})
        if d is None:
            ref = str(entity.get("reference_id") or "")
            if ref.startswith("cfw_"):
                try:
                    d = await self.withdrawals.find_one({"_id": ObjectId(ref[4:])})
                except Exception:  # noqa: BLE001
                    d = None
        if d is None:
            return "unknown_payout"
        if self.verify_webhooks:
            return await self._verified_payout_event(name, d, entity)
        if entity.get("id") and not d.get("payoutId"):
            # The webhook beat the create-payout response: remember the payout id now.
            await self.withdrawals.update_one({"_id": d["_id"], "payoutId": None},
                                              {"$set": {"payoutId": entity["id"]}})
        if name == "payout.processed":
            if d["status"] == "failed":
                await self._alert_processed_after_failure(d)
            await self._finish(str(d["_id"]), "processed")
        elif name == "payout.reversed":
            # Also after "processed": the bank or clearing house returned the money.
            await self._finish(str(d["_id"]), "reversed",
                               reason="The bank did not accept the payout. Your Berry is back.")
        elif name in ("payout.failed", "payout.rejected", "payout.cancelled"):
            await self._finish(str(d["_id"]), "failed",
                               reason="The bank did not accept the payout. Your Berry is back.")
        return name

    async def _verified_payout_event(self, name: str, d: dict[str, Any], entity: dict[str, Any]) -> str:
        """Test/live: re-fetches the payout and applies the status RazorpayX reports (the same
        path as the lost-webhook poll), whatever the event name claims."""
        wid = str(d["_id"])
        known = d.get("payoutId")
        payout = await self._fetch_verified(self.gateway.fetch_payout, known or entity.get("id"), "payout")
        if payout is None:
            return "unverified"
        if not known:
            # Bind a payout id only to the withdrawal RazorpayX says it belongs to.
            if payout.get("reference_id") != f"cfw_{wid}":
                self._unverified("payout", withdrawalId=wid)
                return "unverified"
            await self.withdrawals.update_one({"_id": d["_id"], "payoutId": None},
                                              {"$set": {"payoutId": payout.get("id") or entity.get("id")}})
        if payout.get("status") == "processed" and d["status"] == "failed":
            await self._alert_processed_after_failure(d)
        await self.withdrawals.update_one({"_id": d["_id"]}, {"$set": {"checkedAt": self._now()}})
        await self._apply_payout_status(wid, payout)
        return name

    async def retry_pending(self) -> int:
        """Sends payouts that never reached RazorpayX (same idempotency key, under the lease)."""
        n = 0
        async for d in self.withdrawals.find({"status": "processing", "payoutId": None,
                                              "needsReview": {"$ne": True}}).limit(50):
            await self._send_payout(d)
            n += 1
        return n

    async def _poll(self, d: dict[str, Any]) -> bool | None:
        """Fetches one payout from RazorpayX and applies its status (lost-webhook recovery).
        True: the withdrawal changed state; False: unchanged; None: RazorpayX unavailable."""
        try:
            payout = await self.gateway.fetch_payout(d["payoutId"])
        except (GatewayError, AppError) as exc:
            self._count("payouts.reconcile_errors")
            log.warning("payout status unavailable", withdrawalId=str(d["_id"]), error=str(exc)[:200])
            return None
        await self.withdrawals.update_one({"_id": d["_id"]}, {"$set": {"checkedAt": self._now()}})
        before = d["status"]
        await self._apply_payout_status(str(d["_id"]), payout)
        fresh = await self.withdrawals.find_one({"_id": d["_id"]}, {"status": 1})
        return bool(fresh and fresh["status"] != before)

    async def settle_in_flight(self, limit: int = 50) -> int:
        """Polls payouts still processing (webhook lost) and recently processed ones (a bank
        may still return them). Returns how many changed state."""
        now = self._now()
        changed = 0
        queries = [
            {"status": "processing", "payoutId": {"$ne": None},
             "$or": [{"checkedAt": None}, {"checkedAt": {"$lt": now - PAYOUT_RECHECK}}]},
            {"status": "processed", "payoutId": {"$ne": None}, "processedAt": {"$gt": now - PROCESSED_WATCH},
             "$or": [{"checkedAt": None}, {"checkedAt": {"$lt": now - PROCESSED_RECHECK}}]},
        ]
        for q in queries:
            async for d in self.withdrawals.find(q).limit(limit):
                if await self._poll(d) is True:
                    changed += 1
        return changed

    async def sweep(self) -> dict[str, int]:
        """Periodic job (every 5 minutes while payments are enabled)."""
        out = {"sent": await self.retry_pending(), "settled": await self.settle_in_flight(),
               "validations": await self.recheck_pending_validations()}
        return out if any(out.values()) else {}

    async def list_withdrawals(self, user_id: str) -> list[dict[str, Any]]:
        return [d async for d in self.withdrawals.find({"userId": ObjectId(user_id)})
                .sort([("createdAt", -1)]).limit(50)]

    # ------------------------------------------------------------------ administrators
    @staticmethod
    def admin_withdrawal_view(d: dict[str, Any]) -> AdminWithdrawalView:
        return AdminWithdrawalView(
            id=str(d["_id"]), amount_berry=d["amount"], status=d["status"], created_at=d["createdAt"],
            updated_at=d["updatedAt"], failure_reason=d.get("failureReason"), user_id=str(d["userId"]),
            account_type=d.get("accountType"), payout_id=d.get("payoutId"), reference_id=f"cfw_{d['_id']}",
            payout_attempts=int(d.get("payoutAttempts") or 0), needs_review=bool(d.get("needsReview")),
            checked_at=d.get("checkedAt"), processed_at=d.get("processedAt"),
        )

    async def admin_list_withdrawals(self, *, status: str | None, needs_review: bool | None,
                                     limit: int) -> list[dict[str, Any]]:
        q: dict[str, Any] = {}
        if status:
            q["status"] = status
        if needs_review is not None:
            q["needsReview"] = True if needs_review else {"$ne": True}
        # Work still in flight: oldest first (most likely stuck); history: newest first.
        order = 1 if status == "processing" else -1
        return [d async for d in self.withdrawals.find(q).sort([("createdAt", order), ("_id", order)])
                .limit(limit)]

    async def get_withdrawal(self, withdrawal_id: str) -> dict[str, Any]:
        """Any withdrawal by id (administration): NOT_FOUND when there is none."""
        d = await self.withdrawals.find_one({"_id": ObjectId(withdrawal_id)})
        if d is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        return d

    async def admin_recheck_withdrawal(self, withdrawal_id: str) -> dict[str, Any]:
        """Re-polls a payout RazorpayX knows, or re-sends one that never reached it (same
        idempotency key, so RazorpayX returns the existing payout if the first call did land)."""
        d = await self.withdrawals.find_one({"_id": ObjectId(withdrawal_id)})
        if d is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        if d["status"] not in ("processing", "processed"):
            raise AppError("INVALID_STATE", "This withdrawal is already settled.")
        if d.get("payoutId"):
            if await self._poll(d) is None:
                raise AppError("UPSTREAM_FAILED", "RazorpayX could not be reached. Try again.")
        elif d["status"] == "processing":
            if not self.payouts_available():
                raise AppError("SERVICE_UNAVAILABLE", "Payouts are not available right now.")
            await self._send_payout(d)
        return await self.withdrawals.find_one({"_id": d["_id"]})  # type: ignore[return-value]

    async def admin_fail_withdrawal(self, admin, withdrawal_id: str) -> dict[str, Any]:
        """After an administrator confirmed in the RazorpayX dashboard (reference ``cfw_<id>``)
        that no payout exists for a withdrawal flagged ``needsReview``: returns the Berry."""
        d = await self.withdrawals.find_one({"_id": ObjectId(withdrawal_id)})
        if d is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        if d["status"] != "processing" or d.get("payoutId") or not d.get("needsReview"):
            raise AppError("INVALID_STATE", "Only a withdrawal flagged for review that never got a "
                                            "payout id can be marked failed.")
        if d.get("claimedUntil") and d["claimedUntil"] > self._now():
            raise AppError("VERSION_CONFLICT", "A payout call for this withdrawal is in progress. Try again shortly.")
        await self._finish(withdrawal_id, "failed", reason="The payout did not go through. Your Berry is back.",
                           actor_id=admin.id)
        return await self.withdrawals.find_one({"_id": d["_id"]})  # type: ignore[return-value]

    async def admin_list_accounts(self, *, status: str | None, limit: int) -> list[dict[str, Any]]:
        q: dict[str, Any] = {"active": True}
        if status:
            q["status"] = status
        return [d async for d in self.accounts.find(q).sort([("createdAt", 1), ("_id", 1)]).limit(limit)]

    async def admin_accounts_of(self, user_id: str) -> list[dict[str, Any]]:
        return [d async for d in self.accounts.find({"userId": ObjectId(user_id)})
                .sort([("createdAt", -1), ("_id", -1)]).limit(20)]

    async def admin_recheck_account(self, user_id: str) -> dict[str, Any]:
        acct = await self.get(user_id)
        if acct is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        if acct["status"] != "pending_verification":
            raise AppError("INVALID_STATE", "These payout details are not waiting for verification.")
        await self._recheck_validation(acct)
        return await self.accounts.find_one({"_id": acct["_id"]})  # type: ignore[return-value]


def new_withdrawal_id() -> str:
    return new_id()
