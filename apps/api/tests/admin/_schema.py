"""Response-model conformance: a response must validate against the ``response_model`` its route
declares (the OpenAPI contract), and must not carry fields the model does not document.

Routes return ``send_data(...)`` (a ready JSONResponse), so FastAPI never validates them; this
check is what keeps the documented models and the real payloads together.
"""

from __future__ import annotations

import importlib
from functools import cache
from typing import Any

import httpx
from fastapi.routing import APIRoute
from pydantic import TypeAdapter
from starlette.routing import Match

from cofoundry_api.core.http import API_PREFIX
from cofoundry_api.modules import MODULES


@cache
def api_routes() -> tuple[APIRoute, ...]:
    """Every module route, in mounting order (paths relative to ``/api/v1``)."""
    out: list[APIRoute] = []
    for path in MODULES:
        router = getattr(importlib.import_module(path), "router", None)
        if router is not None:
            out += [r for r in router.routes if isinstance(r, APIRoute)]
    return tuple(out)


def route_for(method: str, path: str) -> APIRoute:
    assert path.startswith(API_PREFIX), path
    scope = {"type": "http", "path": path[len(API_PREFIX):], "root_path": "", "method": method}
    for route in api_routes():
        if route.matches(scope)[0] == Match.FULL:
            return route
    raise AssertionError(f"no route serves {method} {path}")


def _undocumented(actual: Any, documented: Any, at: str = "$") -> list[str]:
    out: list[str] = []
    if isinstance(actual, dict) and isinstance(documented, dict):
        for key, value in actual.items():
            if key not in documented:
                out.append(f"{at}.{key}")
            else:
                out += _undocumented(value, documented[key], f"{at}.{key}")
    elif isinstance(actual, list) and isinstance(documented, list):
        for i, (a, d) in enumerate(zip(actual, documented, strict=False)):
            out += _undocumented(a, d, f"{at}[{i}]")
    return out


def documented(app, response: httpx.Response) -> Any:  # noqa: ARG001 (kept for call sites)
    """Asserts the response matches its route's response model; returns ``data``."""
    request = response.request
    route = route_for(request.method, request.url.path)
    assert route.response_model is not None, f"{request.method} {route.path}: no response_model"
    body = response.json()
    adapter = TypeAdapter(route.response_model)
    model = adapter.validate_python(body)  # raises with the mismatching fields
    dumped = adapter.dump_python(model, by_alias=True, mode="json")
    missing = _undocumented(body, dumped)
    assert not missing, f"{request.method} {route.path}: undocumented fields {missing}"
    return body["data"]
