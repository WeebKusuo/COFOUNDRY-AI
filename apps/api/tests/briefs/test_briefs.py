"""Briefs over HTTP. Ports apps/server/test/briefs.test.ts."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from bson import ObjectId

from cofoundry_api.core.canonical import canonical_json, sha256_hex
from cofoundry_api.core.idempotency import IdempotencyRecord
from cofoundry_api.core.models import new_id, utcnow

TEXT_60 = "We reconcile UPI and bank payments for small merchants each day."


def complete_changes(**overrides):
    """Every field needed to publish (Section 26 PayPilot-like)."""
    return {
        "teaser": "Harden our Node.js reconciliation API in a bounded backend contributor trial.",
        "problem": f"Problem: {TEXT_60}",
        "solution": f"Solution: {TEXT_60}",
        "industryTags": ["fintech"],
        "missionTags": ["reliability", "automation"],
        "teamSkills": [{"skillId": "nodejs", "level": 2}],
        "requiredSkills": [
            {"skillId": "nodejs", "level": 4, "importance": 2, "mandatory": False},
            {"skillId": "rest-api", "level": 3, "importance": 1, "mandatory": True},
        ],
        "hoursRequiredPerWeek": 8,
        "commitmentMonths": 3,
        "mandatoryAvailability": True,
        "mandatoryCommitment": False,
        "compensation": {
            "type": "paid", "amountMinor": 200_000, "paymentDueDays": 7,
            "methodNote": "External bank/UPI transfer agreed directly.", "benefitDescription": "",
        },
        **overrides,
    }


@pytest.fixture
async def users(create_user):
    return {
        "founder": await create_user("founder@test.example", ["founder"]),
        "founder2": await create_user("founder2@test.example", ["founder"]),
        "candidate": await create_user("cand@test.example", ["candidate"]),
        "elsewhere": await create_user("elsewhere@test.example", ["candidate"],
                                       cohort_id="other-cohort"),
        "dual": await create_user("dual@test.example", ["founder", "candidate"]),
        "mod": await create_user("mod@test.example", ["moderator"]),
    }


@pytest.fixture
def as_user(app_ctx, api_client_factory, users):
    async def login(email: str):
        c = api_client_factory(app_ctx[0])
        r = await c.login(email)
        assert r.status_code == 200, r.text
        return c

    return login


@pytest.fixture
def briefs_col(app_ctx):
    return app_ctx[1].mongo.db["startup_briefs"]


async def stored(col, bid: str) -> dict:
    return await col.find_one({"_id": ObjectId(bid)})


async def create_draft(c, body=None):
    r = await c.post("/startups", body or {"title": "Webhook worker"}, idempotent=True)
    assert r.status_code == 201, r.text
    return r.json()["data"]


async def published_brief(c):
    draft = await create_draft(c)
    patched = await c.patch(f"/startups/{draft['id']}",
                            {"expectedVersion": 0, "changes": complete_changes()})
    assert patched.status_code == 200, patched.text
    pub = await c.post(f"/startups/{draft['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert pub.status_code == 200, pub.text
    return pub.json()["data"]


# ------------------------------------------------------------------ create
async def test_creates_version_0_draft_with_server_constants(as_user, users, briefs_col):
    f = await as_user("founder@test.example")
    r = await f.post("/startups", {"title": "  Webhook worker  "}, idempotent=True)
    assert r.status_code == 201
    d = r.json()["data"]
    assert d["status"] == "draft" and d["version"] == 0 and d["title"] == "Webhook worker"
    assert d["roleKey"] == "backend-node-v1" and d["opportunityType"] == "contributor"
    assert d["workMode"] == "remote" and d["ipPolicyVersion"] == "creator-owned-v3.0"
    assert d["compensation"]["type"] == "paid" and d["compensation"]["amountMinor"] is None
    assert d["publishedAt"] is None
    doc = await stored(briefs_col, d["id"])
    assert str(doc["founderUserId"]) == users["founder"].id
    assert isinstance(doc["founderUserId"], ObjectId)
    assert "clonedFromId" not in doc and "seedKey" not in doc


async def test_requires_founder_role_csrf_and_idempotency_key(as_user):
    c = await as_user("cand@test.example")
    assert (await c.post("/startups", {"title": "x"}, idempotent=True)).status_code == 403
    f = await as_user("founder@test.example")
    missing = await f.post("/startups", {"title": "x"})
    assert missing.status_code == 400
    assert "Idempotency-Key" in missing.json()["error"]["message"]
    assert (await f.post("/startups", {"title": "x"}, idempotent="nope")).status_code == 400
    csrf = await f.post("/startups", {"title": "x"}, idempotent=True, csrf=False,
                        headers={"X-CSRF-Token": "wrong"})
    assert csrf.status_code == 403 and csrf.json()["error"]["code"] == "CSRF_INVALID"


async def test_rejects_unknown_and_server_owned_fields_and_requires_title(as_user, users):
    f = await as_user("founder@test.example")
    for body in ({"title": "A", "status": "open"}, {"title": "A", "version": 3},
                 {"title": "A", "founderUserId": users["candidate"].id},
                 {"title": "A", "ipPolicyVersion": "mine"}, {"teaser": "no title"},
                 {"title": ""}, {"title": "x" * 101}, {"title": "A", "teaser": None}):
        r = await f.post("/startups", body, idempotent=True)
        assert r.status_code == 422, body
        assert r.json()["error"]["code"] == "VALIDATION_FAILED"


async def test_replays_same_key_and_body_without_duplicate(as_user, briefs_col):
    f = await as_user("founder@test.example")
    key = str(uuid.uuid4())
    first = await f.post("/startups", {"title": "Once"}, idempotent=key)
    again = await f.post("/startups", {"title": "Once"}, idempotent=key)
    assert first.status_code == 201 and again.status_code == 201
    assert again.json()["data"]["id"] == first.json()["data"]["id"]
    assert await briefs_col.count_documents({}) == 1


async def test_same_key_different_body_conflicts(as_user):
    f = await as_user("founder@test.example")
    key = str(uuid.uuid4())
    await f.post("/startups", {"title": "One"}, idempotent=key)
    r = await f.post("/startups", {"title": "Two"}, idempotent=key)
    assert r.status_code == 409 and r.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


async def test_keys_are_scoped_per_actor(as_user):
    key = str(uuid.uuid4())
    a = await as_user("founder@test.example")
    b = await as_user("founder2@test.example")
    ra = await a.post("/startups", {"title": "Same"}, idempotent=key)
    rb = await b.post("/startups", {"title": "Same"}, idempotent=key)
    assert rb.status_code == 201
    assert rb.json()["data"]["id"] != ra.json()["data"]["id"]


async def test_frees_key_after_failed_attempt(as_user):
    f = await as_user("founder@test.example")
    key = str(uuid.uuid4())
    assert (await f.post("/startups", {"title": ""}, idempotent=key)).status_code == 422
    # Validation runs before reservation; a failure inside the operation also releases it.
    assert (await f.post("/startups", {"title": "Fixed"}, idempotent=key)).status_code == 201


async def test_releases_key_when_operation_fails(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    key = str(uuid.uuid4())
    first = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 0}, idempotent=key)
    assert first.status_code == 422
    await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": complete_changes()})
    second = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 1}, idempotent=key)
    assert second.status_code == 200
    assert second.json()["data"]["status"] == "open"


async def test_completes_interrupted_attempt_with_reserved_id(as_user, users, app_ctx, briefs_col):
    _, ctr = app_ctx
    f = await as_user("founder@test.example")
    key = str(uuid.uuid4())
    reserved_id = new_id()
    # Simulate a crash after reservation and before the insert.
    await ctr.idempotency.reserve(IdempotencyRecord(
        actor_user_id=users["founder"].id, route="POST /startups", key=key.lower(),
        body_hash=sha256_hex(canonical_json({"title": "Retried"})), resource_id=reserved_id,
        response_status=None, expires_at=utcnow() + timedelta(minutes=1),
    ))
    r = await f.post("/startups", {"title": "Retried"}, idempotent=key)
    assert r.status_code == 201
    assert r.json()["data"]["id"] == reserved_id
    assert await briefs_col.count_documents({}) == 1


async def test_treats_expired_key_as_unused(as_user, app_ctx):
    _, ctr = app_ctx
    f = await as_user("founder@test.example")
    key = str(uuid.uuid4())
    await f.post("/startups", {"title": "Old"}, idempotent=key)
    await ctr.mongo.db["idempotency_records"].update_many(
        {}, {"$set": {"expiresAt": utcnow() - timedelta(milliseconds=1)}})
    r = await f.post("/startups", {"title": "New body"}, idempotent=key)
    assert r.status_code == 201
    assert r.json()["data"]["title"] == "New body"
    assert await ctr.idempotency.purge_expired(utcnow() + timedelta(hours=25)) == 1


# ------------------------------------------------------------------ patch
async def test_patch_applies_changes_and_normalises(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    r = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": {
        "teaser": "  Ｆｕｌｌ-width teaser  ",
        "requiredSkills": [{"skillId": "Node.js", "level": 4, "importance": 2, "mandatory": False}],
    }})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["version"] == 1 and data["teaser"] == "Full-width teaser"
    assert data["requiredSkills"][0]["skillId"] == "nodejs"
    again = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 1, "changes": {"title": "T2"}})
    assert again.json()["data"]["version"] == 2
    assert again.json()["data"]["teaser"] == "Full-width teaser"


PATCH_CASES = [
    ({"teaser": "x" * 501}, "body.changes.teaser"),
    ({"problem": "x" * 3001}, "body.changes.problem"),
    ({"hoursRequiredPerWeek": 41}, "body.changes.hoursRequiredPerWeek"),
    ({"commitmentMonths": 0}, "body.changes.commitmentMonths"),
    ({"hoursRequiredPerWeek": 2.5}, "body.changes.hoursRequiredPerWeek"),
    ({"industryTags": ["space"]}, "body.changes.industryTags.0"),
    ({"missionTags": ["privacy", "privacy"]}, "body.changes.missionTags"),
    ({"requiredSkills": [{"skillId": "cobol", "level": 3, "importance": 3, "mandatory": False}]},
     "body.changes.requiredSkills.0.skillId"),
    ({"requiredSkills": [{"skillId": "nodejs", "level": 3, "importance": 3, "mandatory": False},
                         {"skillId": "node", "level": 2, "importance": 1, "mandatory": True}]},
     "body.changes.requiredSkills"),
    ({"requiredSkills": [{"skillId": "git", "level": 0, "importance": 3, "mandatory": False}]},
     "body.changes.requiredSkills.0.level"),
    ({"teamSkills": [{"skillId": "git", "level": 6}]}, "body.changes.teamSkills.0.level"),
    ({"requiredSkills": [{"skillId": s, "level": 3, "importance": 3, "mandatory": False}
                         for s in ["nodejs", "javascript", "typescript", "rest-api",
                                   "authentication", "mongodb", "sql", "testing", "git"]]},
     "body.changes.requiredSkills"),
    ({"compensation": {"type": "equity", "amountMinor": None, "paymentDueDays": None,
                       "methodNote": "", "benefitDescription": ""}},
     "body.changes.compensation.type"),
    ({"compensation": {"type": "paid", "amountMinor": 10.5, "paymentDueDays": 7,
                       "methodNote": "", "benefitDescription": ""}},
     "body.changes.compensation.amountMinor"),
    ({"compensation": {"type": "paid", "amountMinor": 100, "paymentDueDays": 31,
                       "methodNote": "", "benefitDescription": ""}},
     "body.changes.compensation.paymentDueDays"),
    ({"compensation": {"type": "unpaid", "currency": "USD"}}, "body.changes.compensation.currency"),
    ({"status": "open"}, "body.changes.status"),
    ({"title": None}, "body.changes.title"),
]


async def test_patch_enforces_maximums_ranges_enums_and_duplicates(as_user, briefs_col):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    ok = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": {"teaser": "short"}})
    assert ok.status_code == 200
    for changes, field in PATCH_CASES:
        r = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 1, "changes": changes})
        assert r.status_code == 422, changes
        assert field in r.json()["error"]["fieldErrors"], (changes, r.json())
    empty = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 1, "changes": {}})
    assert empty.status_code == 422
    assert empty.json()["error"]["fieldErrors"] == {"body.changes": ["Change at least one field."]}
    assert (await stored(briefs_col, d["id"]))["version"] == 1


async def test_patch_messages_match_contract(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    r = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": {
        "hoursRequiredPerWeek": 41, "teaser": "x" * 501,
        "teamSkills": [{"skillId": "git", "level": 6}],
        "compensation": {"type": "paid", "amountMinor": 0, "paymentDueDays": None,
                         "methodNote": "", "benefitDescription": ""}}})
    errs = r.json()["error"]["fieldErrors"]
    assert errs["body.changes.hoursRequiredPerWeek"] == ["Use 1-40 hours."]
    assert errs["body.changes.teaser"] == ["Teaser can be at most 500 characters."]
    assert errs["body.changes.teamSkills.0.level"] == ["Use 0-5."]
    assert errs["body.changes.compensation.amountMinor"] == ["Amount must be at least ₹0.01."]


async def test_patch_stale_version_conflicts(as_user, briefs_col):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": {"teaser": "tab one"}})
    stale = await f.patch(f"/startups/{d['id']}",
                          {"expectedVersion": 0, "changes": {"teaser": "tab two"}})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    assert (await stored(briefs_col, d["id"]))["teaser"] == "tab one"


async def test_hides_other_founders_drafts_and_refuses_non_founders(as_user, briefs_col):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    other = await as_user("founder2@test.example")
    r = await other.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": {"title": "Mine"}})
    assert r.status_code == 404
    assert (await other.get(f"/startups/{d['id']}")).status_code == 404
    c = await as_user("cand@test.example")
    r = await c.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": {"title": "x"}})
    assert r.status_code == 403
    r = await f.patch("/startups/not-an-id", {"expectedVersion": 0, "changes": {"title": "x"}})
    assert r.status_code == 404
    assert (await stored(briefs_col, d["id"]))["title"] == "Webhook worker"


# ------------------------------------------------------------------ publish
async def test_lists_every_missing_field_before_publishing(as_user, briefs_col):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    r = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 0}, idempotent=True)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_FAILED"
    assert sorted(r.json()["error"]["fieldErrors"]) == sorted([
        "brief.commitmentMonths", "brief.compensation.amountMinor", "brief.compensation.methodNote",
        "brief.compensation.paymentDueDays", "brief.hoursRequiredPerWeek", "brief.industryTags",
        "brief.missionTags", "brief.problem", "brief.requiredSkills", "brief.solution",
        "brief.teaser",
    ])
    assert (await stored(briefs_col, d["id"]))["status"] == "draft"


async def test_enforces_publish_time_minimum_lengths(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    await f.patch(f"/startups/{d['id']}",
                  {"expectedVersion": 0, "changes": complete_changes(teaser="x" * 49)})
    r = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert r.status_code == 422
    assert r.json()["error"]["fieldErrors"] == {"brief.teaser": ["Use 50-500 characters."]}


async def test_requires_a_skill_gap(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": complete_changes(
        teamSkills=[{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 5}])})
    r = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert r.status_code == 422 and r.json()["error"]["code"] == "NO_SKILL_GAP"


async def test_publishes_as_open_version_1_then_refuses_edits(as_user, briefs_col):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": complete_changes()})
    stale = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 0}, idempotent=True)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    r = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["status"] == "open" and data["version"] == 1
    assert isinstance(data["publishedAt"], str) and data["publishedAt"].endswith("Z")
    assert (await stored(briefs_col, d["id"]))["transitionRevision"] == 1
    edit = await f.patch(f"/startups/{d['id']}", {"expectedVersion": 1, "changes": {"title": "New"}})
    assert edit.status_code == 409 and edit.json()["error"]["code"] == "INVALID_STATE"
    repeat = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert repeat.status_code == 200 and repeat.json()["data"]["version"] == 1


async def test_clears_compensation_fields_not_belonging_to_type(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    await f.patch(f"/startups/{d['id']}", {"expectedVersion": 0, "changes": complete_changes(
        compensation={"type": "credit_reference", "amountMinor": 5000, "paymentDueDays": 3,
                      "methodNote": "left over",
                      "benefitDescription": "A written reference and credit in our changelog."})})
    r = await f.post(f"/startups/{d['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["compensation"] == {
        "type": "credit_reference", "amountMinor": None, "paymentDueDays": None, "methodNote": "",
        "benefitDescription": "A written reference and credit in our changelog.",
    }


# ------------------------------------------------------------------ close and clone
async def test_closes_once_with_reason_and_never_reopens(as_user, briefs_col):
    f = await as_user("founder@test.example")
    b = await published_brief(f)
    too_long = await f.post(f"/startups/{b['id']}/close", {"reason": "x" * 501}, idempotent=True)
    assert too_long.status_code == 422
    r = await f.post(f"/startups/{b['id']}/close", {"reason": "Found someone"}, idempotent=True)
    assert r.status_code == 200
    assert r.json()["data"]["status"] == "closed"
    assert r.json()["data"]["closeReason"] == "Found someone"
    assert (await f.post(f"/startups/{b['id']}/close", {"reason": ""}, idempotent=True)).status_code == 200
    pub = await f.post(f"/startups/{b['id']}/publish", {"expectedVersion": 1}, idempotent=True)
    assert pub.status_code == 409 and pub.json()["error"]["code"] == "INVALID_STATE"
    assert (await stored(briefs_col, b["id"]))["transitionRevision"] == 2


async def test_close_cascades_to_interviews_and_collaboration(as_user, app_ctx):
    _, ctr = app_ctx
    calls: list[str] = []

    class Failing:
        async def on_brief_closed(self, bid):
            calls.append(f"interviews:{bid}")
            raise RuntimeError("boom")

    class Recording:
        async def on_brief_closed(self, bid):
            calls.append(f"collaboration:{bid}")

    old_i, old_c = getattr(ctr, "interviews", None), getattr(ctr, "collaboration", None)
    f = await as_user("founder@test.example")
    b = await published_brief(f)
    ctr.interviews, ctr.collaboration = Failing(), Recording()
    try:
        r = await f.post(f"/startups/{b['id']}/close", {"reason": ""}, idempotent=True)
    finally:
        ctr.interviews, ctr.collaboration = old_i, old_c
    # Both cascades ran although the first failed; the failure surfaces as a 500.
    assert calls == [f"interviews:{b['id']}", f"collaboration:{b['id']}"]
    assert r.status_code == 500


async def test_refuses_to_close_a_draft(as_user):
    f = await as_user("founder@test.example")
    d = await create_draft(f)
    r = await f.post(f"/startups/{d['id']}/close", {"reason": ""}, idempotent=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


async def test_clones_into_new_draft_and_leaves_original(as_user, briefs_col):
    f = await as_user("founder@test.example")
    b = await published_brief(f)
    r = await f.post(f"/startups/{b['id']}/clone", {}, idempotent=True)
    assert r.status_code == 201
    d = r.json()["data"]
    assert d["status"] == "draft" and d["version"] == 0 and d["clonedFromId"] == b["id"]
    assert d["publishedAt"] is None and d["teaser"] == complete_changes()["teaser"]
    assert d["id"] != b["id"]
    assert (await stored(briefs_col, b["id"]))["status"] == "open"
    assert isinstance((await stored(briefs_col, d["id"]))["clonedFromId"], ObjectId)
    assert (await f.post(f"/startups/{b['id']}/clone", {"extra": 1}, idempotent=True)).status_code == 422
    other = await as_user("founder2@test.example")
    assert (await other.post(f"/startups/{b['id']}/clone", {}, idempotent=True)).status_code == 404


# ------------------------------------------------------------------ visibility
CONFIDENTIAL = ["problem", "solution", "teamSkills", "founderUserId", "closeReason",
                "transitionRevision"]


async def test_owner_gets_full_brief_plus_preview(as_user):
    f = await as_user("founder@test.example")
    b = await published_brief(f)
    r = await f.get(f"/startups/{b['id']}")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["access"] == "owner"
    assert d["brief"]["problem"].startswith("Problem:")
    assert d["preview"]["title"] == "Webhook worker"


async def test_candidates_see_only_the_teaser_projection(as_user):
    f = await as_user("founder@test.example")
    b = await published_brief(f)
    c = await as_user("cand@test.example")
    r = await c.get(f"/startups/{b['id']}")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["access"] == "preview" and "brief" not in d
    preview = d["preview"]
    for field in CONFIDENTIAL:
        assert field not in preview
    for leak in ("Problem:", "Solution:", "founder@test.example"):
        assert leak not in r.text
    assert preview["title"] == "Webhook worker"
    assert preview["hoursRequiredPerWeek"] == 8 and preview["commitmentMonths"] == 3
    assert preview["trialCapHours"] == 10 and preview["ipPolicyVersion"] == "creator-owned-v3.0"
    assert preview["compensation"] == {
        "type": "paid", "amountMinor": 200_000, "currency": "INR", "payer": "founder",
        "paymentDueDays": 7, "methodNote": "External bank/UPI transfer agreed directly."}
    assert preview["founder"] == {"displayName": "founder", "demoAccount": True,
                                  "companyUrl": None, "completedSprintCount": 0}


async def test_404_for_drafts_closed_other_cohorts_moderators_and_suspended(as_user, users, app_ctx):
    _, ctr = app_ctx
    users_col = ctr.mongo.db["users"]
    fid = ObjectId(users["founder"].id)
    f = await as_user("founder@test.example")
    draft = await create_draft(f)
    open_ = await published_brief(f)
    c = await as_user("cand@test.example")
    assert (await c.get(f"/startups/{draft['id']}")).status_code == 404
    for email in ("elsewhere@test.example", "mod@test.example", "founder2@test.example"):
        viewer = await as_user(email)
        r = await viewer.get(f"/startups/{open_['id']}")
        assert r.status_code == 404, email
        assert "Webhook" not in r.text
    await users_col.update_one({"_id": fid}, {"$set": {"status": "suspended"}})
    assert (await c.get(f"/startups/{open_['id']}")).status_code == 404
    await users_col.update_one({"_id": fid}, {"$set": {"status": "active", "roles": ["candidate"]}})
    assert (await c.get(f"/startups/{open_['id']}")).status_code == 404
    await users_col.update_one({"_id": fid}, {"$set": {"roles": ["founder"]}})
    f = await as_user("founder@test.example")
    await f.post(f"/startups/{open_['id']}/close", {"reason": ""}, idempotent=True)
    assert (await c.get(f"/startups/{open_['id']}")).status_code == 404
    assert (await c.get("/startups/123")).status_code == 404


async def test_requires_a_session_for_every_brief_route(client, users):
    assert (await client.get("/startups?scope=mine")).status_code == 401
    assert (await client.get(f"/startups/{new_id()}")).status_code == 401
    assert (await client.post("/startups", {"title": "x"}, idempotent=True)).status_code == 401


# ------------------------------------------------------------------ lists
async def test_lists_own_briefs_newest_first_with_cursor(as_user):
    f = await as_user("founder@test.example")
    a = await create_draft(f, {"title": "A"})
    b = await create_draft(f, {"title": "B"})
    c = await create_draft(f, {"title": "C"})
    other = await as_user("founder2@test.example")
    await create_draft(other, {"title": "Not mine"})
    page1 = await f.get("/startups?scope=mine&limit=2")
    assert page1.status_code == 200
    body = page1.json()
    assert [x["id"] for x in body["data"]] == [c["id"], b["id"]]
    assert "problem" not in body["data"][0]
    assert isinstance(body["nextCursor"], str)
    page2 = await f.get(f"/startups?scope=mine&limit=2&cursor={body['nextCursor']}")
    assert [x["id"] for x in page2.json()["data"]] == [a["id"]]
    assert page2.json()["nextCursor"] is None


async def test_validates_scope_limit_cursor_and_role(as_user):
    f = await as_user("founder@test.example")
    assert (await f.get("/startups")).status_code == 422
    assert (await f.get("/startups?scope=all")).status_code == 422
    assert (await f.get("/startups?scope=mine&limit=51")).status_code == 422
    assert (await f.get("/startups?scope=mine&cursor=garbage")).status_code == 422
    r = await f.get("/startups?scope=mine&sort=title")
    assert r.status_code == 422
    assert r.json()["error"]["fieldErrors"] == {"query.sort": ["Unknown field."]}
    assert (await f.get("/startups?scope=discover")).status_code == 403
    c = await as_user("cand@test.example")
    assert (await c.get("/startups?scope=mine")).status_code == 403


async def test_discovers_only_open_briefs_from_active_cohort_founders(as_user):
    f = await as_user("founder@test.example")
    open_ = await published_brief(f)
    await create_draft(f, {"title": "Hidden draft"})
    closed = await published_brief(f)
    await f.post(f"/startups/{closed['id']}/close", {"reason": ""}, idempotent=True)
    dual = await as_user("dual@test.example")
    await published_brief(dual)
    c = await as_user("cand@test.example")
    r = await c.get("/startups?scope=discover")
    assert r.status_code == 200
    listed = [x["id"] for x in r.json()["data"]]
    assert len(listed) == 2 and open_["id"] in listed
    assert "Problem:" not in r.text
    # A founder-candidate never discovers their own briefs (no self-pairing).
    own = await dual.get("/startups?scope=discover")
    assert [x["id"] for x in own.json()["data"]] == [open_["id"]]
    elsewhere = await as_user("elsewhere@test.example")
    assert (await elsewhere.get("/startups?scope=discover")).json()["data"] == []


async def test_preview_reports_completed_trials_when_attached(as_user, app_ctx):
    _, ctr = app_ctx

    async def trials(_fid):
        return 3

    f = await as_user("founder@test.example")
    b = await published_brief(f)
    ctr.briefs.attach_completed_trials(trials)
    c = await as_user("cand@test.example")
    r = await c.get(f"/startups/{b['id']}")
    assert r.json()["data"]["preview"]["founder"]["completedSprintCount"] == 3
