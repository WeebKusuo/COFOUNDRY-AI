"""Candidate resume contracts (Phase 4 amendment to v3.0, which originally deferred uploads).

Port of ``packages/shared/src/resume.ts``.

A candidate may store one private PDF resume. The server validates it, extracts its text in a
bounded worker and keeps versioned metadata. Only the candidate can download the file; founders
never receive the file or its text. The extracted text — with contact details removed — is the
input for future resume-based interview question generation, which must check availability
(resume_interview_readiness) before starting.

The regular expressions are kept verbatim from the TS source and compiled with JavaScript
semantics (ASCII ``\\b``/``\\d``, ECMAScript ``\\s``) via ``_jscompat.compile_js_regex``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict

from ._jscompat import compile_js_regex, js_number_to_string, js_to_fixed, js_trim

__all__ = [
    "RESUME_LIMITS",
    "RESUME_CONTENT_TYPE",
    "RESUME_POLICY_VERSION",
    "RESUME_CONSENT_HEADER",
    "RESUME_EXPECTED_VERSION_HEADER",
    "RESUME_FILENAME_HEADER",
    "RESUME_PROCESSING_NOTICE",
    "RESUME_EXTRACTION_STATUSES",
    "ResumeExtractionStatus",
    "ResumeExtraction",
    "ResumeMetadata",
    "CandidateResumeData",
    "ContactRedactionCounts",
    "ContactRedactionResult",
    "redact_contact_details",
    "sanitize_resume_filename",
    "ResumeInterviewReady",
    "ResumeInterviewNotReady",
    "ResumeInterviewReadiness",
    "resume_interview_readiness",
    "format_bytes",
]

RESUME_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        # Strict upload size limit.
        "maxBytes": 5 * 1024 * 1024,
        # Pages processed for text; later pages are ignored and the extraction is marked truncated.
        "maxPages": 10,
        # Stored extracted text, in characters; longer text is truncated.
        "maxTextChars": 30_000,
        # Wall-clock limit for one extraction.
        "extractionTimeoutMs": 15_000,
        "filenameMax": 120,
        # Upload/replace rate limit per candidate.
        "uploadsPerHour": 10,
    }
)

RESUME_CONTENT_TYPE: Final = "application/pdf"

# Version of the resume-processing notice the candidate consents to on upload.
RESUME_POLICY_VERSION: Final = "resume-processing-v1"

# Header carrying the consent version on upload (the body is the PDF itself).
RESUME_CONSENT_HEADER: Final = "X-Resume-Consent"
# Header carrying the optimistic-concurrency version on upload (0 = no resume yet).
RESUME_EXPECTED_VERSION_HEADER: Final = "X-Expected-Version"
# Header carrying the original file name, URI-encoded. Display only — never a storage path.
RESUME_FILENAME_HEADER: Final = "X-Filename"

RESUME_PROCESSING_NOTICE: Final = (
    "Your resume is stored privately. Only you can download it — founders never receive the file "
    "or its text. CoFoundry extracts the text so a future interview you accept can ask questions "
    "about your experience; email addresses, phone numbers and links are removed before that "
    "text is used. Delete it at any time: the file and the extracted text are removed."
)

# succeeded: text was extracted. no_text: the PDF opened but contains no extractable text (for
# example a scanned image; there is no OCR), so resume-based questions are unavailable.
# PDFs that cannot be opened (malformed, encrypted, too slow) are rejected and never stored.
RESUME_EXTRACTION_STATUSES: Final = ("succeeded", "no_text")
ResumeExtractionStatus = Literal["succeeded", "no_text"]


class ResumeExtraction(TypedDict):
    status: ResumeExtractionStatus
    #: Extractor implementation and version, recorded for reproducibility.
    extractorVersion: str
    pageCount: int
    pagesProcessed: int
    textChars: int
    #: True when pages or characters beyond the limits were ignored.
    truncated: bool
    #: SHA-256 of the stored extracted text (hex); identifies the exact text used later.
    textSha256: str
    extractedAt: str


class ResumeMetadata(TypedDict):
    #: Increments on every upload or replacement; never reused, even after deletion.
    version: int
    #: Sanitised display name.
    filename: str
    sizeBytes: int
    #: SHA-256 of the uploaded file (hex).
    fileSha256: str
    uploadedAt: str
    extraction: ResumeExtraction


class CandidateResumeData(TypedDict):
    """GET /candidate/resume (and the response to upload)."""

    resume: ResumeMetadata | None
    #: The last version number issued (0 if never uploaded); the next upload expects it.
    currentVersion: int
    #: True while an active resume-processing consent record exists.
    consent: bool
    policyVersion: Literal["resume-processing-v1"]


class ContactRedactionCounts(TypedDict):
    emails: int
    phones: int
    urls: int


class ContactRedactionResult(TypedDict):
    text: str
    redactions: ContactRedactionCounts


# Every quantifier is bounded so matching stays linear on hostile input (no catastrophic
# backtracking on long runs without an "@" or a separator).
_EMAIL: Final = compile_js_regex(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}", "g")
_URL_LIKE: Final = compile_js_regex(r"\b(?:https?:\/\/|www\.)[^\s<>()]{1,2048}", "gi")
# Links written without a scheme, e.g. "linkedin.com/in/jane" or "github.com/jane". Limited to
# common TLDs so technology names such as "Node.js/Express" are not mistaken for links.
_BARE_LINK: Final = compile_js_regex(
    r"\b(?:[a-z0-9-]{1,63}\.){1,5}(?:com|org|net|io|dev|in|co|me|ai|app|edu|gov|info|xyz|tech|site|page|uk|us|so|sh)\/[^\s<>()]{0,2048}",
    "gi",
)
_PROFILE_HOSTS: Final = compile_js_regex(
    r"\b(?:linkedin\.com|github\.com|gitlab\.com|bitbucket\.org|behance\.net|dribbble\.com)\b",
    "gi",
)
# A run of digits and phone separators; bounded, so matching stays linear.
_PHONE_RUN: Final = compile_js_regex(r"\+?\(?\d[\d ().-]{8,60}\d", "g")
_SPACE_SPLIT: Final = compile_js_regex(r"(\s+)")
_TRAILING_PUNCTUATION: Final = compile_js_regex(r"[.,;:!?]+$")
_ASCII_DIGITS: Final = frozenset("0123456789")


def _digit_count(s: str) -> int:
    # s.replace(/\D/g, '').length — \D is "not an ASCII digit" in JS.
    return sum(1 for ch in s if ch in _ASCII_DIGITS)


def _redact_phone_run(run: str, counts: ContactRedactionCounts) -> str:
    """Within one run of digits and separators, redact every whitespace-separated group of 10-15
    digits ("+91 98765 43210"), including several numbers in a row or a number next to a year.
    Shorter leftovers (years, ranges) are kept."""
    if _digit_count(run) < 10:
        return run
    parts = _SPACE_SPLIT.split(run)  # keep separators so the text layout survives
    out: list[str] = []
    i = 0
    while i < len(parts):
        if _digit_count(parts[i]) == 0:
            out.append(parts[i])  # a separator between numbers stays as written
            i += 1
            continue
        digits = 0
        j = i
        best = -1
        # Extend the group token by token while it can still be a phone number.
        while j < len(parts):
            d = _digit_count(parts[j])
            if digits + d > 15:
                break
            digits += d
            if digits >= 10 and d > 0:
                best = j
            j += 1
        if best >= 0:
            counts["phones"] += 1
            out.append("[phone removed]")
            i = best + 1
        else:
            out.append(parts[i])
            i += 1
    return "".join(out)


def redact_contact_details(text: str) -> ContactRedactionResult:
    """Data minimisation for AI inputs (Section 23): remove email addresses, phone numbers and
    links from resume text.

    Names cannot be removed reliably by pattern and are not attempted; callers must not send
    identity fields alongside the text. Deterministic, no network access.
    """
    counts: ContactRedactionCounts = {"emails": 0, "phones": 0, "urls": 0}

    def link(m: re.Match[str]) -> str:
        counts["urls"] += 1
        # Sentence punctuation after a link is not part of it.
        trailing = _TRAILING_PUNCTUATION.search(m.group(0))
        return f"[link removed]{trailing.group(0) if trailing else ''}"

    def email(_m: re.Match[str]) -> str:
        counts["emails"] += 1
        return "[email removed]"

    out = _EMAIL.sub(email, text)
    out = _URL_LIKE.sub(link, out)
    out = _BARE_LINK.sub(link, out)
    out = _PROFILE_HOSTS.sub(link, out)
    out = _PHONE_RUN.sub(lambda m: _redact_phone_run(m.group(0), counts), out)
    return {"text": out, "redactions": counts}


_PATH_SEPARATORS: Final = compile_js_regex(r"[\\/]")
_UNSAFE_FILENAME_CHARS: Final = compile_js_regex(r"[\u0000-\u001f\u007f<>:\"|?*]", "g")
_WHITESPACE_RUN: Final = compile_js_regex(r"\s+", "g")
_LEADING_DOTS: Final = compile_js_regex(r"^\.+")
_PDF_SUFFIX: Final = compile_js_regex(r"\.pdf$", "i")


def sanitize_resume_filename(raw: str | None) -> str:
    """Safe display filename: last path segment only, control and reserved characters replaced,
    whitespace collapsed, ".pdf" enforced, bounded length. Never used to build a storage path."""
    name = unicodedata.normalize("NFKC", raw if raw is not None else "")
    name = _PATH_SEPARATORS.split(name)[-1]
    name = _UNSAFE_FILENAME_CHARS.sub("_", name)
    name = js_trim(_WHITESPACE_RUN.sub(" ", name))
    name = _LEADING_DOTS.sub("", name, count=1)
    base = _PDF_SUFFIX.sub("", name, count=1)
    if base == "":
        base = "resume"
    # Bound by UTF-16 length (what databases and String.length count), never splitting a code point.
    maximum = RESUME_LIMITS["filenameMax"] - 4
    bounded: list[str] = []
    length = 0
    for ch in base:
        units = 2 if ord(ch) > 0xFFFF else 1
        if length + units > maximum:
            break
        bounded.append(ch)
        length += units
    return "".join(bounded) + ".pdf"


class ResumeInterviewReady(TypedDict):
    ready: Literal[True]
    version: int
    textSha256: str


class ResumeInterviewNotReady(TypedDict):
    ready: Literal[False]
    reason: Literal["no_resume", "no_text", "consent_missing"]


#: Why a resume-based interview can or cannot start (checked before any question generation).
ResumeInterviewReadiness = ResumeInterviewReady | ResumeInterviewNotReady


def resume_interview_readiness(
    state: CandidateResumeData | Mapping[str, Any],
) -> ResumeInterviewReadiness:
    # `!state.resume` / `!state.consent`: a missing key behaves like JS `undefined`.
    resume = state.get("resume")
    if resume is None:
        return {"ready": False, "reason": "no_resume"}
    if not state.get("consent"):
        return {"ready": False, "reason": "consent_missing"}
    if resume["extraction"]["status"] != "succeeded":
        return {"ready": False, "reason": "no_text"}
    return {
        "ready": True,
        "version": resume["version"],
        "textSha256": resume["extraction"]["textSha256"],
    }


def format_bytes(size: int | float) -> str:
    """``1536 -> "2 KB"``: uses JS ``toFixed`` rounding (ties away from zero), not banker's."""
    if size < 1024:
        return f"{js_number_to_string(size)} B"
    if size < 1024 * 1024:
        return f"{js_to_fixed(size / 1024, 0)} KB"
    return f"{js_to_fixed(size / (1024 * 1024), 1)} MB"
