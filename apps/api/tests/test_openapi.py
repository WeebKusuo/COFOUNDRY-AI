"""The published OpenAPI contract (audits M1, L1, L56).

* errors are documented with the envelope the API really sends, request headers and binary
  bodies are declared;
* every success response has a schema (each package adds ``response_model=Envelope[...]`` to
  its own routes; this test lists the operations that still have none);
* docs/api/openapi.fastapi.json is what the code generates (regenerate with
  ``cd apps/api && .venv/Scripts/python scripts/export_openapi.py``).
"""

from __future__ import annotations

import json

import pytest
import pytest_asyncio

from cofoundry_api.config import REPO_ROOT
from cofoundry_api.core.http import CSRF_EXEMPT_ROUTES, MUTATING, PUBLIC_ROUTES, RAW_BODY_ROUTES
from cofoundry_api.core.openapi import BINARY_RESPONSES
from cofoundry_api.main import build_openapi_document

COMMITTED = REPO_ROOT / "docs" / "api" / "openapi.fastapi.json"
V1 = "/api/v1"


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def doc():
    return json.loads(json.dumps(await build_openapi_document()))


def operations(doc):
    for path, item in doc["paths"].items():
        for method, op in item.items():
            yield method.upper(), path, op


def header_refs(op) -> set[str]:
    return {p["$ref"].rsplit("/", 1)[-1] for p in op.get("parameters", []) if "$ref" in p}


async def test_errors_use_the_real_envelope_on_every_operation(doc):
    text = json.dumps(doc)
    assert "HTTPValidationError" not in text  # FastAPI's {detail: [...]} is never sent
    envelope = doc["components"]["schemas"]["ErrorEnvelope"]
    assert envelope["required"] == ["error", "requestId"]
    detail = doc["components"]["schemas"]["ErrorDetail"]
    assert {"VALIDATION_FAILED", "CSRF_INVALID", "RATE_LIMITED"} <= set(
        detail["properties"]["code"]["enum"])
    for method, path, op in operations(doc):
        responses = op["responses"]
        assert "5XX" in responses, (method, path)
        if path == f"{V1}/health":
            continue
        for status in ("400", "404", "422", "429"):
            assert responses[status]["$ref"].startswith("#/components/responses/"), (method, path)
        if path.startswith(V1 + "/"):
            assert "401" in responses and "403" in responses, (method, path)
        assert ("413" in responses) == (method in MUTATING), (method, path)
    limited = doc["components"]["responses"]["RateLimited"]
    assert "Retry-After" in limited["headers"] and "X-Request-Id" in limited["headers"]
    assert "402" in doc["paths"][f"{V1}/interviews"]["post"]["responses"]


async def test_mutations_declare_csrf_idempotency_and_interview_client_headers(doc):
    for method, path, op in operations(doc):
        if not path.startswith(V1 + "/"):
            continue
        rel = f"{method} {path[len(V1):]}"
        refs = header_refs(op)
        if method in MUTATING and rel not in CSRF_EXEMPT_ROUTES:
            assert "CsrfToken" in refs, rel
        else:
            assert "CsrfToken" not in refs, rel
    paths = doc["paths"]
    for create in (f"{V1}/startups", f"{V1}/interviews", f"{V1}/offers"):
        assert "IdempotencyKey" in header_refs(paths[create]["post"]), create
    assert "IdempotencyKey" not in header_refs(paths[f"{V1}/auth/login"]["post"])
    assert "InterviewClientRequired" in header_refs(paths[f"{V1}/interviews/{{iid}}/start"]["post"])
    assert "InterviewClient" in header_refs(paths[f"{V1}/interviews/{{iid}}"]["get"])
    params = doc["components"]["parameters"]
    assert params["CsrfToken"]["name"] == "X-CSRF-Token" and params["CsrfToken"]["required"]
    assert params["IdempotencyKey"]["schema"]["format"] == "uuid"


async def test_public_operations_need_no_session(doc):
    assert doc["security"] == [{"sessionCookie": []}]
    assert doc["components"]["securitySchemes"]["sessionCookie"]["in"] == "cookie"
    for method, path, op in operations(doc):
        rel = f"{method} {path[len(V1):]}" if path.startswith(V1) else None
        public = rel is None or rel in PUBLIC_ROUTES
        assert (op.get("security") == []) == public, (method, path)
    errors = doc["paths"][f"{V1}/client-errors"]["post"]
    assert errors["security"] == [] and "204" in errors["responses"]


async def test_binary_bodies_are_declared_with_their_media_types(doc):
    paths = doc["paths"]
    for (method, path), (media, _) in BINARY_RESPONSES.items():
        assert path in paths, f"BINARY_RESPONSES entry for a route that does not exist: {path}"
        content = paths[path][method.lower()]["responses"]["200"]["content"]
        assert list(content) == [media]
    resume = paths[f"{V1}/candidate/resume/file"]["get"]["responses"]["200"]["content"]
    assert "application/pdf" in resume
    upload = paths[f"{V1}/candidate/resume"]["put"]["requestBody"]
    assert list(upload["content"]) == ["application/pdf"] and upload["required"]
    audio = paths[f"{V1}/interviews/{{iid}}/turns/{{n}}/audio"]["post"]["requestBody"]["content"]
    assert "audio/webm" in audio and "audio/wav" in audio
    documented_raw = sum(1 for _, _, op in operations(doc) if "BinaryBody" in json.dumps(
        op.get("requestBody", {})))
    assert documented_raw == len(RAW_BODY_ROUTES)


async def test_every_success_response_has_a_schema(doc):
    """Each feature package declares response_model=Envelope[...] / ListEnvelope[...] on its own
    routes (the routes keep returning send_data); this lists the ones still undocumented."""
    offenders = []
    for method, path, op in operations(doc):
        for status, resp in op["responses"].items():
            if not status.startswith("2") or status == "204":
                continue
            content = resp.get("content") or {}
            if not content or any(not media.get("schema") for media in content.values()):
                offenders.append(f"{method} {path} -> {status}")
    assert not offenders, "operations without a response schema:\n  " + "\n  ".join(offenders)


async def test_committed_document_matches_the_code(doc):
    committed = json.loads(COMMITTED.read_text("utf-8"))
    if committed == doc:
        return
    live_ops = {(m, p) for m, p, _ in operations(doc)}
    file_ops = {(m, p) for m, p, _ in operations(committed)}
    changed = sorted(f"{m} {p}" for m, p in live_ops & file_ops
                     if committed["paths"][p][m.lower()] != doc["paths"][p][m.lower()])
    pytest.fail(
        "docs/api/openapi.fastapi.json is stale; regenerate it with "
        "`cd apps/api && .venv/Scripts/python scripts/export_openapi.py`.\n"
        f"only in the code: {sorted(f'{m} {p}' for m, p in live_ops - file_ops)}\n"
        f"only in the file: {sorted(f'{m} {p}' for m, p in file_ops - live_ops)}\n"
        f"changed operations: {changed[:40]}"
        + ("" if changed or live_ops != file_ops else "\n(components or info differ)")
    )


async def test_the_export_ignores_the_shell_environment(doc, monkeypatch):
    """A stray (even invalid) setting in the developer's or CI's shell can neither crash the
    export nor change the document (before the fix SESSION_TTL_SECONDS=86400 raised ConfigError)."""
    import os

    stray = {"SESSION_TTL_SECONDS": "86400", "SIGNUP_ENABLED": "false", "API_DOCS": "false",
             "NODE_ENV": "production", "PAYMENTS_ENABLED": "not-a-bool"}
    for name, value in stray.items():
        monkeypatch.setenv(name, value)
    again = json.loads(json.dumps(await build_openapi_document()))
    assert again == doc
    # and the environment itself is left untouched
    assert {name: os.environ.get(name) for name in stray} == stray
