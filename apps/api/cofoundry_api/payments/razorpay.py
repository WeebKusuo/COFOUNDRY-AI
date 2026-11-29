"""Razorpay gateway client (Payments + RazorpayX), real and mock.

Only the server talks to Razorpay; the browser only runs Razorpay Standard Checkout with the
public key id and an order id we created. Card/UPI/bank credentials are entered into
Razorpay's own frame and never reach CoFoundry; contributor bank details are passed straight
through to RazorpayX (fund accounts) and only the returned ids and masked digits are stored.

Signatures (constant-time HMAC-SHA256, hex):
  checkout callback:  HMAC(key_secret, f"{order_id}|{payment_id}")
  webhooks:           HMAC(webhook_secret, raw request body)   header X-Razorpay-Signature

The mock implements the same interface in memory for tests and local demos
(``RAZORPAY_MODE=mock``, refused in production). It never moves money; signatures are still
real HMACs with the configured secrets so the verification code paths are exercised.

Error classification (``GatewayError``) decides whether money movements are reversed, so it is
deliberately conservative — "outcome unknown" whenever Razorpay may have acted:

* network errors / timeouts, 5xx, 429, 409 (an idempotent request with the same key is still
  being processed), unexpected redirects and unreadable 2xx bodies → ``retryable=True``
  (callers keep the money movement pending and reconcile it, never guess "failed");
* other 4xx → ``retryable=False`` with ``status`` set: Razorpay validated and refused the call.

Every call carries ``X-Request-Id`` (the API request that caused it) so a gateway call can be
matched to our logs; refunds carry ``X-Refund-Idempotency`` and payouts
``X-Payout-Idempotency`` so a retried call never creates a second refund or payout.
"""

from __future__ import annotations

import itertools
import secrets
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ..config import PaymentsConfig
from ..core.crypto import constant_time_equals, hmac_sha256_hex
from ..core.errors import AppError
from ..core.logs import get_logger, outbound_headers

log = get_logger("razorpay")


class GatewayError(Exception):
    """Razorpay rejected or could not process a call. ``message`` is safe to log."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False,
                 code: str | None = None):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.code = code

    @property
    def definite(self) -> bool:
        """Razorpay answered and refused (4xx), or the call was refused locally before anything
        was sent: nothing was created, so our side may be undone."""
        return not self.retryable


def checkout_signature(key_secret: str, order_id: str, payment_id: str) -> str:
    return hmac_sha256_hex(key_secret, f"{order_id}|{payment_id}")


def verify_checkout_signature(key_secret: str, order_id: str, payment_id: str, signature: str) -> bool:
    if not signature or len(signature) > 128:
        return False
    return constant_time_equals(checkout_signature(key_secret, order_id, payment_id), signature)


def verify_webhook_signature(webhook_secret: str, raw_body: bytes, signature: str | None) -> bool:
    if not signature or len(signature) > 128:
        return False
    return constant_time_equals(hmac_sha256_hex(webhook_secret, raw_body), signature)


class Gateway(Protocol):
    key_id: str

    async def create_order(self, *, amount_paise: int, receipt: str, notes: dict[str, str]) -> dict[str, Any]: ...
    async def fetch_payment(self, payment_id: str) -> dict[str, Any]: ...
    async def capture_payment(self, payment_id: str, amount_paise: int) -> dict[str, Any]: ...
    async def fetch_order_payments(self, order_id: str) -> list[dict[str, Any]]: ...
    async def refund_payment(self, payment_id: str, amount_paise: int, receipt: str,
                             notes: dict[str, str]) -> dict[str, Any]: ...
    async def fetch_payment_refunds(self, payment_id: str) -> list[dict[str, Any]]: ...
    async def fetch_dispute(self, dispute_id: str) -> dict[str, Any]: ...
    async def create_contact(self, *, name: str, email: str, reference_id: str) -> dict[str, Any]: ...
    async def create_fund_account(self, *, contact_id: str, details: dict[str, Any]) -> dict[str, Any]: ...
    async def validate_fund_account(self, *, fund_account_id: str, reference: str,
                                    account_type: str = "bank_account") -> dict[str, Any]: ...
    async def fetch_validation(self, validation_id: str) -> dict[str, Any]: ...
    async def create_payout(self, *, fund_account_id: str, amount_paise: int, mode: str,
                            reference_id: str, idempotency_key: str, narration: str) -> dict[str, Any]: ...
    async def fetch_payout(self, payout_id: str) -> dict[str, Any]: ...


def _resource(path: str) -> str:
    """``/v1/payments/pay_x/refund`` → ``payments`` (never the ids, which the log need not see)."""
    parts = [p for p in path.split("?")[0].split("/") if p]
    return parts[1] if len(parts) > 1 else (parts[0] if parts else "")


class RazorpayGateway:
    """HTTP client for the Razorpay REST API (``RAZORPAY_MODE`` test or live)."""

    def __init__(self, config: PaymentsConfig, transport: httpx.AsyncBaseTransport | None = None):
        assert config.key_id and config.key_secret
        self.key_id = config.key_id
        self._config = config
        self._client = httpx.AsyncClient(
            base_url=config.base_url,
            auth=(config.key_id, config.key_secret),
            timeout=httpx.Timeout(15.0, connect=5.0),
            headers={"Accept": "application/json", "User-Agent": "cofoundry-api"},
            transport=transport,
            follow_redirects=False,
        )

    async def _call(self, method: str, path: str, *, json: Any = None,
                    headers: dict[str, str] | None = None) -> dict[str, Any]:
        h = {**outbound_headers(), **(headers or {})}  # X-Request-Id of the current request
        what = f"{method} {_resource(path)}"
        try:
            r = await self._client.request(method, path, json=json, headers=h)
        except httpx.HTTPError as exc:
            log.warning("razorpay call failed: unreachable", call=what, error=type(exc).__name__)
            raise GatewayError(f"razorpay unreachable: {type(exc).__name__}", retryable=True) from None
        if 300 <= r.status_code < 400:
            # Never followed (follow_redirects=False). Razorpay may or may not have acted.
            log.warning("razorpay call failed: unexpected redirect", call=what, status=r.status_code)
            raise GatewayError(f"razorpay {what} redirected: {r.status_code}", status=r.status_code,
                               retryable=True)
        if r.status_code >= 400:
            detail, code = "", None
            try:
                err = r.json().get("error", {}) or {}
                detail = str(err.get("description", ""))[:200]
                code = str(err.get("code"))[:60] if err.get("code") else None
            except (ValueError, AttributeError):
                pass
            retryable = r.status_code >= 500 or r.status_code in (409, 429)
            log.warning("razorpay call failed", call=what, status=r.status_code, code=code,
                        retryable=retryable)
            raise GatewayError(f"razorpay {what} failed: {r.status_code} {detail}".strip(),
                               status=r.status_code, retryable=retryable, code=code)
        try:
            body = r.json()
        except ValueError:
            log.warning("razorpay call failed: unreadable response", call=what, status=r.status_code)
            raise GatewayError(f"razorpay {what} returned an unreadable body", status=r.status_code,
                               retryable=True) from None
        if not isinstance(body, dict):
            raise GatewayError(f"razorpay {what} returned an unexpected body", status=r.status_code,
                               retryable=True)
        return body

    async def create_order(self, *, amount_paise, receipt, notes):
        return await self._call("POST", "/v1/orders", json={
            "amount": amount_paise, "currency": "INR", "receipt": receipt[:40], "notes": notes,
        })

    async def fetch_payment(self, payment_id):
        return await self._call("GET", f"/v1/payments/{payment_id}")

    async def capture_payment(self, payment_id, amount_paise):
        return await self._call("POST", f"/v1/payments/{payment_id}/capture",
                                json={"amount": amount_paise, "currency": "INR"})

    async def fetch_order_payments(self, order_id):
        return (await self._call("GET", f"/v1/orders/{order_id}/payments")).get("items", [])

    async def refund_payment(self, payment_id, amount_paise, receipt, notes, idempotency_key=None):
        # X-Refund-Idempotency (10+ chars): a retried call after a timeout never refunds twice.
        headers = {"X-Refund-Idempotency": idempotency_key} if idempotency_key else None
        return await self._call("POST", f"/v1/payments/{payment_id}/refund",
                                json={"amount": amount_paise, "receipt": receipt[:40], "notes": notes,
                                      "speed": "normal"}, headers=headers)

    async def fetch_payment_refunds(self, payment_id):
        return (await self._call("GET", f"/v1/payments/{payment_id}/refunds")).get("items", [])

    async def fetch_dispute(self, dispute_id):
        """Razorpay Disputes API (``GET /v1/disputes/{id}``). UNVERIFIED with real keys, like
        every other call: only the mock has answered it."""
        return await self._call("GET", f"/v1/disputes/{dispute_id}")

    async def create_contact(self, *, name, email, reference_id):
        return await self._call("POST", "/v1/contacts", json={
            "name": name[:50], "email": email, "type": "vendor", "reference_id": reference_id[:40],
        })

    async def create_fund_account(self, *, contact_id, details):
        return await self._call("POST", "/v1/fund_accounts", json={"contact_id": contact_id, **details})

    async def validate_fund_account(self, *, fund_account_id, reference, account_type="bank_account"):
        """Penny drop (bank account) or VPA check of an existing fund account, in the shape of
        Razorpay's "Validate a Bank Account" page; a VPA validation sends no ₹1 ``amount``. The
        response carries ``results`` (older docs) or ``validation_results`` — callers read both.

        UNVERIFIED for VPAs: Razorpay's "Validate a VPA" page documents another request
        (``source_account_number``, ``validation_type``, an inline ``fund_account``). Account
        validation does not exist in RazorpayX test mode, so neither shape could be tried; check
        with live keys before enabling withdrawals (BERRY_AND_PAYMENTS.md, RUNBOOK §7). A refused
        validation leaves the details unverified, and unverified details are never paid."""
        if not self._config.payout_account_number:
            raise GatewayError("RAZORPAYX_ACCOUNT_NUMBER is not configured")
        body: dict[str, Any] = {
            "account_number": self._config.payout_account_number,
            "fund_account": {"id": fund_account_id},
            "notes": {"reference": reference[:40]},
        }
        if account_type != "vpa":
            body.update(amount=100, currency="INR")
        return await self._call("POST", "/v1/fund_accounts/validations", json=body)

    async def fetch_validation(self, validation_id):
        return await self._call("GET", f"/v1/fund_accounts/validations/{validation_id}")

    async def create_payout(self, *, fund_account_id, amount_paise, mode, reference_id,
                            idempotency_key, narration):
        if not self._config.payout_account_number:
            raise GatewayError("RAZORPAYX_ACCOUNT_NUMBER is not configured")
        return await self._call("POST", "/v1/payouts", json={
            "account_number": self._config.payout_account_number,
            "fund_account_id": fund_account_id, "amount": amount_paise, "currency": "INR",
            "mode": mode, "purpose": "payout", "queue_if_low_balance": True,
            "reference_id": reference_id[:40], "narration": narration[:30],
        }, headers={"X-Payout-Idempotency": idempotency_key})

    async def fetch_payout(self, payout_id):
        return await self._call("GET", f"/v1/payouts/{payout_id}")

    async def aclose(self) -> None:
        await self._client.aclose()


@dataclass
class MockGateway:
    """In-memory Razorpay double. ``simulate_payment`` plays the customer completing Checkout."""

    config: PaymentsConfig
    key_id: str = "rzp_test_mock"
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    payments: dict[str, dict[str, Any]] = field(default_factory=dict)
    refunds: dict[str, dict[str, Any]] = field(default_factory=dict)
    contacts: dict[str, dict[str, Any]] = field(default_factory=dict)
    fund_accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    payouts: dict[str, dict[str, Any]] = field(default_factory=dict)
    validations: dict[str, dict[str, Any]] = field(default_factory=dict)
    disputes: dict[str, dict[str, Any]] = field(default_factory=dict)
    fail_next: str | None = None
    #: Knobs for tests: the status new refunds / validations / payouts start in.
    refund_status: str = "processed"
    validation_status: str = "completed"
    validation_account_status: str = "active"
    payout_status: str = "processing"
    _seq: Any = field(default_factory=lambda: itertools.count(1))

    def __post_init__(self):
        self.key_id = self.config.key_id or "rzp_test_mock"

    def _id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._seq):06d}{secrets.token_hex(4)}"

    def _maybe_fail(self, op: str) -> None:
        if self.fail_next == op:
            self.fail_next = None
            raise GatewayError(f"mock {op} failed", status=502, retryable=True)

    async def create_order(self, *, amount_paise, receipt, notes):
        self._maybe_fail("create_order")
        oid = self._id("order")
        self.orders[oid] = {"id": oid, "amount": amount_paise, "currency": "INR", "receipt": receipt,
                            "notes": notes, "status": "created"}
        return dict(self.orders[oid])

    def simulate_payment(self, order_id: str, *, status: str = "captured",
                         amount_paise: int | None = None) -> dict[str, str]:
        """Returns the Checkout success payload a browser would post back."""
        order = self.orders[order_id]
        pid = self._id("pay")
        self.payments[pid] = {"id": pid, "order_id": order_id, "status": status,
                              "amount": amount_paise if amount_paise is not None else order["amount"],
                              "currency": "INR", "method": "upi", "captured": status == "captured"}
        if status == "captured":
            order["status"] = "paid"
        return {"razorpayOrderId": order_id, "razorpayPaymentId": pid,
                "razorpaySignature": checkout_signature(self.config.key_secret or "", order_id, pid)}

    async def fetch_payment(self, payment_id):
        self._maybe_fail("fetch_payment")
        if payment_id not in self.payments:
            raise GatewayError("mock payment not found", status=404)
        return dict(self.payments[payment_id])

    async def capture_payment(self, payment_id, amount_paise):
        p = self.payments[payment_id]
        if p["status"] != "authorized" or p["amount"] != amount_paise:
            raise GatewayError("mock capture refused", status=400)
        p.update(status="captured", captured=True)
        self.orders[p["order_id"]]["status"] = "paid"
        return dict(p)

    async def fetch_order_payments(self, order_id):
        self._maybe_fail("fetch_order_payments")
        return [dict(p) for p in self.payments.values() if p["order_id"] == order_id]

    async def refund_payment(self, payment_id, amount_paise, receipt, notes, idempotency_key=None):
        self._maybe_fail("refund")
        if idempotency_key:
            for r in self.refunds.values():
                if r.get("idempotency_key") == idempotency_key:
                    return dict(r)  # X-Refund-Idempotency: the same refund, never a second one
        if self.fail_next == "refund_timeout":
            # The refund IS created at Razorpay but the response never arrives.
            self.fail_next = None
            rid = self._id("rfnd")
            self.refunds[rid] = {"id": rid, "payment_id": payment_id, "amount": amount_paise,
                                 "status": self.refund_status, "receipt": receipt,
                                 "idempotency_key": idempotency_key}
            raise GatewayError("mock refund timed out", retryable=True)
        if self.fail_next == "refund_rejected":
            self.fail_next = None
            raise GatewayError("mock refund rejected", status=400)
        rid = self._id("rfnd")
        self.refunds[rid] = {"id": rid, "payment_id": payment_id, "amount": amount_paise,
                             "status": self.refund_status, "receipt": receipt,
                             "idempotency_key": idempotency_key}
        return dict(self.refunds[rid])

    async def fetch_payment_refunds(self, payment_id):
        self._maybe_fail("fetch_refunds")
        return [dict(r) for r in self.refunds.values() if r["payment_id"] == payment_id]

    def simulate_refund(self, payment_id: str, *, status: str = "processed",
                        amount_paise: int | None = None) -> dict[str, Any]:
        """Plays a refund made outside CoFoundry (the Razorpay dashboard)."""
        rid = self._id("rfnd")
        amount = amount_paise if amount_paise is not None else self.payments[payment_id]["amount"]
        self.refunds[rid] = {"id": rid, "payment_id": payment_id, "amount": amount,
                             "status": status, "receipt": None, "idempotency_key": None}
        return dict(self.refunds[rid])

    def simulate_dispute(self, payment_id: str, *, status: str = "open",
                         amount_paise: int | None = None) -> dict[str, Any]:
        """Plays the card network opening a dispute (chargeback) on a payment."""
        did = self._id("disp")
        amount = amount_paise if amount_paise is not None else self.payments[payment_id]["amount"]
        self.disputes[did] = {"id": did, "entity": "dispute", "payment_id": payment_id,
                              "amount": amount, "currency": "INR", "amount_deducted": 0,
                              "status": status, "phase": "chargeback"}
        return dict(self.disputes[did])

    async def fetch_dispute(self, dispute_id):
        self._maybe_fail("fetch_dispute")
        if dispute_id not in self.disputes:
            raise GatewayError("mock dispute not found", status=404)
        return dict(self.disputes[dispute_id])

    async def create_contact(self, *, name, email, reference_id):
        cid = self._id("cont")
        self.contacts[cid] = {"id": cid, "name": name, "reference_id": reference_id}
        return dict(self.contacts[cid])

    async def create_fund_account(self, *, contact_id, details):
        self._maybe_fail("fund_account")
        fid = self._id("fa")
        acct = {"id": fid, "contact_id": contact_id, "account_type": details["account_type"]}
        if details["account_type"] == "bank_account":
            num = details["bank_account"]["account_number"]
            acct["bank_account"] = {"ifsc": details["bank_account"]["ifsc"],
                                    "name": details["bank_account"]["name"],
                                    "account_number": "X" * (len(num) - 4) + num[-4:]}
        else:
            acct["vpa"] = {"address": details["vpa"]["address"]}
        self.fund_accounts[fid] = acct
        return dict(acct)

    async def validate_fund_account(self, *, fund_account_id, reference, account_type="bank_account"):
        self._maybe_fail("validate")
        vid = self._id("fav")
        done = self.validation_status in ("completed", "failed")
        self.validations[vid] = {
            "id": vid, "entity": "fund_account.validation", "status": self.validation_status,
            "fund_account": {"id": fund_account_id, "account_type": account_type},
            "results": {"account_status": self.validation_account_status if done else None,
                        "registered_name": "MOCK ACCOUNT HOLDER" if done else None},
        }
        return dict(self.validations[vid])

    async def fetch_validation(self, validation_id):
        self._maybe_fail("fetch_validation")
        if validation_id not in self.validations:
            raise GatewayError("mock validation not found", status=404)
        return dict(self.validations[validation_id])

    async def create_payout(self, *, fund_account_id, amount_paise, mode, reference_id,
                            idempotency_key, narration):
        self._maybe_fail("payout")
        for p in self.payouts.values():
            if p["idempotency_key"] == idempotency_key:
                return dict(p)
        if self.fail_next == "payout_timeout":
            # The payout IS created at RazorpayX but the response never arrives.
            self.fail_next = None
            pid = self._id("pout")
            self.payouts[pid] = {"id": pid, "status": self.payout_status, "amount": amount_paise,
                                 "reference_id": reference_id, "idempotency_key": idempotency_key}
            raise GatewayError("mock payout timed out", retryable=True)
        if self.fail_next == "payout_rejected":
            self.fail_next = None
            raise GatewayError("mock payout rejected", status=400)
        pid = self._id("pout")
        self.payouts[pid] = {"id": pid, "status": self.payout_status, "amount": amount_paise,
                             "reference_id": reference_id, "idempotency_key": idempotency_key}
        return dict(self.payouts[pid])

    async def fetch_payout(self, payout_id):
        self._maybe_fail("fetch_payout")
        if payout_id not in self.payouts:
            raise GatewayError("mock payout not found", status=404)
        return dict(self.payouts[payout_id])

    async def aclose(self) -> None:
        return None


class DisabledGateway:
    key_id = ""

    def __getattr__(self, name: str):
        async def refuse(*_a, **_k):
            raise AppError("SERVICE_UNAVAILABLE", "Payments are not available right now.")

        return refuse


def build_gateway(config: PaymentsConfig) -> Any:
    if config.mode in ("test", "live"):
        return RazorpayGateway(config)
    if config.mode == "mock":
        return MockGateway(config)
    return DisabledGateway()
