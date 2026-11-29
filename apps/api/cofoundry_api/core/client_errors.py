"""Browser crash reports: ``POST /api/v1/client-errors`` (contract C5).

The SPA reports uncaught errors, unhandled promise rejections, React render crashes and failed
script/chunk loads, so website failures reach operators like API failures do. Nothing is stored:
each report becomes one ERROR line under component ``web`` (``event=web.client_error``) and the
``web.client_error`` / ``web.client_error.<kind>`` counters of ``cofoundry_events_total``.

* Public (crashes happen on the sign-in page too) and CSRF-exempt: reports are sent with
  ``navigator.sendBeacon`` / ``fetch(..., {keepalive: true})``, which cannot add headers and run
  while the page is failing or unloading. The exact ``Origin`` is still required (cross-site pages
  cannot post), the body must be JSON (``application/json``) of at most 8 KiB, and unknown fields
  are refused (422).
* Rate limited per client IP (10 per minute) and process-wide (300 per minute, bounding the log
  volume of a distributed flood); never counted as user activity for the idle timeout.
* Every free-text field is scrubbed again here — query strings and fragments, e-mail addresses,
  long opaque tokens and credential patterns — the client is asked to send no personal data, but
  it is never trusted to.
"""

from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import Field

from .deps import Ctr, client_ip_of, user_agent_of
from .http import ip_key
from .logs import get_logger, redact_text
from .models import StrictInput
from .respond import no_content

log = get_logger("web")
router = APIRouter(tags=["observability"])

ClientErrorKind = Literal["error", "unhandledrejection", "react", "resource"]
CLIENT_ERROR_KINDS: tuple[str, ...] = ("error", "unhandledrejection", "react", "resource")
UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class ClientErrorReport(StrictInput):
    """One browser-side failure. Send route TEMPLATES (``/founder/briefs/:id``), never URLs with
    query strings, and no user data in ``message``."""

    kind: ClientErrorKind = Field(description="error | unhandledrejection | react | resource")
    message: str = Field(max_length=500, description="Error message (at most 500 characters).")
    route: str = Field(max_length=200, description="Route template where it happened.")
    stack: str | None = Field(default=None, max_length=4000,
                              description="Stack trace (at most 4000 characters).")
    build_id: str | None = Field(default=None, min_length=1, max_length=64,
                                 pattern=r"^[A-Za-z0-9._:+-]+$",
                                 description="Web build identifier (version or commit).")
    last_request_id: str | None = Field(default=None, pattern=UUID_PATTERN,
                                        description="requestId of the last API response seen.")


# Every pattern runs on up to 4000 attacker-chosen characters ON THE EVENT LOOP, so each must be
# linear: a match may only start where a run of its characters starts (negative lookbehind) and the
# runs are consumed possessively (``*+``/``++``, Python 3.11+), so a run without the delimiter the
# pattern needs is scanned once instead of once per start position (the earlier patterns took
# ~1.6 s on ``"/" * 4000``, stalling every other request).
_PATH_CHAR = r"[^\s?#\"'<>()]"
# A URL or path (a run containing "/") followed by a query string or fragment: the tail is dropped.
_URL_TAIL = re.compile(
    rf"(?<!{_PATH_CHAR})((?={_PATH_CHAR}*/){_PATH_CHAR}*+)[?#][^\s\"'<>()]*+"
)
_EMAIL_CHAR = r"[^\s@\"'<>()\[\],;:]"
_EMAIL = re.compile(rf"(?<!{_EMAIL_CHAR}){_EMAIL_CHAR}++@{_EMAIL_CHAR}+\.[A-Za-z]{{2,}}")
_OPAQUE = re.compile(r"[A-Za-z0-9_\-]{40,}|\b[A-Fa-f0-9]{32,}\b")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def scrub_client_text(value: str, max_chars: int) -> str:
    """Removes what must never reach the logs from browser-supplied text."""
    s = _CONTROL.sub(" ", value)
    s = _URL_TAIL.sub(r"\1", s)
    s = _EMAIL.sub("[email]", s)
    s = _OPAQUE.sub("[redacted]", s)
    return redact_text(s, max_chars=max_chars)


@router.post(
    "/client-errors",
    status_code=204,
    response_class=Response,
    responses={204: {"description": "Reported (nothing is returned)."}},
    summary="Report a browser-side error",
)
async def report_client_error(request: Request, body: ClientErrorReport, c: Ctr) -> Response:
    c.limits.client_errors.hit(ip_key(client_ip_of(request)))
    c.limits.client_errors_global.hit("all")
    route = body.route.split("?", 1)[0].split("#", 1)[0]
    fields: dict[str, object] = {
        "event": "web.client_error",
        "kind": body.kind,
        "clientMessage": scrub_client_text(body.message, 500),
        "route": scrub_client_text(route, 200),
    }
    if body.stack:
        fields["stack"] = scrub_client_text(body.stack, 4000)
    if body.build_id:
        fields["buildId"] = body.build_id
    if body.last_request_id:
        fields["lastRequestId"] = body.last_request_id.lower()
    ua = user_agent_of(request)
    if ua:
        fields["userAgent"] = scrub_client_text(ua, 200)
    log.error("browser error reported", **fields)
    c.metrics.count("web.client_error")
    c.metrics.count(f"web.client_error.{body.kind}")
    return no_content()
