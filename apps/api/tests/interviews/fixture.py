"""Shared Phase 7-10 fixture (port of apps/server/test/support/interview-fixture.ts): the
Section 26 demo cohort and PayPilot brief, a fresh recommendation batch, resume text for
candidates, and helpers that walk an invitation to a live interview. AI, speech and code
execution use the deterministic test doubles unless a test passes its own.

Differences from the TS harness: the stores are the real MongoDB stores (tests tamper with a
session through ``put_record``), the clock starts at the real current time (MongoDB TTL indexes
see real dates), and signed-in sessions follow the fake clock, so tests that move the clock by
more than the 30-minute idle timeout sign in again (``relogin``).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from cofoundry_api.ai import AI_CAPABILITIES, AiProviderRegistry, CallableAdapter, create_mock_adapters
from cofoundry_api.ai.module import AiCallSettings
from cofoundry_api.coding import create_reference_mock_judge
from cofoundry_api.core.canonical import sha256_hex
from cofoundry_api.interviews.store import session_to_doc
from cofoundry_api.profiles.models import ConsentKey
from cofoundry_api.resumes.models import CurrentResume
from cofoundry_api.shared import INTERVIEW_CONSENT_POLICY_VERSION, RESUME_POLICY_VERSION, VERSIONS
from cofoundry_api.speech import create_mock_speech_services
from tests.conftest import FakeClock
from tests.recommendations.test_recommendations import seed_fixture

RESUME_TEXT = "\n".join([
    "Asha Rao",
    "asha.rao@example.com | +91 98765 43210 | linkedin.com/in/asha-rao",
    "Backend engineer with 4 years of Node.js and TypeScript experience.",
    "Built a payment reconciliation REST API in Node.js and MongoDB that processes 2 million ledger rows a day.",
    "Implemented idempotent webhook handling with retries and exponential backoff for a payments team.",
    "Designed JWT authentication with refresh tokens and role-based access control.",
    "Skills: Node.js, TypeScript, MongoDB, REST APIs, Docker, testing with Vitest.",
])


async def _no_sleep(_ms: float, _signal: Any = None) -> None:
    return None


class Spy:
    """Mock adapters with every input recorded, plus optional per-capability overrides
    (``overrides[capability](input, ctx)`` -> AdapterOutput or dict ``{"output": ...}``)."""

    def __init__(self, overrides: dict[str, Callable[..., Awaitable[Any]]] | None = None):
        base = create_mock_adapters()
        self.base = base
        self.inputs: list[tuple[str, Any]] = []
        self.overrides = dict(overrides or {})
        adapters = {}
        for cap in AI_CAPABILITIES:
            adapters[cap] = CallableAdapter(base[cap].descriptor, self._runner(cap))
        self.registry = AiProviderRegistry(adapters)

    def _runner(self, cap: str):
        async def run(inp, ctx):
            self.inputs.append((cap, inp))
            o = self.overrides.get(cap)
            if o is not None:
                return await o(inp, ctx)
            return await self.base[cap].run(inp, ctx)

        return run

    def calls(self, cap: str) -> list[Any]:
        return [i for c, i in self.inputs if c == cap]


def mock_run(cap: str):
    """The plain mock adapter's ``run`` for ``cap`` (used inside overrides)."""
    return create_mock_adapters()[cap].run


class InterviewFixture:
    def __init__(self, app, c, clock, users, brief_id, client_factory):
        self.app, self.c, self.clock = app, c, clock
        self.users, self.brief_id = users, brief_id
        self._client_factory = client_factory
        self.speech = c.speech
        self.judge = c.judge

    @property
    def db(self):
        return self.c.mongo.db

    def later(self, **delta) -> None:
        self.clock.advance(**delta)

    async def as_(self, local: str):
        client = self._client_factory(self.app)
        r = await client.login(self.users[local].email_lower)
        assert r.status_code == 200, r.text
        client.local = local
        return client

    async def relogin(self, client) -> None:
        r = await client.login(self.users[client.local].email_lower)
        assert r.status_code == 200, r.text

    async def idle(self) -> None:
        await self.c.interviews.drain()

    async def drain_jobs(self) -> int:
        return await self.c.evaluation_worker.drain()

    async def search(self, client) -> dict[str, Any]:
        r = await client.post(f"/startups/{self.brief_id}/recommendations", {}, idempotent=True)
        assert r.status_code == 201, r.text
        return r.json()["data"]

    async def seed_resume(self, local: str, text: str = RESUME_TEXT) -> None:
        """Stores a resume directly (like the TS fixture: no change notification)."""
        u = self.users[local]
        at = self.clock()
        await self.c.profile_store.grant_consent(
            ConsentKey(user_id=u.id, purpose="resume_processing", target_id=u.id),
            RESUME_POLICY_VERSION, at,
        )
        existing = await self.c.resume_store.find(u.id)
        current = CurrentResume.model_validate({
            "storageKey": f"k-{u.id}",
            "filename": "resume.pdf",
            "sizeBytes": 1000,
            "fileSha256": sha256_hex(text),
            "uploadedAt": at,
            "extraction": {
                "status": "succeeded" if len(text) > 0 else "no_text",
                "extractorVersion": "pdfjs-6.3.289-v1",
                "pageCount": 1,
                "pagesProcessed": 1,
                "textChars": len(text),
                "truncated": False,
                "textSha256": sha256_hex(text),
                "extractedAt": at,
            },
        })
        saved = await self.c.resume_store.save(u.id, existing.version if existing else 0, current, text)
        assert saved != "conflict"

    async def invite(self, client, local: str, batch: dict[str, Any] | None = None) -> dict[str, Any]:
        b = batch or await self.search(client)
        r = await client.post("/interviews", {
            "briefId": self.brief_id, "candidateUserId": self.users[local].id, "batchId": b["batchId"],
        }, idempotent=True)
        assert r.status_code == 201, r.text
        return r.json()["data"]

    async def acknowledge(self, client, iid: str) -> dict[str, Any]:
        r = await client.post(f"/interviews/{iid}/brief-access", {
            "confidentialityAcknowledged": True, "noticeVersion": VERSIONS["confidentialityNotice"],
        })
        assert r.status_code == 200, r.text
        return r.json()["data"]

    async def accept(self, client, iid: str, **items: bool) -> dict[str, Any]:
        view = (await client.get(f"/interviews/{iid}")).json()["data"]
        r = await client.post(f"/interviews/{iid}/accept", {
            "briefVersion": view["briefVersion"],
            "profileRevision": view["currentProfileRevision"],
            "consent": {
                "policyVersion": INTERVIEW_CONSENT_POLICY_VERSION,
                "items": {"assessment": True, "external_ai_processing": True,
                          "speech_transcription": True, **items},
            },
        })
        assert r.status_code == 200, r.text
        return r.json()["data"]

    async def prepare(self, client, iid: str) -> dict[str, Any]:
        """Prepares the question plan (started automatically on accept) and waits for it."""
        await self.idle()
        r = await client.post(f"/interviews/{iid}/prepare", {})
        assert r.status_code == 200, r.text
        await self.idle()
        return await self.get(client, iid)

    async def start(self, client, iid: str, client_id: str | None = None) -> tuple[dict[str, Any], str]:
        cid = client_id or str(uuid.uuid4())
        pre = await self.get(client, iid)
        if pre["status"] == "accepted":
            await self.prepare(client, iid)
        r = await client.post(f"/interviews/{iid}/start", {}, headers={"X-Interview-Client": cid})
        assert r.status_code == 200, r.text
        await self.idle()
        return await self.get(client, iid, cid), cid

    async def get(self, client, iid: str, client_id: str | None = None) -> dict[str, Any]:
        headers = {"X-Interview-Client": client_id} if client_id else None
        r = await client.get(f"/interviews/{iid}", headers=headers)
        assert r.status_code == 200, r.text
        return r.json()["data"]

    async def record(self, iid: str) -> dict[str, Any]:
        rec = await self.c.interview_store.find_by_id(iid)
        assert rec is not None
        return rec

    async def put_record(self, rec: dict[str, Any]) -> None:
        """Writes a session document as-is (the TS tests set the memory store directly)."""
        doc = session_to_doc(rec)
        await self.db["interview_sessions"].replace_one({"_id": doc["_id"]}, doc, upsert=True)

    async def answer(self, client, iid: str, client_id: str, turn: int, text: str, **extra) -> dict[str, Any]:
        r = await client.post(f"/interviews/{iid}/turns/{turn}/answer",
                              {"text": text, "inputMode": "typed", **extra},
                              headers={"X-Interview-Client": client_id})
        assert r.status_code == 200, r.text
        await self.idle()
        return await self.get(client, iid, client_id)


async def build(make_app, create_user, api_client_factory, *, ai=None, speech=None, judge=None,
                ai_call: AiCallSettings | None = None, settings=None, **overrides) -> InterviewFixture:
    clock = FakeClock()
    ov: dict[str, Any] = {
        "ai": ai if ai is not None else AiProviderRegistry(create_mock_adapters()),
        "speech": speech if speech is not None else create_mock_speech_services(),
        "judge": judge if judge is not None else create_reference_mock_judge(),
        "ai_call": ai_call or AiCallSettings(timeout_ms=5_000, max_attempts=2),
        "interview_sleep": _no_sleep,
        "evaluation_backoff_ms": 0,
        **overrides,
    }
    app, c = make_app(settings=settings, now=clock, overrides=ov)
    users, brief_id = await seed_fixture(c, create_user, clock)
    return InterviewFixture(app, c, clock, users, brief_id, api_client_factory)


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)
