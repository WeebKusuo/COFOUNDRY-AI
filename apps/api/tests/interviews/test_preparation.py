"""Port of apps/server/test/interviews.preparation.test.ts.

Resume-first preparation: after acceptance the server parses the resume and prepares the
opening question of every planned topic; Start is enabled only when that plan is ready for the
current resume version, and the interview asks the prepared questions.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid

import pytest

from cofoundry_api.ai import ProviderCallError
from cofoundry_api.interviews.policy import PLANNED_TOPICS

from .fixture import RESUME_TEXT, Spy, mock_run


class Flow:
    def __init__(self, f, founder, asha, iid):
        self.f, self.founder, self.asha, self.iid = f, founder, asha, iid

    async def view(self):
        return await self.f.get(self.asha, self.iid)

    async def prepare(self):
        return await self.asha.post(f"/interviews/{self.iid}/prepare", {})

    async def start(self, client: str | None = None):
        return await self.asha.post(f"/interviews/{self.iid}/start", {},
                                    headers={"X-Interview-Client": client or str(uuid.uuid4())})


async def invited(build_iv, **options) -> Flow:
    f = await build_iv(**options)
    founder = await f.as_("founder")
    iid = (await f.invite(founder, "asha"))["id"]
    asha = await f.as_("asha")
    await f.acknowledge(asha, iid)
    return Flow(f, founder, asha, iid)


def gated(cap: str):
    """An adapter for ``cap`` that blocks until ``gate`` is set. ``run.entered`` is set as soon
    as the call has started, so a test can act while the call is provably in flight (waiting on
    it removes the race with the background task that makes the call)."""
    gate = asyncio.Event()
    entered = asyncio.Event()

    async def run(inp, ctx):
        entered.set()
        await gate.wait()
        return await mock_run(cap)(inp, ctx)

    run.entered = entered  # type: ignore[attr-defined]
    return gate, run


async def test_prepares_the_plan_on_acceptance_and_enables_start_only_when_ready(build_iv):
    gate, run = gated("question_plan")
    spy = Spy({"question_plan": run})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    accepted = await f.accept(fl.asha, fl.iid)
    assert accepted["readiness"]["questions"]["status"] == "preparing"
    assert "prepare" in accepted["allowedActions"]

    # Start is refused while the questions are being prepared.
    early = await fl.start()
    assert early.status_code == 409 and early.json()["error"]["code"] == "PREPARATION_REQUIRED"
    # A second prepare call while running does not start another run.
    assert (await fl.prepare()).status_code == 200

    gate.set()
    await f.idle()
    v = await fl.view()
    assert v["status"] == "accepted"
    q = v["readiness"]["questions"]
    assert (q["status"], q["plannedCount"], q["resumeVersion"], q["message"]) == (
        "ready", PLANNED_TOPICS, 1, None)
    assert len(q["basedOn"]["projects"]) > 0
    assert "MongoDB" in q["basedOn"]["technologies"]
    # One resume parse and one plan call, even with the extra prepare request.
    assert len(spy.calls("resume_context")) == 1
    assert len(spy.calls("question_plan")) == 1
    # The prepared prompts are not sent to the client before the interview.
    rec = await f.record(fl.iid)
    assert len(rec["questionPlan"]) == PLANNED_TOPICS
    assert rec["questionPlan"][1]["prompt"] not in json.dumps(v)

    assert (await fl.start()).status_code == 200


async def test_builds_the_plan_from_the_redacted_resume_context(build_iv):
    spy = Spy()
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    plan = spy.calls("question_plan")[0]
    assert [s["type"] for s in plan["slots"]] == [
        "background", "resume_project", "fundamentals", "resume_project", "architecture",
        "problem_solving", "scenario",
    ]
    assert len(plan["candidate"]["resumeContext"]["projects"]) > 0
    assert len(plan["role"]["requiredSkills"]) > 0
    sent = json.dumps([i for _, i in spy.inputs])
    assert "asha.rao@example.com" not in sent
    assert "98765" not in sent
    assert "Asha Rao" not in sent
    # Resume-project questions quote the resume.
    rec = await f.record(fl.iid)
    for q in [q for q in rec["questionPlan"] if q["type"] == "resume_project"]:
        assert q["resumeEvidence"] in RESUME_TEXT
    gb = rec["questionPlan"][0]["generatedBy"]
    assert gb["provider"] == "mock" and gb["promptVersion"] == "question-plan-v2"


async def test_prepares_distinct_questions_from_a_resume_with_a_single_project(build_iv):
    fl = await invited(build_iv)
    f = fl.f
    await f.seed_resume("asha", "\n".join([
        "Riya Demo - Backend Developer",
        "Built a Node.js REST API for invoice reconciliation with MongoDB and Jest tests.",
        "Added JWT authentication and rate limiting to an Express service.",
        "Skills: Node.js, TypeScript, MongoDB, Docker, Git",
    ]))
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    assert (await fl.view())["readiness"]["questions"]["status"] == "ready"
    plan = (await f.record(fl.iid))["questionPlan"]
    assert len({q["prompt"] for q in plan}) == len(plan)


async def test_waits_for_the_resume_no_plan_no_prepare_no_start_without_one(build_iv):
    fl = await invited(build_iv)
    f = fl.f
    v = await f.accept(fl.asha, fl.iid)
    assert v["readiness"]["questions"]["status"] == "waiting_for_resume"
    p = await fl.prepare()
    assert p.status_code == 409 and p.json()["error"]["code"] == "RESUME_REQUIRED"
    assert (await fl.start()).status_code == 409

    # Adding the resume on the readiness screen, then preparing, enables Start.
    await f.seed_resume("asha")
    assert (await fl.view())["readiness"]["questions"]["status"] == "not_started"
    assert (await fl.prepare()).status_code == 200
    await f.idle()
    assert (await fl.view())["readiness"]["questions"]["status"] == "ready"


async def test_a_failed_or_invalid_plan_is_retryable_never_replaced_by_generic_questions(build_iv):
    mode = {"v": "fail"}

    async def plan(inp, ctx):
        if mode["v"] == "fail":
            raise ProviderCallError("upstream_failed", "503")
        out = await mock_run("question_plan")(inp, ctx)
        if mode["v"] == "invent":
            out.output["questions"][1]["resumeEvidence"] = "Led a team of 40 engineers at a FAANG company"
        return out

    spy = Spy({"question_plan": plan})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    v = await fl.view()
    assert v["readiness"]["questions"]["status"] == "failed"
    assert re.search(r"could not be prepared", v["readiness"]["questions"]["message"])
    assert (await f.record(fl.iid)).get("questionPlan") is None
    assert (await fl.start()).status_code == 409

    mode["v"] = "invent"
    assert (await fl.prepare()).status_code == 200
    await f.idle()
    v = await fl.view()
    assert v["readiness"]["questions"]["status"] == "failed"
    assert re.search(r"did not pass our checks", v["readiness"]["questions"]["message"])

    mode["v"] = "ok"
    assert (await fl.prepare()).status_code == 200
    await f.idle()
    assert (await fl.view())["readiness"]["questions"]["status"] == "ready"


async def test_a_replaced_resume_makes_the_plan_stale_until_prepared_again(build_iv):
    fl = await invited(build_iv)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    assert (await fl.view())["readiness"]["questions"]["status"] == "ready"

    await f.seed_resume("asha", f"{RESUME_TEXT}\nBuilt a GraphQL gateway in Node.js that aggregates five internal services.")
    stale = await fl.view()
    assert stale["readiness"]["questions"]["status"] == "stale"
    assert stale["readiness"]["resume"] == {"ready": True, "resumeVersion": 2}
    assert (await fl.start()).json()["error"]["code"] == "PREPARATION_REQUIRED"

    assert (await fl.prepare()).status_code == 200
    await f.idle()
    q = (await fl.view())["readiness"]["questions"]
    assert q["status"] == "ready" and q["resumeVersion"] == 2
    assert (await f.record(fl.iid))["resumeRef"]["resumeVersion"] == 2


async def test_asks_the_prepared_questions_first_without_a_model_call(build_iv):
    spy = Spy()
    fl = await invited(build_iv, ai=spy.registry)
    f, asha, iid = fl.f, fl.asha, fl.iid
    await f.seed_resume("asha")
    await f.accept(asha, iid)
    _, cid = await f.start(asha, iid)
    plan = (await f.record(iid))["questionPlan"]
    v = await f.get(asha, iid, cid)
    assert v["currentTurnIndex"] == 1
    assert v["turns"][1]["prompt"] == plan[0]["prompt"] and v["turns"][1]["intent"] == "new_topic"
    assert len(spy.calls("interview_turn")) == 0

    # A skipped answer must change topic: the next prepared question, again without a model call.
    v = await f.answer(asha, iid, cid, 1, "", skip=True)
    assert v["turns"][2]["prompt"] == plan[1]["prompt"]
    assert v["turns"][2]["questionType"] == "resume_project"
    assert len(spy.calls("interview_turn")) == 0
    # A real answer goes to the live interviewer, which may follow up (adaptive)...
    v = await f.answer(asha, iid, cid, 2,
                       "I built the reconciliation API because the ledger had drift; for example I added a trade-off between batch size and latency.")
    assert v["turns"][3]["parentIndex"] == 2
    turn_input = spy.calls("interview_turn")[-1]
    assert turn_input["plannedNext"]["prompt"] == plan[2]["prompt"]
    # ...and when it opens a new topic, the prepared question is asked.
    v = await f.answer(asha, iid, cid, 3, "Okay.")
    v = await f.answer(asha, iid, cid, 4, "", skip=True)
    opened = [t for t in v["turns"] if t["kind"] == "question" and t["parentIndex"] is None]
    assert [t["prompt"] for t in opened] == [p["prompt"] for p in plan[: len(opened)]]
    stored = await f.record(iid)
    assert stored["turns"][1]["expectedConcepts"] == plan[0]["expectedConcepts"]
    assert stored["turns"][1]["generatedBy"]["promptVersion"] == "question-plan-v2"


async def test_an_interrupted_preparation_becomes_a_retryable_failure_when_its_lease_expires(build_iv):
    async def never(_inp, _ctx):
        await asyncio.Event().wait()

    spy = Spy({"question_plan": never})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    assert (await fl.view())["readiness"]["questions"]["status"] == "preparing"
    f.later(minutes=60)
    await f.relogin(fl.asha)
    v = await fl.view()
    assert v["readiness"]["questions"]["status"] == "failed"
    assert re.search(r"took too long", v["readiness"]["questions"]["message"])


async def test_withdrawing_consent_during_preparation_cancels_and_keeps_no_plan(build_iv):
    gate, run = gated("question_plan")
    spy = Spy({"question_plan": run})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    assert (await fl.asha.post(f"/interviews/{fl.iid}/consent/withdraw", {})).status_code == 200
    gate.set()
    await f.idle()
    rec = await f.record(fl.iid)
    assert rec["status"] == "cancelled"
    assert rec.get("questionPlan") is None
    assert (await fl.prepare()).status_code == 409


async def test_deleting_the_resume_drops_prepared_material_and_discards_a_running_preparation(build_iv):
    gate = {"e": asyncio.Event()}

    async def ctx_run(inp, ctx):
        await gate["e"].wait()
        return await mock_run("resume_context")(inp, ctx)

    spy = Spy({"resume_context": ctx_run})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    # Deleted while the resume is being read: the result is discarded, no plan call follows.
    assert (await fl.asha.delete("/candidate/resume")).status_code == 204
    gate["e"].set()
    await f.idle()
    rec = await f.record(fl.iid)
    assert len(spy.calls("question_plan")) == 0
    assert rec["resumeTextForAi"] is None
    assert rec.get("questionPlan") is None
    assert (await fl.view())["readiness"]["questions"]["status"] == "waiting_for_resume"

    # Prepared, then deleted: resume text, context and plan are removed from the interview.
    await f.seed_resume("asha")
    assert (await fl.prepare()).status_code == 200
    await f.idle()
    assert (await fl.view())["readiness"]["questions"]["status"] == "ready"
    assert (await fl.asha.delete("/candidate/resume")).status_code == 204
    rec = await f.record(fl.iid)
    assert (rec["resumeTextForAi"], rec["resumeContext"], rec["questionPlan"], rec["resumeRef"]) == (
        None, None, None, None)
    assert (await fl.start()).status_code == 409


@pytest.mark.parametrize("slow_start", [False, True])
async def test_withdrawing_consent_after_the_resume_is_read_stops_before_the_plan_call(build_iv, slow_start):
    gate, run = gated("resume_context")
    spy = Spy({"resume_context": run})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    if slow_start:
        # Reproduces the busy-CI race deterministically: the background preparation reaches the
        # resume call only after the accept response (the old test withdrew consent too early).
        real = f.c.interviews.consent_still_active

        async def slow(rec):
            await asyncio.sleep(0.05)
            return await real(rec)

        f.c.interviews.consent_still_active = slow
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    # The preparation runs in a background task: withdraw only once the resume is being read
    # (withdrawing earlier legitimately stops it before the resume call, which is not this case).
    await asyncio.wait_for(run.entered.wait(), timeout=10)
    assert (await fl.asha.post(f"/interviews/{fl.iid}/consent/withdraw", {})).status_code == 200
    gate.set()
    await f.idle()
    assert [c for c, _ in spy.inputs] == ["resume_context"]
    rec = await f.record(fl.iid)
    assert rec["status"] == "cancelled" and rec.get("questionPlan") is None


async def test_pauses_preparation_after_repeated_failures_then_allows_it_an_hour_later(build_iv):
    async def fail(_inp, _ctx):
        raise ProviderCallError("upstream_failed", "503")

    spy = Spy({"question_plan": fail})
    fl = await invited(build_iv, ai=spy.registry)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    for _ in range(1, 10):
        assert (await fl.prepare()).status_code == 200
        await f.idle()
    assert (await f.record(fl.iid))["generation"]["failures"] == 10
    paused = await fl.prepare()
    assert paused.status_code == 429
    assert re.search(r"about an hour", paused.json()["error"]["message"])
    f.later(minutes=61)
    await f.relogin(fl.asha)
    assert (await fl.prepare()).status_code == 200
    await f.idle()
    assert (await f.record(fl.iid))["generation"]["failures"] == 1


async def test_skips_a_prepared_question_that_would_repeat_one_already_asked(build_iv):
    fl = await invited(build_iv)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    stored = await f.record(fl.iid)
    plan = stored["questionPlan"]
    # Corrupt the plan so the second topic repeats the first question.
    await f.put_record({**stored, "questionPlan": [
        {**q, "prompt": plan[0]["prompt"]} if i == 1 else q for i, q in enumerate(plan)
    ]})
    _, cid = await f.start(fl.asha, fl.iid)
    res = await fl.asha.post(f"/interviews/{fl.iid}/turns/1/answer",
                             {"text": "", "inputMode": "typed", "skip": True},
                             headers={"X-Interview-Client": cid})
    assert res.status_code == 200
    await f.idle()
    v = await f.get(fl.asha, fl.iid, cid)
    assert v["turns"][2]["prompt"] != plan[0]["prompt"]
    assert v["turns"][2]["questionType"] == "resume_project" and v["turns"][2]["parentIndex"] is None


async def test_the_founder_never_sees_preparation_details_or_prepared_questions(build_iv):
    fl = await invited(build_iv)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    res = await fl.founder.get(f"/interviews/{fl.iid}")
    assert res.status_code == 200
    v = res.json()["data"]
    assert v["readiness"] is None and v["turns"] == [] and v["generation"]["status"] == "idle"
    plan = (await f.record(fl.iid))["questionPlan"]
    assert plan[0]["prompt"] not in json.dumps(v)
    assert (await fl.founder.post(f"/interviews/{fl.iid}/prepare", {})).status_code == 403



