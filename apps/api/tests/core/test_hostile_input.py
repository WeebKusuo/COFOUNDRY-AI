"""Hostile client input that used to cost the server: a request path that stalled the access
log's redaction (audit S3) and out-of-range timestamps that became HTTP 500 (audit S4)."""

from __future__ import annotations

import base64
import json
import time

import pytest
from fastapi import APIRouter, Request
from pydantic import TypeAdapter, ValidationError

from cofoundry_api.core.errors import AppError
from cofoundry_api.core.models import StrictInput, UtcDateTime, parse_iso
from cofoundry_api.core.pagination import decode_cursor
from cofoundry_api.core.respond import send_data
from tests.core.logcapture import capture_logs

# Before year 1 (or after 9999) once converted to UTC: datetime.astimezone raised OverflowError.
OUT_OF_RANGE = ["0001-01-01T00:00:00+01:00", "9999-12-31T23:30:00-01:00"]


def _cursor(created_at: str) -> str:
    raw = json.dumps([created_at, "a" * 24]).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class WhenBody(StrictInput):
    when: UtcDateTime


when_router = APIRouter()


@when_router.post("/__test/when")
async def when(request: Request, body: WhenBody):
    return send_data(request, {"ok": True})


# ------------------------------------------------------------------ S3: access-log redaction
@pytest.mark.parametrize("prefix", ["/", "/api/v1/"])
async def test_a_hostile_request_path_does_not_stall_the_access_log(client, prefix):
    """Before: the access line's path went through a quadratic JWT pattern, ~1.3 s per request
    for 'eyJ-' * 16000 on any path (404, 401 and 429 answers are logged too)."""
    hostile = prefix + "eyJ-" * 16000
    best = float("inf")
    with capture_logs("cofoundry.http") as logs:
        for _ in range(3):
            started = time.perf_counter()
            r = await client.http.get(hostile)
            best = min(best, time.perf_counter() - started)
    assert r.status_code in (401, 404)
    access = [x for x in logs.records if x["msg"] == "request completed"]
    assert len(access) == 3 and all(len(x["path"]) <= 2001 for x in access)
    assert best < 0.5


# ------------------------------------------------------------------ S4: out-of-range timestamps
@pytest.mark.parametrize("value", OUT_OF_RANGE)
def test_out_of_range_timestamps_are_invalid_input_not_an_overflow(value):
    with pytest.raises(ValueError):
        parse_iso(value)
    with pytest.raises(ValidationError):
        TypeAdapter(UtcDateTime).validate_python(value)
    with pytest.raises(AppError) as err:
        decode_cursor(_cursor(value))
    assert err.value.field_errors == {"query.cursor": ["Invalid cursor."]}


async def test_out_of_range_cursor_and_body_dates_answer_422(make_app, api_client_factory,
                                                             create_user):
    app, c = make_app(overrides={"extra_routers": [when_router]})
    await create_user("ada@example.test", ["founder"], container_override=c)
    client = api_client_factory(app)
    assert (await client.login("ada@example.test")).status_code == 200
    for value in OUT_OF_RANGE:
        for path in ("/wallet/transactions", "/payments/orders"):
            r = await client.get(path, params={"cursor": _cursor(value)})
            assert r.status_code == 422, (path, r.text)
            assert r.json()["error"]["fieldErrors"] == {"query.cursor": ["Invalid cursor."]}
        r = await client.post("/__test/when", {"when": value})
        assert r.status_code == 422, r.text
        assert r.json()["error"]["fieldErrors"] == {"body.when": ["Date-time is out of range."]}
    r = await client.post("/__test/when", {"when": "2026-01-02T03:04:05Z"})
    assert r.status_code == 200
