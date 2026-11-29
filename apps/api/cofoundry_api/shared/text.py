"""Text normalisation helpers (Section 03).

Port of ``packages/shared/src/text.ts``.
"""

from __future__ import annotations

import unicodedata

from ._jscompat import js_trim
from .constants import SKILL_ALIASES, SKILL_IDS, SkillId

__all__ = ["normalize_text", "text_length", "resolve_skill_id"]


def normalize_text(value: str) -> str:
    """Section 03: text is trimmed, Unicode-normalised (NFKC) and stored as plain text.

    Never render the result as HTML. Trimming uses the JavaScript whitespace set
    (``String.prototype.trim``), not ``str.strip()``.
    """
    return js_trim(unicodedata.normalize("NFKC", value))


def text_length(value: str) -> int:
    """Length measured in user-perceived code points after normalisation.

    ``Array.from(s).length`` counts code points, which is exactly Python's ``len``.
    """
    return len(value)


def resolve_skill_id(value: str) -> SkillId | None:
    """Resolve a skill identifier or one of the fixed aliases. Returns None for anything else.

    Free text is rejected with the allowed choices, never AI-normalised (Section 03).
    """
    key = normalize_text(value).lower()
    if key in SKILL_IDS:
        return key  # type: ignore[return-value]
    return SKILL_ALIASES.get(key)
