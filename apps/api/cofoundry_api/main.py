"""Application factory and process entry point (port of apps/server/src/index.ts + app.ts).

``python -m cofoundry_api`` (or ``uvicorn`` via ``serve()``) fails fast when configuration is
invalid, MongoDB is unreachable or — in production — transactions cannot run or migrations
are pending. Two listeners: the public app on PORT and a loopback-only readiness/metrics app
on INTERNAL_PORT. OpenAPI docs: Swagger UI at /api/docs and the document at /api/openapi.json
(``settings.api_docs``: on outside production, off in production unless API_DOCS=true).
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import ConfigError, Settings, describe_settings, load_settings
from .container import Container
from .core.client_errors import router as client_errors_router
from .core.errors import AppError
from .core.http import API_PREFIX, WEBHOOK_PREFIX, ApiGuardMiddleware, count_refusal
from .core.logs import configure_logging, get_logger, scrub_error_event
from .core.openapi import install_api_docs, install_openapi
from .core.respond import request_id_of, send_error
from .core.validation import errors_to_field_errors, is_json_decode_error
from .db.migrations import migration_status
from .db.mongo import Mongo, check_transaction_support, connect_mongo, ping_database
from .modules import mount_routers

log = get_logger("app")

OPENAPI_URL = "/api/openapi.json"
DOCS_URL = "/api/docs"


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        if exc.status >= 500:
            log.error("request failed", errorCode=exc.code)
        count_refusal(request.app.state.container.metrics, exc)
        return send_error(request_id_of(request), exc.code, exc.message, exc.field_errors,
                          exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errs = exc.errors()
        if is_json_decode_error(errs):
            return send_error(request_id_of(request), "BAD_REQUEST",
                              "The request body is not valid JSON.")
        return send_error(request_id_of(request), "VALIDATION_FAILED", "Some fields are invalid.",
                          errors_to_field_errors(errs))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        rid = request_id_of(request)
        if exc.status_code == 413:
            return send_error(rid, "BODY_TOO_LARGE", "The request body is too large.")
        if exc.status_code in (404, 405):
            if request.url.path.startswith("/api/"):
                return send_error(rid, "NOT_FOUND", "The requested resource was not found.")
            return PlainTextResponse("Not found", 404)
        if exc.status_code == 400:
            return send_error(rid, "BAD_REQUEST", "The request body could not be read.")
        return send_error(rid, "INTERNAL_ERROR", "Something went wrong on our side. Try again.")


def _is_source_map(path: Path) -> bool:
    # Hidden source maps (vite `sourcemap: 'hidden'`) are for error tracking uploads only:
    # they contain the original source and are never served.
    return path.suffix.lower() == ".map"


def _mount_web(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if not index.exists():
        # Production refuses to start without the build (config); this is development only.
        log.warning("web build not found; SPA is not served", webDistDir=str(dist))
        return
    shell = index.read_text("utf-8")
    root = dist.resolve()
    assets = (dist / "assets").resolve()

    @app.get("/assets/{path:path}", include_in_schema=False)
    async def asset(path: str):
        target = (assets / path).resolve()
        if not target.is_relative_to(assets) or not target.is_file() or _is_source_map(target):
            return PlainTextResponse("Not found", 404)
        return FileResponse(target, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(request: Request, path: str):
        if path == "api" or path.startswith("api/"):
            return send_error(request_id_of(request), "NOT_FOUND",
                              "The requested resource was not found.")
        candidate = (dist / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            if _is_source_map(candidate):
                return PlainTextResponse("Not found", 404)
            return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
        if "text/html" not in request.headers.get("accept", "text/html") and "*/*" not in \
                request.headers.get("accept", ""):
            return PlainTextResponse("Not found", 404)
        nonce = request.scope["state"]["csp_nonce"]
        html = re.sub(r"<head(\s[^>]*)?>",
                      lambda m: f'{m.group(0)}<meta name="csp-nonce" nonce="{nonce}" />',
                      shell, count=1, flags=re.I)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


API_DESCRIPTION = """\
Same-origin browser API of CoFoundry AI (served under `/api/v1`; webhooks under `/api/webhooks`).

* **Envelopes.** Success: `{data, requestId}`; lists: `{data: [...], nextCursor, requestId}`;
  errors: `{error: {code, message, fieldErrors?}, requestId}` (`ErrorEnvelope`) for every error
  status. `requestId` equals the `X-Request-Id` response header (client-sent ids are ignored).
* **Session.** An HttpOnly cookie (`__Host-cofoundry`) set by sign-in and by `GET /auth/csrf`.
  Only operations marked `security: []` work signed out (401 `UNAUTHENTICATED` otherwise).
* **Mutations** (POST/PUT/PATCH/DELETE) need the exact `Origin` of the app and the session's
  `X-CSRF-Token` (403 `CSRF_INVALID`); creates and state transitions also need an
  `Idempotency-Key` UUID (400 without, 409 `IDEMPOTENCY_CONFLICT` when reused with another body).
* **Bodies** are JSON only (128 KiB; multipart is refused) except the documented raw uploads.
  Unknown fields are refused (422 `VALIDATION_FAILED` with `fieldErrors`).
* **Rate limits** answer 429 `RATE_LIMITED` with `Retry-After`.
"""


def create_app(container: Container) -> FastAPI:
    settings = container.settings
    docs = settings.api_docs

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if container.overrides.get("background", True):
            container.start_background()
        try:
            yield
        finally:
            await container.stop_background()

    app = FastAPI(
        title="CoFoundry AI API",
        version="0.2.0",
        description=API_DESCRIPTION,
        docs_url=None,  # Swagger UI is served by install_api_docs (CSP-compatible)
        redoc_url=None,
        openapi_url=OPENAPI_URL if docs else None,
        lifespan=lifespan,
    )
    app.state.container = container
    _install_error_handlers(app)
    install_openapi(app)
    if docs:
        install_api_docs(app, openapi_url=OPENAPI_URL, docs_url=DOCS_URL)
    mount_routers(app, API_PREFIX, WEBHOOK_PREFIX)
    app.include_router(client_errors_router, prefix=API_PREFIX)
    # Test-only routes, behind the same guards (must precede the /api catch-all below).
    for extra in container.overrides.get("extra_routers", []):
        app.include_router(extra, prefix=API_PREFIX)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                   include_in_schema=False)
    async def api_not_found(request: Request, rest: str):
        return send_error(request_id_of(request), "NOT_FOUND",
                          "The requested resource was not found.")

    if settings.serve_web:
        _mount_web(app, settings.web_dist_dir)
    app.add_middleware(ApiGuardMiddleware)
    if settings.trust_proxy_hops > 0:
        # Outermost: X-Forwarded-For is gone before anything reads the client address.
        app.add_middleware(TrustedProxyHeaders, networks=settings.trusted_proxy_networks)
    return app


class TrustedProxyHeaders:
    """X-Forwarded-For counts only when the connected peer is a trusted reverse proxy
    (``TRUSTED_PROXY_CIDRS``, default loopback). A client that reaches the listener directly
    is keyed on its own address: with the header left in place it could send a fresh
    ``X-Forwarded-For`` with every request and get a new budget from every per-IP limiter."""

    def __init__(self, app: Any, networks: tuple[Any, ...]):
        self.app = app
        self.networks = networks

    def trusted(self, scope: dict[str, Any]) -> bool:
        peer = (scope.get("client") or (None, 0))[0]
        try:
            ip = ipaddress.ip_address(peer)
        except (TypeError, ValueError):
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip in net for net in self.networks)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket") and not self.trusted(scope):
            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"x-forwarded-for"]
            scope = {**scope, "headers": headers}
        await self.app(scope, receive, send)


def create_internal_app(container: Container) -> FastAPI:
    """Loopback-only readiness and metrics (never exposed through the proxy)."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/ready")
    async def ready(request: Request):
        db = await ping_database(container.mongo)
        if not db["ok"]:
            body = {"status": "not_ready", "checks": {
                "database": db, "transactions": {"ok": False},
                "migrations": {"ok": False, "current": 0, "expected": 0}}}
            return _json(body, 503)
        tx_ok, _ = await check_transaction_support(container.mongo)
        mig = await migration_status(container.mongo)
        ok = tx_ok and bool(mig["upToDate"])
        body = {"status": "ready" if ok else "not_ready", "checks": {
            "database": db, "transactions": {"ok": tx_ok},
            "migrations": {"ok": mig["upToDate"], "current": mig["current"],
                           "expected": mig["expected"]}}}
        return _json(body, 200 if ok else 503)

    @app.get("/metrics")
    async def metrics():
        return PlainTextResponse(container.metrics.render(),
                                 media_type="text/plain; version=0.0.4")

    return app


def _json(data, status: int) -> Response:
    import json

    return Response(json.dumps({"data": data, "requestId": "internal"}), status,
                    media_type="application/json", headers={"Cache-Control": "no-store"})


def sentry_no_frame_locals(sentry_sdk: Any) -> dict[str, Any]:
    """The ``sentry_sdk.init`` option that stops the SDK collecting stack-frame local variables
    (sent by default; they hold request bodies with passwords, outgoing e-mails with reset links,
    TOTP secrets...). sentry-sdk 1.24+/2.x call it ``include_local_variables``; a release that
    replaced it with ``data_collection`` gets that instead (unknown options make init fail, so the
    SDK's own option table decides). ``scrub_error_event`` drops ``vars`` from frames as well."""
    options = getattr(getattr(sentry_sdk, "consts", None), "DEFAULT_OPTIONS", None) or {}
    if "include_local_variables" not in options:
        if "data_collection" in options:
            return {"data_collection": {"stack_frame_variables": False}}
        if "with_locals" in options:  # sentry-sdk < 1.24
            return {"with_locals": False}
    return {"include_local_variables": False}


def _init_sentry(container: Container) -> None:
    dsn = container.settings.sentry_dsn
    if not dsn:
        return
    try:
        import sentry_sdk  # type: ignore[import-not-found]
    except ImportError:
        log.error("SENTRY_DSN is set but sentry-sdk is not installed; error tracking is OFF "
                  "(pip install -r apps/api/requirements-sentry.txt)")
        return

    sentry_sdk.init(
        dsn=dsn, send_default_pii=False, traces_sample_rate=0.0,
        environment=container.settings.env,
        # Masks secrets but keeps stack frames (redact() would truncate them).
        before_send=scrub_error_event,
        before_send_transaction=scrub_error_event,
        **sentry_no_frame_locals(sentry_sdk),
    )
    container._sentry = sentry_sdk
    log.info("error tracking enabled")


def loop_exception_handler(container: Container):
    """asyncio's last resort for exceptions nobody awaited ("Task exception was never
    retrieved", failing callbacks): logged at ERROR, counted and reported like job failures."""

    def handle(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        exc = context.get("exception")
        task = context.get("task") or context.get("future")
        name = task.get_name() if isinstance(task, asyncio.Task) else "asyncio"
        if isinstance(exc, BaseException):
            container.report_job_failure(name, exc)
        else:
            log.error("event loop error", event="job.failed", job=name,
                      detail=str(context.get("message", ""))[:500])
            container.metrics.job_failed(name)

    return handle


async def build_container(settings: Settings) -> Container:
    mongo: Mongo = connect_mongo(settings.mongodb_uri)
    await mongo.db.command("ping")
    log.info("mongodb connected")
    tx_ok, reason = await check_transaction_support(mongo)
    if not tx_ok:
        if settings.is_production:
            raise RuntimeError("MongoDB transactions are unavailable; a replica set is required.")
        log.warning("MongoDB transactions are unavailable; run MongoDB as a replica set. "
                    "Berry ledger and collaboration writes are NOT atomic in this mode.",
                    reason=reason)
    mig = await migration_status(mongo)
    if not mig["upToDate"]:
        if settings.is_production:
            raise RuntimeError(f"Pending migrations {mig['pending']}; run the migrate command.")
        log.warning("pending migrations; run `python -m cofoundry_api.cli migrate`",
                    pending=mig["pending"])
    container = Container(settings, mongo, transactions=tx_ok)
    _init_sentry(container)
    return container


async def serve() -> None:
    import uvicorn

    try:
        settings = load_settings()
    except ConfigError as err:
        sys.stderr.write(f"{err}\n")
        raise SystemExit(1) from None
    configure_logging(settings.log_level, settings.log_format, settings.log_file)
    log.info("starting cofoundry api", **describe_settings(settings))
    for w in settings.warnings:
        log.warning(w)
    container = await build_container(settings)
    asyncio.get_running_loop().set_exception_handler(loop_exception_handler(container))
    app = create_app(container)
    servers = [uvicorn.Server(uvicorn.Config(
        app, host=settings.host,
        port=settings.port, proxy_headers=False, server_header=False, date_header=True,
        timeout_keep_alive=5, log_config=None, h11_max_incomplete_event_size=16 * 1024,
    ))]
    if settings.internal_port > 0:
        servers.append(uvicorn.Server(uvicorn.Config(
            create_internal_app(container), host="127.0.0.1", port=settings.internal_port,
            log_config=None, server_header=False,
        )))
        log.info("internal readiness probe on 127.0.0.1", port=settings.internal_port)
    try:
        await asyncio.gather(*(s.serve() for s in servers))
    finally:
        await container.mongo.client.close()


#: Settings the published OpenAPI document is generated with (no database is contacted).
OPENAPI_EXPORT_ENV = {
    "NODE_ENV": "development", "APP_ORIGIN": "http://localhost:5173",
    "MONGODB_URI": "mongodb://127.0.0.1:1/openapi", "RAZORPAY_MODE": "mock",
    "RAZORPAY_KEY_ID": "rzp_test_docs", "RAZORPAY_KEY_SECRET": "docs-secret-not-used",
    "RAZORPAY_WEBHOOK_SECRET": "docs-secret-not-used", "EMAIL_PROVIDER": "memory",
    "LOG_LEVEL": "silent",
}


def openapi_export_settings() -> Settings:
    """The fixed settings the published document is generated with: OPENAPI_EXPORT_ENV alone, so
    a SESSION_TTL_SECONDS=86400 or SIGNUP_ENABLED=false in the developer's or CI's shell can
    neither crash nor change the export."""
    return load_settings(dict(OPENAPI_EXPORT_ENV), use_environment=False)


async def build_openapi_document() -> dict[str, Any]:
    """The document committed as docs/api/openapi.fastapi.json (scripts/export_openapi.py writes
    it; tests/test_openapi.py fails when it drifts from the code)."""
    settings = openapi_export_settings()
    mongo = connect_mongo(settings.mongodb_uri, server_selection_timeout_ms=100)
    try:
        container = Container(settings, mongo, transactions=False, overrides={"background": False})
        return create_app(container).openapi()
    finally:
        await mongo.client.close()
