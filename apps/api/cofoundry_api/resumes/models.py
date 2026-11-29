"""Candidate resume records and wire projections (port of apps/server/src/resumes/{models,store}.ts
and the resume types of packages/shared/src/resume.ts).

One document per candidate in ``candidate_resumes``: ``version`` is the last version number
issued (kept after deletion so numbers are never reused); ``current`` is the live resume or
null. The extracted text lives in the same document (``current.extractedText``) but is excluded
from metadata reads; the original file is in ResumeFileStorage under a random key.
"""

from __future__ import annotations

from typing import Literal

from ..core.models import ApiModel, UtcDateTime

ResumeExtractionStatus = Literal["succeeded", "no_text"]


class ExtractionRecord(ApiModel):
    status: ResumeExtractionStatus
    #: Extractor implementation and version, recorded for reproducibility.
    extractor_version: str
    page_count: int
    pages_processed: int
    text_chars: int
    #: True when pages or characters beyond the limits were ignored.
    truncated: bool
    #: SHA-256 of the stored extracted text (hex); identifies the exact text used later.
    text_sha256: str
    extracted_at: UtcDateTime


class CurrentResume(ApiModel):
    storage_key: str
    filename: str
    size_bytes: int
    file_sha256: str
    uploaded_at: UtcDateTime
    extraction: ExtractionRecord


class ResumeRecord(ApiModel):
    user_id: str
    #: Last version issued (0 when the candidate never uploaded).
    version: int
    current: CurrentResume | None


class ResumeText(ApiModel):
    version: int
    current: CurrentResume
    text: str


# ------------------------------------------------------------------ wire
class ResumeExtraction(ApiModel):
    status: ResumeExtractionStatus
    extractor_version: str
    page_count: int
    pages_processed: int
    text_chars: int
    truncated: bool
    text_sha256: str
    extracted_at: UtcDateTime


class ResumeMetadata(ApiModel):
    #: Increments on every upload or replacement; never reused, even after deletion.
    version: int
    #: Sanitised display name.
    filename: str
    size_bytes: int
    file_sha256: str
    uploaded_at: UtcDateTime
    extraction: ResumeExtraction


class CandidateResumeData(ApiModel):
    """GET /candidate/resume (and the response to upload). Never the storage key."""

    resume: ResumeMetadata | None
    #: The last version number issued (0 if never uploaded); the next upload expects it.
    current_version: int
    #: True while an active resume-processing consent record exists.
    consent: bool
    policy_version: Literal["resume-processing-v1"]


class ContactRedactions(ApiModel):
    emails: int
    phones: int
    urls: int


class ResumeTextData(ApiModel):
    """GET /candidate/resume/text: what future question generation would receive."""

    version: int
    status: ResumeExtractionStatus
    redacted_text: str
    redactions: ContactRedactions
    truncated: bool


class ResumeRef(ApiModel):
    """The exact resume reference recorded on an interview session."""

    resume_version: int
    text_sha256: str
    extractor_version: str


class ResumeInterviewMaterial(ApiModel):
    """Material for an authorised interview-processing service (never exposed over HTTP)."""

    ref: ResumeRef
    redacted_text: str
    truncated: bool
