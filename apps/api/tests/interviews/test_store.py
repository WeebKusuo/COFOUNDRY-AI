"""Port of apps/server/test/interviews.integration.test.ts: the MongoDB interview stores —
unique brief/candidate pairs, conditional replace on rev, newest-first paging, the reconcile
query, leased job claims and idempotent reports — plus the review store of migration 14."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from bson import ObjectId

from cofoundry_api.core.models import iso
from cofoundry_api.interviews.records import idle_generation


def oid() -> str:
    return str(ObjectId())


def record(**over):
    now = datetime(2026, 10, 17, 10, 0, tzinfo=UTC)
    r = {
        "id": oid(), "rev": 0, "briefId": oid(), "briefVersion": 1, "candidateUserId": oid(),
        "founderUserId": oid(), "recommendationBatchId": oid(), "status": "invited",
        "evaluationStatus": "none", "invitedAt": now, "expiresAt": now + timedelta(days=7),
        "briefPreview": {"title": "T"}, "briefFull": {"id": "x"}, "briefAccessAt": None,
        "acceptedAt": None, "declinedAt": None, "declineReason": None, "cancelledAt": None,
        "cancellationReason": None, "cancellationNote": None, "consent": None,
        "consentRecordId": None, "profileSnapshot": None, "resumeRef": None,
        "resumeTextForAi": None, "resumeContext": None, "resumeInjectionSuspected": False,
        "startedAt": None, "conversationDeadline": None, "globalDeadline": None,
        "codingDeadline": None, "submittedAt": None, "turns": [], "generation": idle_generation(),
        "coding": None, "activeClientId": None, "lastHeartbeatAt": None, "manualRetriesUsed": 0,
        "reportId": None, "minimizedAt": None, "createdAt": now, "updatedAt": now,
    }
    r.update(over)
    return r


async def test_creates_the_migration_7_and_14_indexes(app_ctx):
    _, c = app_ctx
    names = set(await c.mongo.db["interview_sessions"].index_information())
    assert {"brief_candidate_unique", "founder_invitedAt", "candidate_invitedAt", "status_expiresAt",
            "status_evaluation_submittedAt"} <= names
    jobs = await c.mongo.db["evaluation_jobs"].index_information()
    assert jobs["sessionId_unique"]["unique"] is True
    reviews = await c.mongo.db["report_reviews"].index_information()
    assert reviews["interview_revision_unique"]["unique"] is True


async def test_enforces_one_interview_per_pair_and_idempotent_inserts(app_ctx):
    _, c = app_ctx
    store = c.interview_store
    r = record()
    assert await store.insert(r) == "created"
    assert await store.insert(r) == "exists"
    assert await store.insert(record(briefId=r["briefId"], candidateUserId=r["candidateUserId"])) == "duplicate_pair"
    assert (await store.find_by_pair(r["briefId"], r["candidateUserId"]))["id"] == r["id"]


async def test_replaces_only_when_the_revision_matches_and_round_trips_nested_data(app_ctx):
    _, c = app_ctx
    store = c.interview_store
    r = record()
    await store.insert(r)
    turns = [{"index": 0, "kind": "intro", "prompt": "Hello", "askedAt": "2026-10-17T10:00:00.000Z"}]
    saved = await store.replace({**r, "status": "in_progress", "turns": turns}, 0)
    assert saved["rev"] == 1 and saved["status"] == "in_progress" and saved["turns"][0]["prompt"] == "Hello"
    assert await store.replace({**r, "status": "cancelled"}, 0) is None
    assert (await store.find_by_id(r["id"]))["status"] == "in_progress"
    # ObjectId fields are stored as ObjectIds (joins and indexes like the Express documents).
    doc = await c.mongo.db["interview_sessions"].find_one({"_id": ObjectId(r["id"])})
    assert isinstance(doc["briefId"], ObjectId) and isinstance(doc["founderUserId"], ObjectId)


async def test_lists_newest_first_with_a_stable_cursor_and_counts_daily_invitations(app_ctx):
    _, c = app_ctx
    store = c.interview_store
    founder = oid()
    base = datetime(2026, 10, 18, 10, 0, tzinfo=UTC)
    for i in range(3):
        await store.insert(record(founderUserId=founder, invitedAt=base + timedelta(seconds=i)))
    first = await store.list({"founderUserId": founder}, None, 2)
    assert len(first) == 3
    nxt = await store.list({"founderUserId": founder}, (first[1]["invitedAt"], first[1]["id"]), 2)
    assert [r["id"] for r in nxt] == [first[2]["id"]]
    assert await store.count_invited_since(founder, base + timedelta(milliseconds=500)) == 2


async def test_finds_sessions_needing_reconciliation(app_ctx):
    _, c = app_ctx
    store = c.interview_store
    now = datetime(2026, 12, 1, tzinfo=UTC)
    due = record(expiresAt=now - timedelta(milliseconds=1))
    lease = record(status="in_progress", conversationDeadline=now + timedelta(minutes=1),
                   globalDeadline=now + timedelta(minutes=1),
                   generation=idle_generation(status="running", leaseUntil=iso(now - timedelta(milliseconds=1))))
    fine = record(expiresAt=now + timedelta(days=1))
    for r in (due, lease, fine):
        await store.insert(r)
    ids = await store.find_ids_needing_reconcile(now, 100)
    assert due["id"] in ids and lease["id"] in ids
    assert fine["id"] not in ids


async def test_finds_submitted_sessions_still_waiting_for_evaluation_oldest_first(app_ctx):
    _, c = app_ctx
    store = c.interview_store

    def at(m):
        return datetime(2026, 10, 17, 11, m, tzinfo=UTC)

    old = record(status="submitted", evaluationStatus="queued", submittedAt=at(1))
    older = record(status="submitted", evaluationStatus="queued", submittedAt=at(0))
    fresh = record(status="submitted", evaluationStatus="queued", submittedAt=at(9))
    done = record(status="submitted", evaluationStatus="succeeded", submittedAt=at(0))
    for r in (old, older, fresh, done):
        await store.insert(r)
    ids = await store.find_awaiting_evaluation(at(5), 100)
    mine = {old["id"], older["id"], fresh["id"], done["id"]}
    assert [i for i in ids if i in mine] == [older["id"], old["id"]]


def job(session_id: str):
    at = datetime(2026, 10, 17, 10, 0, tzinfo=UTC)
    return {
        "id": oid(), "sessionId": session_id, "founderUserId": oid(), "status": "queued",
        "attempts": 0, "maxAttempts": 2, "nextRunAt": at, "leaseOwner": None, "leaseUntil": None,
        "lastErrorCode": None,
        "steps": {"answers": {}, "communication": None, "codeGrade": None, "codeReview": None},
        "createdAt": at, "updatedAt": at, "finishedAt": None,
    }


async def test_enqueues_once_per_session_claims_with_a_lease_and_only_the_owner_saves(app_ctx):
    _, c = app_ctx
    jobs = c.evaluation_jobs
    session_id = oid()
    j = job(session_id)
    await jobs.enqueue(j)
    assert (await jobs.enqueue(job(session_id)))["id"] == j["id"]
    now = datetime(2026, 10, 17, 10, 0, 5, tzinfo=UTC)
    claimed = await jobs.claim(now, "w1", 60_000)
    assert (claimed["id"], claimed["status"], claimed["attempts"], claimed["leaseOwner"]) == (
        j["id"], "running", 1, "w1")
    assert await jobs.claim(now, "w2", 60_000) is None
    steps = {"answers": {"1": {"status": "skipped"}}, "communication": None, "codeGrade": None,
             "codeReview": None}
    assert await jobs.save_steps(j["id"], "w2", steps, now) is False
    assert await jobs.save_steps(j["id"], "w1", steps, now + timedelta(minutes=1)) is True
    # An expired lease can be taken over after a crash.
    takeover = await jobs.claim(now + timedelta(minutes=2), "w2", 60_000)
    assert takeover["leaseOwner"] == "w2" and takeover["attempts"] == 2
    assert takeover["steps"]["answers"]["1"]["status"] == "skipped"
    assert await jobs.finish(j["id"], "w1", "succeeded", None, now) is False
    assert await jobs.finish(j["id"], "w2", "failed", "upstream_failed", now) is True
    requeued = await jobs.requeue(session_id, now, 4)
    assert (requeued["status"], requeued["attempts"], requeued["maxAttempts"]) == ("queued", 0, 4)
    await jobs.cancel(session_id, now)
    assert (await jobs.find_by_session(session_id))["status"] == "cancelled"


async def test_stores_immutable_report_versions_idempotently(app_ctx):
    _, c = app_ctx
    reports = c.report_store
    session_id = oid()
    r1 = {"id": oid(), "sessionId": session_id, "version": 1, "rubricVersion": "rubric-interview-v1",
          "generatedAt": datetime.now(UTC), "data": {"summary": "a"}}
    await reports.insert(r1)
    assert (await reports.insert({**r1, "id": oid(), "data": {"summary": "b"}}))["data"] == {"summary": "a"}
    await reports.insert({**r1, "id": oid(), "version": 2, "data": {"summary": "c"}})
    latest = await reports.find_latest(session_id)
    assert latest["version"] == 2 and latest["data"] == {"summary": "c"}


async def test_review_revisions_are_unique_and_kept_as_history(app_ctx):
    _, c = app_ctx
    reviews = c.report_review_store
    iid, founder = oid(), oid()

    def review(rev):
        return {"id": oid(), "interviewId": iid, "founderUserId": founder, "revision": rev,
                "reportVersion": 1, "areaReviews": [], "answerFlags": [], "overallNote": f"r{rev}",
                "decision": None, "createdAt": datetime.now(UTC)}

    assert await reviews.insert(review(1)) is True
    assert await reviews.insert(review(1)) is False  # a concurrent save of the same revision loses
    assert await reviews.insert(review(2)) is True
    assert (await reviews.latest(iid))["overallNote"] == "r2"
    assert [r["revision"] for r in await reviews.history(iid)] == [2, 1]
    await reviews.delete_for_session(iid)
    assert await reviews.latest(iid) is None
