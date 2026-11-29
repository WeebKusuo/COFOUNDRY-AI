"""Candidate-only resume routes (port of apps/server/src/http/routes/resumes.ts).

The upload is the ONLY route that accepts a non-JSON body: a raw ``application/pdf`` request
(never multipart), capped at RESUME_LIMITS.maxBytes, after session, Origin and CSRF checks have
already passed.
"""

from __future__ import annotations

import re
import urllib.parse

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..core.deps import Ctr, require_role
from ..core.errors import AppError
from ..core.http import API_PREFIX, register_raw_body_route
from ..core.models import Envelope
from ..core.respond import no_content, send_data
from ..shared import (
    RESUME_CONSENT_HEADER,
    RESUME_CONTENT_TYPE,
    RESUME_EXPECTED_VERSION_HEADER,
    RESUME_FILENAME_HEADER,
    RESUME_LIMITS,
)
from ..shared._jscompat import utf16_slice
from .models import CandidateResumeData, ResumeTextData
from .service import ResumeUpload

RESUME_UPLOAD_PATH = "/candidate/resume"
UPLOAD_LIMITER = "resume_upload"

router = APIRouter(tags=["resumes"])

register_raw_body_route(
    "PUT", re.escape(f"{API_PREFIX}{RESUME_UPLOAD_PATH}"), (RESUME_CONTENT_TYPE,),
    RESUME_LIMITS["maxBytes"],
)

_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")

# --- OpenAPI documentation of the non-JSON bodies (no effect on request handling) ---
_PDF = {"schema": {"type": "string", "format": "binary"}}
_UPLOAD_DOC = {
    "requestBody": {
        "required": True,
        "description": f"The PDF itself (raw body, never multipart), at most "
                       f"{RESUME_LIMITS['maxBytes']} bytes.",
        "content": {RESUME_CONTENT_TYPE: _PDF},
    },
    "parameters": [
        {"name": RESUME_CONSENT_HEADER, "in": "header", "required": True,
         "description": "The resume-processing policy version the candidate agreed to.",
         "schema": {"type": "string"}},
        {"name": RESUME_EXPECTED_VERSION_HEADER, "in": "header", "required": True,
         "description": "The current resume version (currentVersion; 0 before the first upload).",
         "schema": {"type": "string", "pattern": "^[0-9]{1,9}$"}},
        {"name": RESUME_FILENAME_HEADER, "in": "header", "required": False,
         "description": "The original file name, percent-encoded (encodeURIComponent).",
         "schema": {"type": "string"}},
    ],
}


class PdfResponse(Response):
    """Documentation class: the download answers the PDF bytes, not JSON."""

    media_type = RESUME_CONTENT_TYPE


def decode_filename(raw: str | None) -> str | None:
    """``decodeURIComponent(raw).slice(0, 512)``; malformed encodings mean "no name"."""
    if not raw:
        return None
    if _PERCENT.search(raw):
        return None
    try:
        decoded = urllib.parse.unquote(raw, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    return utf16_slice(decoded, 512)


def expected_version(raw: str | None) -> int:
    if raw is None or not re.fullmatch(r"[0-9]{1,9}", raw):
        raise AppError(
            "VALIDATION_FAILED", "Some fields are invalid.",
            field_errors={f"headers.{RESUME_EXPECTED_VERSION_HEADER}":
                          ["Send the current resume version."]},
        )
    return int(raw)


def _encode_uri_component(value: str) -> str:
    return urllib.parse.quote(value, safe="-_.!~*'()")


def attachment(filename: str) -> str:
    """RFC 6266 Content-Disposition with an ASCII fallback and a UTF-8 name."""
    # JS regexes without the u flag work on UTF-16 code units: astral characters become "__".
    ascii_name = "".join(
        ("__" if ord(ch) > 0xFFFF else "_") if not (0x20 <= ord(ch) <= 0x7E) else ch
        for ch in filename
    )
    ascii_name = re.sub(r'["\\]', "_", ascii_name)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{_encode_uri_component(filename)}"


@router.get(RESUME_UPLOAD_PATH, response_model=Envelope[CandidateResumeData])
async def get_resume(request: Request, c: Ctr, user=require_role("candidate")):
    return send_data(request, await c.resumes.get(user))


@router.put(RESUME_UPLOAD_PATH, response_model=Envelope[CandidateResumeData],
            openapi_extra=_UPLOAD_DOC)
async def upload_resume(request: Request, c: Ctr, user=require_role("candidate")):
    """Body: the PDF itself. Headers: X-Resume-Consent, X-Expected-Version, X-Filename."""
    c.limits.get(UPLOAD_LIMITER).hit(f"resume:{user.id}")
    # Rejects anything but a raw application/pdf body before a single byte is read.
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype != RESUME_CONTENT_TYPE:
        raise AppError("VALIDATION_FAILED", "Upload a PDF file.",
                       field_errors={"file": ["Upload a PDF file."]})
    data = await request.body()
    if len(data) > RESUME_LIMITS["maxBytes"]:
        raise AppError("BODY_TOO_LARGE", "The request body is too large.")
    result = await c.resumes.upload(user, ResumeUpload(
        data=data,
        filename=decode_filename(request.headers.get(RESUME_FILENAME_HEADER)),
        consent_version=request.headers.get(RESUME_CONSENT_HEADER),
        expected_version=expected_version(request.headers.get(RESUME_EXPECTED_VERSION_HEADER)),
    ))
    return send_data(request, result)


@router.delete(RESUME_UPLOAD_PATH, status_code=204)
async def delete_resume(c: Ctr, user=require_role("candidate")):
    await c.resumes.remove(user)
    return no_content()


@router.get(
    f"{RESUME_UPLOAD_PATH}/file", response_class=PdfResponse,
    responses={200: {"description": "The original PDF, as an attachment.",
                     "content": {RESUME_CONTENT_TYPE: _PDF}}},
)
async def download_resume(c: Ctr, user=require_role("candidate")):
    data, filename = await c.resumes.file(user)
    return Response(
        content=data,
        status_code=200,
        media_type=RESUME_CONTENT_TYPE,
        headers={
            "Content-Disposition": attachment(filename),
            # Never rendered inline by this origin; downloaded as a file.
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


@router.get(f"{RESUME_UPLOAD_PATH}/text", response_model=Envelope[ResumeTextData])
async def resume_text(request: Request, c: Ctr, user=require_role("candidate")):
    return send_data(request, await c.resumes.text(user))
