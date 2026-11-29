"""HTTP foundation: envelope, security headers, mutation guards, validation, rate limits.
Ports apps/server/test/app.test.ts and rate-limits.test.ts."""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import Field

from cofoundry_api.core.errors import AppError
from cofoundry_api.core.models import StrictInput
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from cofoundry_api.core.respond import send_data

echo_router = APIRouter()


class EchoBody(StrictInput):
    name: str = Field(min_length=2)
    age: int = Field(ge=0)


@echo_router.post("/__test/echo")
async def echo(request: Request, body: EchoBody):
    return send_data(request, body)


@echo_router.get("/__test/app-error")
async def app_error():
    raise AppError("INVALID_STATE", "Not now.")


@echo_router.get("/__test/boom")
async def boom():
    raise RuntimeError("secret internal detail at /srv/x.py")


def app_with_test_routes(make_app, **kw):
    overrides = kw.pop("overrides", {})
    overrides["extra_routers"] = [echo_router]
    return make_app(overrides=overrides, **kw)


async def signed_in(make_app, api_client_factory, create_user, **kw):
    app, c = app_with_test_routes(make_app, **kw)
    await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    r = await client.login("ada@example.test")
    assert r.status_code == 200, r.text
    return client, c


async def test_health_ignores_client_request_ids(client):
    r = await client.get("/health", headers={"X-Request-Id": "attacker-chosen"})
    assert r.json()["requestId"] != "attacker-chosen"


async def test_health_reveals_no_internals(client):
    r = await client.get("/health")
    assert r.json() == {"data": {"status": "ok"}, "requestId": r.json()["requestId"]}
    assert "server" not in {k.lower() for k in r.headers} or "uvicorn" not in r.headers.get("server", "")


async def test_csp_is_strict_and_hsts_only_in_production(client, make_app, settings_factory,
                                                         api_client_factory):
    r = await client.get("/health")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "unsafe-eval" not in csp
    assert "object-src 'none'" in csp
    assert "strict-transport-security" not in r.headers
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "access-control-allow-origin" not in r.headers  # same-origin API, no CORS


async def test_unknown_route_404_once_signed_in(make_app, api_client_factory, create_user):
    client, _ = await signed_in(make_app, api_client_factory, create_user)
    r = await client.get("/does-not-exist")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    r = await client.http.get("/api/v2/whatever")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


async def test_app_error_and_hidden_internals(make_app, api_client_factory, create_user):
    client, _ = await signed_in(make_app, api_client_factory, create_user)
    r = await client.get("/__test/app-error")
    assert r.status_code == 409 and r.json()["error"] == {"code": "INVALID_STATE", "message": "Not now."}
    r = await client.get("/__test/boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secret" not in r.text and "srv" not in r.text


async def test_mutation_guards(make_app, api_client_factory, create_user):
    client, _ = await signed_in(make_app, api_client_factory, create_user)
    ok = {"name": "Ada", "age": 3}
    r = await client.post("/__test/echo", ok, origin=None)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_INVALID"
    r = await client.post("/__test/echo", ok, origin="https://evil.example")
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_INVALID"
    r = await client.post("/__test/echo", ok, csrf=False)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_INVALID"
    r = await client.post("/__test/echo", ok, headers={"X-CSRF-Token": "forged"}, csrf=False)
    assert r.status_code == 403
    r = await client.post("/__test/echo", ok)
    assert r.status_code == 200 and r.json()["data"] == ok

    r = await client.send("POST", "/__test/echo", raw=(b"--x\r\n", "multipart/form-data; boundary=x"))
    assert r.status_code == 400 and "uploads" in r.json()["error"]["message"]
    r = await client.send("POST", "/__test/echo", raw=(b"name=x", "application/x-www-form-urlencoded"))
    assert r.status_code == 400 and "JSON" in r.json()["error"]["message"]
    r = await client.send("POST", "/__test/echo", raw=(b"{not json", "application/json"))
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_REQUEST"
    big = b'{"name":"' + b"x" * (129 * 1024) + b'","age":1}'
    r = await client.send("POST", "/__test/echo", raw=(big, "application/json"))
    assert r.status_code == 413 and r.json()["error"]["code"] == "BODY_TOO_LARGE"


async def test_validation_reports_unknown_and_every_invalid_field(make_app, api_client_factory,
                                                                  create_user):
    client, _ = await signed_in(make_app, api_client_factory, create_user)
    r = await client.post("/__test/echo", {"name": "Ada", "age": 1, "isAdmin": True})
    assert r.status_code == 422
    assert r.json()["error"]["fieldErrors"] == {"body.isAdmin": ["Unknown field."]}
    r = await client.post("/__test/echo", {"name": "A", "age": -1})
    fe = r.json()["error"]["fieldErrors"]
    assert set(fe) == {"body.name", "body.age"}


async def test_general_rate_limit_per_session_with_retry_after(make_app, api_client_factory,
                                                               create_user):
    limits = default_rate_limits()
    limits.general = RateLimiter("general", 60, 3)
    app, c = app_with_test_routes(make_app, limits=limits)
    await create_user("ada@example.test", ["founder"], container_override=c)
    await create_user("bob@example.test", ["founder"], container_override=c)
    a, b = api_client_factory(app), api_client_factory(app)
    await a.login("ada@example.test")
    await b.login("bob@example.test")
    limits.general.reset()
    for _ in range(3):
        assert (await a.get("/me")).status_code == 200
    r = await a.get("/me")
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r.headers["retry-after"]) >= 1
    # health is never limited; another session from the same IP is unaffected
    assert (await a.get("/health")).status_code == 200
    assert (await b.get("/me")).status_code == 200


async def test_csrf_bootstrap_limited_to_30_per_minute(client):
    for _ in range(30):
        assert (await client.http.get("/api/v1/auth/csrf")).status_code == 200
    r = await client.http.get("/api/v1/auth/csrf")
    assert r.status_code == 429


async def test_openapi_docs_are_served_outside_production(client):
    r = await client.http.get("/api/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    assert "/api/v1/auth/login" in paths
