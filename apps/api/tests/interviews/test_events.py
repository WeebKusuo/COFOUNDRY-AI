"""Interview lifecycle domain events (audit gap L13): ids and non-content metadata only, consent
withdrawal at WARNING, code runs logged with language / test counts / judge latency (never
code), and background crashes logged at ERROR with the redacted stack and reported."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager

from .fixture import InterviewFixture
from .test_evaluation import SOLVED, flow, submit_code


class Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def find(self, msg: str) -> list[logging.LogRecord]:
        return [r for r in self.records if r.getMessage() == msg]


@contextmanager
def captured():
    root = logging.getLogger("cofoundry")
    handler = Records()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


async def actions(f: InterviewFixture, iid: str) -> list:
    return [e for e in await f.c.audit.list_for_target("interview", iid)
            if e.action.startswith("interview.")]


def by_action(events: list, action: str) -> list:
    return [e for e in events if e.action == action]


async def test_lifecycle_events_carry_ids_and_metadata_only(build_iv):
    with captured() as logs:
        fl = await flow(build_iv, answers=2)
        # A reconnect (start again with another client) is not a second start.
        again = await fl.asha.post(f"/interviews/{fl.iid}/start", {},
                                   headers={"X-Interview-Client": fl.client})
        assert again.status_code == 200
        await submit_code(fl)
        await fl.f.drain_jobs()
    f, iid = fl.f, fl.iid
    events = await actions(f, iid)
    accepted = by_action(events, "interview.accepted")
    assert len(accepted) == 1
    assert accepted[0].actor_id == f.users["asha"].id
    assert accepted[0].metadata == {"briefId": f.brief_id, "briefVersion": 1,
                                    "policyVersion": "interview-ai-v1", "speechTranscription": True}
    started = by_action(events, "interview.started")
    assert len(started) == 1 and started[0].metadata["plannedQuestions"] == 7
    submitted = by_action(events, "interview.coding_submitted")
    assert len(submitted) == 1
    meta = submitted[0].metadata
    assert meta["language"] == "javascript" and meta["autoSubmitted"] is False
    assert meta["codeChars"] == len(SOLVED)
    # Never code, answers or explanation text in the events.
    dumped = json.dumps([e.model_dump(mode="json") for e in events])
    assert "MOCK_REFERENCE" not in dumped and "idempotency key" not in dumped
    assert "Set for linear time" not in dumped
    # The audit trail is also in the structured log.
    assert logs.find("interview.accepted")


async def test_decline_cancel_and_consent_withdrawal_events(build_iv):
    f = await build_iv()
    founder = await f.as_("founder")
    batch = await f.search(founder)
    declined = (await f.invite(founder, "asha", batch))["id"]
    cancelled = (await f.invite(founder, "dev", batch))["id"]
    asha = await f.as_("asha")
    with captured() as logs:
        assert (await asha.post(f"/interviews/{declined}/decline",
                                {"reason": "My private reason"})).status_code == 200
        assert (await asha.post(f"/interviews/{declined}/decline", {})).status_code == 200  # replay
        assert (await founder.post(f"/interviews/{cancelled}/cancel",
                                   {"reason": "A confidential note"})).status_code == 200
    d = by_action(await actions(f, declined), "interview.declined")
    assert len(d) == 1 and d[0].metadata == {"reasonGiven": True}
    c = by_action(await actions(f, cancelled), "interview.cancelled")
    assert len(c) == 1 and c[0].actor_id == f.users["founder"].id
    assert c[0].metadata == {"reason": "founder_cancelled", "fromStatus": "invited", "byRole": "founder"}
    text = " ".join(r.getMessage() + json.dumps(getattr(r, "fields", {}), default=str) for r in logs.records)
    assert "My private reason" not in text and "A confidential note" not in text


async def test_consent_withdrawal_is_audited_at_warning(build_iv):
    # Consent withdrawal (accepted -> cancelled) is audited at WARNING.
    f2 = await build_iv()
    founder2 = await f2.as_("founder")
    iid = (await f2.invite(founder2, "asha"))["id"]
    asha2 = await f2.as_("asha")
    await f2.acknowledge(asha2, iid)
    await f2.accept(asha2, iid)
    await f2.idle()
    with captured() as logs:
        assert (await asha2.post(f"/interviews/{iid}/consent/withdraw", {})).status_code == 200
        assert (await asha2.post(f"/interviews/{iid}/consent/withdraw", {})).status_code == 200
    w = by_action(await actions(f2, iid), "interview.consent_withdrawn")
    assert len(w) == 1
    assert w[0].metadata == {"fromStatus": "accepted", "interviewCancelled": True,
                             "evaluationStopped": False}
    warn = logs.find("interview.consent_withdrawn")
    assert warn and warn[0].levelno == logging.WARNING


async def test_evaluation_retry_and_auto_submission_events(build_iv):
    from cofoundry_api.ai import ProviderCallError

    from .fixture import Spy, mock_run

    state = {"failing": True}

    async def comm(inp, ctx):
        if state["failing"]:
            raise ProviderCallError("upstream_failed", "502")
        return await mock_run("communication_evaluation")(inp, ctx)

    fl = await flow(build_iv, answers=2, ai=Spy({"communication_evaluation": comm}).registry)
    # The coding deadline submits the autosaved draft: audited as an automatic submission.
    await fl.asha.put(f"/interviews/{fl.iid}/coding/draft",
                      {"language": "python", "code": "def x():\n    return 1"},
                      headers={"X-Interview-Client": fl.client})
    fl.f.later(minutes=21)
    await fl.f.c.interviews.sweep()
    auto = by_action(await actions(fl.f, fl.iid), "interview.auto_submitted")
    assert len(auto) == 1 and auto[0].actor_id is None
    assert auto[0].metadata == {"fromStatus": "coding", "codeSubmitted": True, "reason": "coding_deadline"}
    await fl.f.drain_jobs()
    state["failing"] = False
    await fl.f.relogin(fl.founder)
    r = await fl.founder.post(f"/interviews/{fl.iid}/evaluation/retry", {})
    assert r.status_code == 200, r.text
    retried = by_action(await actions(fl.f, fl.iid), "interview.evaluation_retried")
    assert len(retried) == 1 and retried[0].actor_id == fl.f.users["founder"].id
    assert retried[0].metadata == {"byRole": "founder", "manualRetriesUsed": 1, "jobRequeued": True}


async def test_code_runs_are_logged_without_code(build_iv):
    fl = await flow(build_iv, answers=2)
    with captured() as logs:
        r = await fl.asha.post(f"/interviews/{fl.iid}/coding/run",
                               {"language": "javascript", "code": SOLVED},
                               headers={"X-Interview-Client": fl.client})
        assert r.status_code == 200, r.text
    runs = logs.find("code run")
    assert len(runs) == 1
    fields = runs[0].fields  # type: ignore[attr-defined]
    assert fields["language"] == "javascript" and fields["status"] == "completed"
    assert fields["passed"] == fields["total"] >= 2
    assert isinstance(fields["judgeMs"], int) and fields["judge"] == "mock"
    assert "MOCK_REFERENCE" not in json.dumps(fields, default=str)


async def test_background_crashes_are_logged_at_error_and_reported(build_iv):
    f = await build_iv()
    reported: list[bool] = []
    f.c.report_exception = lambda: reported.append(True)

    async def boom():
        raise KeyError("questionPlan")

    with captured() as logs:
        f.c.interviews._background(boom())
        await f.idle()
    crashed = logs.find("interview background task crashed")
    assert len(crashed) == 1 and crashed[0].levelno == logging.ERROR
    assert crashed[0].exc_info is not None and crashed[0].exc_info[0] is KeyError
    assert reported == [True]
    assert f.c.metrics.job_failures["interview_background"] == 1

    # The evaluation worker's own crash path too — run as the periodic job would, and counted
    # under its name (the runbook's cofoundry_job_failures_total alert covers it).
    async def broken_claim(*_a, **_k):
        raise RuntimeError("storage outage")

    f.c.evaluation_jobs.claim = broken_claim
    job = next(j for j in f.c.periodic if j.name == "evaluation_worker")
    with captured() as logs:
        await f.c.run_job_once(job)
    tick = logs.find("evaluation tick crashed")
    assert len(tick) == 1 and tick[0].levelno == logging.ERROR and tick[0].exc_info is not None
    assert reported == [True, True]
    assert f.c.metrics.job_failures["evaluation_worker"] == 1
    assert 'cofoundry_job_failures_total{job="evaluation_worker"} 1' in f.c.metrics.render()


async def test_an_evaluation_step_crash_is_counted_as_a_job_failure(build_iv):
    """A bug inside one evaluation step is caught by the worker (the job is retried later), so
    the periodic runner never sees it: the worker counts it itself."""
    f = await build_iv()
    reported: list[bool] = []
    f.c.report_exception = lambda: reported.append(True)
    worker = f.c.evaluation_worker
    rec = {"id": "s1", "status": "submitted", "evaluationStatus": "queued",
           "consentRecordId": "c", "consent": {"policyVersion": "interview-ai-v1"},
           "candidateUserId": None, "turns": []}
    calls: list[tuple] = []

    async def record(*a, **_k):
        calls.append(a)

    async def find_by_id(_sid):
        return rec

    async def consent_active(_rec):
        return True

    async def crash(*_a, **_k):
        raise RuntimeError("bug in a step")

    worker.store.find_by_id = find_by_id
    f.c.interviews.consent_still_active = consent_active
    f.c.interviews.mark_evaluation = record
    worker.jobs.save_steps = record
    worker.jobs.reschedule = record
    worker._evaluate_communication = crash
    job = {"id": "j1", "sessionId": "s1", "steps": {"answers": {}}, "attempts": 1,
           "maxAttempts": 3}
    with captured() as logs:
        await worker._process(job)
    assert len(logs.find("evaluation step crashed")) == 1
    assert f.c.metrics.job_failures["evaluation_worker"] == 1 and reported == [True]
    assert ("s1", "queued") in calls  # rescheduled, not lost
