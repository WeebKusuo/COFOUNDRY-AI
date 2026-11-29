"""The real Razorpay HTTP client (``RazorpayGateway``) against ``httpx.MockTransport``: request
shapes, authentication and idempotency headers, response parsing and — most importantly — the
error classification that decides whether a refund or payout is reversed."""

from __future__ import annotations

import base64
import dataclasses
import json

import httpx
import pytest

from cofoundry_api.core.logs import request_id_var
from cofoundry_api.payments.razorpay import GatewayError, RazorpayGateway
from tests.payments.test_berry import founder_client, pay, topup

ACCOUNT = "7878780080316316"


@pytest.fixture
def config(settings_factory):
    s = settings_factory(RAZORPAY_MODE="test", RAZORPAYX_ACCOUNT_NUMBER=ACCOUNT)
    return s.payments


class Recorder:
    """Answers like Razorpay and records every request."""

    def __init__(self, reply=None):
        self.requests: list[httpx.Request] = []
        self.reply = reply or (lambda req: httpx.Response(200, json={"id": "x", "items": []}))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.reply(request)

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content or b"{}")


def gateway(config, rec: Recorder) -> RazorpayGateway:
    return RazorpayGateway(config, transport=httpx.MockTransport(rec))


async def test_client_never_follows_redirects_and_authenticates(config):
    rec = Recorder()
    gw = gateway(config, rec)
    assert gw._client.follow_redirects is False
    await gw.fetch_payment("pay_ABCDEFGHIJKLMN")
    req = rec.last
    assert req.method == "GET" and req.url.path == "/v1/payments/pay_ABCDEFGHIJKLMN"
    assert str(req.url).startswith("https://api.razorpay.com/")
    token = base64.b64encode(f"{config.key_id}:{config.key_secret}".encode()).decode()
    assert req.headers["authorization"] == f"Basic {token}"
    assert req.headers["accept"] == "application/json"
    await gw.aclose()


async def test_orders_capture_and_payment_listing_shapes(config):
    rec = Recorder(lambda req: httpx.Response(200, json={"id": "order_1", "amount": 50000,
                                                         "items": [{"id": "pay_1"}]}))
    gw = gateway(config, rec)
    out = await gw.create_order(amount_paise=50000, receipt="cf_" + "a" * 60, notes={"orderId": "o"})
    assert out["id"] == "order_1"
    assert (rec.last.method, rec.last.url.path) == ("POST", "/v1/orders")
    assert rec.body() == {"amount": 50000, "currency": "INR", "receipt": ("cf_" + "a" * 60)[:40],
                          "notes": {"orderId": "o"}}
    await gw.capture_payment("pay_1", 50000)
    assert (rec.last.method, rec.last.url.path) == ("POST", "/v1/payments/pay_1/capture")
    assert rec.body() == {"amount": 50000, "currency": "INR"}
    assert await gw.fetch_order_payments("order_1") == [{"id": "pay_1"}]
    assert rec.last.url.path == "/v1/orders/order_1/payments"
    await gw.aclose()


async def test_refund_sends_receipt_speed_and_idempotency_key(config):
    rec = Recorder(lambda req: httpx.Response(200, json={"id": "rfnd_1", "status": "processed",
                                                         "items": [{"id": "rfnd_1"}]}))
    gw = gateway(config, rec)
    await gw.refund_payment("pay_1", 40000, "cfr_abcdefabcdef_1", {"orderId": "o", "attempt": "1"},
                            idempotency_key="cfr_abcdefabcdef_1")
    req = rec.last
    assert (req.method, req.url.path) == ("POST", "/v1/payments/pay_1/refund")
    assert rec.body() == {"amount": 40000, "receipt": "cfr_abcdefabcdef_1",
                          "notes": {"orderId": "o", "attempt": "1"}, "speed": "normal"}
    assert req.headers["x-refund-idempotency"] == "cfr_abcdefabcdef_1"
    assert await gw.fetch_payment_refunds("pay_1") == [{"id": "rfnd_1"}]
    assert rec.last.url.path == "/v1/payments/pay_1/refunds"
    await gw.aclose()


async def test_contacts_fund_accounts_and_validation_shapes(config):
    rec = Recorder(lambda req: httpx.Response(200, json={"id": "fav_1", "status": "created"}))
    gw = gateway(config, rec)
    await gw.create_contact(name="K" * 80, email="k@example.test", reference_id="cf_" + "1" * 50)
    assert rec.last.url.path == "/v1/contacts"
    assert rec.body() == {"name": "K" * 50, "email": "k@example.test", "type": "vendor",
                          "reference_id": ("cf_" + "1" * 50)[:40]}
    details = {"account_type": "vpa", "vpa": {"address": "kabir@okbank"}}
    await gw.create_fund_account(contact_id="cont_1", details=details)
    assert rec.last.url.path == "/v1/fund_accounts"
    assert rec.body() == {"contact_id": "cont_1", **details}

    await gw.validate_fund_account(fund_account_id="fa_1", reference="r" * 60)
    assert (rec.last.method, rec.last.url.path) == ("POST", "/v1/fund_accounts/validations")
    assert rec.body() == {"account_number": ACCOUNT, "fund_account": {"id": "fa_1"}, "amount": 100,
                          "currency": "INR", "notes": {"reference": "r" * 40}}
    # A VPA validation is not a penny drop: no amount/currency (the bank-account shape is refused).
    await gw.validate_fund_account(fund_account_id="fa_2", reference="ref", account_type="vpa")
    assert rec.body() == {"account_number": ACCOUNT, "fund_account": {"id": "fa_2"},
                          "notes": {"reference": "ref"}}
    await gw.fetch_validation("fav_1")
    assert (rec.last.method, rec.last.url.path) == ("GET", "/v1/fund_accounts/validations/fav_1")
    await gw.aclose()


async def test_payout_shape_and_idempotency_header(config):
    rec = Recorder(lambda req: httpx.Response(200, json={"id": "pout_1", "status": "processing"}))
    gw = gateway(config, rec)
    await gw.create_payout(fund_account_id="fa_1", amount_paise=60000, mode="UPI",
                           reference_id="cfw_" + "b" * 24, idempotency_key="b" * 24,
                           narration="CoFoundry payout to a contributor")
    req = rec.last
    assert (req.method, req.url.path) == ("POST", "/v1/payouts")
    assert req.headers["x-payout-idempotency"] == "b" * 24
    assert rec.body() == {"account_number": ACCOUNT, "fund_account_id": "fa_1", "amount": 60000,
                          "currency": "INR", "mode": "UPI", "purpose": "payout",
                          "queue_if_low_balance": True, "reference_id": "cfw_" + "b" * 24,
                          "narration": "CoFoundry payout to a contributor"[:30]}
    await gw.fetch_payout("pout_1")
    assert (rec.last.method, rec.last.url.path) == ("GET", "/v1/payouts/pout_1")
    await gw.aclose()


async def test_payouts_and_validations_need_the_source_account(config):
    gw = gateway(dataclasses.replace(config, payout_account_number=None), Recorder())
    for call in (gw.create_payout(fund_account_id="fa", amount_paise=1, mode="UPI", reference_id="r",
                                  idempotency_key="k" * 10, narration="n"),
                 gw.validate_fund_account(fund_account_id="fa", reference="r")):
        with pytest.raises(GatewayError) as err:
            await call
        assert err.value.definite and not err.value.retryable
    await gw.aclose()


async def test_request_id_is_forwarded(config):
    rec = Recorder()
    gw = gateway(config, rec)
    token = request_id_var.set("rid-123")
    try:
        await gw.fetch_payout("pout_1")
    finally:
        request_id_var.reset(token)
    assert rec.last.headers["x-request-id"] == "rid-123"
    await gw.fetch_payout("pout_1")
    assert "x-request-id" not in rec.last.headers
    token = request_id_var.set("not a safe id; x=1")  # never forwarded verbatim
    try:
        await gw.fetch_payout("pout_1")
    finally:
        request_id_var.reset(token)
    assert "x-request-id" not in rec.last.headers
    await gw.aclose()


@pytest.mark.parametrize(("reply", "retryable", "status"), [
    (httpx.ConnectError("refused"), True, None),
    (httpx.ReadTimeout("slow"), True, None),
    (httpx.Response(500, json={"error": {"code": "SERVER_ERROR"}}), True, 500),
    (httpx.Response(502, text="bad gateway"), True, 502),
    (httpx.Response(429, json={"error": {"description": "Too many requests"}}), True, 429),
    # The same idempotency key is still being processed: the outcome is NOT known.
    (httpx.Response(409, json={"error": {"code": "BAD_REQUEST_ERROR"}}), True, 409),
    (httpx.Response(302, headers={"location": "https://elsewhere.example/"}), True, 302),
    (httpx.Response(200, text="<html>not json</html>"), True, 200),
    (httpx.Response(400, json={"error": {"code": "BAD_REQUEST_ERROR",
                                         "description": "The amount is invalid"}}), False, 400),
    (httpx.Response(401, json={"error": {"code": "BAD_REQUEST_ERROR"}}), False, 401),
    (httpx.Response(404, json={"error": {"code": "BAD_REQUEST_ERROR"}}), False, 404),
])
async def test_error_classification(config, reply, retryable, status):
    def handler(request):
        if isinstance(reply, Exception):
            raise reply
        return reply

    rec = Recorder(handler)
    gw = gateway(config, rec)
    with pytest.raises(GatewayError) as err:
        await gw.refund_payment("pay_1", 100, "cfr_x_1", {}, idempotency_key="cfr_abcdef_1")
    assert err.value.retryable is retryable
    assert err.value.status == status
    assert err.value.definite is (not retryable)
    assert len(rec.requests) == 1  # a redirect is never followed
    if status == 400:
        assert err.value.code == "BAD_REQUEST_ERROR" and "amount is invalid" in str(err.value)
    assert "pay_1" not in str(err.value)  # ids stay out of the message
    await gw.aclose()


async def test_real_client_timeout_keeps_refund_pending_and_berry_debited(
        make_app, api_client_factory, create_user, config):
    """End to end with the real client's classification: a refund call that times out must
    never be treated as refused (that would restore Berry although Razorpay refunded)."""
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user)
    a = await topup(client, c, 400)
    await pay(client, c, a)

    def timeout(request):
        raise httpx.ReadTimeout("refund response lost")

    real = gateway(config, Recorder(timeout))
    c.payment_gateway.refund_payment = real.refund_payment  # the rest stays the mock
    r = await client.post(f"/payments/orders/{a['orderId']}/refund", {})
    assert r.status_code == 200 and r.json()["data"]["status"] == "refund_pending"
    assert (await client.get("/wallet")).json()["data"]["funds"] == 0
    await real.aclose()

    # A definite 4xx refusal from the real client restores the Berry.
    b = await topup(client, c, 300)
    await pay(client, c, b)
    real = gateway(config, Recorder(lambda req: httpx.Response(
        400, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "refused"}})))
    c.payment_gateway.refund_payment = real.refund_payment
    r = await client.post(f"/payments/orders/{b['orderId']}/refund", {})
    assert r.status_code == 502
    assert (await client.get("/wallet")).json()["data"]["funds"] == 300
    assert (await c.ledger.verify_integrity())["ok"]
    await real.aclose()
