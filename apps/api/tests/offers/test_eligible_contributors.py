"""M9 / M21: ``GET /offers/eligible-contributors`` lists exactly the contributors a founder may
make an offer to (interviewed, matched or recently recommended; active; never across a block),
so the UI can offer a picker instead of a raw contributor id."""

from __future__ import annotations

from datetime import timedelta

from bson import ObjectId


async def eligible(client, **params):
    r = await client.get("/offers/eligible-contributors", params=params)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def body(user_id: str, brief_id: str | None = None) -> dict:
    return {"contributorUserId": user_id, "briefId": brief_id, "title": "Payout retries",
            "description": "Add retries with backoff to the payout webhook consumer.",
            "deliverables": ["Retry worker"], "amountBerry": 100}


async def test_recommended_contributors_are_eligible_until_the_results_expire(cf):
    fx = await cf()
    founder = fx.founder
    assert await eligible(founder) == []
    await fx.f.search(founder)
    rows = await eligible(founder)
    assert [r["displayName"] for r in rows] == ["Asha", "Dev", "Isha", "Nila"]
    for r in rows:
        assert r["reason"] == "recommended" and r["reasons"] == ["recommended"]
        assert r["briefId"] == fx.brief_id and r["userId"] == fx.users[r["displayName"].lower()].id
    # The listed contributor really can receive an offer (the same rule as POST /offers).
    created = await founder.post("/offers", body(rows[2]["userId"], fx.brief_id), idempotent=True)
    assert created.status_code == 201, created.text
    # Recommendation entries are kept for 24 hours; after that nobody is "recently recommended".
    await fx.later(timedelta(hours=25))
    await fx.c.recommendations.purge_expired_entries()
    assert await eligible(founder) == []
    late = await founder.post("/offers", body(rows[3]["userId"]), idempotent=True)
    assert late.status_code == 404


async def test_matches_and_interviews_rank_first_and_blocks_or_suspensions_hide(cf):
    fx = await cf()
    founder = fx.founder
    await fx.matched("asha")  # interviewed, matched (and recommended by the search it used)
    await fx.f.invite(founder, "dev")  # a pending interview invitation
    rows = await eligible(founder)
    by = {r["displayName"]: r for r in rows}
    assert [r["displayName"] for r in rows] == ["Asha", "Dev", "Isha", "Nila"]
    assert by["Asha"]["reason"] == "matched"
    assert by["Asha"]["reasons"][:2] == ["matched", "interviewed"]
    assert by["Dev"]["reason"] == "interviewed" and by["Dev"]["reasons"][0] == "interviewed"
    assert by["Isha"]["reason"] == "recommended"
    assert {r["briefId"] for r in rows} == {fx.brief_id}
    # Limited to one of the founder's own briefs; anybody else's (or none) is 404.
    assert [r["displayName"] for r in await eligible(founder, briefId=fx.brief_id)] == [
        "Asha", "Dev", "Isha", "Nila"]
    missing = await founder.get("/offers/eligible-contributors", params={"briefId": str(ObjectId())})
    assert missing.status_code == 404
    invalid = await founder.get("/offers/eligible-contributors", params={"briefId": "nope"})
    assert invalid.status_code == 422
    # Never across a block (either direction), never a suspended account.
    assert (await founder.post("/blocks", {"targetUserId": fx.users["isha"].id},
                               idempotent=True)).status_code == 201
    await fx.c.identity.suspend_user(fx.users["nila"].id)
    assert [r["displayName"] for r in await eligible(founder)] == ["Asha", "Dev"]
    for uid in (fx.users["isha"].id, fx.users["nila"].id):
        assert (await founder.post("/offers", body(uid), idempotent=True)).status_code == 404
    for r in await eligible(founder):
        res = await founder.post("/offers", body(r["userId"], r["briefId"]), idempotent=True)
        assert res.status_code == 201, res.text
    # Founders only.
    asha = await fx.as_("asha")
    assert (await asha.get("/offers/eligible-contributors")).status_code == 403
