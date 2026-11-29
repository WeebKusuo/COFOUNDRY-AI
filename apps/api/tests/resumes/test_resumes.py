"""Resumes over HTTP. Ports apps/server/test/resumes.test.ts.

``prepareResumeForInterview`` / ``readinessOf`` belong to the interviews module; the readiness
cases here exercise the resume side of that integration point
(``ResumeService.read_for_interview_processing``).
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.parse
from pathlib import Path

import pytest

from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from cofoundry_api.profiles.models import ConsentKey
from cofoundry_api.resumes.extract import ExtractionLimits, create_pdf_text_extractor
from cofoundry_api.resumes.service import looks_like_pdf
from cofoundry_api.resumes.storage import MemoryFileStorage
from cofoundry_api.shared import RESUME_LIMITS, RESUME_POLICY_VERSION, redact_contact_details
from tests.conftest import TEST_ORIGIN

FIXTURES = Path(__file__).resolve().parents[3] / "server" / "test" / "fixtures" / "resumes"


def fixture(name: str) -> bytes:
    return (FIXTURES / f"{name}.pdf").read_bytes()


def headers(expected_version: int, **overrides) -> dict[str, str]:
    h = {
        "X-Resume-Consent": RESUME_POLICY_VERSION,
        "X-Expected-Version": str(expected_version),
        "X-Filename": urllib.parse.quote("Riya résumé.pdf"),
    }
    h.update(overrides)
    return {k: v for k, v in h.items() if v is not None}


async def upload(c, data: bytes, expected_version: int = 0, content_type: str = "application/pdf",
                 **extra):
    return await c.put("/candidate/resume", raw=(data, content_type),
                       headers=headers(expected_version, **extra))


@pytest.fixture
def build(make_app, api_client_factory):
    """(app, container, files) with in-memory file storage, like the TS harness."""

    def factory(extractor=None, limit: int | None = None):
        files = MemoryFileStorage()
        overrides = {"resume_files": files}
        if extractor is not None:
            overrides["resume_extractor"] = extractor
        kwargs = {}
        if limit is not None:
            limits = default_rate_limits()
            limits.extra["resume_upload"] = RateLimiter("resume_upload", 60, limit)
            kwargs["limits"] = limits
        app, ctr = make_app(overrides=overrides, **kwargs)
        return app, ctr, files

    return factory


@pytest.fixture
async def env(build, create_user):
    app, ctr, files = build()
    users = {
        "candidate": await create_user("cand@test.example", ["candidate"], container_override=ctr),
        "other": await create_user("other@test.example", ["candidate"], container_override=ctr),
        "founder": await create_user("founder@test.example", ["founder"], container_override=ctr),
    }
    return app, ctr, files, users


@pytest.fixture
def as_user(api_client_factory):
    async def login(app, email: str):
        c = api_client_factory(app)
        r = await c.login(email)
        assert r.status_code == 200, r.text
        return c

    return login


def resume_consent(user_id: str) -> ConsentKey:
    return ConsentKey(user_id=user_id, purpose="resume_processing", target_id=user_id)


# ------------------------------------------------------------------ upload validation
async def test_stores_text_pdf_with_versioned_metadata_and_consent(env, as_user):
    app, ctr, files, users = env
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-text"))
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["currentVersion"] == 1 and d["consent"] is True
    assert d["policyVersion"] == RESUME_POLICY_VERSION
    res = d["resume"]
    assert res["version"] == 1 and res["filename"] == "Riya résumé.pdf"
    assert res["sizeBytes"] == len(fixture("resume-text"))
    ex = res["extraction"]
    assert ex["status"] == "succeeded" and ex["pageCount"] == 1 and ex["pagesProcessed"] == 1
    assert ex["truncated"] is False
    assert re.match(r"^pypdf-\d+\.\d+\.\d+/text-v1$", ex["extractorVersion"])
    assert re.fullmatch(r"[a-f0-9]{64}", res["fileSha256"])
    assert re.fullmatch(r"[a-f0-9]{64}", ex["textSha256"])
    assert "storageKey" not in r.text
    assert not re.search(r"[a-f0-9]{32}\.pdf", r.text)
    assert "riya.demo@example.com" not in r.text
    assert len(files.files) == 1
    assert await ctr.profile_store.has_active_consent(resume_consent(users["candidate"].id))


async def test_requires_consent_to_current_policy_version(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    for consent in (None, "resume-processing-v0", "yes"):
        r = await c.put("/candidate/resume", raw=(fixture("resume-text"), "application/pdf"),
                        headers=headers(0, **{"X-Resume-Consent": consent}))
        assert r.status_code == 422
        assert "consent" in r.json()["error"]["fieldErrors"]
    assert len(files.files) == 0


async def test_accepts_only_raw_pdf_bodies_with_pdf_signature(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    wrong = await upload(c, fixture("resume-text"), content_type="application/octet-stream")
    assert wrong.status_code == 422
    assert wrong.json()["error"]["fieldErrors"]["file"][0] == "Upload a PDF file."
    multipart = await c.http.put(
        "/api/v1/candidate/resume",
        headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": c.csrf or await c.fetch_csrf()},
        files={"file": ("resume.pdf", fixture("resume-text"), "application/pdf")},
    )
    assert multipart.status_code == 400
    not_pdf = await upload(c, b"<html><script>alert(1)</script></html>" * 5)
    assert not_pdf.status_code == 422
    assert not_pdf.json()["error"]["fieldErrors"]["file"][0] == "This file is not a PDF."
    empty = await upload(c, b"")
    assert empty.status_code == 422
    assert len(files.files) == 0


async def test_rejects_files_over_the_size_limit_with_413(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    big = b"%PDF-1.7\n" + bytes(RESUME_LIMITS["maxBytes"]) + b"\n%%EOF\n"
    r = await upload(c, big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "BODY_TOO_LARGE"
    assert len(files.files) == 0


async def test_rejects_malformed_and_password_protected_pdfs(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    malformed = await upload(c, fixture("resume-malformed"))
    assert malformed.status_code == 422
    assert "could not be read" in malformed.json()["error"]["fieldErrors"]["file"][0]
    encrypted = await upload(c, fixture("resume-encrypted"))
    assert encrypted.status_code == 422
    assert "password-protected" in encrypted.json()["error"]["fieldErrors"]["file"][0]
    assert len(files.files) == 0
    d = (await c.get("/candidate/resume")).json()["data"]
    assert d["resume"] is None and d["currentVersion"] == 0


async def test_rejects_pdf_whose_extraction_exceeds_time_limit(build, create_user, as_user):
    app, ctr, files = build(extractor=create_pdf_text_extractor(
        ExtractionLimits(max_pages=10, max_text_chars=30_000, timeout_ms=1, max_heap_mb=64)))
    await create_user("cand@test.example", ["candidate"], container_override=ctr)
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-text"))
    assert r.status_code == 422
    assert "too long" in r.json()["error"]["fieldErrors"]["file"][0]
    assert len(files.files) == 0


async def test_stores_pdf_without_text_as_no_text(env, as_user):
    app, ctr, _, users = env
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-no-text"))
    assert r.status_code == 200
    ex = r.json()["data"]["resume"]["extraction"]
    assert ex["status"] == "no_text" and ex["textChars"] == 0
    assert await ctr.resumes.read_for_interview_processing(users["candidate"].id) == {
        "ready": False, "reason": "no_text"}


async def test_processes_at_most_the_page_limit_and_marks_truncated(env, as_user):
    app, *_ = env
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-12-pages"))
    assert r.status_code == 200
    ex = r.json()["data"]["resume"]["extraction"]
    assert ex["pageCount"] == 12 and ex["pagesProcessed"] == RESUME_LIMITS["maxPages"]
    assert ex["truncated"] is True
    text = (await c.get("/candidate/resume/text")).json()["data"]["redactedText"]
    assert "Page 10 of" in text and "Page 11 of" not in text


async def test_sanitises_display_filename_and_never_uses_it_for_storage(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-text"),
                     **{"X-Filename": urllib.parse.quote("../../etc/<passwd>\u0000.PDF")})
    assert r.status_code == 200
    assert r.json()["data"]["resume"]["filename"] == "_passwd__.pdf"
    assert re.fullmatch(r"[a-f0-9]{32}", next(iter(files.files)))


async def test_limits_uploads_per_candidate(build, create_user, as_user):
    app, ctr, _ = build(limit=2)
    await create_user("cand@test.example", ["candidate"], container_override=ctr)
    c = await as_user(app, "cand@test.example")
    assert (await upload(c, fixture("resume-text"), 0)).status_code == 200
    assert (await upload(c, fixture("resume-text"), 1)).status_code == 200
    limited = await upload(c, fixture("resume-text"), 2)
    assert limited.status_code == 429
    assert "retry-after" in limited.headers


# ------------------------------------------------------------------ replace, read, delete
async def test_replaces_with_optimistic_concurrency_and_deletes_old_file(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    await upload(c, fixture("resume-text"))
    first_key = next(iter(files.files))
    stale = await upload(c, fixture("resume-12-pages"), 0)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    missing = await upload(c, fixture("resume-text"), 1, **{"X-Expected-Version": "one"})
    assert missing.status_code == 422
    assert missing.json()["error"]["fieldErrors"] == {
        "headers.X-Expected-Version": ["Send the current resume version."]}
    r = await upload(c, fixture("resume-12-pages"), 1)
    assert r.status_code == 200
    assert r.json()["data"]["resume"]["version"] == 2
    assert len(files.files) == 1 and first_key not in files.files


async def test_owner_downloads_original_as_attachment(env, as_user):
    app, *_ = env
    c = await as_user(app, "cand@test.example")
    await upload(c, fixture("resume-text"))
    r = await c.get("/candidate/resume/file")
    assert r.status_code == 200
    assert r.content == fixture("resume-text")
    assert r.headers["content-type"] == "application/pdf"
    assert re.fullmatch(
        r"attachment; filename=\"Riya r_sum_.pdf\"; filename\*=UTF-8''Riya%20r%C3%A9sum%C3%A9.pdf",
        r.headers["content-disposition"])
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    assert "no-store" in r.headers["cache-control"]


async def test_shows_owner_the_redacted_text(env, as_user):
    app, *_ = env
    c = await as_user(app, "cand@test.example")
    await upload(c, fixture("resume-text"))
    r = await c.get("/candidate/resume/text")
    assert r.status_code == 200
    t = r.json()["data"]["redactedText"]
    assert "Built a Node.js REST API" in t
    for leak in ("riya.demo@example.com", "98765", "riya-demo.example.dev"):
        assert leak not in t
    assert r.json()["data"]["redactions"] == {"emails": 1, "phones": 1, "urls": 1}


async def test_delete_removes_everything_and_never_reuses_versions(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    await upload(c, fixture("resume-text"))
    assert (await c.delete("/candidate/resume")).status_code == 204
    assert len(files.files) == 0
    assert (await c.get("/candidate/resume/file")).status_code == 404
    assert (await c.get("/candidate/resume/text")).status_code == 404
    state = (await c.get("/candidate/resume")).json()["data"]
    # Deletion issues a new version too, so numbers are never reused.
    assert state["resume"] is None and state["currentVersion"] == 2 and state["consent"] is False
    assert (await c.delete("/candidate/resume")).status_code == 204
    assert (await upload(c, fixture("resume-text"), 0)).status_code == 409
    again = await upload(c, fixture("resume-text"), 2)
    assert again.json()["data"]["resume"]["version"] == 3


async def test_upload_started_before_a_delete_conflicts(env, as_user):
    app, _, files, _ = env
    c = await as_user(app, "cand@test.example")
    await upload(c, fixture("resume-text"))
    await c.delete("/candidate/resume")
    stale = await upload(c, fixture("resume-text"), 1)
    assert stale.status_code == 409
    assert len(files.files) == 0
    d = (await c.get("/candidate/resume")).json()["data"]
    assert d["resume"] is None and d["consent"] is False


async def test_rolls_back_file_and_new_consent_when_save_fails(env, as_user, monkeypatch):
    app, ctr, files, users = env

    async def failing(*_args, **_kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(ctr.resume_store, "save", failing)
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-text"))
    assert r.status_code == 500
    assert len(files.files) == 0
    assert not await ctr.profile_store.has_active_consent(resume_consent(users["candidate"].id))


async def test_stores_long_non_ascii_filenames_within_limit(env, as_user):
    app, *_ = env
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-text"), **{"X-Filename": urllib.parse.quote("😀" * 100)})
    assert r.status_code == 200
    name = r.json()["data"]["resume"]["filename"]
    assert len(name.encode("utf-16-le")) // 2 <= RESUME_LIMITS["filenameMax"]
    assert name.endswith(".pdf")


async def test_malformed_filename_encoding_falls_back_to_default(env, as_user):
    app, *_ = env
    c = await as_user(app, "cand@test.example")
    r = await upload(c, fixture("resume-text"), **{"X-Filename": "%E0%A4%A"})
    assert r.status_code == 200
    assert r.json()["data"]["resume"]["filename"] == "resume.pdf"


# ------------------------------------------------------------------ access control
async def test_denies_founders_and_other_candidates(env, as_user):
    app, _, files, _ = env
    owner = await as_user(app, "cand@test.example")
    await upload(owner, fixture("resume-text"))
    f = await as_user(app, "founder@test.example")
    for p in ("/candidate/resume", "/candidate/resume/file", "/candidate/resume/text"):
        assert (await f.get(p)).status_code == 403, p
    assert (await upload(f, fixture("resume-text"))).status_code == 403
    assert (await f.delete("/candidate/resume")).status_code == 403
    other = await as_user(app, "other@test.example")
    assert (await other.get("/candidate/resume")).json()["data"]["resume"] is None
    assert (await other.get("/candidate/resume/file")).status_code == 404
    assert len(files.files) == 1


async def test_never_includes_resume_data_in_public_profile(env, as_user):
    app, _, _, users = env
    owner = await as_user(app, "cand@test.example")
    await upload(owner, fixture("resume-text"))
    r = await owner.get(f"/profiles/{users['candidate'].id}")
    assert not re.search(r"resume|Riya|invoice reconciliation", r.text, re.I)


async def test_requires_session_and_csrf_for_uploads(env, as_user, api_client_factory):
    app, *_ = env
    anon = api_client_factory(app)
    assert (await anon.get("/candidate/resume")).status_code == 401
    c = await as_user(app, "cand@test.example")
    r = await c.put("/candidate/resume", raw=(fixture("resume-text"), "application/pdf"),
                    headers=headers(0), csrf=False)
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_INVALID"


# ------------------------------------------------------------------ interview integration point
async def test_reports_readiness_no_resume_consent_missing_and_ready(env, as_user):
    app, ctr, _, users = env
    cid = users["candidate"].id
    assert await ctr.resumes.read_for_interview_processing(cid) == {
        "ready": False, "reason": "no_resume"}
    c = await as_user(app, "cand@test.example")
    up = (await upload(c, fixture("resume-text"))).json()["data"]
    ready = await ctr.resumes.read_for_interview_processing(cid)
    assert ready["ready"] is True
    ref = ready["material"].ref
    assert ref.resume_version == 1
    assert ref.text_sha256 == up["resume"]["extraction"]["textSha256"]
    assert ref.extractor_version == up["resume"]["extraction"]["extractorVersion"]
    text = ready["material"].redacted_text
    for leak in (cid, "cand@test.example", "riya.demo@example.com", "98765", "https://"):
        assert leak not in text
    assert "Node.js" in text
    await ctr.profile_store.withdraw_consent(resume_consent(cid), ctr.now())
    assert await ctr.resumes.read_for_interview_processing(cid) == {
        "ready": False, "reason": "consent_missing"}


async def test_change_listeners_run_and_failures_are_swallowed(env, as_user):
    app, ctr, _, users = env
    seen: list[str] = []

    async def failing(_uid):
        raise RuntimeError("boom")

    async def record(uid):
        seen.append(uid)

    ctr.resumes.on_changed(failing)
    ctr.resumes.on_changed(record)
    c = await as_user(app, "cand@test.example")
    assert (await upload(c, fixture("resume-text"))).status_code == 200
    assert (await c.delete("/candidate/resume")).status_code == 204
    assert seen == [users["candidate"].id] * 2


# ------------------------------------------------------------------ helpers
def test_recognises_pdf_signatures_strictly():
    assert looks_like_pdf(fixture("resume-text"))
    assert not looks_like_pdf(b"%PDF-1.7 but no end marker at all here")
    assert not looks_like_pdf(b"xx%PDF-1.7\n%%EOF\n%%EOF%%EOF")


async def test_runs_extractions_with_bounded_concurrency():
    serial = create_pdf_text_extractor(ExtractionLimits(
        max_pages=10, max_text_chars=30_000, timeout_ms=15_000, max_heap_mb=128, max_concurrent=1))
    results = await asyncio.gather(*(serial(fixture("resume-text")) for _ in range(3)))
    assert all(r.ok for r in results)


def test_redacts_phone_numbers_in_linear_time():
    r = redact_contact_details("Call +91 98765 43210, (022) 4567-8901 or 9876543210. Year 2019-2023.")
    assert not re.search(r"98765|4567|9876543210", r["text"])
    assert "2019-2023" in r["text"]
    assert r["redactions"]["phones"] == 3
    for text, phones in (("Mobile 9876543210 9123456789", 2),
                         ("Phone: +91 98765 43210 2019 - 2023", 1)):
        out = redact_contact_details(text)
        assert out["redactions"]["phones"] == phones, text
        assert not re.search(r"98765|9123456789", out["text"])
    assert "2019 - 2023" in redact_contact_details("Phone: +91 98765 43210 2019 - 2023")["text"]
    for hostile in ("1" * 200_000, "a" * 200_000, "1 " * 100_000, "x." * 100_000,
                    "a" * 100_000 + "@", "www." * 50_000):
        start = time.perf_counter()
        redact_contact_details(hostile)
        assert time.perf_counter() - start < 2.0


async def test_memory_storage_refuses_keys_that_are_not_server_generated():
    storage = MemoryFileStorage()
    with pytest.raises(ValueError, match="invalid storage key"):
        await storage.get("../../etc/passwd")
    with pytest.raises(ValueError, match="invalid storage key"):
        await storage.delete("a" * 31)
    assert await storage.get("0" * 32) is None
