"""Candidate resume handling (Phase 4 amendment) — port of apps/server/src/resumes/service.ts.

- Only the candidate's own session can upload, read metadata, download, view the redacted text
  or delete. No founder-facing route or projection includes any resume data.
- Upload requires consent to RESUME_POLICY_VERSION. Consent is recorded before the resume is
  saved; deleting the resume withdraws it. Writes are ordered so that a stored resume always
  has an active consent and a failure never exposes data: metadata first on delete (stops all
  processing access), then the file, then the consent record.
- Files that cannot be opened (malformed, encrypted, too slow or too complex) are rejected and
  never stored. PDFs without extractable text are stored with status no_text.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..auth.models import UserRecord
from ..core.canonical import sha256_hex
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import utcnow
from ..profiles.models import ConsentKey
from ..profiles.store import ProfileStore
from ..shared import (
    RESUME_LIMITS,
    RESUME_POLICY_VERSION,
    redact_contact_details,
    resume_interview_readiness,
    sanitize_resume_filename,
)
from .extract import EXTRACTOR_VERSION, PdfTextExtractor
from .models import (
    CandidateResumeData,
    ContactRedactions,
    CurrentResume,
    ExtractionRecord,
    ResumeInterviewMaterial,
    ResumeMetadata,
    ResumeRecord,
    ResumeRef,
    ResumeTextData,
)
from .storage import ResumeFileStorage
from .store import ResumeStore

log = get_logger("resumes")

FAILURE_MESSAGES = {
    "encrypted": "This PDF is password-protected. Upload a version without a password.",
    "malformed": "This PDF could not be read. Export it again from your editor and retry.",
    "timeout": "This PDF took too long to process. Upload a simpler or smaller export.",
    "resource_limit": "This PDF is too complex to process. Upload a simpler or smaller export.",
}

_PDF_HEADER = re.compile(r"^%PDF-[12]\.\d")


@dataclass
class ResumeUpload:
    data: bytes
    filename: str | None
    consent_version: str | None
    expected_version: int


def _file_error(message: str) -> AppError:
    return AppError("VALIDATION_FAILED", message, field_errors={"file": [message]})


def looks_like_pdf(data: bytes) -> bool:
    """Section 03-style signature check: the file must start with a PDF header and carry an
    end-of-file marker near its end. The declared Content-Type alone is never trusted."""
    if len(data) < 16:
        return False
    if not _PDF_HEADER.match(data[:8].decode("latin-1")):
        return False
    return "%%EOF" in data[max(0, len(data) - 2048):].decode("latin-1")


def consent_key(user_id: str) -> ConsentKey:
    return ConsentKey(user_id=user_id, purpose="resume_processing", target_id=user_id)


def _to_metadata(version: int, c: CurrentResume) -> ResumeMetadata:
    return ResumeMetadata(
        version=version, filename=c.filename, size_bytes=c.size_bytes, file_sha256=c.file_sha256,
        uploaded_at=c.uploaded_at, extraction=c.extraction.model_dump(),
    )


class ResumeService:
    def __init__(
        self,
        resumes: ResumeStore,
        files: ResumeFileStorage,
        profiles: ProfileStore,
        extract: PdfTextExtractor,
        now: Callable[[], datetime] = utcnow,
    ):
        self.resumes = resumes
        self.files = files
        self.profiles = profiles
        self.extract = extract
        self._now = now
        self._change_listeners: list[Callable[[str], Awaitable[Any]]] = []

    def on_changed(self, listener: Callable[[str], Awaitable[Any]]) -> None:
        """Called after a candidate's resume was replaced or deleted (e.g. interviews drop
        material prepared from the previous version). Listener failures are logged, never
        thrown."""
        self._change_listeners.append(listener)

    async def _notify_changed(self, user_id: str) -> None:
        for listener in self._change_listeners:
            try:
                await listener(user_id)
            except Exception as err:  # noqa: BLE001
                log.warning("resume change listener failed", err=type(err).__name__)

    async def _view(self, user_id: str, record: ResumeRecord | None) -> CandidateResumeData:
        consent = await self.profiles.has_active_consent(consent_key(user_id))
        return CandidateResumeData(
            resume=_to_metadata(record.version, record.current)
            if record is not None and record.current is not None else None,
            current_version=record.version if record is not None else 0,
            consent=consent,
            policy_version=RESUME_POLICY_VERSION,
        )

    async def get(self, user: UserRecord) -> CandidateResumeData:
        return await self._view(user.id, await self.resumes.find(user.id))

    async def upload(self, user: UserRecord, upload: ResumeUpload) -> CandidateResumeData:
        if upload.consent_version != RESUME_POLICY_VERSION:
            message = "Agree to the resume processing notice to upload."
            raise AppError("VALIDATION_FAILED", message, field_errors={"consent": [message]})
        if len(upload.data) == 0:
            raise _file_error("The file is empty.")
        if len(upload.data) > RESUME_LIMITS["maxBytes"]:
            raise AppError("BODY_TOO_LARGE", "Resumes can be at most 5 MB.")
        if not looks_like_pdf(upload.data):
            raise _file_error("This file is not a PDF.")

        existing = await self.resumes.find(user.id)
        if (existing.version if existing else 0) != upload.expected_version:
            raise self._conflict()

        extracted = await self.extract(upload.data)
        if not extracted.ok:
            log.info("resume rejected by extractor", reason=extracted.reason)
            raise _file_error(FAILURE_MESSAGES[extracted.reason or "malformed"])

        at = self._now()
        text = extracted.text
        storage_key = await self.files.put(upload.data)
        current = CurrentResume(
            storage_key=storage_key,
            filename=sanitize_resume_filename(upload.filename),
            size_bytes=len(upload.data),
            file_sha256=sha256_hex(upload.data),
            uploaded_at=at,
            extraction=ExtractionRecord(
                status="succeeded" if len(text) > 0 else "no_text",
                extractor_version=EXTRACTOR_VERSION,
                page_count=extracted.page_count,
                pages_processed=extracted.pages_processed,
                text_chars=len(text),  # Array.from(text).length: code points
                truncated=extracted.truncated,
                text_sha256=sha256_hex(text),
                extracted_at=at,
            ),
        )
        # Consent before the resume becomes visible to any processing path.
        key = consent_key(user.id)
        had_consent = await self.profiles.has_active_consent(key)
        try:
            if not had_consent:
                await self.profiles.grant_consent(key, RESUME_POLICY_VERSION, at)
            saved = await self.resumes.save(user.id, upload.expected_version, current, text)
        except BaseException:
            await self._rollback(user.id, storage_key, had_consent)
            raise
        if saved == "conflict":
            await self._rollback(user.id, storage_key, had_consent)
            raise self._conflict()
        if saved.replaced_storage_key:
            await self._delete_file(saved.replaced_storage_key)
        await self._notify_changed(user.id)
        return await self._view(user.id, saved.record)

    async def remove(self, user: UserRecord) -> None:
        removed_key = await self.resumes.clear(user.id)
        if removed_key:
            await self._delete_file(removed_key)
        await self.profiles.withdraw_consent(consent_key(user.id), self._now())
        await self._notify_changed(user.id)

    async def file(self, user: UserRecord) -> tuple[bytes, str]:
        """``(bytes, filename)`` of the stored original."""
        record = await self.resumes.find(user.id)
        if record is None or record.current is None:
            raise AppError("NOT_FOUND", "No resume is stored.")
        data = await self.files.get(record.current.storage_key)
        if data is None:
            log.warning("resume file missing from storage", version=record.version)
            raise AppError("NOT_FOUND", "No resume is stored.")
        return data, record.current.filename

    async def text(self, user: UserRecord) -> ResumeTextData:
        found = await self.resumes.find_with_text(user.id)
        if found is None:
            raise AppError("NOT_FOUND", "No resume is stored.")
        redacted = redact_contact_details(found.text)
        return ResumeTextData(
            version=found.version,
            status=found.current.extraction.status,
            redacted_text=redacted["text"],
            redactions=ContactRedactions(**redacted["redactions"]),
            truncated=found.current.extraction.truncated,
        )

    async def read_for_interview_processing(self, candidate_user_id: str) -> dict[str, Any]:
        """The only path by which resume content leaves the candidate's own routes: for an
        authorised interview-processing service, after re-checking consent and extraction
        status. Returns ``{"ready": True, "material": ResumeInterviewMaterial}`` or
        ``{"ready": False, "reason": ...}``."""
        state = await self._view(candidate_user_id, await self.resumes.find(candidate_user_id))
        readiness = resume_interview_readiness(state.model_dump(by_alias=True, mode="json"))
        if not readiness["ready"]:
            return dict(readiness)
        found = await self.resumes.find_with_text(candidate_user_id)
        if found is None or found.version != readiness["version"]:
            return {"ready": False, "reason": "no_resume"}
        redacted = redact_contact_details(found.text)
        return {
            "ready": True,
            "material": ResumeInterviewMaterial(
                ref=ResumeRef(
                    resume_version=found.version,
                    text_sha256=found.current.extraction.text_sha256,
                    extractor_version=found.current.extraction.extractor_version,
                ),
                redacted_text=redacted["text"],
                truncated=found.current.extraction.truncated,
            ),
        }

    async def _rollback(self, user_id: str, storage_key: str, had_consent: bool) -> None:
        """Undo a failed upload: remove the unreferenced file and, if this attempt granted the
        consent and no resume is stored (another tab may have saved one meanwhile), withdraw
        it again."""
        await self._delete_file(storage_key)
        if had_consent:
            return
        stored = await self.resumes.find(user_id)
        if stored is None or stored.current is None:
            await self.profiles.withdraw_consent(consent_key(user_id), self._now())

    @staticmethod
    def _conflict() -> AppError:
        return AppError(
            "VERSION_CONFLICT",
            "Your resume changed since you opened this page. Reload to see the latest version.",
        )

    async def _delete_file(self, key: str) -> None:
        try:
            await self.files.delete(key)
        except Exception as err:  # noqa: BLE001
            # The metadata no longer references the file, so it is unreachable; log for cleanup.
            log.warning("failed to delete replaced resume file", err=type(err).__name__)
