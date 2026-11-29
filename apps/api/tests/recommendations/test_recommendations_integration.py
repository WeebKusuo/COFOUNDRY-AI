"""Matching and recommendation batches end to end on MongoDB with the Section 26 fixtures.

Ports apps/server/test/recommendations.integration.test.ts. Profiles are edited through the
real profile routes; the seed ``--reset`` scenario runs only once the demo seed is ported.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
import pytest_asyncio
from bson import ObjectId

from cofoundry_api.core.models import utcnow

from .test_recommendations import World, names, seed_fixture


@pytest_asyncio.fixture(loop_scope="session")
async def live(make_app, create_user, api_client_factory):
    app, c = make_app()  # real clock, like the TS integration suite
    users, brief_id = await seed_fixture(c, create_user, c.now)
    return World(app, c, c.now, users, brief_id, api_client_factory)


async def test_creates_the_batch_indexes(live):
    indexes = await live.db["recommendation_batches"].index_information()
    assert {"briefId_generatedAt", "generatedAt"} <= set(indexes)


def _profile_put_body(profile: dict, **changes) -> dict:
    fields = {k: v for k, v in profile.items() if k not in ("userId", "revision", "updatedAt")}
    return {
        **fields,
        "expectedRevision": profile["revision"],
        "projects": [
            {k: p[k] for k in ("id", "title", "description", "skillTags", "url")}
            for p in fields["projects"]
        ],
        **changes,
    }


async def test_full_flow_on_mongodb(live):
    # --- reproduces the Section 26 groups from the stored data (MAT-01)
    f = await live.as_("founder")
    briefs = await f.get("/startups?scope=mine")
    assert briefs.status_code == 200, briefs.text
    brief_id = briefs.json()["data"][0]["id"]
    assert brief_id == live.brief_id
    res = await live.search(f)
    assert res.status_code == 201
    data = res.json()["data"]
    assert names(data["recommendations"]) == ["Asha", "Dev"]
    assert names(data["provisional"]) == ["Isha"]
    assert names(data["nearMatches"]) == ["Nila"]
    assert data["recommendations"][1]["score"] == pytest.approx(73.392857, abs=5e-7)
    assert data["nearMatches"][0]["score"] == pytest.approx(96.666667, abs=5e-7)
    assert data["exclusions"]["totalExcluded"] == 2

    stored = await live.db["recommendation_batches"].find_one({"_id": ObjectId(data["batchId"])})
    assert stored["briefVersion"] == 1
    assert stored["algorithmVersion"] == "match-v3.0"
    assert stored["totalExcluded"] == 2
    assert len(stored["entries"]) == 4
    text = json.dumps(stored, default=str)
    for leak in ("Asha", "@demo", "headline"):
        assert leak not in text
    # Whole numbers are stored as integers, like the Node driver wrote them.
    assert isinstance(stored["entries"][0]["score"], int)
    assert isinstance(stored["createdAt"], type(stored["generatedAt"]))

    latest = await live.latest(f)
    assert latest.status_code == 200
    assert latest.json()["data"]["batchId"] == data["batchId"]

    # --- invalidates the batch after a listed candidate saves their profile
    dev = await live.as_("dev")
    profile = (await dev.get("/candidate/profile")).json()["data"]
    saved = await dev.put("/candidate/profile",
                          _profile_put_body(profile, headline="Updated headline"))
    assert saved.status_code == 200, saved.text
    res = await live.latest(f)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "STALE_RECOMMENDATION"
    # A new search uses the new revision.
    fresh = await live.search(f)
    assert fresh.json()["data"]["recommendations"][1]["profileRevision"] == 2

    # --- hides a candidate who turns discovery off, on the very next read
    asha = await live.as_("asha")
    profile = (await asha.get("/candidate/profile")).json()["data"]
    off = await asha.put(
        "/candidate/profile",
        _profile_put_body(profile, discoveryEnabled=False, discoveryConsent=False),
    )
    assert off.status_code == 200, off.text
    res = await live.latest(f)
    assert res.status_code == 200
    assert names(res.json()["data"]["recommendations"]) == ["Dev"]
    assert "Asha" not in res.text
    fresh = await live.search(f)
    assert "Asha" not in fresh.text
    assert fresh.json()["data"]["exclusions"]["totalExcluded"] == 2

    # --- purges entries older than 24 hours
    await live.db["recommendation_batches"].update_many(
        {}, {"$set": {"generatedAt": utcnow() - timedelta(hours=25)}}
    )
    assert await live.c.recommendations.purge_expired_entries() > 0
    remaining = [d async for d in live.db["recommendation_batches"].find({})]
    assert remaining and all(d["entries"] == [] and d["entriesPurgedAt"] for d in remaining)


async def test_seed_reset_removes_demo_founders_batches(live):
    from cofoundry_api.seed import seed_demo as run

    f = await live.as_("founder")
    assert (await live.search(f)).status_code == 201
    await run(live.c.mongo, demo_mode=True, password="demo-password-for-tests", reset=True)
    assert await live.db["recommendation_batches"].count_documents({}) == 0
