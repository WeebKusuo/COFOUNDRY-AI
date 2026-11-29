"""Isolated PDF text extraction worker (run as a separate process by ``extract.py``).

Usage: ``python -I _pdf_worker.py MAX_PAGES MAX_TEXT_CHARS MAX_HEAP_MB`` with the PDF bytes on
stdin; writes one JSON object to stdout. Imports only the standard library and pypdf (no
application code), so it runs with ``-I`` (isolated mode). The parent enforces the wall-clock
timeout by killing the process; on POSIX the address space is capped here as well, so a
hostile or pathological file cannot exhaust the API process. Only plain text leaves the worker.
"""

from __future__ import annotations

import io
import json
import logging
import sys

# String.prototype.trim whitespace (ECMAScript WhiteSpace + LineTerminator).
_JS_WS = "\t\n\x0b\x0c\r \xa0          " \
         "      　﻿"


def _limit_memory(max_heap_mb: int) -> None:
    try:
        import resource  # POSIX only
    except ImportError:
        return
    limit = (max_heap_mb + 256) * 1024 * 1024
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ValueError, OSError):
        pass


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=True))
    sys.stdout.flush()


def main() -> int:
    max_pages, max_chars, max_heap_mb = (int(a) for a in sys.argv[1:4])
    _limit_memory(max_heap_mb)
    logging.disable(logging.CRITICAL)  # pypdf warnings may echo document content
    data = sys.stdin.buffer.read()
    # Outside the try: a broken installation must fail loudly, not as "malformed".
    from pypdf import PasswordType, PdfReader

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            # Like pdf.js: a document that opens with the empty user password is readable.
            try:
                opened = reader.decrypt("") != PasswordType.NOT_DECRYPTED
            except Exception:  # noqa: BLE001
                opened = False
            if not opened:
                _emit({"ok": False, "reason": "encrypted"})
                return 0
        page_count = len(reader.pages)
        pages_processed = min(page_count, max_pages)
        text = ""
        truncated = page_count > max_pages
        for n in range(pages_processed):
            page_text = reader.pages[n].extract_text() or ""
            text += page_text.strip(_JS_WS) + "\n\n"
            if len(text) > max_chars:
                text = text[:max_chars]
                truncated = True
                break
        _emit({"ok": True, "text": text, "pageCount": page_count,
               "pagesProcessed": pages_processed, "truncated": truncated})
    except MemoryError:
        _emit({"ok": False, "reason": "resource_limit"})
    except RecursionError:
        _emit({"ok": False, "reason": "resource_limit"})
    except Exception:  # noqa: BLE001 — anything unreadable is "malformed"
        _emit({"ok": False, "reason": "malformed"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
