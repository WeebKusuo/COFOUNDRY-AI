"""Response-model contract checks (M1), shared by the collaboration, safety and offers tests.

* ``assert_model``: a live response body validates against the route's documented model and
  dumps back to exactly the same JSON — no field the route sends is missing from the model,
  no required field is missing from the response, and every value has the documented type.
* ``schema_gaps``: OpenAPI operations of a router whose 2xx response has no JSON schema (or a
  204 that documents a body).
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel


def assert_model(model: type[BaseModel], body: dict[str, Any]) -> None:
    parsed = model.model_validate(body)
    assert parsed.model_dump(by_alias=True, mode="json", exclude_unset=True) == body


def schema_gaps(router) -> list[tuple[str, str, str]]:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    gaps: list[tuple[str, str, str]] = []
    for path, ops in app.openapi()["paths"].items():
        for method, op in ops.items():
            for code, resp in op.get("responses", {}).items():
                if not code.startswith("2"):
                    continue
                content = resp.get("content")
                if code == "204":
                    if content:
                        gaps.append((method.upper(), path, "204 documents a body"))
                    continue
                schema = (content or {}).get("application/json", {}).get("schema")
                if not schema:
                    gaps.append((method.upper(), path, code))
    return gaps


def operation_count(router) -> int:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return sum(len(ops) for ops in app.openapi()["paths"].values())
