"""Demo seeding and the seeded fixtures on MongoDB. Ports the seeding cases of
apps/server/test/auth.integration.test.ts, profiles.integration.test.ts and the brief/resume
parts of phase4.integration.test.ts."""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from cofoundry_api.core.crypto import PasswordPolicyError
from cofoundry_api.core.models import utcnow
from cofoundry_api.profiles.models import ConsentKey
from cofoundry_api.resumes.storage import LocalFileStorage
from cofoundry_api.seed import (
    DEMO_ACCOUNTS,
    DEMO_BRIEFS,
    DEMO_CANDIDATE_PROFILES,
    SeedRefusedError,
    run_seed_cli,
    seed_demo,
)
from cofoundry_api.shared import (
    PROFILE_DISCLOSURE_POLICY_VERSION,
    RESUME_POLICY_VERSION,
    brief_publish_gaps,
    empty_brief_draft,
)

PASSWORD = "demo-password-for-tests"
FIXTURES = Path(__file__).resolve().parents[3] / "server" / "test" / "fixtures" / "resumes"
FOUNDER = next(a.email for a in DEMO_ACCOUNTS if "founder" in a.roles)
MODERATOR = next(a.email for a in DEMO_ACCOUNTS if "moderator" in a.roles)


def email(local: str) -> str:
    return next(a.email for a in DEMO_ACCOUNTS if a.email.startswith(f"{local}@"))


def pdf(name: str) -> bytes:
    return (FIXTURES / f"{name}.pdf").read_bytes()


async def seed(ctr, **kw):
    return await seed_demo(ctr.mongo, demo_mode=kw.pop("demo_mode", True),
                           password=kw.pop("password", PASSWORD), **kw)


async def user_id(ctr, local: str) -> str:
    doc = await ctr.mongo.db["users"].find_one({"emailLower": email(local)})
    return str(doc["_id"])


_HASHES: dict[str, str] = {}


@pytest.fixture(autouse=True)
def shared_hashes(monkeypatch):
    """Real Argon2id parameters are deliberately slow; reuse one hash per password."""
    import cofoundry_api.seed as seed_module

    real = seed_module.hash_password

    async def cached(password: str) -> str:
        if password not in _HASHES:
            _HASHES[password] = await real(password)
        return _HASHES[password]

    monkeypatch.setattr(seed_module, "hash_password", cached)


@pytest.fixture
async def seeded(app_ctx):
    app, ctr = app_ctx
    summary = await seed(ctr)
    return app, ctr, summary


@pytest.fixture
def as_user(api_client_factory):
    async def login(app, local_or_email: str, password: str = PASSWORD):
        c = api_client_factory(app)
        addr = local_or_email if "@" in local_or_email else email(local_or_email)
        r = await c.login(addr, password)
        assert r.status_code == 200, r.text
        return c

    return login


# ------------------------------------------------------------------ demo seeding (auth.integration)
async def test_refuses_to_run_unless_demo_mode(app_ctx):
    with pytest.raises(SeedRefusedError):
        await seed(app_ctx[1], demo_mode=False)


async def test_refuses_passwords_outside_policy(app_ctx):
    with pytest.raises(PasswordPolicyError, match="12-128"):
        await seed(app_ctx[1], password="short")


async def test_refuses_before_migrations(app_ctx):
    _, ctr = app_ctx
    col = ctr.mongo.db["schema_migrations"]
    latest = await col.find_one(sort=[("_id", -1)])
    await col.delete_one({"_id": latest["_id"]})
    try:
        with pytest.raises(SeedRefusedError, match="Run migrations first"):
            await seed(ctr)
    finally:
        await col.insert_one(latest)


async def test_creates_every_demo_account_with_argon2id_and_demo_labels(seeded):
    _, ctr, summary = seeded
    assert len(summary.created) == len(DEMO_ACCOUNTS)
    founder = await ctr.mongo.db["users"].find_one({"emailLower": FOUNDER})
    assert founder["roles"] == ["founder"] and founder["status"] == "active"
    assert founder["accountMode"] == "demo" and founder["authVersion"] == 1
    assert founder["emailVerifiedAt"] is None and founder["cohortId"] == "demo-v3.0"
    assert founder["seedKey"] == "demo:founder:paypilot"
    assert founder["passwordHash"].startswith("$argon2id$v=19$m=65536,t=3,p=1$")


async def test_is_idempotent_second_run_changes_nothing(seeded):
    _, ctr, _ = seeded
    summary = await seed(ctr)
    assert summary.created == [] and summary.updated == []
    assert len(summary.unchanged) == len(DEMO_ACCOUNTS)
    assert summary.profiles_created == 0 and summary.briefs_created == 0
    assert await ctr.mongo.db["users"].count_documents({"accountMode": "demo"}) == len(DEMO_ACCOUNTS)


async def test_unique_emails_and_users_without_seed_key_coexist(seeded, create_user):
    _, ctr, _ = seeded
    with pytest.raises(DuplicateKeyError):
        await ctr.mongo.db["users"].insert_one({"emailLower": FOUNDER, "passwordHash": "x"})
    # Users without a seedKey never store null under the sparse unique index.
    await create_user("a@test.example", ["candidate"])
    await create_user("b@test.example", ["candidate"])
    assert await ctr.mongo.db["users"].count_documents({"seedKey": None}) == 2
    assert await ctr.mongo.db["users"].count_documents({"seedKey": {"$type": "null"}}) == 0


async def test_seeded_login_and_changed_password_ends_old_sessions(seeded, as_user,
                                                                   api_client_factory):
    app, ctr, _ = seeded
    client = await as_user(app, MODERATOR)
    assert (await client.get("/me")).status_code == 200
    summary = await seed(ctr, password="a-new-demo-password")
    assert len(summary.updated) == len(DEMO_ACCOUNTS)
    assert (await client.get("/me")).status_code == 401
    fresh = api_client_factory(app)
    assert (await fresh.login(MODERATOR, PASSWORD)).status_code == 401
    assert (await fresh.login(MODERATOR, "a-new-demo-password")).status_code == 200
    doc = await ctr.mongo.db["users"].find_one({"emailLower": MODERATOR})
    assert doc["authVersion"] == 2


async def test_reset_removes_demo_accounts_and_sessions_then_recreates(seeded, as_user):
    app, ctr, _ = seeded
    client = await as_user(app, FOUNDER)
    summary = await seed(ctr, reset=True)
    assert summary.removed == len(DEMO_ACCOUNTS)
    assert len(summary.created) == len(DEMO_ACCOUNTS)
    assert (await client.get("/me")).status_code == 401


async def test_refuses_to_seed_a_database_with_pilot_accounts(seeded, create_user):
    _, ctr, _ = seeded
    await create_user("real.person@pilot.example", ["candidate"], account_mode="pilot",
                      cohort_id="pilot-1")
    with pytest.raises(SeedRefusedError, match="pilot accounts"):
        await seed(ctr, reset=True)
    # The refused reset deleted nothing.
    assert await ctr.mongo.db["users"].count_documents({"accountMode": "demo"}) == len(DEMO_ACCOUNTS)


# ------------------------------------------------------------------ fixture profiles
async def test_creates_one_revision_1_profile_per_demo_candidate_and_founder(seeded):
    _, ctr, summary = seeded
    db = ctr.mongo.db
    assert summary.profiles_created == 8
    assert await db["candidate_profiles"].count_documents({}) == 7
    assert await db["founder_profiles"].count_documents({}) == 1
    store = ctr.profile_store
    asha = await store.find_candidate(await user_id(ctr, "asha"))
    assert asha.revision == 1
    assert [s.model_dump(by_alias=True) for s in asha.skills] == [
        {"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 3}]
    assert asha.available_hours_per_week == 10 and asha.commitment_months == 3
    assert asha.industry_tags == ["fintech"] and asha.mission_tags == ["reliability", "automation"]
    assert asha.discovery_enabled is True
    assert (await store.find_candidate(await user_id(ctr, "isha"))).projects == []
    assert (await store.find_candidate(await user_id(ctr, "kabir"))).available_hours_per_week == 6
    assert (await store.find_candidate(await user_id(ctr, "nila"))).commitment_months == 2
    assert (await store.find_candidate(await user_id(ctr, "hidden"))).discovery_enabled is False


async def test_records_disclosure_consent_for_discoverable_fixtures_only(seeded):
    _, ctr, _ = seeded
    discoverable = len([p for p in DEMO_CANDIDATE_PROFILES.values() if p["discoverable"]])
    assert await ctr.mongo.db["consent_records"].count_documents({"withdrawnAt": None}) == discoverable
    hidden = await user_id(ctr, "hidden")
    key = ConsentKey(user_id=hidden, purpose="profile_discovery", target_id=hidden)
    assert not await ctr.profile_store.has_active_consent(key)
    doc = await ctr.mongo.db["consent_records"].find_one({})
    assert doc["policyVersion"] == PROFILE_DISCLOSURE_POLICY_VERSION
    assert isinstance(doc["userId"], ObjectId) and doc["activeKey"].startswith("profile_discovery:")


async def test_does_not_overwrite_profiles_on_rerun(seeded):
    _, ctr, _ = seeded
    dev = await user_id(ctr, "dev")
    before = await ctr.profile_store.find_candidate(dev)
    summary = await seed(ctr)
    assert summary.profiles_created == 0
    assert await ctr.profile_store.find_candidate(dev) == before


async def test_profile_store_one_profile_per_user_and_optimistic_revisions(seeded):
    _, ctr, _ = seeded
    store = ctr.profile_store
    asha = await user_id(ctr, "asha")
    current = await store.find_candidate(asha)
    fields = current.fields()
    assert await store.save_candidate(asha, 0, fields) == "conflict"
    assert await store.save_candidate(asha, 7, fields) == "conflict"
    saved = await store.save_candidate(asha, 1, fields.model_copy(update={"headline": "Updated"}))
    assert saved.revision == 2 and saved.headline == "Updated"
    assert await store.save_candidate(asha, 1, fields) == "conflict"
    founder = await user_id(ctr, "founder")
    with pytest.raises(DuplicateKeyError):
        await ctr.mongo.db["founder_profiles"].insert_one(
            {"userId": ObjectId(founder), "revision": 1, "bio": ""})


async def test_one_active_consent_per_user_purpose_target_and_history(app_ctx):
    _, ctr = app_ctx
    store = ctr.profile_store
    uid = str(ObjectId())
    key = ConsentKey(user_id=uid, purpose="profile_discovery", target_id=uid)
    await asyncio.gather(*(store.grant_consent(key, PROFILE_DISCLOSURE_POLICY_VERSION, utcnow())
                           for _ in range(3)))
    col = ctr.mongo.db["consent_records"]
    assert await col.count_documents({"userId": ObjectId(uid), "withdrawnAt": None}) == 1
    assert await store.withdraw_consent(key, utcnow()) == 1
    assert not await store.has_active_consent(key)
    await store.grant_consent(key, PROFILE_DISCLOSURE_POLICY_VERSION, utcnow())
    assert await col.count_documents({"userId": ObjectId(uid)}) == 2
    assert await store.has_active_consent(key)


async def test_seeded_candidate_edits_a_project_and_it_persists(seeded, as_user):
    app, *_ = seeded
    c = await as_user(app, "dev")
    profile = (await c.get("/candidate/profile")).json()["data"]
    assert profile["revision"] == 1 and profile["discoveryEnabled"] is True
    assert profile["discoveryConsent"] is True
    project = profile["projects"][0]
    r = await c.put("/candidate/profile", {
        "expectedRevision": 1,
        **{k: profile[k] for k in ("headline", "bio", "skills", "industryTags", "missionTags",
                                   "availableHoursPerWeek", "commitmentMonths", "opportunityTypes")},
        "projects": [{"id": project["id"], "title": project["title"],
                      "description": project["description"], "skillTags": project["skillTags"],
                      "url": "https://github.com/dev/invoices"}],
        "discoveryEnabled": True,
        "discoveryConsent": True,
    })
    assert r.status_code == 200, r.text
    again = (await c.get("/candidate/profile")).json()["data"]
    assert again["revision"] == 2
    assert again["projects"][0]["id"] == project["id"]
    assert again["projects"][0]["evidenceStatus"] == "project_linked"


async def test_shows_discoverable_fixtures_and_hides_hidden(seeded, as_user):
    app, ctr, _ = seeded
    f = await as_user(app, "founder")
    nila = await f.get(f"/profiles/{await user_id(ctr, 'nila')}")
    assert nila.status_code == 200 and nila.json()["data"]["displayName"] == "Nila"
    assert "@demo.cofoundry.test" not in nila.text
    assert (await f.get(f"/profiles/{await user_id(ctr, 'hidden')}")).status_code == 404


async def test_turning_discovery_off_hides_profile_and_unsets_active_key(seeded, as_user):
    app, ctr, _ = seeded
    c = await as_user(app, "mira")
    p = (await c.get("/candidate/profile")).json()["data"]
    off = await c.put("/candidate/profile", {
        "expectedRevision": p["revision"],
        **{k: p[k] for k in ("headline", "bio", "skills", "industryTags", "missionTags",
                             "availableHoursPerWeek", "commitmentMonths", "opportunityTypes")},
        "projects": [{k: x[k] for k in ("id", "title", "description", "skillTags", "url")}
                     for x in p["projects"]],
        "discoveryEnabled": False,
        "discoveryConsent": False,
    })
    assert off.status_code == 200, off.text
    f = await as_user(app, "founder")
    mira = await user_id(ctr, "mira")
    assert (await f.get(f"/profiles/{mira}")).status_code == 404
    record = await ctr.mongo.db["consent_records"].find_one({"userId": ObjectId(mira)})
    assert record["withdrawnAt"] is not None and "activeKey" not in record


async def test_reset_recreates_demo_profiles_and_consents(seeded):
    _, ctr, _ = seeded
    asha = await user_id(ctr, "asha")
    current = await ctr.profile_store.find_candidate(asha)
    await ctr.profile_store.save_candidate(
        asha, 1, current.fields().model_copy(update={"headline": "Updated"}))
    summary = await seed(ctr, reset=True)
    assert summary.profiles_created == 8
    fresh = await ctr.profile_store.find_candidate(await user_id(ctr, "asha"))
    assert fresh.revision == 1 and fresh.headline != "Updated"


# ------------------------------------------------------------------ PayPilot brief (phase4)
async def test_brief_indexes_exist(app_ctx):
    _, ctr = app_ctx
    db = ctr.mongo.db

    async def names(col):
        return [i["name"] async for i in await db[col].list_indexes()]

    assert {"founderUserId_status", "founderUserId_createdAt", "status_createdAt",
            "seedKey_unique"} <= set(await names("startup_briefs"))
    assert {"actor_route_key_unique", "expiresAt"} <= set(await names("idempotency_records"))
    assert "userId_unique" in await names("candidate_resumes")


async def test_publishes_the_fixture_brief_once_with_contract_values(seeded):
    _, ctr, summary = seeded
    col = ctr.mongo.db["startup_briefs"]
    docs = [d async for d in col.find({"seedKey": "demo:brief:paypilot"})]
    assert summary.briefs_created == 1 and len(docs) == 1
    d = docs[0]
    expected = {
        "status": "open", "version": 1, "transitionRevision": 1, "roleKey": "backend-node-v1",
        "opportunityType": "contributor", "workMode": "remote", "hoursRequiredPerWeek": 8,
        "commitmentMonths": 3, "mandatoryAvailability": True, "mandatoryCommitment": False,
        "industryTags": ["fintech"], "missionTags": ["reliability", "automation"],
        "ipPolicyVersion": "creator-owned-v3.0",
    }
    assert {k: d[k] for k in expected} == expected
    assert d["compensation"] == {"type": "paid", "amountMinor": 200_000, "paymentDueDays": 7,
                                 "methodNote": "External bank/UPI transfer agreed directly.",
                                 "benefitDescription": ""}
    assert d["requiredSkills"] == [
        {"skillId": "nodejs", "level": 4, "importance": 2, "mandatory": False},
        {"skillId": "rest-api", "level": 3, "importance": 1, "mandatory": True},
    ]
    assert isinstance(d["founderUserId"], ObjectId) and d["publishedAt"] is not None
    assert brief_publish_gaps(DEMO_BRIEFS[0].fields) == []
    again = await seed(ctr)
    assert again.briefs_created == 0
    assert await col.count_documents({"seedKey": "demo:brief:paypilot"}) == 1


async def test_shows_seeded_brief_to_cohort_candidate_as_teaser(seeded, as_user):
    app, *_ = seeded
    c = await as_user(app, "asha")
    lst = await c.get("/startups?scope=discover")
    assert lst.status_code == 200 and len(lst.json()["data"]) == 1
    bid = lst.json()["data"][0]["id"]
    view = await c.get(f"/startups/{bid}")
    d = view.json()["data"]
    assert d["access"] == "preview"
    founder = d["preview"]["founder"]
    assert "PayPilot" in founder["displayName"]
    assert founder["companyUrl"] == "https://paypilot.example" and founder["demoAccount"] is True
    assert "partial-payment matching rules" not in view.text and "by hand" not in view.text


async def test_brief_lifecycle_on_mongodb(seeded, as_user):
    app, ctr, _ = seeded
    col = ctr.mongo.db["startup_briefs"]
    f = await as_user(app, "founder")
    key = str(uuid.uuid4())
    created = await f.post("/startups", {"title": "Mongo brief"}, idempotent=key)
    assert created.status_code == 201
    bid = created.json()["data"]["id"]
    assert (await f.post("/startups", {"title": "Mongo brief"}, idempotent=key)).json()["data"]["id"] == bid
    assert await col.count_documents({"title": "Mongo brief"}) == 1
    fields = {
        **empty_brief_draft("Mongo brief"),
        "teaser": "A teaser that is comfortably longer than fifty characters in total.",
        "problem": "A problem statement that is comfortably longer than fifty characters.",
        "solution": "A solution statement that is comfortably longer than fifty characters.",
        "industryTags": ["commerce"], "missionTags": ["access"],
        "requiredSkills": [{"skillId": "mongodb", "level": 3, "importance": 4, "mandatory": True}],
        "hoursRequiredPerWeek": 6, "commitmentMonths": 2,
        "compensation": {"type": "unpaid", "amountMinor": None, "paymentDueDays": None,
                         "methodNote": "", "benefitDescription": ""},
    }
    changes = {k: v for k, v in fields.items() if k != "title"}
    patched = await f.patch(f"/startups/{bid}", {"expectedVersion": 0, "changes": changes})
    assert patched.status_code == 200, patched.text
    assert patched.json()["data"]["version"] == 1
    stale = await f.patch(f"/startups/{bid}", {"expectedVersion": 0, "changes": {"title": "x"}})
    assert stale.status_code == 409
    pub = await f.post(f"/startups/{bid}/publish", {"expectedVersion": 1}, idempotent=True)
    assert pub.status_code == 200, pub.text
    assert pub.json()["data"]["status"] == "open" and pub.json()["data"]["version"] == 1
    clone = await f.post(f"/startups/{bid}/clone", {}, idempotent=True)
    assert clone.status_code == 201
    assert clone.json()["data"]["clonedFromId"] == bid
    closed = await f.post(f"/startups/{bid}/close", {"reason": "Done"}, idempotent=True)
    assert closed.json()["data"]["status"] == "closed"
    doc = await col.find_one({"_id": ObjectId(bid)})
    assert doc["status"] == "closed" and doc["closeReason"] == "Done"
    assert doc["transitionRevision"] == 2
    mine = await f.get("/startups?scope=mine&limit=1")
    assert [x["id"] for x in mine.json()["data"]] == [clone.json()["data"]["id"]]
    nxt = await f.get(f"/startups?scope=mine&limit=1&cursor={mine.json()['nextCursor']}")
    assert nxt.json()["data"][0]["id"] == bid


async def test_one_idempotency_record_per_actor_route_and_key(app_ctx):
    _, ctr = app_ctx
    col = ctr.mongo.db["idempotency_records"]
    doc = {"actorUserId": ObjectId(), "route": "POST /startups", "key": str(uuid.uuid4()),
           "bodyHash": "h", "resourceId": "r", "expiresAt": utcnow() + timedelta(seconds=1)}
    await col.insert_one(dict(doc))
    with pytest.raises(DuplicateKeyError):
        await col.insert_one(dict(doc))
    await col.insert_one({**doc, "route": "POST /other"})


async def test_one_resume_document_per_candidate(app_ctx):
    _, ctr = app_ctx
    col = ctr.mongo.db["candidate_resumes"]
    uid = ObjectId()
    await col.insert_one({"userId": uid, "version": 1, "current": None})
    with pytest.raises(DuplicateKeyError):
        await col.insert_one({"userId": uid, "version": 1, "current": None})


# ------------------------------------------------------------------ resumes with local storage
@pytest.fixture
async def local_env(make_app):
    storage_dir = tempfile.mkdtemp(prefix="cf-resumes-")
    app, ctr = make_app(overrides={"resume_files": LocalFileStorage(storage_dir)})
    await seed(ctr)
    return app, ctr, Path(storage_dir)


def listing(d: Path) -> list[str]:
    return sorted(n for n in os.listdir(d) if not n.startswith("."))


async def test_resume_stored_privately_replaced_and_deleted(local_env, as_user):
    app, ctr, storage_dir = local_env
    c = await as_user(app, "asha")
    up = await c.put("/candidate/resume", raw=(pdf("resume-text"), "application/pdf"), headers={
        "X-Resume-Consent": RESUME_POLICY_VERSION, "X-Expected-Version": "0",
        "X-Filename": "resume.pdf"})
    assert up.status_code == 200, up.text
    stored = listing(storage_dir)
    assert len(stored) == 1 and stored[0].endswith(".pdf") and len(stored[0]) == 36
    if os.name != "nt":
        assert os.stat(storage_dir / stored[0]).st_mode & 0o777 == 0o600
    asha = ObjectId(await user_id(ctr, "asha"))
    doc = await ctr.mongo.db["candidate_resumes"].find_one({"userId": asha})
    assert "Node.js REST API" in doc["current"]["extractedText"]

    replaced = await c.put("/candidate/resume", raw=(pdf("resume-no-text"), "application/pdf"),
                           headers={"X-Resume-Consent": RESUME_POLICY_VERSION,
                                    "X-Expected-Version": "1"})
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["data"]["resume"]["version"] == 2
    assert replaced.json()["data"]["resume"]["filename"] == "resume.pdf"
    after = listing(storage_dir)
    assert len(after) == 1 and after[0] != stored[0]

    assert (await c.delete("/candidate/resume")).status_code == 204
    assert os.listdir(storage_dir) == []
    cleared = await ctr.mongo.db["candidate_resumes"].find_one({"userId": asha})
    assert cleared["version"] == 3 and cleared["current"] is None


async def test_local_storage_refuses_keys_not_server_generated(local_env):
    _, _, storage_dir = local_env
    storage = LocalFileStorage(storage_dir)
    with pytest.raises(ValueError, match="invalid storage key"):
        await storage.get("../../etc/passwd")
    with pytest.raises(ValueError, match="invalid storage key"):
        await storage.delete("a" * 31)
    assert await storage.get("0" * 32) is None


async def test_seed_reset_removes_demo_briefs_resumes_and_files(local_env, as_user):
    app, ctr, storage_dir = local_env
    c = await as_user(app, "dev")
    r = await c.put("/candidate/resume", raw=(pdf("resume-text"), "application/pdf"), headers={
        "X-Resume-Consent": RESUME_POLICY_VERSION, "X-Expected-Version": "0"})
    assert r.status_code == 200
    f = await as_user(app, "founder")
    assert (await f.post("/startups", {"title": "Ad hoc"}, idempotent=True)).status_code == 201
    storage = LocalFileStorage(storage_dir)
    deleted: list[str] = []

    async def delete_file(key: str) -> None:
        deleted.append(key)
        await storage.delete(key)

    summary = await seed(ctr, reset=True, delete_resume_file=delete_file)
    assert len(deleted) == 1
    assert os.listdir(storage_dir) == []
    assert await ctr.mongo.db["candidate_resumes"].count_documents({}) == 0
    # Demo briefs are recreated from the fixture; ad-hoc demo briefs are gone.
    assert await ctr.mongo.db["startup_briefs"].count_documents({}) == 1
    assert await ctr.mongo.db["idempotency_records"].count_documents({}) == 0
    assert summary.briefs_created == 1


# ------------------------------------------------------------------ CLI
async def test_cli_seeds_and_refuses_outside_demo_mode(settings_factory, migrated, clean_db,
                                                       capsys, monkeypatch):
    monkeypatch.setenv("SEED_DEMO_PASSWORD", PASSWORD)
    off = settings_factory(DEMO_MODE="false")
    assert await run_seed_cli(off, reset=False, assume_yes=True) == 1
    assert "DEMO_MODE" in capsys.readouterr().err
    on = settings_factory(DEMO_MODE="true")
    assert await run_seed_cli(on, reset=False, assume_yes=True) == 0
    out = capsys.readouterr().out
    assert "founder@demo.cofoundry.test" in out and "development default" not in out
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert await run_seed_cli(on, reset=True, assume_yes=False) == 1
    assert "Reset cancelled." in capsys.readouterr().err
    assert await run_seed_cli(on, reset=True, assume_yes=True) == 0
