"""Recommendation batches over HTTP. Ports apps/server/test/recommendations.test.ts.

The TS suite used in-memory stores and mutated their records directly; here the same changes
are made on the MongoDB documents. Blocks are real ``blocks`` documents (founder -> candidate).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from bson import ObjectId

from cofoundry_api.core.errors import AppError
from cofoundry_api.core.models import new_id, utcnow
from cofoundry_api.core.ratelimit import RateLimiter, default_rate_limits
from cofoundry_api.recommendations.routes import SEARCH_LIMITER
from cofoundry_api.shared import PROFILE_DISCLOSURE_POLICY_VERSION
from tests.conftest import FakeClock

from .fixtures import DEMO_ACCOUNTS, DEMO_CANDIDATE_PROFILES, DEMO_COHORT_ID, PAYPILOT_FIELDS


START = utcnow().replace(year=2026, month=10, day=17, hour=10, minute=0, second=0, microsecond=0)


class World:
    def __init__(self, app, c, clock, users, brief_id, client_factory):
        self.app, self.c, self.clock = app, c, clock
        self.users, self.brief_id = users, brief_id
        self._client_factory = client_factory

    @property
    def db(self):
        return self.c.mongo.db

    async def as_(self, local: str):
        client = self._client_factory(self.app)
        r = await client.login(self.users[local].email_lower)
        assert r.status_code == 200, r.text
        return client

    async def search(self, client, key: str | None = None):
        return await client.post(
            f"/startups/{self.brief_id}/recommendations", {}, idempotent=key or True
        )

    async def latest(self, client, suffix: str = ""):
        return await client.get(f"/startups/{self.brief_id}/recommendations{suffix}")

    async def block(self, founder_local: str, candidate_local: str):
        await self.db["blocks"].insert_one({
            "_id": ObjectId(),
            "blockerUserId": ObjectId(self.users[founder_local].id),
            "blockedUserId": ObjectId(self.users[candidate_local].id),
            "createdAt": self.clock(),
        })

    async def withdraw_discovery(self, local: str):
        from cofoundry_api.profiles.models import ConsentKey

        uid = self.users[local].id
        await self.c.profile_store.withdraw_consent(
            ConsentKey(user_id=uid, purpose="profile_discovery", target_id=uid), self.clock()
        )

    async def set_profile(self, local: str, **values):
        await self.db["candidate_profiles"].update_one(
            {"userId": ObjectId(self.users[local].id)}, {"$set": values}
        )

    async def set_user(self, local: str, **values):
        await self.db["users"].update_one({"_id": ObjectId(self.users[local].id)}, {"$set": values})


async def grant_discovery(c, user_id: str, version: str, at):
    from cofoundry_api.profiles.models import ConsentKey

    await c.profile_store.grant_consent(
        ConsentKey(user_id=user_id, purpose="profile_discovery", target_id=user_id), version, at
    )


async def seed_fixture(c, create_user, clock) -> tuple[dict, str]:
    """Section 26 candidates and the PayPilot brief, from the seed fixtures."""
    from cofoundry_api.briefs.models import BriefDraftFields
    from cofoundry_api.briefs.store import NewDraft
    from cofoundry_api.profiles.models import CandidateProfileFields, ProjectRecord

    users = {}
    for account in DEMO_ACCOUNTS:
        local = account["email"].split("@")[0]
        users[local] = await create_user(
            account["email"], account["roles"], display_name=account["displayName"],
            cohort_id=DEMO_COHORT_ID,
        )
        fixture = DEMO_CANDIDATE_PROFILES.get(account["seedKey"])
        if not fixture:
            continue
        u = users[local]
        fields = CandidateProfileFields(
            headline=fixture["headline"],
            bio=fixture["bio"],
            skills=fixture["skills"],
            industry_tags=fixture["industryTags"],
            mission_tags=fixture["missionTags"],
            available_hours_per_week=fixture["availableHoursPerWeek"],
            commitment_months=fixture["commitmentMonths"],
            opportunity_types=["contributor"],
            projects=[
                ProjectRecord(
                    id=new_id(), title=p["title"], description=p["description"],
                    skill_tags=p["skillTags"], url=p["url"],
                    evidence_status="project_linked" if p["url"] else "self_reported",
                )
                for p in fixture["projects"]
            ],
            discovery_enabled=fixture["discoverable"],
        )
        saved = await c.profile_store.save_candidate(u.id, 0, fields)
        assert saved != "conflict"
        if fixture["discoverable"]:
            await grant_discovery(c, u.id, PROFILE_DISCLOSURE_POLICY_VERSION, clock())
    founder = users["founder"]
    record, _ = await c.brief_store.insert_draft(
        NewDraft(id=new_id(), founder_user_id=founder.id,
                 fields=BriefDraftFields.model_validate(PAYPILOT_FIELDS), cloned_from_id=None)
    )
    published = await c.brief_store.publish(record.id, founder.id, 0, record.compensation, clock())
    assert published is not None and published.version == 1
    return users, record.id


@pytest_asyncio.fixture(loop_scope="session")
async def world(make_app, create_user, api_client_factory):
    pytest.importorskip("cofoundry_api.briefs.store")
    clock = FakeClock(START)
    app, c = make_app(now=clock)
    if getattr(c, "brief_store", None) is None:
        pytest.skip("briefs module not ported yet")
    users, brief_id = await seed_fixture(c, create_user, clock)
    return World(app, c, clock, users, brief_id, api_client_factory)


def names(entries) -> list[str]:
    return [e["profile"]["displayName"] for e in entries]


# ------------------------------------------------------------ POST /startups/:id/recommendations
async def test_produces_the_section26_groups_exact_scores_and_gate_counts_mat01(world):
    f = await world.as_("founder")
    res = await world.search(f)
    assert res.status_code == 201, res.text
    data = res.json()["data"]
    assert data["algorithmVersion"] == "match-v3.0"
    assert names(data["recommendations"]) == ["Asha", "Dev"]
    assert names(data["provisional"]) == ["Isha"]
    assert names(data["nearMatches"]) == ["Nila"]
    assert data["recommendations"][0]["score"] == 100
    assert data["recommendations"][1]["score"] == pytest.approx(73.392857, abs=5e-7)
    p = data["provisional"][0]
    assert (p["score"], p["coverageWeight"], p["provisional"]) == (100, 0.8, True)
    assert data["nearMatches"][0]["score"] == pytest.approx(96.666667, abs=5e-7)
    assert data["exclusions"] == {
        "totalExcluded": 2,
        "gates": [
            {"code": "opportunity_type", "count": 0},
            {"code": "essential_skill", "count": 1},
            {"code": "minimum_hours", "count": 1},
            {"code": "minimum_commitment", "count": 0},
        ],
    }
    assert data["generatedAt"] == "2026-10-17T10:00:00.000Z"
    assert data["expiresAt"] == "2026-10-17T10:15:00.000Z"
    # Hidden appears nowhere, not even in counts; Kabir and Mira are only counted.
    for absent in ("Hidden", "Kabir", "Mira"):
        assert absent not in res.text


async def test_persists_only_computed_results_and_revisions_never_profile_text(world):
    f = await world.as_("founder")
    res = await world.search(f)
    batch_id = res.json()["data"]["batchId"]
    stored = await world.db["recommendation_batches"].find_one({"_id": ObjectId(batch_id)})
    assert stored["briefId"] == ObjectId(world.brief_id)
    assert stored["founderUserId"] == ObjectId(world.users["founder"].id)
    assert stored["briefVersion"] == 1
    assert stored["algorithmVersion"] == "match-v3.0"
    assert stored["entriesPurgedAt"] is None
    assert len(stored["entries"]) == 4
    assert stored["entries"][0]["profileRevision"] == 1
    text = json.dumps(stored, default=str)
    assert DEMO_CANDIDATE_PROFILES["demo:candidate:asha"]["headline"] not in text
    assert "Asha" not in text


async def test_returns_privacy_safe_profiles(world):
    # Resume data exists for Asha; it must never reach the founder.
    await world.db["candidate_resumes"].insert_one({
        "_id": ObjectId(), "userId": ObjectId(world.users["asha"].id),
        "current": {"originalFilename": "asha-cv.pdf", "extractedText": "Riya reference"},
    })
    f = await world.as_("founder")
    res = await world.search(f)
    for leak in ("@demo.cofoundry.test", "asha-cv", "resume", "Riya", "discoveryConsent",
                 "passwordHash", "cohortId", 'status"'):
        assert leak not in res.text, leak
    profile = res.json()["data"]["recommendations"][0]["profile"]
    assert sorted(profile) == sorted([
        "bio", "commitmentMonths", "availableHoursPerWeek", "demoAccount", "displayName",
        "headline", "industryTags", "missionTags", "projects", "skills",
    ])
    assert profile["demoAccount"] is True
    assert sorted(profile["projects"][0]) == sorted(
        ["id", "title", "description", "skillTags", "url", "evidenceStatus"]
    )


async def test_is_owner_only_founder_only_idempotent_and_needs_an_open_brief(world, create_user):
    c = await world.as_("asha")
    assert (await world.search(c)).status_code == 403
    other = await create_user("other-founder@test.example", ["founder"], cohort_id=DEMO_COHORT_ID)
    world.users["other"] = other
    o = await world.as_("other")
    assert (await world.search(o)).status_code == 404
    f = await world.as_("founder")
    path = f"/startups/{world.brief_id}/recommendations"
    assert (await f.post(path, {})).status_code == 400
    assert (await f.post(path, {"limit": 5}, idempotent=True)).status_code == 422
    assert (await f.post("/startups/nope/recommendations", {}, idempotent=True)).status_code == 404
    key = str(uuid.uuid4())
    first = await world.search(f, key)
    again = await world.search(f, key)
    assert again.status_code == 201
    assert again.json()["data"]["batchId"] == first.json()["data"]["batchId"]
    assert again.json()["data"] == first.json()["data"]
    assert await world.db["recommendation_batches"].count_documents({}) == 1
    await world.c.brief_store.close(world.brief_id, world.users["founder"].id, "", world.clock())
    closed = await world.search(f)
    assert closed.status_code == 409
    assert closed.json()["error"]["code"] == "INVALID_STATE"


async def test_serialises_duplicate_concurrent_requests_by_key(world):
    f = await world.as_("founder")
    await f.fetch_csrf()
    key = str(uuid.uuid4())
    a, b = await asyncio.gather(world.search(f, key), world.search(f, key))
    assert [a.status_code, b.status_code] == [201, 201]
    assert a.json()["data"]["batchId"] == b.json()["data"]["batchId"]
    c, d = await asyncio.gather(world.search(f), world.search(f))
    assert c.json()["data"]["batchId"] != d.json()["data"]["batchId"]
    assert await world.db["recommendation_batches"].count_documents({}) == 3


async def test_excludes_blocked_suspended_other_cohort_undiscoverable_and_self(world):
    await world.block("founder", "asha")
    await world.set_user("dev", status="suspended")
    await world.set_user("kabir", cohortId="elsewhere")
    await world.set_profile("mira", discoveryEnabled=False)
    # The founder also holds the candidate role and a discoverable profile: never self-matched.
    founder = world.users["founder"]
    await world.set_user("founder", roles=["founder", "candidate"])
    isha_doc = await world.db["candidate_profiles"].find_one(
        {"userId": ObjectId(world.users["isha"].id)}
    )
    await world.db["candidate_profiles"].insert_one(
        {**isha_doc, "_id": ObjectId(), "userId": ObjectId(founder.id)}
    )
    await grant_discovery(world.c, founder.id, "v", world.clock())
    f = await world.as_("founder")
    data = (await world.search(f)).json()["data"]
    assert names([*data["recommendations"], *data["provisional"], *data["nearMatches"]]) == [
        "Isha", "Nila",
    ]
    assert data["exclusions"]["totalExcluded"] == 0


async def test_blocks_count_in_either_direction(world):
    await world.db["blocks"].insert_one({
        "_id": ObjectId(), "blockerUserId": ObjectId(world.users["asha"].id),
        "blockedUserId": ObjectId(world.users["founder"].id), "createdAt": world.clock(),
    })
    f = await world.as_("founder")
    data = (await world.search(f)).json()["data"]
    assert names(data["recommendations"]) == ["Dev"]


async def test_requires_an_active_discovery_consent_not_just_the_flag(world):
    await world.withdraw_discovery("asha")
    f = await world.as_("founder")
    assert names((await world.search(f)).json()["data"]["recommendations"]) == ["Dev"]


async def test_rate_limits_searches_per_founder(make_app, create_user, api_client_factory):
    pytest.importorskip("cofoundry_api.briefs.store")
    clock = FakeClock(START)
    limits = default_rate_limits()
    limits.extra[SEARCH_LIMITER] = RateLimiter(SEARCH_LIMITER, 60, 2)
    app, c = make_app(now=clock, limits=limits)
    if getattr(c, "brief_store", None) is None:
        pytest.skip("briefs module not ported yet")
    users, brief_id = await seed_fixture(c, create_user, clock)
    w = World(app, c, clock, users, brief_id, api_client_factory)
    f = await w.as_("founder")
    assert (await w.search(f)).status_code == 201
    assert (await w.search(f)).status_code == 201
    limited = await w.search(f)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"
    assert limited.headers.get("Retry-After")


async def test_refuses_an_oversized_cohort_instead_of_sampling_it(world):
    asha = world.users["asha"]
    user_doc = await world.db["users"].find_one({"_id": ObjectId(asha.id)})
    profile_doc = await world.db["candidate_profiles"].find_one({"userId": ObjectId(asha.id)})
    bulk = [ObjectId() for _ in range(1000)]
    await world.db["users"].insert_many([
        {**user_doc, "_id": oid, "emailLower": f"bulk{i}@x.example"} for i, oid in enumerate(bulk)
    ])
    await world.db["candidate_profiles"].insert_many([
        {**profile_doc, "_id": ObjectId(), "userId": oid} for oid in bulk
    ])
    f = await world.as_("founder")
    # Discovery on but no consent: these people are not discoverable and must not count.
    assert (await world.search(f)).status_code == 201
    now = world.clock()
    await world.db["consent_records"].insert_many([
        {"_id": ObjectId(), "userId": oid, "purpose": "profile_discovery", "targetId": oid,
         "policyVersion": "v", "grantedAt": now, "withdrawnAt": None,
         "activeKey": f"profile_discovery:{oid}:{oid}", "createdAt": now, "updatedAt": now}
        for oid in bulk
    ])
    res = await world.search(f)
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "CAPACITY_LIMIT"


# ------------------------------------------------------------ GET (freshness, privacy re-checks)
async def test_returns_the_latest_batch_or_409_when_there_is_none(world):
    f = await world.as_("founder")
    none = await world.latest(f)
    assert none.status_code == 409
    assert none.json()["error"]["code"] == "STALE_RECOMMENDATION"
    await world.search(f)
    world.clock.advance(seconds=1)
    second = await world.search(f)
    res = await world.latest(f)
    assert res.status_code == 200
    assert res.json()["data"]["batchId"] == second.json()["data"]["batchId"]
    bad = await world.latest(f, "?refresh=1")
    assert bad.status_code == 422
    assert bad.json()["error"]["fieldErrors"] == {"query.refresh": ["Unknown field."]}


async def test_expires_after_15_minutes_mat08(world):
    f = await world.as_("founder")
    await world.search(f)
    world.clock.advance(minutes=15, milliseconds=-1)
    assert (await world.latest(f)).status_code == 200
    world.clock.advance(milliseconds=1)
    res = await world.latest(f)
    assert res.status_code == 409
    assert "expired" in res.json()["error"]["message"]


async def test_becomes_stale_when_a_listed_candidate_edits_their_profile(world):
    f = await world.as_("founder")
    await world.search(f)
    await world.set_profile("dev", revision=2)
    res = await world.latest(f)
    assert res.status_code == 409
    assert "updated their profile" in res.json()["error"]["message"]


async def test_withholds_hidden_candidates_without_refilling_mat07(world):
    f = await world.as_("founder")
    first = (await world.search(f)).json()["data"]
    await world.withdraw_discovery("asha")
    await world.set_profile("isha", discoveryEnabled=False)
    await world.block("founder", "nila")
    res = await world.latest(f)
    assert res.status_code == 200
    data = res.json()["data"]
    assert names(data["recommendations"]) == ["Dev"]
    assert data["provisional"] == []
    assert data["nearMatches"] == []
    # Withheld silently: nothing in the response reveals that anyone disappeared.
    assert "withheldSinceGeneration" not in data
    assert data["batchId"] == first["batchId"]
    assert data["exclusions"] == first["exclusions"]
    for n in ("Asha", "Isha", "Nila"):
        assert n not in res.text


async def test_becomes_stale_when_the_brief_closes_and_hides_batches_from_others(
    world, create_user
):
    f = await world.as_("founder")
    await world.search(f)
    world.users["other"] = await create_user(
        "other-founder@test.example", ["founder"], cohort_id=DEMO_COHORT_ID
    )
    o = await world.as_("other")
    assert (await world.latest(o)).status_code == 404
    assert (await world.latest(await world.as_("asha"))).status_code == 403
    await world.c.brief_store.close(world.brief_id, world.users["founder"].id, "", world.clock())
    assert (await world.latest(f)).status_code == 409


async def test_removes_personal_entries_after_24_hours_then_treats_the_batch_as_stale(world):
    f = await world.as_("founder")
    res = await world.search(f)
    world.clock.advance(hours=24, milliseconds=1)
    assert await world.c.recommendations.purge_expired_entries() == 1
    stored = await world.c.recommendation_store.find_by_id(res.json()["data"]["batchId"])
    assert stored.entries == []
    assert stored.entries_purged_at == world.clock()
    # The session also follows the fake clock, so sign in again after the 24 hours.
    f = await world.as_("founder")
    assert (await world.latest(f)).status_code == 409
    assert await world.c.recommendations.purge_expired_entries() == 0


async def test_retention_sweep_is_registered_every_5_minutes(world):
    jobs = {j.name: j for j in world.c.periodic}
    assert jobs["recommendations"].interval_seconds == 300
    assert await jobs["recommendations"].run() == 0


# ------------------------------------------------------------ invitation boundary
async def test_accepts_a_listed_unchanged_still_eligible_candidate(world):
    f = await world.as_("founder")
    batch_id = (await world.search(f)).json()["data"]["batchId"]
    ok = await world.c.recommendations.resolve_for_invitation(
        world.users["founder"], brief_id=world.brief_id, batch_id=batch_id,
        candidate_user_id=world.users["dev"].id,
    )
    assert ok.profile_revision == 1
    assert ok.brief_version == 1
    assert ok.entry.group == "recommendations"


async def test_refuses_stale_unlisted_changed_or_expired_cases(world):
    f = await world.as_("founder")
    batch_id = (await world.search(f)).json()["data"]["batchId"]

    async def attempt(candidate_user_id: str, bid: str = batch_id):
        with pytest.raises(AppError) as exc:
            await world.c.recommendations.resolve_for_invitation(
                world.users["founder"], brief_id=world.brief_id, batch_id=bid,
                candidate_user_id=candidate_user_id,
            )
        assert exc.value.code == "STALE_RECOMMENDATION"

    await attempt(world.users["kabir"].id)
    await attempt(world.users["dev"].id, new_id())
    await world.set_profile("dev", revision=2)
    await attempt(world.users["dev"].id)
    world.clock.advance(minutes=15)
    await attempt(world.users["asha"].id)


async def test_refuses_a_candidate_who_no_longer_passes_the_gates(world):
    f = await world.as_("founder")
    batch_id = (await world.search(f)).json()["data"]["batchId"]
    # Same revision (no profile save), but the opportunity type is gone: gate fails.
    await world.set_profile("asha", opportunityTypes=[])
    with pytest.raises(AppError) as exc:
        await world.c.recommendations.resolve_for_invitation(
            world.users["founder"], brief_id=world.brief_id, batch_id=batch_id,
            candidate_user_id=world.users["asha"].id,
        )
    assert exc.value.code == "STALE_RECOMMENDATION"
    assert "requirements" in exc.value.message


async def test_recently_recommended(world):
    f = await world.as_("founder")
    await world.search(f)
    svc = world.c.recommendations
    founder = world.users["founder"].id
    assert await svc.recently_recommended(founder, world.users["dev"].id) is True
    assert await svc.recently_recommended(founder, world.users["kabir"].id) is False
    assert await svc.recently_recommended(world.users["asha"].id, world.users["dev"].id) is False


async def test_replay_after_completion_rereads_the_stored_batch(world):
    f = await world.as_("founder")
    key = str(uuid.uuid4())
    first = await world.search(f, key)
    await world.set_profile("dev", revision=2)
    replay = await world.search(f, key)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "STALE_RECOMMENDATION"
    assert first.status_code == 201


async def test_timestamps_are_iso_with_milliseconds(world):
    # Sanity: the response timestamps are ISO strings with millisecond precision.
    f = await world.as_("founder")
    data = (await world.search(f)).json()["data"]
    assert data["generatedAt"].endswith("Z") and len(data["generatedAt"]) == 24
    assert (world.clock() + timedelta(minutes=15)).isoformat()[:19] == data["expiresAt"][:19]
