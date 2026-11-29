"""Candidate resumes (private PDF, bounded text extraction).

Attaches ``container.resume_store`` (ResumeStore), ``container.resume_files`` (file storage),
``container.resume_extractor`` and ``container.resumes`` (ResumeService), and registers the
``resume_upload`` rate limiter (RESUME_LIMITS.uploadsPerHour per candidate per hour).

Test overrides (``container.overrides``): ``resume_files`` (e.g. MemoryFileStorage) and
``resume_extractor`` (a ``create_pdf_text_extractor(...)`` with other limits).
"""

from __future__ import annotations

from ..core.ratelimit import RateLimiter
from ..shared import RESUME_LIMITS
from .extract import create_pdf_text_extractor
from .routes import UPLOAD_LIMITER, router
from .service import ResumeService
from .storage import LocalFileStorage
from .store import ResumeStore

__all__ = ["router", "setup"]


def setup(container) -> None:
    overrides = container.overrides
    container.limits.extra.setdefault(
        UPLOAD_LIMITER, RateLimiter(UPLOAD_LIMITER, 60 * 60, RESUME_LIMITS["uploadsPerHour"])
    )
    store = ResumeStore(container.mongo, now=container.now)
    files = overrides.get("resume_files") or LocalFileStorage(container.settings.resume_storage_dir)
    extractor = overrides.get("resume_extractor") or create_pdf_text_extractor()
    container.resume_store = store
    container.resume_files = files
    container.resume_extractor = extractor
    container.resumes = ResumeService(store, files, container.profile_store, extractor,
                                      now=container.now)
