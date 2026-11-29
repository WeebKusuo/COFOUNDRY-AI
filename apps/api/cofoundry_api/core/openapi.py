"""OpenAPI document and the interactive docs page.

``install_openapi(app)`` post-processes FastAPI's generated document so that it describes what
the API really does on the wire:

* the error envelope ``{error: {code, message, fieldErrors?}, requestId}`` for every error
  status (FastAPI's default 422 ``HTTPValidationError`` is never what this API answers);
* the ``X-Request-Id`` response header, ``Retry-After`` on 429;
* the request headers the browser pipeline and the routes require: ``X-CSRF-Token`` on every
  mutation, ``Idempotency-Key`` on creates/transitions and ``X-Interview-Client`` on live
  interview routes (detected from the helpers the endpoint calls, see ``HEADER_USES``);
* the session cookie as the security scheme (``security: []`` on public routes);
* binary responses (``BINARY_RESPONSES``) and raw request bodies (``RAW_BODY_ROUTES``).

Response bodies come from each route's ``response_model=Envelope[...]`` / ``ListEnvelope[...]``
(``core/models.py``); routes keep returning ``send_data(...)``, the model documents the shape.

``install_api_docs(app, ...)`` serves Swagger UI at ``/api/docs`` under a page-specific CSP:
the Swagger UI bundle and stylesheet come from a pinned jsDelivr URL with Subresource
Integrity, the init code is a same-origin script (no inline script), and nothing else may load.
"""

from __future__ import annotations

import inspect
import itertools
import re
import types
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import routing as fastapi_routing
from fastapi.responses import HTMLResponse, Response
from fastapi.routing import APIRoute

from .errors import ERROR_STATUS
from .http import API_PREFIX, CSRF_EXEMPT_ROUTES, MUTATING, PUBLIC_ROUTES, RAW_BODY_ROUTES

if TYPE_CHECKING:
    from fastapi import FastAPI

# ---------------------------------------------------------------- registries
#: Operations answering with a binary body instead of a JSON envelope:
#: (METHOD, full OpenAPI path) -> (media type, description).
BINARY_RESPONSES: dict[tuple[str, str], tuple[str, str]] = {
    ("GET", f"{API_PREFIX}/candidate/resume/file"): (
        "application/pdf",
        "The stored resume PDF, as an attachment (sandboxed CSP).",
    ),
    ("GET", f"{API_PREFIX}/interviews/{{iid}}/turns/{{n}}/speech"): (
        "audio/wav",
        "The question of this turn, synthesised as WAV audio.",
    ),
    ("GET", f"{API_PREFIX}/interviews/{{iid}}/voice-test"): (
        "audio/wav",
        "A short synthesised WAV clip to test the speakers.",
    ),
}


def register_binary_response(method: str, path: str, media_type: str, description: str) -> None:
    """Documents a route that returns raw bytes (``path`` relative to /api/v1)."""
    BINARY_RESPONSES[(method.upper(), f"{API_PREFIX}{path}")] = (media_type, description)


#: Error statuses beyond the common set, per operation.
EXTRA_ERROR_STATUSES: dict[tuple[str, str], tuple[int, ...]] = {
    # The founder plan's paywall: no free interview request left and no active subscription.
    ("POST", f"{API_PREFIX}/interviews"): (402,),
}

#: Request headers documented on individual operations (outside the browser pipeline).
OPERATION_HEADERS: dict[tuple[str, str], tuple[dict[str, Any], ...]] = {
    ("POST", "/api/webhooks/razorpay"): ({
        "name": "X-Razorpay-Signature", "in": "header", "required": True,
        "description": "HMAC-SHA256 (hex) of the raw body with the webhook secret; unsigned or "
                       "mis-signed deliveries change nothing.",
        "schema": {"type": "string"},
    },),
}


#: Request headers documented on every operation whose endpoint, or a module-level helper it
#: calls, uses one of the named functions. The first match per header name wins.
HEADER_USES: tuple[tuple[str, frozenset[str]], ...] = (
    ("IdempotencyKey", frozenset({"run_idempotent", "idempotency_key_of"})),
    ("InterviewClientRequired", frozenset({"require_client_id"})),
    ("InterviewClient", frozenset({"client_id_of"})),
)
_HEADER_NAMES = {
    "CsrfToken": "X-CSRF-Token",
    "IdempotencyKey": "Idempotency-Key",
    "InterviewClientRequired": "X-Interview-Client",
    "InterviewClient": "X-Interview-Client",
}

# ---------------------------------------------------------------- components
_REF = "#/components"
_REQUEST_ID_HEADER = {"$ref": f"{_REF}/headers/XRequestId"}

_STATUS_TEXT = {
    400: ("BadRequest", "The request could not be read: bad JSON, a non-JSON body, a missing "
                        "Idempotency-Key, an unsupported upload."),
    401: ("Unauthenticated", "No signed-in session (or wrong sign-in credentials)."),
    402: ("PaymentRequired", "The founder plan is needed for this action."),
    403: ("Forbidden", "CSRF_INVALID (missing/expired X-CSRF-Token or a foreign Origin), the role "
                       "or ownership does not allow it, or the area needs two-step verification."),
    404: ("NotFound", "Unknown route, or a resource that does not exist or is not yours."),
    409: ("Conflict", "The resource is not in a state that allows this (or a concurrent change)."),
    413: ("PayloadTooLarge", "The request body exceeds the route's limit."),
    422: ("ValidationFailed", "Fields are invalid or unknown (see error.fieldErrors)."),
    429: ("RateLimited", "Too many requests; retry after the Retry-After seconds."),
    500: ("ServerError", "INTERNAL_ERROR (no internals are exposed), UPSTREAM_FAILED (502) or "
                         "SERVICE_UNAVAILABLE / CAPACITY_LIMIT (503)."),
}


def _codes_for(status: int) -> list[str]:
    if status == 500:
        return sorted(c for c, s in ERROR_STATUS.items() if s >= 500)
    return sorted(c for c, s in ERROR_STATUS.items() if s == status)


def _components() -> dict[str, dict[str, Any]]:
    by_status: dict[int, list[str]] = {}
    for code, status in ERROR_STATUS.items():
        by_status.setdefault(status, []).append(code)
    table = "; ".join(f"{s}: {', '.join(sorted(c))}" for s, c in sorted(by_status.items()))
    schemas = {
        "ErrorDetail": {
            "type": "object",
            "required": ["code", "message"],
            "properties": {
                "code": {
                    "type": "string",
                    "enum": sorted(ERROR_STATUS),
                    "description": f"Stable machine-readable code. HTTP status by code: {table}.",
                },
                "message": {"type": "string", "description": "Safe to show to the user."},
                "fieldErrors": {
                    "type": "object",
                    "additionalProperties": {"type": "array", "items": {"type": "string"}},
                    "description": "VALIDATION_FAILED: field path (body.x, query.y, params.z, "
                                   "headers.h) -> messages.",
                },
            },
        },
        "ErrorEnvelope": {
            "type": "object",
            "required": ["error", "requestId"],
            "properties": {
                "error": {"$ref": f"{_REF}/schemas/ErrorDetail"},
                "requestId": {"type": "string", "format": "uuid",
                              "description": "Same as the X-Request-Id response header."},
            },
        },
        "BinaryBody": {"type": "string", "format": "binary"},
    }
    responses: dict[str, Any] = {}
    for status, (name, text) in _STATUS_TEXT.items():
        codes = _codes_for(status)
        headers: dict[str, Any] = {"X-Request-Id": _REQUEST_ID_HEADER}
        if status == 429:
            headers["Retry-After"] = {"$ref": f"{_REF}/headers/RetryAfter"}
        responses[name] = {
            "description": f"{text} Codes: {', '.join(codes)}." if codes else text,
            "headers": headers,
            "content": {"application/json": {"schema": {"$ref": f"{_REF}/schemas/ErrorEnvelope"}}},
        }
    parameters = {
        "CsrfToken": {
            "name": "X-CSRF-Token", "in": "header", "required": True,
            "description": "Synchronizer token of the session, from GET /api/v1/auth/csrf. "
                           "Required on every mutation (403 CSRF_INVALID otherwise), together "
                           "with the exact Origin of the app. Swagger UI (/api/docs) fills "
                           "this in itself: type any placeholder.",
            "schema": {"type": "string", "maxLength": 128},
        },
        "IdempotencyKey": {
            "name": "Idempotency-Key", "in": "header", "required": True,
            "description": "A UUID chosen by the client for this create/transition; a retry with "
                           "the same key and body replays the first result (24 h), a different "
                           "body is 409 IDEMPOTENCY_CONFLICT.",
            "schema": {"type": "string", "format": "uuid"},
        },
        "InterviewClientRequired": {
            "name": "X-Interview-Client", "in": "header", "required": True,
            "description": "UUID of the browser tab that runs the live interview (one active "
                           "client per interview; 409 ACTIVE_ELSEWHERE for another).",
            "schema": {"type": "string", "format": "uuid"},
        },
        "InterviewClient": {
            "name": "X-Interview-Client", "in": "header", "required": False,
            "description": "UUID of the browser tab that runs the live interview, when there is one.",
            "schema": {"type": "string", "format": "uuid"},
        },
    }
    headers_c = {
        "XRequestId": {
            "description": "Server-generated id of this request (client-sent ids are ignored); "
                           "quote it when reporting a problem.",
            "schema": {"type": "string", "format": "uuid"},
        },
        "RetryAfter": {"description": "Seconds to wait before retrying.",
                       "schema": {"type": "integer", "minimum": 1}},
    }
    security = {
        "sessionCookie": {
            "type": "apiKey", "in": "cookie", "name": "__Host-cofoundry",
            "description": "Opaque session cookie set by sign-in and by GET /auth/csrf "
                           "(named cofoundry-dev outside production). HttpOnly, SameSite=Lax.",
        }
    }
    return {"schemas": schemas, "responses": responses, "parameters": parameters,
            "headers": headers_c, "securitySchemes": security}


# ---------------------------------------------------------------- endpoint introspection
def _global_names(fn: Callable[..., Any], depth: int = 2) -> set[str]:
    """Global/attribute names used by ``fn`` (nested functions included), following the
    module-level helpers of the same module it calls up to ``depth`` levels."""
    code = getattr(fn, "__code__", None)
    if code is None:
        return set()
    names: set[str] = set()
    stack = [code]
    while stack:
        co = stack.pop()
        names.update(co.co_names)
        stack.extend(c for c in co.co_consts if isinstance(c, types.CodeType))
    if depth > 0:
        module_globals = getattr(fn, "__globals__", {})
        for name in list(names):
            target = module_globals.get(name)
            if (inspect.isfunction(target) and target is not fn
                    and target.__module__ == fn.__module__):
                names |= _global_names(target, depth - 1)
    return names


_PARAM = re.compile(r"\{([^}:]+)(?::[^}]*)?\}")
_SAMPLES = ("0123456789abcdef01234567", "1", "a")


def _raw_body_route(method: str, path: str):
    """The RAW_BODY_ROUTES entry for an OpenAPI path, matched with sample parameter values."""
    names = _PARAM.findall(path)
    for combo in itertools.product(_SAMPLES, repeat=len(names)):
        values = iter(combo)
        sample = _PARAM.sub(lambda _m: next(values), path)
        for r in RAW_BODY_ROUTES:
            if r.method == method and r.path.fullmatch(sample):
                return r
    return None


# ---------------------------------------------------------------- post-processing
def _error_refs(method: str, path: str) -> dict[str, Any]:
    def ref(status: int) -> dict[str, str]:
        return {"$ref": f"{_REF}/responses/{_STATUS_TEXT[status][0]}"}

    if path == f"{API_PREFIX}/health":
        return {"5XX": ref(500)}
    in_v1 = path.startswith(API_PREFIX + "/")
    statuses = [400, 401, 403, 404, 409, 413, 422, 429] if in_v1 else [400, 404, 413, 422, 429]
    if method not in MUTATING:
        statuses.remove(413)
    statuses += EXTRA_ERROR_STATUSES.get((method, path), ())
    out = {str(s): ref(s) for s in sorted(set(statuses))}
    out["5XX"] = ref(500)
    return out


def _refs(value: Any) -> set[str]:
    """Every ``$ref`` target inside a JSON document."""
    found: set[str] = set()
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            ref = v.get("$ref")
            if isinstance(ref, str):
                found.add(ref)
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return found


def _route_index(app: FastAPI) -> dict[tuple[str, str], Callable[..., Any]]:
    """(METHOD, full path) -> endpoint function of every documented route. FastAPI >= 0.16x
    keeps included routers as nested objects (``iter_route_contexts`` resolves their prefixes);
    older versions flattened them into ``app.routes``."""
    index: dict[tuple[str, str], Callable[..., Any]] = {}
    iter_contexts = getattr(fastapi_routing, "iter_route_contexts", None)
    if iter_contexts is not None:
        for ctx in iter_contexts(app.routes):
            route = ctx.original_route
            if isinstance(route, APIRoute) and route.include_in_schema:
                for m in ctx.methods or ():
                    index[(m.upper(), ctx.path_format)] = route.endpoint
        return index
    for route in app.routes:
        if isinstance(route, APIRoute) and route.include_in_schema:
            for m in route.methods or ():
                index[(m.upper(), route.path_format)] = route.endpoint
    return index


def postprocess_openapi(app: FastAPI, schema: dict[str, Any]) -> dict[str, Any]:
    components = schema.setdefault("components", {})
    for section, values in _components().items():
        components.setdefault(section, {}).update(values)
    schema["security"] = [{"sessionCookie": []}]
    routes = _route_index(app)

    for path, item in schema.get("paths", {}).items():
        for method_lc, op in item.items():
            method = method_lc.upper()
            if not isinstance(op, dict) or method not in MUTATING | {"GET", "HEAD", "OPTIONS"}:
                continue
            rel = path[len(API_PREFIX):] if path.startswith(API_PREFIX) else None
            route_key = f"{method} {rel}" if rel is not None else None
            responses = op.setdefault("responses", {})
            # FastAPI's generated 422 describes a shape this API never sends.
            if "422" in responses and "HTTPValidationError" in str(responses["422"]):
                del responses["422"]
            for status, resp in responses.items():
                if isinstance(resp, dict) and "$ref" not in resp:
                    resp.setdefault("headers", {})["X-Request-Id"] = _REQUEST_ID_HEADER
            for status, ref in _error_refs(method, path).items():
                responses.setdefault(status, ref)

            # binary bodies
            binary = BINARY_RESPONSES.get((method, path))
            if binary is not None:
                media, description = binary
                ok = responses.setdefault("200", {})
                ok["description"] = description
                ok["content"] = {media: {"schema": {"$ref": f"{_REF}/schemas/BinaryBody"}}}
            raw = _raw_body_route(method, path)
            if raw is not None:
                op["requestBody"] = {
                    "required": True,
                    "description": f"The file itself as the raw body (at most {raw.max_bytes} "
                                   "bytes; multipart is refused).",
                    "content": {ct: {"schema": {"$ref": f"{_REF}/schemas/BinaryBody"}}
                                for ct in raw.content_types},
                }

            # security and request headers
            if rel is None or route_key in PUBLIC_ROUTES:
                op["security"] = []
            params = op.setdefault("parameters", [])
            present: set[str] = set()
            for p in params:
                if isinstance(p, dict) and "$ref" in p:
                    present.add(_HEADER_NAMES.get(p["$ref"].rsplit("/", 1)[-1], "").lower())
                elif isinstance(p, dict) and p.get("in") == "header":
                    present.add(str(p.get("name", "")).lower())

            def add(component: str) -> None:
                name = _HEADER_NAMES[component].lower()
                if name not in present:
                    params.append({"$ref": f"{_REF}/parameters/{component}"})
                    present.add(name)

            if rel is not None and method in MUTATING and route_key not in CSRF_EXEMPT_ROUTES:
                add("CsrfToken")
            endpoint = routes.get((method, path))
            if endpoint is not None:
                used = _global_names(endpoint)
                for component, functions in HEADER_USES:
                    if used & functions:
                        add(component)
            for extra in OPERATION_HEADERS.get((method, path), ()):
                if extra["name"].lower() not in present:
                    params.append(dict(extra))
                    present.add(extra["name"].lower())
            if not params:
                del op["parameters"]

    # Drop FastAPI's validation-error schemas once nothing references them.
    schemas = components.get("schemas", {})
    for name in ("HTTPValidationError", "ValidationError"):
        if name in schemas:
            others = {k: v for k, v in schemas.items() if k != name}
            target = f"{_REF}/schemas/{name}"
            if target not in _refs(schema.get("paths", {})) | _refs(others):
                del schemas[name]
    return schema


def install_openapi(app: FastAPI) -> None:
    """Replaces ``app.openapi`` with the post-processed, cached document."""
    generate = app.openapi  # FastAPI's own (caches in app.openapi_schema)
    built: dict[str, Any] = {}

    def openapi() -> dict[str, Any]:
        if "doc" not in built:
            app.openapi_schema = None
            built["doc"] = postprocess_openapi(app, generate())
            app.openapi_schema = built["doc"]
        return built["doc"]

    app.openapi = openapi  # type: ignore[method-assign]


# ---------------------------------------------------------------- Swagger UI
#: Pinned Swagger UI release (published 2026-10-30) and the SRI hashes of its two files, checked
#: against the npm tarball (sha512 integrity of swagger-ui-dist-5.34.1.tgz). To upgrade, change
#: all three together: `openssl dgst -sha384 -binary <file> | openssl base64 -A`.
SWAGGER_UI_VERSION = "5.34.1"
SWAGGER_UI_BASE = f"https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_UI_VERSION}"
SWAGGER_UI_JS = (f"{SWAGGER_UI_BASE}/swagger-ui-bundle.js",
                 "sha384-XFYN47VzPiDY6qPtxYKg0nqUeW/upo20xf1j2SUE7gT/i35FJB4cuS/71Iegzk8Z")
SWAGGER_UI_CSS = (f"{SWAGGER_UI_BASE}/swagger-ui.css",
                  "sha384-4c3vsE5f+trhFyHrFrLM1fFGUn531NIaC7dcqEWIJdoRQJ5CkJbSuSCwXLpaS1KF")

#: Initialises Swagger UI (same-origin script, no inline code). "Try it out" on a same-origin
#: mutation fetches a fresh CSRF token for the browser's session and ALWAYS overwrites the header:
#: X-CSRF-Token is a required parameter, so Swagger UI refuses to send until something is typed,
#: and that placeholder must never reach the API (it would answer 403 CSRF_INVALID).
SWAGGER_INIT_JS = """\
(function () {
  "use strict";
  var root = document.getElementById("swagger-ui");
  var mutating = /^(POST|PUT|PATCH|DELETE)$/i;
  function csrfToken() {
    return fetch("/api/v1/auth/csrf", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    })
      .then(function (r) { return r.json(); })
      .then(function (body) { return body && body.data ? body.data.csrfToken : null; })
      .catch(function () { return null; });
  }
  function sameOrigin(url) {
    try {
      return new URL(url, window.location.href).origin === window.location.origin;
    } catch (e) {
      return false;
    }
  }
  window.ui = window.SwaggerUIBundle({
    url: root.getAttribute("data-openapi-url"),
    dom_id: "#swagger-ui",
    layout: "BaseLayout",
    deepLinking: true,
    showExtensions: true,
    showCommonExtensions: true,
    validatorUrl: null,
    presets: [window.SwaggerUIBundle.presets.apis],
    requestInterceptor: function (req) {
      if (!mutating.test(req.method || "") || !sameOrigin(req.url)) return req;
      return csrfToken().then(function (token) {
        req.headers = req.headers || {};
        if (token) req.headers["X-CSRF-Token"] = token;
        else delete req.headers["X-CSRF-Token"];
        return req;
      });
    },
  });
})();
"""


def docs_csp() -> str:
    """CSP of the docs page: the two pinned Swagger UI files, the same-origin init script, inline
    style ATTRIBUTES (React sets them), data: images from the stylesheet, same-origin fetches."""
    return "; ".join([
        "default-src 'none'",
        f"script-src 'self' {SWAGGER_UI_JS[0]}",
        f"style-src {SWAGGER_UI_CSS[0]}",
        "style-src-attr 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
        "object-src 'none'",
    ])


def swagger_ui_html(*, title: str, openapi_url: str, init_url: str) -> str:
    def esc(value: str) -> str:
        return (value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
                .replace(">", "&gt;"))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<link rel="stylesheet" href="{SWAGGER_UI_CSS[0]}" integrity="{SWAGGER_UI_CSS[1]}" crossorigin="anonymous" referrerpolicy="no-referrer">
</head>
<body>
<div id="swagger-ui" data-openapi-url="{esc(openapi_url)}"></div>
<script src="{SWAGGER_UI_JS[0]}" integrity="{SWAGGER_UI_JS[1]}" crossorigin="anonymous" referrerpolicy="no-referrer"></script>
<script src="{esc(init_url)}"></script>
</body>
</html>
"""


def install_api_docs(app: FastAPI, *, openapi_url: str, docs_url: str = "/api/docs") -> None:
    """Swagger UI at ``docs_url`` (call before any catch-all route is added)."""
    init_url = f"{docs_url}/swagger-init.js"
    html = swagger_ui_html(title=f"{app.title} - API docs", openapi_url=openapi_url,
                           init_url=init_url)

    @app.get(docs_url, include_in_schema=False)
    async def swagger_ui() -> HTMLResponse:
        return HTMLResponse(html, headers={"Content-Security-Policy": docs_csp()})

    @app.get(init_url, include_in_schema=False)
    async def swagger_init() -> Response:
        return Response(SWAGGER_INIT_JS, media_type="text/javascript; charset=utf-8")
