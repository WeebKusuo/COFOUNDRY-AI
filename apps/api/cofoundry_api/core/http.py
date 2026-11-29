"""Browser-API security pipeline (ports apps/server/src/http/app.ts + middleware/*.ts).

One pure-ASGI middleware applies, in the Express order:

1. server-generated request id (``X-Request-Id``; client ids are never trusted) and a per-
   response CSP nonce; access log line (with the error code; WARNING for security refusals,
   ERROR for 5xx) + metrics; strict security headers on every response;
2. for ``/api/v1``: ``Cache-Control: no-store`` → exact-Origin check on mutations → session
   cookie resolution → general rate limit (per session or IP, plus per account or IP) →
   JSON-only body guard and size limits (streamed, not just Content-Length) → CSRF synchronizer
   token on every mutation (except ``CSRF_EXEMPT_ROUTES``) → deny-by-default sign-in check
   (only ``PUBLIC_ROUTES`` are reachable signed out).

CORS: the API is same-origin only. No ``Access-Control-*`` headers are ever sent, so browsers
refuse cross-origin reads; mutations additionally need the exact Origin and a CSRF token.
Webhooks (``/api/webhooks/*``) bypass the browser pipeline and authenticate by signature.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import re
import secrets
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from starlette.exceptions import HTTPException as StarletteHTTPException

from .crypto import matches_hash
from .errors import AppError
from .logs import get_logger, request_id_var, user_id_var
from .respond import send_error

if TYPE_CHECKING:
    from ..container import Container

log = get_logger("http")

API_PREFIX = "/api/v1"
WEBHOOK_PREFIX = "/api/webhooks"
JSON_BODY_LIMIT = 128 * 1024
MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: "METHOD /path" (relative to /api/v1) reachable without a signed-in session. Deny by default:
#: a new route is protected unless someone deliberately adds it here.
PUBLIC_ROUTES: set[str] = {
    "GET /health",
    "GET /auth/csrf",
    "POST /auth/login",
    "POST /auth/login/mfa",
    "POST /auth/register",
    "POST /auth/email/verify",
    "POST /auth/email/resend",
    "POST /auth/password/forgot",
    "POST /auth/password/reset",
    "POST /client-errors",
}

#: Mutations that skip the CSRF synchronizer token (the exact-Origin check still applies). Only
#: the browser's crash reports: they are sent with navigator.sendBeacon / fetch(keepalive), which
#: cannot add headers, often while the page is failing or unloading. They change no state.
CSRF_EXEMPT_ROUTES: frozenset[str] = frozenset({"POST /client-errors"})

#: Routes that never count as user activity (do not extend the 30-minute idle window), in
#: addition to requests sent with ``X-CoFoundry-Activity: background``.
BACKGROUND_ROUTES: frozenset[str] = frozenset({"POST /client-errors"})

#: Smaller JSON body caps for individual routes ("METHOD /path" relative to /api/v1).
JSON_BODY_LIMITS: dict[str, int] = {"POST /client-errors": 8 * 1024}


@dataclass(frozen=True)
class RawBodyRoute:
    method: str
    path: re.Pattern[str]
    content_types: tuple[str, ...]
    max_bytes: int


RAW_BODY_ROUTES: list[RawBodyRoute] = []


def register_public_route(route: str) -> None:
    PUBLIC_ROUTES.add(route)


def register_raw_body_route(method: str, path_regex: str, content_types: tuple[str, ...],
                            max_bytes: int) -> None:
    """Allow one non-JSON body type on one route (resume PDF, interview audio). Never multipart."""
    RAW_BODY_ROUTES.append(
        RawBodyRoute(method.upper(), re.compile(path_regex), content_types, max_bytes)
    )


# ---------------------------------------------------------------- cookies
@dataclass(frozen=True)
class CookieSettings:
    """Production: __Host-cofoundry; HttpOnly; Secure; SameSite=Lax; Path=/; no Domain."""

    name: str
    secure: bool


def cookie_settings(is_production: bool) -> CookieSettings:
    return CookieSettings("__Host-cofoundry", True) if is_production else CookieSettings(
        "cofoundry-dev", False
    )


_COOKIE_VALUE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def read_cookie(headers: dict[str, str], name: str) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    for part in raw.split(";"):
        k, sep, v = part.partition("=")
        if sep and k.strip() == name:
            v = v.strip()
            return v if _COOKIE_VALUE.match(v) else None
    return None


def serialize_cookie(settings: CookieSettings, value: str, max_age: int) -> str:
    parts = [f"{settings.name}={value}", "Path=/", f"Max-Age={max_age}", "HttpOnly", "SameSite=Lax"]
    if settings.secure:
        parts.append("Secure")
    return "; ".join(parts)


# ---------------------------------------------------------------- headers
#: What Razorpay Standard Checkout needs from the page that embeds it (checkout.js as served by
#: https://checkout.razorpay.com/v1/checkout.js, inspected 2026-11; Razorpay publishes no CSP
#: list for web Checkout, so re-check after Razorpay changes and when CSP violations appear):
#: * script: checkout.js itself; preferences fetched by JSONP from api.razorpay.com; a sampled
#:   risk-detection bundle from cdn.razorpay.com;
#: * frame: the Checkout iframe (api.razorpay.com/v1/checkout/public, checkout.razorpay.com);
#: * connect: api.razorpay.com and the lumberjack telemetry hosts (sendBeacon / fetch);
#: * img: payment-method and app icons from cdn.razorpay.com;
#: * style: checkout.js injects a <style> element WITHOUT a nonce (spinner, mobile layout); a
#:   nonce in the same directive would make browsers ignore 'unsafe-inline', so the allowance is
#:   given in ``style-src-elem`` only (``style-src`` keeps the nonce for older browsers);
#: * form-action: the redirect flow posts a form to api.razorpay.com;
#: * popups: netbanking, wallets and 3-D Secure open Razorpay popups that talk back to the
#:   opener, so COOP is ``same-origin-allow-popups`` instead of ``same-origin``.
RAZORPAY_CHECKOUT = {
    "script": ("https://checkout.razorpay.com", "https://api.razorpay.com",
               "https://cdn.razorpay.com"),
    "frame": ("https://api.razorpay.com", "https://checkout.razorpay.com"),
    "connect": ("https://api.razorpay.com", "https://lumberjack.razorpay.com",
                "https://lumberjack-cx.razorpay.com", "https://lumberjack-metrics.razorpay.com"),
    "img": ("https://cdn.razorpay.com",),
    "form": ("https://api.razorpay.com",),
}


def content_security_policy(nonce: str, *, hsts: bool, payments: bool) -> str:
    script = ["'self'"]
    frame = ["'none'"]
    connect = ["'self'"]
    img = ["'self'", "data:"]
    form = ["'self'"]
    if payments:
        script += RAZORPAY_CHECKOUT["script"]
        frame = list(RAZORPAY_CHECKOUT["frame"])
        connect += RAZORPAY_CHECKOUT["connect"]
        img += RAZORPAY_CHECKOUT["img"]
        form += RAZORPAY_CHECKOUT["form"]
    directives = [
        "default-src 'self'",
        f"script-src {' '.join(script)}",
        f"style-src 'self' 'nonce-{nonce}'",
    ]
    if payments:
        directives.append("style-src-elem 'self' 'unsafe-inline'")
    directives += [
        "style-src-attr 'unsafe-inline'",
        f"img-src {' '.join(img)}",
        "font-src 'self'",
        f"connect-src {' '.join(connect)}",
        f"frame-src {' '.join(frame)}",
        "media-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        f"form-action {' '.join(form)}",
        "frame-ancestors 'none'",
        "manifest-src 'self'",
        "worker-src 'self' blob:",
    ]
    if hsts:
        directives.append("upgrade-insecure-requests")
    return "; ".join(directives)


def security_headers(nonce: str, *, hsts: bool, payments: bool) -> list[tuple[bytes, bytes]]:
    h = [
        ("content-security-policy", content_security_policy(nonce, hsts=hsts, payments=payments)),
        # Razorpay's payment popups need their opener (see RAZORPAY_CHECKOUT).
        ("cross-origin-opener-policy", "same-origin-allow-popups" if payments else "same-origin"),
        ("cross-origin-resource-policy", "same-origin"),
        ("origin-agent-cluster", "?1"),
        ("referrer-policy", "no-referrer"),
        ("x-content-type-options", "nosniff"),
        ("x-dns-prefetch-control", "off"),
        ("x-download-options", "noopen"),
        ("x-frame-options", "SAMEORIGIN"),
        ("x-permitted-cross-domain-policies", "none"),
        ("x-xss-protection", "0"),
        ("permissions-policy", "geolocation=(), usb=(), camera=(self), microphone=(self)"),
    ]
    if hsts:
        h.append(("strict-transport-security", "max-age=31536000; includeSubDomains"))
    return [(k.encode(), v.encode()) for k, v in h]


# ---------------------------------------------------------------- metrics
@dataclass
class Metrics:
    """Minimal Prometheus-style counters, exposed on the loopback internal port."""

    requests: dict[tuple[str, str, int], int] = field(default_factory=lambda: defaultdict(int))
    duration_sum: dict[tuple[str, str], float] = field(default_factory=lambda: defaultdict(float))
    buckets: dict[tuple[str, str, float], int] = field(default_factory=lambda: defaultdict(int))
    errors: int = 0
    events: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    job_failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    #: 429s by the limiter that refused them (``cofoundry_rate_limited_total{limiter=...}``).
    limiter_refusals: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    BOUNDS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        self.requests[(method, route, status)] += 1
        self.duration_sum[(method, route)] += seconds
        for b in self.BOUNDS:
            if seconds <= b:
                self.buckets[(method, route, b)] += 1
        if status >= 500:
            self.errors += 1

    def count(self, event: str) -> None:
        self.events[event] += 1

    def job_failed(self, job: str) -> None:
        """A periodic, background or worker job raised (``cofoundry_job_failures_total``)."""
        self.job_failures[job] += 1

    def render(self) -> str:
        lines = ["# TYPE cofoundry_http_requests_total counter"]
        for (m, r, s), n in sorted(self.requests.items()):
            lines.append(f'cofoundry_http_requests_total{{method="{m}",route="{r}",status="{s}"}} {n}')
        lines.append("# TYPE cofoundry_http_request_duration_seconds_sum counter")
        for (m, r), v in sorted(self.duration_sum.items()):
            lines.append(f'cofoundry_http_request_duration_seconds_sum{{method="{m}",route="{r}"}} {v:.6f}')
        lines.append("# TYPE cofoundry_http_request_duration_seconds_bucket counter")
        for (m, r, b), n in sorted(self.buckets.items()):
            lines.append(
                f'cofoundry_http_request_duration_seconds_bucket{{method="{m}",route="{r}",le="{b}"}} {n}'
            )
        lines.append(f"cofoundry_http_server_errors_total {self.errors}")
        lines.append("# TYPE cofoundry_events_total counter")
        for e, n in sorted(self.events.items()):
            lines.append(f'cofoundry_events_total{{event="{e}"}} {n}')
        lines.append("# TYPE cofoundry_job_failures_total counter")
        for j, n in sorted(self.job_failures.items()):
            lines.append(f'cofoundry_job_failures_total{{job="{j}"}} {n}')
        lines.append("# TYPE cofoundry_rate_limited_total counter")
        for name, n in sorted(self.limiter_refusals.items()):
            lines.append(f'cofoundry_rate_limited_total{{limiter="{name}"}} {n}')
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- client ip
_BRACKETED = re.compile(r"^\[([0-9A-Fa-f:.]+)\](?::\d{1,5})?$")
_V4_WITH_PORT = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}):\d{1,5}$")


def _parse_hop(value: str) -> str | None:
    """One X-Forwarded-For entry as a canonical address, or None when it is not an address.
    Accepts the ``[v6]:port`` and ``v4:port`` forms some proxies write."""
    v = value.strip().strip('"')
    m = _BRACKETED.match(v) or _V4_WITH_PORT.match(v)
    if m:
        v = m.group(1)
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        return None


def client_ip(scope: dict[str, Any], trust_hops: int) -> str:
    """The client address as seen by the outermost of ``trust_hops`` trusted reverse proxies.

    Every ``X-Forwarded-For`` header LINE is joined in order first (RFC 9110 field-line
    combination): proxies that append their own line instead of extending the client's
    (HAProxy ``option forwardfor``, some CDNs) would otherwise leave the client-written line in
    front. Each trusted proxy appends the address it received the request from, so the entry
    ``trust_hops`` places from the right (the connected peer counting as the last) is the one
    the outermost trusted proxy wrote; anything to its left came from the client and is ignored.
    If that entry is not an IP address (misconfigured hop count), the nearest valid address to
    its right is used, never one further left.
    """
    peer = (scope.get("client") or ("unknown", 0))[0]
    if trust_hops <= 0:
        return peer
    hops: list[str] = []
    for k, v in scope.get("headers", []):
        if k.lower() == b"x-forwarded-for":
            hops += [h.strip() for h in v.decode("latin-1").split(",") if h.strip()]
    if not hops:
        return peer
    chain = hops + [peer]
    idx = max(0, len(chain) - 1 - trust_hops)
    for candidate in chain[idx:-1]:
        parsed = _parse_hop(candidate)
        if parsed is not None:
            return parsed
    return peer


#: IPv6 rate-limit keys aggregate a whole /56: ISPs delegate a /56 (or a /48) to one home or
#: office, so keying per /64 let one subscriber rotate through 256+ independent budgets.
IPV6_KEY_PREFIX = 56


def ip_key(ip: str) -> str:
    """Rate-limit key. IPv6 clients are keyed by their /56 (computed on the parsed address, not
    the compressed text) so one site cannot rotate through its prefix; IPv4-mapped IPv6
    addresses are keyed as the IPv4 address."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return f"ip:{ip[:64]}"
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return f"ip:{addr.ipv4_mapped}"
        net = ipaddress.ip_network(f"{addr}/{IPV6_KEY_PREFIX}", strict=False)
        return f"ip6:{net.network_address}/{IPV6_KEY_PREFIX}"
    return f"ip:{addr}"


# ---------------------------------------------------------------- refusals
#: 4xx answers logged at WARNING on the access line (signals of probing or abuse).
SECURITY_REFUSALS = frozenset({"CSRF_INVALID", "RATE_LIMITED", "FORBIDDEN", "MFA_REQUIRED"})
_ERROR_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def count_refusal(metrics: Metrics, err: AppError) -> None:
    """Security counters for a refused request: CSRF failures, permission refusals
    (``security.forbidden``: a role check or another rule such as an administrator acting on
    their own account), second-factor refusals (``security.mfa_required``) and every 429 (event
    ``security.rate_limited``), plus ``cofoundry_rate_limited_total{limiter=...}`` for refusals
    raised by ``RateLimiter.hit``. (The sign-in routes additionally count their lockouts as
    ``security.rate_limited.<limiter>`` events.)"""
    if err.code == "CSRF_INVALID":
        metrics.count("security.csrf_invalid")
    elif err.code == "FORBIDDEN":
        metrics.count("security.forbidden")
    elif err.code == "MFA_REQUIRED":
        metrics.count("security.mfa_required")
    elif err.code == "RATE_LIMITED":
        metrics.count("security.rate_limited")
        limiter = getattr(err, "limiter", None)
        if limiter:
            metrics.limiter_refusals[limiter] += 1


def _error_code_of(body: bytes) -> str | None:
    """The ``error.code`` of an error envelope (for the access log), or None."""
    if not body or len(body) > 16 * 1024:
        return None
    try:
        doc = json.loads(body)
    except ValueError:
        return None
    err = doc.get("error") if isinstance(doc, dict) else None
    code = err.get("code") if isinstance(err, dict) else None
    return code if isinstance(code, str) and _ERROR_CODE.match(code) else None


# ---------------------------------------------------------------- middleware
class ApiGuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        container: Container = scope["app"].state.container
        settings = container.settings
        request_id = str(uuid.uuid4())
        nonce = base64.b64encode(secrets.token_bytes(16)).decode()
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["csp_nonce"] = nonce
        state["auth"] = None
        rid_token = request_id_var.set(request_id)
        uid_token = user_id_var.set(None)

        path: str = scope["path"]
        method: str = scope["method"].upper()
        is_api = path.startswith("/api/")
        is_v1 = path == API_PREFIX or path.startswith(API_PREFIX + "/")
        extra_headers: list[tuple[bytes, bytes]] = [(b"x-request-id", request_id.encode())]
        extra_headers += security_headers(
            nonce, hsts=settings.is_production, payments=settings.payments.enabled
        )
        if is_api:
            extra_headers.append((b"cache-control", b"no-store"))
        started = time.perf_counter()
        status_box: dict[str, Any] = {"status": 500, "started": False, "error_code": None,
                                      "json": False, "body_seen": False}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_box["started"] = True
                status_box["status"] = message["status"]
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                status_box["json"] = any(
                    k.lower() == b"content-type" and v.startswith(b"application/json")
                    for k, v in headers
                )
                for k, v in extra_headers:
                    # A route that set its own (stricter) header keeps it — e.g. the resume
                    # download's `sandbox; default-src 'none'` CSP or a cacheable asset.
                    if k in present:
                        continue
                    headers.append((k, v))
                for cookie in state.get("set_cookies", []):
                    headers.append((b"set-cookie", cookie.encode("latin-1")))
                message = {**message, "headers": headers}
            elif (message["type"] == "http.response.body" and status_box["status"] >= 400
                  and status_box["json"] and not status_box["body_seen"]):
                # Error envelopes are one small chunk: keep the code for the access line.
                status_box["body_seen"] = True
                status_box["error_code"] = _error_code_of(message.get("body", b""))
            await send(message)

        try:
            if is_v1:
                denied = await self._pre_checks(scope, container, method, path, state)
                if denied is not None:
                    await denied(scope, receive, send_wrapper)
                    return
                receive = self._limited_receive(receive, state.get("body_limit", JSON_BODY_LIMIT))
            await self.app(scope, receive, send_wrapper)
        except Exception:  # noqa: BLE001 — last line of defence: no internals leak
            log.error("unhandled error", exc_info=True, method=method, path=path)
            container.report_exception()
            if not status_box["started"]:
                resp = send_error(request_id, "INTERNAL_ERROR",
                                  "Something went wrong on our side. Try again.")
                await resp(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - started
            route = scope.get("route")
            template = getattr(route, "path", None) or ("/api/*" if is_api else "/*")
            container.metrics.observe(method, template, status_box["status"], elapsed)
            if path != f"{API_PREFIX}/health":
                status = status_box["status"]
                code = status_box["error_code"]
                fields: dict[str, Any] = {
                    # Paths only: query strings may carry sensitive values.
                    "method": method,
                    "path": path,
                    "route": template,
                    "statusCode": status,
                    "responseTimeMs": round(elapsed * 1000, 1),
                }
                if code:
                    fields["errorCode"] = code
                if status >= 500:
                    log.error("request completed", **fields)
                elif code in SECURITY_REFUSALS:
                    log.warning("request completed", **fields)
                else:
                    log.info("request completed", **fields)
            request_id_var.reset(rid_token)
            user_id_var.reset(uid_token)

    @staticmethod
    def _limited_receive(receive, limit: int):
        total = 0

        async def wrapped():
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > limit:
                    raise StarletteHTTPException(413)
            return message

        return wrapped

    async def _pre_checks(self, scope, container: Container, method: str, path: str, state):
        settings = container.settings
        rid = state["request_id"]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        rel = path[len(API_PREFIX):] or "/"
        route_key = f"{method} {rel}"
        try:
            # 1. exact Origin on every mutation
            if method in MUTATING:
                origin = headers.get("origin")
                if not origin or origin != settings.app_origin:
                    raise AppError("CSRF_INVALID", "The request origin is not allowed.")

            # 2. session
            cookies = container.cookies
            token = read_cookie(headers, cookies.name)
            # Background polls (e.g. the SPA's periodic GET /me) and crash reports must not keep
            # an unattended session alive past its idle timeout.
            background = (
                headers.get("x-cofoundry-activity", "").lower() == "background"
                or route_key in BACKGROUND_ROUTES
            )
            resolved = await container.auth.resolve(token, touch=not background) if token else None
            state["auth"] = resolved
            if token and resolved is None:
                state.setdefault("set_cookies", []).append(serialize_cookie(cookies, "", 0))
            if resolved is not None and resolved.user is not None:
                user_id_var.set(resolved.user.id)

            # 3. general rate limit, health excluded. Every request counts against its session
            #    (or its IP before one exists) AND against the account when signed in, or the
            #    client IP when anonymous: opening new sessions never resets either budget.
            ip = client_ip(scope, settings.trust_proxy_hops)
            state["client_ip"] = ip
            if rel != "/health":
                limits = container.limits
                limits.general.hit(f"session:{resolved.session.id}" if resolved else ip_key(ip))
                if resolved is not None and resolved.user is not None:
                    limits.general_user.hit(f"user:{resolved.user.id}")
                else:
                    limits.general_ip.hit(ip_key(ip))

            # 4. JSON-only bodies (multipart always refused), raw bodies only on their route
            ctype = headers.get("content-type", "").lower()
            if ctype.startswith("multipart/"):
                raise AppError("BAD_REQUEST", "File uploads are not supported.")
            length = headers.get("content-length")
            has_body = (length is not None and length != "0") or "transfer-encoding" in headers
            raw = next(
                (r for r in RAW_BODY_ROUTES if r.method == method and r.path.fullmatch(path)), None
            )
            limit = raw.max_bytes if raw else JSON_BODY_LIMITS.get(route_key, JSON_BODY_LIMIT)
            if has_body and not re.match(r"^application/json(\s*;|$)", ctype):
                if raw is None:
                    raise AppError("BAD_REQUEST", "Request bodies must be JSON (application/json).")
                # a raw route answers a wrong content type with its own validation message
            elif has_body and raw is not None:
                limit = JSON_BODY_LIMIT
            if length is not None:
                try:
                    if int(length) > limit:
                        raise AppError("BODY_TOO_LARGE", "The request body is too large.")
                except ValueError:
                    raise AppError("BAD_REQUEST", "The request body could not be read.") from None
            state["body_limit"] = limit

            # 5. CSRF synchronizer token on every mutation (login and logout included), except the
            #    header-less crash reports (CSRF_EXEMPT_ROUTES; their Origin was checked above)
            if method in MUTATING and route_key not in CSRF_EXEMPT_ROUTES:
                presented = headers.get("x-csrf-token")
                session = resolved.session if resolved else None
                if (
                    session is None
                    or not presented
                    or len(presented) > 128
                    or not matches_hash(presented, session.csrf_token_hash)
                ):
                    raise AppError("CSRF_INVALID", "Your security token is missing or expired.")

            # 6. deny by default
            if route_key not in PUBLIC_ROUTES and (resolved is None or resolved.user is None):
                raise AppError("UNAUTHENTICATED", "Sign in to continue.")
        except AppError as err:
            if err.status >= 500:
                log.error("request failed", errorCode=err.code)
            # The access line logs the refusal (WARNING for CSRF and rate-limit codes); the
            # limiter itself logs which budget ran out.
            count_refusal(container.metrics, err)
            return send_error(rid, err.code, err.message, err.field_errors, err.headers)
        return None
