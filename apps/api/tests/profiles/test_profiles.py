"""Profiles over HTTP. Ports apps/server/test/profiles.test.ts."""

from __future__ import annotations

import pytest
from bson import ObjectId

from cofoundry_api.profiles.models import ConsentKey
from cofoundry_api.shared import PROFILE_DISCLOSURE_POLICY_VERSION
from tests.conftest import TEST_ORIGIN

DESCRIPTION = "Built a REST API in Node.js with request validation, tests and retries."


def complete_body(expected_revision: int, **overrides):
    """A complete, discoverable candidate profile body (Section 26 "Asha"-like)."""
    return {
        "expectedRevision": expected_revision,
        "headline": "Backend developer",
        "bio": "I like reliable APIs.",
        "skills": [{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 3}],
        "industryTags": ["fintech"],
        "missionTags": ["reliability", "automation"],
        "availableHoursPerWeek": 10,
        "commitmentMonths": 3,
        "opportunityTypes": ["contributor"],
        "projects": [
            {"title": "Payments API", "description": DESCRIPTION,
             "skillTags": ["nodejs", "rest-api"], "url": None}
        ],
        "discoveryEnabled": True,
        "discoveryConsent": True,
        **overrides,
    }


def draft_body(expected_revision: int, **overrides):
    return {
        "expectedRevision": expected_revision,
        "headline": "",
        "bio": "",
        "skills": [],
        "industryTags": [],
        "missionTags": [],
        "availableHoursPerWeek": None,
        "commitmentMonths": None,
        "opportunityTypes": [],
        "projects": [],
        "discoveryEnabled": False,
        "discoveryConsent": False,
        **overrides,
    }


@pytest.fixture
async def users(create_user):
    return {
        "candidate": await create_user("cand@test.example", ["candidate"]),
        "other": await create_user("other@test.example", ["candidate"]),
        "founder": await create_user("founder@test.example", ["founder"]),
        "dual": await create_user("dual@test.example", ["founder", "candidate"]),
    }


@pytest.fixture
def as_user(app_ctx, api_client_factory):
    async def login(email: str):
        c = api_client_factory(app_ctx[0])
        r = await c.login(email)
        assert r.status_code == 200, r.text
        return c

    return login


async def consents(c, user_id: str) -> list[dict]:
    return [d async for d in c.mongo.db["consent_records"].find({"userId": ObjectId(user_id)})
            .sort([("_id", 1)])]


# ------------------------------------------------------------------ access rules
async def test_requires_a_session_for_every_profile_route(client, users):
    for path in ("/candidate/profile", "/founder/profile", f"/profiles/{users['candidate'].id}"):
        assert (await client.get(path)).status_code == 401


async def test_restricts_candidate_and_founder_routes_to_their_roles(users, as_user):
    f = await as_user("founder@test.example")
    assert (await f.get("/candidate/profile")).status_code == 403
    assert (await f.put("/candidate/profile", draft_body(0))).status_code == 403
    c = await as_user("cand@test.example")
    assert (await c.get("/founder/profile")).status_code == 403
    r = await c.put("/founder/profile", {"expectedRevision": 0, "bio": "", "companyUrl": None})
    assert r.status_code == 403
    dual = await as_user("dual@test.example")
    assert (await dual.get("/founder/profile")).status_code == 200
    assert (await dual.get("/candidate/profile")).status_code == 200


async def test_requires_csrf_for_profile_updates(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", draft_body(0), csrf=False)
    assert r.status_code == 403


# ------------------------------------------------------------------ CRUD and revisions
async def test_blank_unsaved_profile_before_first_save(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.get("/candidate/profile")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["userId"] == users["candidate"].id and d["revision"] == 0
    assert d["skills"] == [] and d["projects"] == []
    assert d["discoveryEnabled"] is False and d["discoveryConsent"] is False
    assert d["updatedAt"] is None


async def test_creates_with_revision_0_then_increments(users, as_user):
    c = await as_user("cand@test.example")
    created = await c.put("/candidate/profile", draft_body(0, headline="Hello"))
    assert created.status_code == 200, created.text
    assert created.json()["data"]["revision"] == 1
    updated = await c.put("/candidate/profile", draft_body(1, headline="Hello again"))
    assert updated.json()["data"]["revision"] == 2
    assert updated.json()["data"]["headline"] == "Hello again"
    assert (await c.get("/candidate/profile")).json()["data"]["revision"] == 2


async def test_rejects_stale_writes_with_version_conflict(users, as_user):
    c = await as_user("cand@test.example")
    await c.put("/candidate/profile", draft_body(0))
    again = await c.put("/candidate/profile", draft_body(0))
    assert again.status_code == 409 and again.json()["error"]["code"] == "VERSION_CONFLICT"
    assert (await c.put("/candidate/profile", draft_body(5))).status_code == 409


async def test_allows_incomplete_drafts_while_discovery_is_off(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", draft_body(0, skills=[{"skillId": "git", "level": 2}]))
    assert r.status_code == 200
    assert r.json()["data"]["discoveryEnabled"] is False


async def test_normalises_text_nfkc_trimmed_plain(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile",
                    draft_body(0, headline="  ＡＰＩ <b>builder</b> ", bio=" ﬁne "))
    assert r.json()["data"]["headline"] == "API <b>builder</b>"
    assert r.json()["data"]["bio"] == "fine"


async def test_never_lets_the_client_write_server_owned_fields(users, as_user):
    c = await as_user("cand@test.example")
    for extra in ({"revision": 9}, {"userId": users["other"].id}, {"discoveryConsentAt": "x"}):
        r = await c.put("/candidate/profile", {**draft_body(0), **extra})
        assert r.status_code == 422
    project = {"title": "X", "description": DESCRIPTION, "skillTags": ["git"], "url": None,
               "evidenceStatus": "project_linked"}
    r = await c.put("/candidate/profile", draft_body(0, projects=[project]))
    assert r.status_code == 422
    assert "body.projects.0.evidenceStatus" in r.json()["error"]["fieldErrors"]


# ------------------------------------------------------------------ validation (Section 03)
async def errors_for(c, **overrides) -> dict[str, list[str]]:
    r = await c.put("/candidate/profile", draft_body(0, **overrides))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_FAILED"
    return r.json()["error"]["fieldErrors"]


async def test_accepts_only_fixed_skill_aliases(users, as_user):
    c = await as_user("cand@test.example")
    ok = await c.put("/candidate/profile", draft_body(0, skills=[
        {"skillId": "Node.js", "level": 3}, {"skillId": "mongo", "level": 2}]))
    assert ok.json()["data"]["skills"] == [
        {"skillId": "nodejs", "level": 3}, {"skillId": "mongodb", "level": 2}]
    errs = await errors_for(c, skills=[{"skillId": "python", "level": 3}])
    assert "Choose one of: nodejs, javascript" in errs["body.skills.0.skillId"][0]


ALL_SKILLS = ["nodejs", "javascript", "typescript", "rest-api", "authentication", "mongodb", "sql",
              "testing", "debugging", "docker", "git", "system-design"]

INVALID = [
    ("duplicate skills (after alias resolution)",
     {"skills": [{"skillId": "node", "level": 2}, {"skillId": "nodejs", "level": 3}]}, "body.skills"),
    ("level 0", {"skills": [{"skillId": "git", "level": 0}]}, "body.skills.0.level"),
    ("level 6", {"skills": [{"skillId": "git", "level": 6}]}, "body.skills.0.level"),
    ("fractional level", {"skills": [{"skillId": "git", "level": 2.5}]}, "body.skills.0.level"),
    ("13 skills", {"skills": [{"skillId": s, "level": 1} for s in [*ALL_SKILLS, "nodejs"]]},
     "body.skills"),
    ("0 hours", {"availableHoursPerWeek": 0}, "body.availableHoursPerWeek"),
    ("41 hours", {"availableHoursPerWeek": 41}, "body.availableHoursPerWeek"),
    ("fractional hours", {"availableHoursPerWeek": 7.5}, "body.availableHoursPerWeek"),
    ("13 months", {"commitmentMonths": 13}, "body.commitmentMonths"),
    ("unknown industry", {"industryTags": ["gaming"]}, "body.industryTags.0"),
    ("6 missions", {"missionTags": ["access", "affordability", "privacy", "sustainability",
                                    "automation", "reliability"]}, "body.missionTags"),
    ("duplicate industries", {"industryTags": ["fintech", "fintech"]}, "body.industryTags"),
    ("non-contributor opportunity", {"opportunityTypes": ["co-founder"]},
     "body.opportunityTypes.0"),
    ("161-char headline", {"headline": "x" * 161}, "body.headline"),
    ("1001-char bio", {"bio": "x" * 1001}, "body.bio"),
    ("string level", {"skills": [{"skillId": "git", "level": "3"}]}, "body.skills.0.level"),
    ("string boolean", {"discoveryConsent": "true"}, "body.discoveryConsent"),
]


@pytest.mark.parametrize(("label", "overrides", "field"), INVALID, ids=[i[0] for i in INVALID])
async def test_rejects_invalid_fields(users, as_user, label, overrides, field):
    c = await as_user("cand@test.example")
    assert field in await errors_for(c, **overrides)


PROJECT_INVALID = [
    ("49-char description", {"description": "x" * 49}, "body.projects.0.description"),
    ("1501-char description", {"description": "x" * 1501}, "body.projects.0.description"),
    ("empty title", {"title": "  "}, "body.projects.0.title"),
    ("101-char title", {"title": "x" * 101}, "body.projects.0.title"),
    ("no skill tags", {"skillTags": []}, "body.projects.0.skillTags"),
    ("9 skill tags", {"skillTags": ALL_SKILLS[:9]}, "body.projects.0.skillTags"),
    ("http link", {"url": "http://example.com/repo"}, "body.projects.0.url"),
    ("IP link", {"url": "https://10.0.0.1/repo"}, "body.projects.0.url"),
    ("localhost link", {"url": "https://localhost/repo"}, "body.projects.0.url"),
    ("link with credentials", {"url": "https://user:pass@example.com"}, "body.projects.0.url"),
    ("javascript: link", {"url": "javascript:alert(1)"}, "body.projects.0.url"),
    ("null id", {"id": None}, "body.projects.0.id"),
]


@pytest.mark.parametrize(("label", "override", "field"), PROJECT_INVALID,
                         ids=[i[0] for i in PROJECT_INVALID])
async def test_rejects_invalid_projects(users, as_user, label, override, field):
    c = await as_user("cand@test.example")
    project = {"title": "API", "description": DESCRIPTION, "skillTags": ["nodejs"], "url": None,
               **override}
    assert field in await errors_for(c, projects=[project])


async def test_validation_messages_match_the_contract(users, as_user):
    c = await as_user("cand@test.example")
    errs = await errors_for(c, headline="x" * 161, availableHoursPerWeek=41,
                            industryTags=["fintech", "fintech"],
                            projects=[{"title": "  ", "description": "short", "skillTags": [],
                                       "url": "http://x.example"}])
    assert errs["body.headline"] == ["Headline can be at most 160 characters."]
    assert errs["body.availableHoursPerWeek"] == ["Use 1-40 hours."]
    assert errs["body.industryTags"] == ["Remove duplicate industries."]
    assert errs["body.projects.0.title"] == ["Title is required."]
    assert errs["body.projects.0.description"] == ["Description needs at least 50 characters."]
    assert errs["body.projects.0.skillTags"] == ["Tag at least one skill."]
    assert errs["body.projects.0.url"] == ["Links must start with https://."]


async def test_allows_at_most_5_projects(users, as_user):
    c = await as_user("cand@test.example")
    project = {"title": "API", "description": DESCRIPTION, "skillTags": ["nodejs"], "url": None}
    errs = await errors_for(c, projects=[project] * 6)
    assert errs["body.projects"] == ["Add at most 5 projects."]
    ok = await c.put("/candidate/profile", draft_body(0, projects=[project] * 5))
    assert ok.status_code == 200
    assert len(ok.json()["data"]["projects"]) == 5


# ------------------------------------------------------------------ projects and evidence
async def test_project_linked_only_from_valid_https_link_and_stable_ids(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", draft_body(0, projects=[
        {"title": "Linked", "description": DESCRIPTION, "skillTags": ["nodejs"],
         "url": "https://github.com/a/b"},
        {"title": "Plain", "description": DESCRIPTION, "skillTags": ["git"], "url": ""},
    ]))
    linked, plain = r.json()["data"]["projects"]
    assert linked["evidenceStatus"] == "project_linked" and linked["url"] == "https://github.com/a/b"
    assert plain["evidenceStatus"] == "self_reported" and plain["url"] is None
    assert len(linked["id"]) == 24
    nxt = await c.put("/candidate/profile", draft_body(1, projects=[
        {"id": linked["id"], "title": "Linked v2", "description": DESCRIPTION,
         "skillTags": ["nodejs"], "url": None}]))
    projects = nxt.json()["data"]["projects"]
    assert len(projects) == 1
    assert projects[0]["id"] == linked["id"] and projects[0]["title"] == "Linked v2"
    assert projects[0]["evidenceStatus"] == "self_reported"


async def test_rejects_ids_that_do_not_belong_to_the_profile(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", draft_body(0, projects=[
        {"id": "a" * 24, "title": "X", "description": DESCRIPTION, "skillTags": ["git"], "url": None}
    ]))
    assert r.status_code == 422
    assert r.json()["error"]["fieldErrors"]["body.projects.0.id"] == ["Unknown project."]


# ------------------------------------------------------------------ discovery and consent
async def test_lists_every_missing_requirement_when_discovery_is_turned_on_early(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", draft_body(0, discoveryEnabled=True))
    assert r.status_code == 422
    assert sorted(r.json()["error"]["fieldErrors"]) == [
        "body.availableHoursPerWeek", "body.commitmentMonths", "body.discoveryConsent",
        "body.industryTags", "body.missionTags", "body.opportunityTypes", "body.skills",
    ]


async def test_requires_disclosure_consent_even_when_complete(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", complete_body(0, discoveryConsent=False))
    assert r.status_code == 422
    assert list(r.json()["error"]["fieldErrors"]) == ["body.discoveryConsent"]


async def test_does_not_require_projects_for_discovery(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", complete_body(0, projects=[]))
    assert r.status_code == 200
    assert r.json()["data"]["discoveryEnabled"] is True


async def test_records_consent_with_policy_version_and_withdraws(users, as_user, app_ctx):
    _, ctr = app_ctx
    cid = users["candidate"].id
    c = await as_user("cand@test.example")
    on = await c.put("/candidate/profile", complete_body(0))
    assert on.json()["data"]["discoveryEnabled"] is True
    assert on.json()["data"]["discoveryConsent"] is True
    records = await consents(ctr, cid)
    assert len(records) == 1
    r0 = records[0]
    assert str(r0["userId"]) == cid and str(r0["targetId"]) == cid
    assert r0["purpose"] == "profile_discovery"
    assert r0["policyVersion"] == PROFILE_DISCLOSURE_POLICY_VERSION
    assert r0["withdrawnAt"] is None

    # Withdrawing consent while still discoverable is refused.
    bad = await c.put("/candidate/profile", complete_body(1, discoveryConsent=False))
    assert bad.status_code == 422

    off = await c.put("/candidate/profile",
                      complete_body(1, discoveryEnabled=False, discoveryConsent=False))
    assert off.json()["data"]["discoveryEnabled"] is False
    assert off.json()["data"]["discoveryConsent"] is False
    records = await consents(ctr, cid)
    assert records[0]["withdrawnAt"] is not None and "activeKey" not in records[0]

    # Re-granting creates a new active record; history is kept.
    await c.put("/candidate/profile", complete_body(2))
    records = await consents(ctr, cid)
    assert len(records) == 2
    assert len([r for r in records if r["withdrawnAt"] is None]) == 1


async def test_can_keep_consent_while_discovery_is_off(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", complete_body(0, discoveryEnabled=False))
    assert r.json()["data"]["discoveryEnabled"] is False
    assert r.json()["data"]["discoveryConsent"] is True


async def test_never_exposes_profile_when_write_fails_after_consent(users, as_user, app_ctx,
                                                                   monkeypatch):
    _, ctr = app_ctx
    store = ctr.profile_store
    original = store.save_candidate
    calls = {"n": 0}

    async def fail_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database unavailable")
        return await original(*args, **kwargs)

    monkeypatch.setattr(store, "save_candidate", fail_once)
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", complete_body(0))
    assert r.status_code == 500
    f = await as_user("founder@test.example")
    assert (await f.get(f"/profiles/{users['candidate'].id}")).status_code == 404
    # Repeating the request completes it.
    assert (await c.put("/candidate/profile", complete_body(0))).status_code == 200
    assert (await f.get(f"/profiles/{users['candidate'].id}")).status_code == 200


# ------------------------------------------------------------------ GET /profiles/:userId
@pytest.fixture
async def discoverable(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", complete_body(0, projects=[
        {"title": "Linked", "description": DESCRIPTION, "skillTags": ["nodejs"],
         "url": "https://github.com/a/b"}]))
    assert r.status_code == 200, r.text
    return users


async def test_shows_discoverable_candidate_without_private_fields(discoverable, as_user):
    cand = discoverable["candidate"]
    f = await as_user("founder@test.example")
    r = await f.get(f"/profiles/{cand.id}")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["userId"] == cand.id and d["displayName"] == "cand" and d["demoAccount"] is True
    assert d["founder"] is None
    assert d["candidate"]["headline"] == "Backend developer"
    assert d["candidate"]["availableHoursPerWeek"] == 10
    text = r.text
    for secret in ("cand@test.example", "revision", "discoveryConsent", "discoveryEnabled",
                   "consent", "passwordHash", "cohortId", "policyVersion"):
        assert secret not in text
    assert d["candidate"]["projects"][0]["evidenceStatus"] == "project_linked"


async def test_hides_non_discoverable_profiles(discoverable, as_user):
    c = await as_user("cand@test.example")
    await c.put("/candidate/profile", complete_body(1, discoveryEnabled=False))
    f = await as_user("founder@test.example")
    r = await f.get(f"/profiles/{discoverable['candidate'].id}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


async def test_hides_profile_if_consent_disappears(discoverable, as_user, app_ctx):
    _, ctr = app_ctx
    cid = discoverable["candidate"].id
    await ctr.profile_store.withdraw_consent(
        ConsentKey(user_id=cid, purpose="profile_discovery", target_id=cid), ctr.now())
    f = await as_user("founder@test.example")
    assert (await f.get(f"/profiles/{cid}")).status_code == 404
    c = await as_user("cand@test.example")
    assert (await c.get("/candidate/profile")).json()["data"]["discoveryEnabled"] is False


async def test_hides_other_cohorts_suspended_unknown_and_malformed(discoverable, as_user,
                                                                   create_user, app_ctx):
    _, ctr = app_ctx
    cand = discoverable["candidate"]
    await create_user("outsider@test.example", ["founder"], cohort_id="other")
    o = await as_user("outsider@test.example")
    assert (await o.get(f"/profiles/{cand.id}")).status_code == 404
    f = await as_user("founder@test.example")
    assert (await f.get(f"/profiles/{'b' * 24}")).status_code == 404
    assert (await f.get("/profiles/not-an-id")).status_code == 404
    assert (await f.get(f"/profiles/{discoverable['other'].id}")).status_code == 404
    assert (await f.get(f"/profiles/{discoverable['founder'].id}")).status_code == 200
    await ctr.mongo.db["users"].update_one({"_id": ObjectId(cand.id)},
                                           {"$set": {"status": "suspended"}})
    assert (await f.get(f"/profiles/{cand.id}")).status_code == 404


async def test_never_shows_another_founders_profile(discoverable, as_user):
    f = await as_user("founder@test.example")
    await f.put("/founder/profile", {"expectedRevision": 0, "bio": "Founder bio", "companyUrl": None})
    c = await as_user("cand@test.example")
    assert (await c.get(f"/profiles/{discoverable['founder'].id}")).status_code == 404


async def test_users_preview_their_own_profile_even_when_not_discoverable(discoverable, as_user):
    o = await as_user("other@test.example")
    await o.put("/candidate/profile", draft_body(0, headline="Private draft"))
    r = await o.get(f"/profiles/{discoverable['other'].id}")
    assert r.status_code == 200
    assert r.json()["data"]["candidate"]["headline"] == "Private draft"


async def test_block_hides_profile(discoverable, as_user, app_ctx):
    _, ctr = app_ctx
    blocked = {(discoverable["founder"].id, discoverable["candidate"].id)}

    async def is_blocked(a, b):
        return (a, b) in blocked or (b, a) in blocked

    ctr.profiles.attach_blocks(is_blocked)
    f = await as_user("founder@test.example")
    assert (await f.get(f"/profiles/{discoverable['candidate'].id}")).status_code == 404


# ------------------------------------------------------------------ founder profile
async def test_founder_profile_create_update_with_revisions(users, as_user):
    f = await as_user("founder@test.example")
    d = (await f.get("/founder/profile")).json()["data"]
    assert d["revision"] == 0 and d["bio"] == "" and d["companyUrl"] is None
    created = await f.put("/founder/profile", {"expectedRevision": 0, "bio": "  Building PayPilot.  ",
                                               "companyUrl": "https://paypilot.example"})
    d = created.json()["data"]
    assert d["revision"] == 1 and d["bio"] == "Building PayPilot."
    assert d["companyUrl"] == "https://paypilot.example/"
    cleared = await f.put("/founder/profile", {"expectedRevision": 1, "bio": "", "companyUrl": ""})
    assert cleared.json()["data"]["revision"] == 2
    assert cleared.json()["data"]["companyUrl"] is None
    stale = await f.put("/founder/profile", {"expectedRevision": 1, "bio": "", "companyUrl": None})
    assert stale.status_code == 409


FOUNDER_INVALID = [
    ({"companyUrl": "http://paypilot.example"}, "body.companyUrl"),
    ({"companyUrl": "https://192.168.1.10"}, "body.companyUrl"),
    ({"bio": "x" * 1001}, "body.bio"),
    ({"startupName": "PayPilot"}, "body.startupName"),
]


@pytest.mark.parametrize(("override", "field"), FOUNDER_INVALID)
async def test_founder_profile_rejects(users, as_user, override, field):
    f = await as_user("founder@test.example")
    r = await f.put("/founder/profile",
                    {"expectedRevision": 0, "bio": "", "companyUrl": None, **override})
    assert r.status_code == 422
    assert field in r.json()["error"]["fieldErrors"]


# ------------------------------------------------------------------ /me summaries
async def test_me_profile_summaries(users, as_user):
    dual = await as_user("dual@test.example")
    assert (await dual.get("/me")).json()["data"]["profileSummaries"] == []
    await dual.put("/founder/profile", {"expectedRevision": 0, "bio": "Hi", "companyUrl": None})
    await dual.put("/candidate/profile", draft_body(0))
    assert (await dual.get("/me")).json()["data"]["profileSummaries"] == [
        {"role": "founder", "revision": 1, "complete": True},
        {"role": "candidate", "revision": 1, "complete": False},
    ]
    await dual.put("/candidate/profile",
                   complete_body(1, discoveryEnabled=False, discoveryConsent=False))
    assert (await dual.get("/me")).json()["data"]["profileSummaries"][1] == {
        "role": "candidate", "revision": 2, "complete": True}


async def test_origin_check_applies(users, as_user):
    c = await as_user("cand@test.example")
    r = await c.put("/candidate/profile", draft_body(0), origin="https://evil.example")
    assert r.status_code == 403
    assert TEST_ORIGIN != "https://evil.example"
