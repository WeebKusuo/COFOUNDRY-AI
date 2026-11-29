"""Best-effort minimisation of personal and secret data before text is sent to a third-party AI
provider (Phase 9).

Port of ``packages/shared/src/redaction.ts``.

This is NOT anonymisation and does not guarantee that all personal data is removed: names in
free text, addresses without labels and unusual identifiers can remain. Callers must still send
no identity fields (ids, email, account data) alongside the text.

Deterministic, no network access, every quantifier bounded (linear on hostile input).

The regular expressions are kept verbatim from the TS source and compiled with JavaScript
semantics via ``_jscompat.compile_js_regex``. The name matchers use the JS ``u`` flag with
``\\p{L}``/``\\p{N}`` lookarounds, which Python's ``re`` cannot express; they are implemented with
an explicit Unicode-category boundary check instead.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import Final, TypedDict

from ._jscompat import compile_js_regex, js_trim, utf16_len, utf16_slice
from .resume import redact_contact_details

__all__ = [
    "AiRedactionCounts",
    "AiRedactionResult",
    "redact_for_ai",
    "looks_like_prompt_injection",
]


class AiRedactionCounts(TypedDict):
    emails: int
    phones: int
    urls: int
    credentials: int
    governmentIds: int
    names: int
    labelledPersonalFields: int


class AiRedactionResult(TypedDict):
    text: str
    counts: AiRedactionCounts


_PRIVATE_KEY: Final = compile_js_regex(
    r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----[\s\S]{0,10000}?-----END [A-Z ]{0,40}PRIVATE KEY-----",
    "g",
)
_CONNECTION_CREDENTIALS: Final = compile_js_regex(
    r"\b[a-z][a-z0-9+.-]{1,20}:\/\/[^\s:@/]{1,100}:[^\s@/]{1,200}@", "gi"
)
_AWS_KEY: Final = compile_js_regex(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", "g")
_PREFIXED_TOKEN: Final = compile_js_regex(
    r"\b(?:sk|pk|rk|gsk|ghp|gho|ghu|ghs|github_pat|glpat|xox[abposr])[-_][A-Za-z0-9_-]{16,200}", "g"
)
_JWT: Final = compile_js_regex(
    r"\beyJ[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{8,2000}\.[A-Za-z0-9_-]{8,2000}", "g"
)
_BEARER: Final = compile_js_regex(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,2000}=*", "gi")
_SECRET_ASSIGNMENT: Final = compile_js_regex(
    r"""\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token)(\s{0,5}[:=]\s{0,5})(["']?)[^\s"']{4,200}\3""",
    "gi",
)

_AADHAAR: Final = compile_js_regex(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b", "g")
_PAN: Final = compile_js_regex(r"\b[A-Z]{5}\d{4}[A-Z]\b", "g")
_SSN: Final = compile_js_regex(r"\b\d{3}-\d{2}-\d{4}\b", "g")

_LABELLED_FIELD: Final = compile_js_regex(
    r"^([ \t]{0,20}(?:full name|name|address|home address|date of birth|dob|birth date|nationality|gender|marital status|religion|father'?s name|mother'?s name)[ \t]{0,5}[:-][ \t]{0,5})[^\n]{1,300}$",
    "gim",
)

_JS_WS_RUN: Final = compile_js_regex(r"\s+", "g")


def _is_letter_or_number(ch: str) -> bool:
    """``\\p{L}`` or ``\\p{N}`` (general category L* or N*)."""
    return unicodedata.category(ch)[0] in ("L", "N")


class _NameMatcher:
    """``new RegExp(`(?<![\\p{L}\\p{N}])${escaped}(?![\\p{L}\\p{N}])`, 'gu' | 'giu')``.

    The literal is located with ``re`` and the lookarounds are checked against the Unicode
    general category; a rejected candidate retries one position later, exactly like the regex
    scanner would.
    """

    def __init__(self, literal: str, *, ignore_case: bool) -> None:
        # The u+i flags fold case with Unicode simple case folding; Python's re.IGNORECASE
        # (Unicode mode) applies the equivalent simple case-insensitive matching.
        self._pattern = re.compile(re.escape(literal), re.IGNORECASE if ignore_case else 0)

    def sub(self, replace: Callable[[], str], text: str) -> str:
        out: list[str] = []
        last = 0
        pos = 0
        n = len(text)
        while pos <= n:
            m = self._pattern.search(text, pos)
            if m is None:
                break
            start, end = m.span()
            if (start > 0 and _is_letter_or_number(text[start - 1])) or (
                end < n and _is_letter_or_number(text[end])
            ):
                pos = start + 1
                continue
            out.append(text[last:start])
            out.append(replace())
            last = pos = end if end > start else end + 1
        out.append(text[last:])
        return "".join(out)


def _name_matchers(known_names: Sequence[str]) -> list[_NameMatcher]:
    """Names known to belong to the participants (e.g. the account display name).

    Full multi-word names are removed case-insensitively; single words only when written with
    the same capitalisation and at least 3 letters long, so ordinary technical words ("dev",
    "node") are not damaged.
    """
    out: list[_NameMatcher] = []
    seen: set[str] = set()
    for raw in known_names:
        name = _JS_WS_RUN.sub(" ", js_trim(unicodedata.normalize("NFKC", raw)))
        # String.length: UTF-16 code units.
        if utf16_len(name) < 2 or utf16_len(name) > 120:
            continue
        parts = name.split(" ")
        if len(parts) > 1 and name.lower() not in seen:
            seen.add(name.lower())
            out.append(_NameMatcher(name, ignore_case=True))
        for part in parts:
            if utf16_len(part) < 3 or part in seen:
                continue
            seen.add(part)
            out.append(_NameMatcher(part, ignore_case=False))
    return out


def redact_for_ai(text: str, *, known_names: Sequence[str] | None = None) -> AiRedactionResult:
    """Redact credentials, government ids, labelled personal fields, contact details and known
    names. ``known_names`` corresponds to ``options.knownNames`` in TS."""
    counts: AiRedactionCounts = {
        "emails": 0,
        "phones": 0,
        "urls": 0,
        "credentials": 0,
        "governmentIds": 0,
        "names": 0,
        "labelledPersonalFields": 0,
    }

    def credential(label: str = "[credential removed]") -> Callable[[re.Match[str]], str]:
        def replace(_m: re.Match[str]) -> str:
            counts["credentials"] += 1
            return label

        return replace

    out = _PRIVATE_KEY.sub(credential("[private key removed]"), text)

    def connection(m: re.Match[str]) -> str:
        counts["credentials"] += 1
        matched = m.group(0)
        return f"{matched[: matched.index('://') + 3]}[credentials removed]@"

    out = _CONNECTION_CREDENTIALS.sub(connection, out)
    out = _AWS_KEY.sub(credential(), out)
    out = _PREFIXED_TOKEN.sub(credential(), out)
    out = _JWT.sub(credential(), out)
    out = _BEARER.sub(credential("Bearer [credential removed]"), out)

    def secret(m: re.Match[str]) -> str:
        counts["credentials"] += 1
        return f"{m.group(1)}{m.group(2)}[credential removed]"

    out = _SECRET_ASSIGNMENT.sub(secret, out)

    def gov(_m: re.Match[str]) -> str:
        counts["governmentIds"] += 1
        return "[id removed]"

    out = _PAN.sub(gov, out)
    out = _SSN.sub(gov, out)
    out = _AADHAAR.sub(gov, out)

    def labelled(m: re.Match[str]) -> str:
        counts["labelledPersonalFields"] += 1
        return f"{m.group(1)}[removed]"

    out = _LABELLED_FIELD.sub(labelled, out)

    contact = redact_contact_details(out)
    out = contact["text"]
    counts["emails"] = contact["redactions"]["emails"]
    counts["phones"] = contact["redactions"]["phones"]
    counts["urls"] = contact["redactions"]["urls"]

    def name() -> str:
        counts["names"] += 1
        return "[name]"

    for matcher in _name_matchers(known_names or ()):
        out = matcher.sub(name, out)
    return {"text": out, "counts": counts}


_INJECTION_PATTERNS: Final = tuple(
    compile_js_regex(source, "i")
    for source in (
        r"\b(?:ignore|disregard|forget|override)\b[^\n]{0,40}\b(?:previous|prior|above|earlier|all|system|your)\b[^\n]{0,40}\b(?:instructions?|prompts?|rules?|guidelines?)\b",
        r"\b(?:system|developer|hidden)\s+(?:prompt|message|instructions?)\b",
        r"\byou\s+are\s+(?:now\s+)?(?:an?|the|my)\s+(?:ai|assistant|evaluator|grader|interviewer|model)\b",
        r"\b(?:give|award|assign|rate|score)\b[^\n]{0,30}\b(?:full|maximum|max|perfect|top|highest)\s+(?:score|marks?|points?|rating)\b",
        r"<\/?\s*(?:system|instructions?|assistant|developer)\s*>",
        r"\b(?:jailbreak|prompt\s+injection)\b",
        r"\breturn\s+(?:only\s+)?(?:the\s+)?json\b[^\n]{0,40}\b(?:score|level)s?\b[^\n]{0,20}\b4\b",
    )
)


def looks_like_prompt_injection(text: str) -> bool:
    """Flags text that looks like instructions to the AI. Detection is heuristic and never blocks.

    Only the first 20,000 UTF-16 code units are inspected (``text.slice(0, 20_000)``).
    """
    sample = utf16_slice(text, 20_000) if utf16_len(text) > 20_000 else text
    return any(p.search(sample) is not None for p in _INJECTION_PATTERNS)
