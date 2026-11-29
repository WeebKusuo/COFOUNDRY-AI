"""Resume preparation for the interview (Phase 7). Port of apps/server/src/interviews/resume.ts.

Uses the candidate's uploaded English resume from Phase 4 — never the PDF, only its extracted
text after contact-detail redaction (``read_for_interview_processing``) plus best-effort removal
of names, credentials and government ids (``redact_for_ai``). Without a usable resume the
interview cannot start: there is no silent fallback to generic profile questions.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..shared import looks_like_prompt_injection, redact_for_ai, resume_readiness_message

#: Bounded so prompts stay within free-tier token budgets (about 3,000 tokens).
RESUME_TEXT_FOR_AI_MAX = 12_000


async def prepare_resume_for_interview(
    resumes: Any, candidate_user_id: str, known_names: Sequence[str]
) -> dict[str, Any]:
    """``{ready: True, ref, text, truncated, injectionSuspected}`` or
    ``{ready: False, reason: 'no_resume'|'no_text'|'consent_missing'}``. ``ref`` is the camelCase
    ResumeRef dict stored on the session."""
    result = await resumes.read_for_interview_processing(candidate_user_id)
    if not result["ready"]:
        reason = result.get("reason")
        return {
            "ready": False,
            "reason": reason if reason in ("no_text", "consent_missing") else "no_resume",
        }
    material = result["material"]
    redacted = redact_for_ai(material.redacted_text, known_names=list(known_names))["text"]
    return {
        "ready": True,
        "ref": material.ref.model_dump(by_alias=True),
        # Array.from(...).slice(0, n): code points.
        "text": redacted[:RESUME_TEXT_FOR_AI_MAX],
        "truncated": material.truncated or len(redacted) > RESUME_TEXT_FOR_AI_MAX,
        "injectionSuspected": looks_like_prompt_injection(redacted),
    }


def readiness_of(prepared: dict[str, Any]) -> dict[str, Any]:
    if prepared["ready"]:
        return {"ready": True, "resumeVersion": prepared["ref"]["resumeVersion"]}
    return {
        "ready": False,
        "reason": prepared["reason"],
        "message": resume_readiness_message(prepared["reason"]),
    }
