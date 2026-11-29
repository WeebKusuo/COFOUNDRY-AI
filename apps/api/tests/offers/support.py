"""Shared helpers for the offer tests: a founder and a contributor with a genuine relationship
(a match by default, so either may block the other), Berry in the founder's wallet and a
controllable clock (signed-in sessions follow it: ``relogin`` after moving it far)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bson import ObjectId

from cofoundry_api.wallet.ledger import SYSTEM_GATEWAY, Posting, earnings_account, funds_account
from tests.conftest import FakeClock

FOUNDER_EMAIL = "f@example.test"
CONTRIBUTOR_EMAIL = "k@example.test"


@dataclass
class Pair:
    app: Any
    c: Any
    clock: FakeClock
    f: Any
    k: Any
    fc: Any
    kc: Any
    topups: int = 0

    async def relogin(self) -> None:
        await self.fc.login(FOUNDER_EMAIL)
        await self.kc.login(CONTRIBUTOR_EMAIL)

    async def later(self, **delta) -> None:
        self.clock.advance(**delta)
        await self.relogin()

    async def topup(self, berry: int) -> None:
        self.topups += 1
        await self.c.ledger.post(Posting(
            key=f"seed:{self.f.id}:{self.topups}", kind="topup",
            lines=((SYSTEM_GATEWAY, -berry), (funds_account(self.f.id), berry)),
            reference_type="t", reference_id=f"seed-{self.topups}"))

    async def funds(self) -> int:
        return await self.c.ledger.balance(funds_account(self.f.id))

    async def earnings(self) -> int:
        return await self.c.ledger.balance(earnings_account(self.k.id))

    async def held(self) -> int:
        return await self.c.escrow.held_by_payer(self.f.id)

    async def integrity_ok(self) -> bool:
        return (await self.c.ledger.verify_integrity())["ok"]

    async def doc(self, oid: str) -> dict[str, Any]:
        d = await self.c.mongo.db["offers"].find_one({"_id": ObjectId(oid)})
        assert d is not None
        return d

    async def view(self, client, oid: str) -> dict[str, Any]:
        r = await client.get(f"/offers/{oid}")
        assert r.status_code == 200, r.text
        return r.json()["data"]

    async def create(self, amount: int = 300, **extra) -> str:
        r = await self.fc.post("/offers", offer_body(self.k, amount, **extra), idempotent=True)
        assert r.status_code == 201, r.text
        return r.json()["data"]["id"]

    async def funded(self, amount: int = 300) -> str:
        """An offer the contributor accepted and the founder's Berry funded automatically."""
        oid = await self.create(amount)
        r = await self.kc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 1})
        assert r.status_code == 200 and r.json()["data"]["status"] == "funded", r.text
        return oid

    async def submitted(self, amount: int = 300) -> str:
        oid = await self.funded(amount)
        r = await self.kc.post(f"/offers/{oid}/submit", {"note": "Delivered"})
        assert r.status_code == 200 and r.json()["data"]["status"] == "submitted", r.text
        return oid

    async def audit_actions(self) -> list[str]:
        return [d["action"] async for d in self.c.mongo.db["audit_events"].find({}, {"action": 1})]

    def emails_to(self, user) -> list[Any]:
        return [m for m in self.c.email.sent if m.to == user.email_lower]


async def add_match(c, f, k) -> None:
    """A minimal (ended-looking) match record: enough for the offer relationship rule and for
    blocking, without an active match the collaboration cascade would end."""
    await c.mongo.db["matches"].insert_one(
        {"founderUserId": ObjectId(f.id), "candidateUserId": ObjectId(k.id),
         "requestId": ObjectId(), "briefId": ObjectId()})


def offer_body(k, amount=300, **extra) -> dict[str, Any]:
    return {"contributorUserId": k.id, "title": "Build the payments webhook",
            "description": "Implement and test the Razorpay webhook handler.",
            "deliverables": ["Handler with tests", "Short README"], "amountBerry": amount, **extra}


async def offer_pair(make_app, api_client_factory, create_user, *, berry: int = 1000,
                     relationship: str = "match", clock: FakeClock | None = None,
                     **kw) -> Pair:
    clock = clock or FakeClock()
    app, c = make_app(now=clock, **kw)
    f = await create_user(FOUNDER_EMAIL, ["founder"], container_override=c, display_name="Rohan")
    k = await create_user(CONTRIBUTOR_EMAIL, ["candidate"], container_override=c,
                          display_name="Dev")
    if relationship == "match":
        await add_match(c, f, k)
    pair = Pair(app, c, clock, f, k, api_client_factory(app), api_client_factory(app))
    if berry:
        await pair.topup(berry)
    await pair.relogin()
    return pair
