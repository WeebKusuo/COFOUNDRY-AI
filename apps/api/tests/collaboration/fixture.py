"""Phase 11-14 fixture (port of apps/server/test/support/collaboration-fixture.ts): the Phase
7-10 cohort with a completed, evaluated interview for a candidate (deterministic mock AI and
the reference mock judge), plus helpers for requests, matches and paid sprints.

Differences from the TS fixture: trial sprints are paid, so ``fund(local, berry)`` tops up a
wallet with a ledger posting (like tests/offers) and ``active()`` funds the founder first;
moving the clock (``later``) signs every client in again (sessions follow the fake clock).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from cofoundry_api.core.models import iso
from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting, earnings_account, funds_account
from tests.interviews.fixture import InterviewFixture, build

STRONG = (
    "I would store an idempotency key in MongoDB because retries must not double charge, for "
    "example when a webhook is delivered twice."
)
SOLVED = (
    "// MOCK_REFERENCE (mock judge returns the trusted reference outputs)\n"
    "function solution() { return 1; }"
)
DAY = timedelta(days=1)
#: The PayPilot brief pays 200000 paise = 2000 Berry.
SPRINT_BERRY = 2000


class CollabFixture:
    def __init__(self, f: InterviewFixture, founder):
        self.f = f
        self.c = f.c
        self.app = f.app
        self.clock = f.clock
        self.users = f.users
        self.brief_id = f.brief_id
        self.founder = founder
        self.clients = [founder]
        self._topups = 0

    @property
    def db(self):
        return self.c.mongo.db

    async def as_(self, local: str):
        client = await self.f.as_(local)
        self.clients.append(client)
        return client

    async def later(self, delta: timedelta) -> None:
        """Moves the clock and signs every client in again (sessions follow the clock)."""
        self.clock.value = self.clock.value + delta
        for cl in self.clients:
            u = await self.c.identity.find_user_by_id(self.users[cl.local].id)
            if u is not None and u.status == "active":
                r = await cl.login(u.email_lower)
                assert r.status_code == 200, r.text

    async def fund(self, local: str, berry: int) -> None:
        self._topups += 1
        uid = self.users[local].id
        await self.c.ledger.post(Posting(
            key=f"test-topup:{uid}:{self._topups}", kind="topup",
            lines=((SYSTEM_GATEWAY, -berry), (funds_account(uid), berry)),
            reference_type="test", reference_id=f"topup-{self._topups}",
        ))

    async def funds(self, local: str) -> int:
        return await self.c.ledger.balance(funds_account(self.users[local].id))

    async def earnings(self, local: str) -> int:
        return await self.c.ledger.balance(earnings_account(self.users[local].id))

    async def integrity_ok(self) -> bool:
        return (await self.c.ledger.verify_integrity())["ok"]

    async def escrow(self, sprint_id: str):
        return await self.c.escrow.get("sprint", sprint_id)

    async def audit_actions(self) -> list[str]:
        return [d["action"] async for d in self.db["audit_events"].find({}, {"action": 1})]

    async def evaluated_interview(self, local: str) -> str:
        f = self.f
        iid = (await f.invite(self.founder, local))["id"]
        cand = await self.as_(local)
        await f.acknowledge(cand, iid)
        await f.accept(cand, iid)
        await f.seed_resume(local)
        v, client_id = await f.start(cand, iid)
        h = {"X-Interview-Client": client_id}
        for _ in range(6):
            if v["status"] != "in_progress":
                break
            await cand.post(f"/interviews/{iid}/turns/{v['currentTurnIndex']}/answer",
                            {"text": STRONG, "inputMode": "typed"}, headers=h)
            await f.idle()
            v = await f.get(cand, iid, client_id)
        if v["status"] == "in_progress":
            await cand.post(f"/interviews/{iid}/conversation/finish", {"confirm": True}, headers=h)
            await f.idle()
        sub = await cand.post(f"/interviews/{iid}/coding/submit", {
            "language": "javascript", "code": SOLVED, "explanation": "Linear time with a Set.",
            "confirm": True,
        }, headers=h)
        assert sub.status_code == 200, sub.text
        await f.drain_jobs()
        after = (await self.founder.get(f"/interviews/{iid}")).json()["data"]
        assert after["evaluationStatus"] == "succeeded", after
        return iid

    async def send_request(self, iid: str, local: str,
                           message: str = "Would you like to collaborate?"):
        return await self.founder.post("/match-requests", {
            "briefId": self.brief_id, "interviewId": iid,
            "candidateUserId": self.users[local].id, "message": message,
        }, idempotent=True)

    async def matched(self, local: str = "asha") -> dict[str, Any]:
        iid = await self.evaluated_interview(local)
        sent = await self.send_request(iid, local)
        assert sent.status_code == 201, sent.text
        cand = await self.as_(local)
        rid = sent.json()["data"]["id"]
        res = await cand.post(f"/match-requests/{rid}/accept", {}, idempotent=True)
        assert res.status_code == 200, res.text
        data = res.json()["data"]
        return {"candidate": cand, "request": data["request"], "match": data["match"],
                "interviewId": iid}

    def proposal(self, **over: Any) -> dict[str, Any]:
        return {
            "title": "Webhook ingestion endpoint",
            "scope": ("Build one REST endpoint that ingests payout webhooks idempotently, with "
                      "tests for retries and duplicates."),
            "deliverables": ["POST /webhooks/payouts endpoint", "Automated tests"],
            "criteria": ["Duplicate deliveries are stored once",
                         "Tests cover retry and duplicate cases"],
            "expectedHours": 6,
            "deadline": iso(self.clock() + 7 * DAY),
            "compensation": {
                "type": "paid", "amountMinor": 200000, "currency": "INR", "payer": "founder",
                "paymentDueDays": 7, "methodNote": "External bank/UPI transfer agreed directly.",
            },
            **over,
        }

    async def propose(self, match: dict[str, Any], by=None, **over: Any) -> dict[str, Any]:
        res = await (by or self.founder).post(f"/matches/{match['id']}/sprints",
                                              self.proposal(**over), idempotent=True)
        assert res.status_code == 201, res.text
        return res.json()["data"]

    async def send(self, by, s: dict[str, Any], **extra: Any):
        return await by.post(f"/sprints/{s['id']}/send",
                             {"expectedVersion": s["version"], **extra}, idempotent=True)

    async def approve(self, by, s: dict[str, Any], **extra: Any):
        return await by.post(f"/sprints/{s['id']}/approve", {
            "expectedVersion": s["version"], "termsHash": s["termsHash"], **extra,
        }, idempotent=True)

    async def active(self, m: dict[str, Any], *, fund: bool = True) -> dict[str, Any]:
        """Founder proposes and sends, the candidate approves: active and funded."""
        if fund:
            await self.fund("founder", SPRINT_BERRY)
        s = await self.propose(m["match"])
        assert (await self.send(self.founder, s)).status_code == 200
        res = await self.approve(m["candidate"], s)
        assert res.status_code == 200, res.text
        return res.json()["data"]

    async def submit(self, cand, s: dict[str, Any], url: str = "https://example.com/w"):
        return await cand.post(f"/sprints/{s['id']}/submit",
                               {"url": url, "sharePermissionAcknowledged": True}, idempotent=True)

    async def get_sprint(self, client, sid: str) -> dict[str, Any]:
        r = await client.get(f"/sprints/{sid}")
        assert r.status_code == 200, r.text
        return r.json()["data"]


async def build_collab(make_app, create_user, api_client_factory, **options) -> CollabFixture:
    f = await build(make_app, create_user, api_client_factory, **options)
    founder = await f.as_("founder")
    founder.local = "founder"
    return CollabFixture(f, founder)
