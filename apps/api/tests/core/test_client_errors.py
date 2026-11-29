"""POST /api/v1/client-errors: browser crash reports (audit M5, contract C5)."""

from __future__ import annotations

import time
import uuid

import pytest
from bson import ObjectId

from cofoundry_api.core.client_errors import scrub_client_text
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from tests.conftest import TEST_ORIGIN, TEST_PASSWORD, FakeClock
from tests.core.logcapture import capture_logs

REPORT = {"kind": "error", "message": "TypeError: x is undefined", "route": "/founder/briefs/:id"}


async def report(client, body, **kw):
    return await client.post("/client-errors", body, csrf=False, **kw)


async def test_signed_out_report_without_csrf_token_is_logged_at_error_and_counted(
        make_app, api_client_factory):
    app, c = make_app()
    client = api_client_factory(app)
    rid = str(uuid.uuid4())
    with capture_logs("cofoundry.web") as logs:
        r = await report(client, {**REPORT, "stack": "TypeError: x\n    at f (/assets/i.js:1:2)",
                                  "buildId": "web-1.4.0+abc123", "lastRequestId": rid},
                         headers={"User-Agent": "Mozilla/5.0 Test"})
    assert r.status_code == 204 and r.content == b""
    assert "set-cookie" not in r.headers  # no session is created for a report
    (line,) = logs.records
    assert line["level"] == "error" and line["component"] == "web"
    assert line["event"] == "web.client_error" and line["kind"] == "error"
    assert line["clientMessage"] == "TypeError: x is undefined"
    assert line["route"] == "/founder/briefs/:id" and line["buildId"] == "web-1.4.0+abc123"
    assert line["lastRequestId"] == rid and line["stack"].startswith("TypeError: x")
    assert line["userAgent"] == "Mozilla/5.0 Test"
    assert c.metrics.events["web.client_error"] == 1
    assert c.metrics.events["web.client_error.error"] == 1


async def test_every_kind_is_accepted(make_app, api_client_factory):
    app, c = make_app()
    client = api_client_factory(app)
    for kind in ("error", "unhandledrejection", "react", "resource"):
        assert (await report(client, {**REPORT, "kind": kind})).status_code == 204
    assert c.metrics.events["web.client_error"] == 4


async def test_the_exact_origin_is_still_required(make_app, api_client_factory):
    app, c = make_app()
    client = api_client_factory(app)
    for origin in (None, "https://evil.example", TEST_ORIGIN + "/"):
        r = await report(client, REPORT, origin=origin)
        assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_INVALID"
    assert c.metrics.events.get("web.client_error", 0) == 0


async def test_json_only_and_at_most_8_kib(make_app, api_client_factory):
    app, _ = make_app()
    client = api_client_factory(app)
    r = await client.send("POST", "/client-errors", raw=(b"kind=error", "text/plain"), csrf=False)
    assert r.status_code == 400
    big = {**REPORT, "stack": "x" * 3_999, "message": "m" * 500}
    assert (await report(client, big)).status_code == 204  # under 8 KiB
    huge = ('{"kind":"error","message":"m","route":"/","stack":"' + "y" * 9_000 + '"}').encode()
    r = await client.send("POST", "/client-errors", raw=(huge, "application/json"), csrf=False)
    assert r.status_code == 413 and r.json()["error"]["code"] == "BODY_TOO_LARGE"


async def test_fields_are_validated(make_app, api_client_factory):
    app, _ = make_app()
    client = api_client_factory(app)
    bad = [
        {**REPORT, "kind": "warning"},
        {**REPORT, "message": "m" * 501},
        {**REPORT, "route": "/" * 201},
        {**REPORT, "stack": "s" * 4_001},
        {**REPORT, "buildId": "b" * 65},
        {**REPORT, "buildId": "has space"},
        {**REPORT, "lastRequestId": "not-a-uuid"},
        {**REPORT, "userEmail": "ada@example.test"},  # unknown field
        {"kind": "error", "message": "no route"},
    ]
    for body in bad:
        r = await report(client, body)
        assert r.status_code == 422, body
        assert r.json()["error"]["code"] == "VALIDATION_FAILED"


async def test_urls_emails_tokens_and_credentials_never_reach_the_log(make_app, api_client_factory):
    app, _ = make_app()
    client = api_client_factory(app)
    token = "Zk3mQ9vT2xR7pL1nB8cW4yH6dJ0sF5gAqWeRtYuI"  # 40 opaque characters
    body = {
        "kind": "unhandledrejection",
        "message": f"fetch https://app.example.com/reset-password?token={token} failed for "
                   "ada@example.test (Bearer abc.def.ghi)",
        "route": "/reset-password?token=abc#frag",
        "stack": f"Error\n    at x (https://app.example.com/assets/a.js?v={token}:1:9)\n"
                 "    at y (/verify-email#token=secret-fragment)",
    }
    with capture_logs("cofoundry.web") as logs:
        assert (await report(client, body)).status_code == 204
    text = logs.text
    for secret in (token, "ada@example.test", "abc.def.ghi", "token=abc", "secret-fragment",
                   "#frag"):
        assert secret not in text, secret
    (line,) = logs.records
    assert line["route"] == "/reset-password"
    assert "https://app.example.com/reset-password failed for [email]" in line["clientMessage"]


async def test_rate_limited_per_ip_and_counted(make_app, api_client_factory):
    limits = default_rate_limits()
    limits.client_errors = RateLimiter("client_errors", 60, 3)
    app, c = make_app(limits=limits)
    page = api_client_factory(app, ip="198.51.100.30")
    codes = [(await report(page, REPORT)).status_code for _ in range(5)]
    assert codes == [204, 204, 204, 429, 429]
    other = api_client_factory(app, ip="198.51.100.31")
    assert (await report(other, REPORT)).status_code == 204
    assert c.metrics.events["web.client_error"] == 4
    assert c.metrics.limiter_refusals["client_errors"] == 2


async def test_a_process_wide_cap_bounds_distributed_floods(make_app, api_client_factory):
    limits = default_rate_limits()
    limits.client_errors_global = RateLimiter("client_errors_global", 60, 2)
    app, _ = make_app(limits=limits)
    codes = [(await report(api_client_factory(app, ip=f"198.51.100.{40 + i}"), REPORT)).status_code
             for i in range(3)]
    assert codes == [204, 204, 429]


async def test_reports_from_a_signed_in_page_carry_the_user_but_do_not_extend_the_session(
        make_app, api_client_factory, create_user):
    clock = FakeClock()
    app, c = make_app(now=clock)
    user = await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    assert (await client.login("ada@example.test", TEST_PASSWORD)).status_code == 200
    session = await c.mongo.db["sessions"].find_one({"userId": ObjectId(user.id)},
                                                    sort=[("_id", -1)])
    before = session["lastSeenAt"]
    clock.advance(minutes=10)
    with capture_logs("cofoundry.web") as logs:
        assert (await report(client, REPORT)).status_code == 204
    assert logs.records[0]["userId"] == user.id
    after = (await c.mongo.db["sessions"].find_one({"_id": session["_id"]}))["lastSeenAt"]
    assert after == before  # a crash report is not user activity
    assert (await client.get("/me")).status_code == 200  # ordinary requests still touch it
    touched = (await c.mongo.db["sessions"].find_one({"_id": session["_id"]}))["lastSeenAt"]
    assert touched > before


# Inputs that made the earlier patterns backtrack quadratically ("/" * 4000 took ~1.6 s ON THE
# EVENT LOOP, so a handful of reports froze every other request), plus the shapes the
# name=value / query / e-mail / opaque-token passes find hardest.
_WORST_CASE_UNITS = ("/", "a", "/a", "//", "?/", "a@", "@a.", "a.", "http:", "://a:", "a='",
                     'a="', "'a': '", "?a=", "x=y&", "a='ab-", "'a='", "&", "=", "f", "0", "ab-",
                     "a/b?c#", "otpauth://", "Bearer ", "mongodb://")


@pytest.mark.parametrize("unit", _WORST_CASE_UNITS)
def test_scrubbing_a_worst_case_stack_is_linear(unit):
    stack = (unit * 4000)[:4000]
    best = min(_timed(scrub_client_text, stack, 4000) for _ in range(3))
    assert best < 0.05, f"{unit!r} * 4000 took {best * 1000:.0f} ms"


def _timed(fn, *args) -> float:
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


def test_linear_patterns_scrub_what_the_old_ones_did():
    cases = {
        "at https://app.example.com/assets/index-3f.js?v=1#L10:20 (x)":
            "at https://app.example.com/assets/index-3f.js (x)",
        "fetch /api/v1/auth/password/reset?token=abc failed": "fetch /api/v1/auth/password/reset failed",
        "see assets/chunk.js?x=1 and //cdn.example/a#frag": "see assets/chunk.js and //cdn.example/a",
        "what? no path here?": "what? no path here?",
        "mail ada.l@example.co.uk, or x@y@z.io": "mail [email], or x@[email]",
        "user@localhost stays": "user@localhost stays",
    }
    for raw, expected in cases.items():
        assert scrub_client_text(raw, 500) == expected, raw
