"""Bounded PDF text extraction (port of apps/server/src/resumes/extract.ts).

The parser (pypdf, BSD-3-Clause; the Express server used pdf.js) runs in a separate process
(``_pdf_worker.py``, isolated interpreter mode) with a wall-clock timeout — the process is
killed on timeout — and, on POSIX, an address-space cap, so a hostile or pathological file
cannot exhaust the API process. At most ``max_concurrent`` extractions run at once; further
uploads wait their turn (bounds total memory). Only plain text strings leave the worker.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pypdf

from ..core.logs import get_logger
from ..shared import RESUME_LIMITS
from ..shared._jscompat import js_trim

PYPDF_VERSION = pypdf.__version__
EXTRACTOR_VERSION = f"pypdf-{PYPDF_VERSION}/text-v1"

log = get_logger("resumes")

WORKER = Path(__file__).with_name("_pdf_worker.py")

ExtractionFailure = Literal["encrypted", "malformed", "timeout", "resource_limit"]


@dataclass(frozen=True)
class ExtractionLimits:
    max_pages: int
    max_text_chars: int
    timeout_ms: int
    #: Worker memory limit (POSIX address-space cap = this + interpreter overhead).
    max_heap_mb: int
    #: Extractions running at once.
    max_concurrent: int = 2


DEFAULT_EXTRACTION_LIMITS = ExtractionLimits(
    max_pages=RESUME_LIMITS["maxPages"],
    max_text_chars=RESUME_LIMITS["maxTextChars"],
    timeout_ms=RESUME_LIMITS["extractionTimeoutMs"],
    max_heap_mb=256,
    max_concurrent=2,
)


@dataclass(frozen=True)
class ExtractionResult:
    ok: bool
    text: str = ""
    page_count: int = 0
    pages_processed: int = 0
    truncated: bool = False
    reason: ExtractionFailure | None = None


PdfTextExtractor = Callable[[bytes], Awaitable[ExtractionResult]]

_CONTROL = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]")
_SPACES = re.compile(r"[ \t ]+")
_AROUND_NEWLINE = re.compile(r" *\n *")
_MANY_NEWLINES = re.compile(r"\n{3,}")


def normalize_extracted_text(raw: str) -> str:
    """Collapses whitespace runs and strips control characters from extracted text."""
    out = unicodedata.normalize("NFKC", raw)
    out = _CONTROL.sub(" ", out)
    out = _SPACES.sub(" ", out)
    out = _AROUND_NEWLINE.sub("\n", out)
    out = _MANY_NEWLINES.sub("\n\n", out)
    return js_trim(out)


def _run_worker(data: bytes, limits: ExtractionLimits) -> ExtractionResult:
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(WORKER), str(limits.max_pages),
             str(limits.max_text_chars * 2), str(limits.max_heap_mb)],
            input=data,
            capture_output=True,
            timeout=limits.timeout_ms / 1000,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ExtractionResult(ok=False, reason="timeout")
    try:
        msg = json.loads(proc.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        if proc.returncode != 0 and b"MemoryError" not in proc.stderr:
            log.warning("pdf extraction worker failed", returncode=proc.returncode)
        reason: ExtractionFailure = "resource_limit" if b"MemoryError" in proc.stderr else "malformed"
        return ExtractionResult(ok=False, reason=reason)
    if not msg.get("ok"):
        return ExtractionResult(ok=False, reason=msg.get("reason", "malformed"))
    text = normalize_extracted_text(msg["text"])
    truncated = bool(msg["truncated"]) or len(text) > limits.max_text_chars
    return ExtractionResult(
        ok=True,
        text=text[: limits.max_text_chars],  # Array.from(text).slice: code points
        page_count=int(msg["pageCount"]),
        pages_processed=int(msg["pagesProcessed"]),
        truncated=truncated,
    )


def create_pdf_text_extractor(limits: ExtractionLimits = DEFAULT_EXTRACTION_LIMITS) -> PdfTextExtractor:
    size = max(1, limits.max_concurrent or 2)
    semaphore: asyncio.Semaphore | None = None

    async def extract(data: bytes) -> ExtractionResult:
        nonlocal semaphore
        if semaphore is None:
            semaphore = asyncio.Semaphore(size)
        async with semaphore:
            # A thread waits on the child process, so this works on every event loop.
            return await asyncio.to_thread(_run_worker, bytes(data), limits)

    return extract
