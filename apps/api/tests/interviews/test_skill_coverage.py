"""Required role skills are always targeted (audit gap M14): the server assigns the brief's
required skills to the prepared topics, repairs plans whose model output leaves them out, and
the mock planner targets them like a compliant model."""

from __future__ import annotations

import pytest

from cofoundry_api.ai import create_mock_adapters
from cofoundry_api.interviews.policy import (
    GUARANTEED_TOPICS,
    MAX_TARGET_SKILLS,
    PLANNED_TOPICS,
    assign_slot_skills,
    new_topic_skills,
    ordered_required_skills,
    question_plan_slots,
    repair_plan_targets,
    uncovered_required_skills,
)
from cofoundry_api.shared import INTERVIEW_LIMITS, SKILL_IDS

from .fixture import Spy, mock_run
from .test_conversation import STRONG
from .test_preparation import invited


def req(*skills: str, **importance: int) -> list[dict]:
    return [{"skillId": s, "level": 3, "importance": importance.get(s.replace("-", "_"), 1),
             "mandatory": False} for s in skills]


# ------------------------------------------------------------------ unit
@pytest.mark.parametrize("n", [1, 2, 3, 6, 7, 8])
def test_every_required_skill_gets_a_prepared_topic(n):
    required = req(*SKILL_IDS[:n])
    slots = assign_slot_skills(required)
    assert len(slots) == PLANNED_TOPICS
    assert slots[0] == []  # the opening background question introduces the candidate
    assert all(len(s) <= MAX_TARGET_SKILLS and len(set(s)) == len(s) for s in slots)
    covered = {sid for s in slots for sid in s}
    assert covered == set(SKILL_IDS[:n])
    # ... and already within the topics every conversation reaches (gap M14 follow-up).
    assert {sid for s in slots[1:GUARANTEED_TOPICS] for sid in s} == set(SKILL_IDS[:n])
    # Every skill slot assesses something when the brief has required skills.
    assert all(slots[i] for i in range(1, PLANNED_TOPICS))


def test_skills_are_ordered_by_importance_then_mandatory_then_brief_order():
    required = [
        {"skillId": "testing", "importance": 2, "mandatory": False},
        {"skillId": "nodejs", "importance": 5, "mandatory": False},
        {"skillId": "sql", "importance": 2, "mandatory": True},
        {"skillId": "docker", "importance": 2, "mandatory": False},
    ]
    assert ordered_required_skills(required) == ["nodejs", "sql", "testing", "docker"]
    slots = assign_slot_skills(required)
    # All four within the always-reached topics (1-3), the most important first ...
    assert slots[1:4] == [["nodejs", "docker"], ["sql"], ["testing"]]
    # ... and dealt again over the later prepared topics.
    assert slots[4:7] == [["nodejs", "docker"], ["sql"], ["testing"]]
    assert [s["targetSkills"] for s in question_plan_slots(required)] == slots


def test_plans_are_repaired_to_target_their_slot_skills():
    required = req("nodejs", "rest-api", "mongodb")
    slots = question_plan_slots(required)
    model = [{"slot": s["slot"], "targetSkills": []} for s in slots]
    model[2]["targetSkills"] = ["typescript", "rest-api"]
    assert uncovered_required_skills(model, required) == ["nodejs", "mongodb"]
    repaired = repair_plan_targets(model, slots)
    assert uncovered_required_skills(repaired, required) == []
    assert repaired[2]["targetSkills"][0] == slots[2]["targetSkills"][0]
    assert "typescript" in repaired[2]["targetSkills"]  # the model's own addition is kept
    assert repaired[0]["targetSkills"] == []


def test_new_topics_after_the_plan_target_the_least_covered_skill():
    required = req("nodejs", "rest-api", "mongodb")
    plan = [{"targetSkills": s} for s in assign_slot_skills(required)]
    # Topic 3 of the plan (index 2) keeps its prepared skills.
    turns = [{"index": i + 1, "kind": "question", "parentIndex": None, "targetSkills": plan[i]["targetSkills"]}
             for i in range(2)]
    assert new_topic_skills(turns, plan, required) == plan[2]["targetSkills"]
    # A plan prepared before skills were assigned still gets the slot's skills.
    assert new_topic_skills(turns, [{"targetSkills": []}] * 7, required) == assign_slot_skills(required)[2]
    # Beyond the plan: the required skill asked least so far.
    many = [{"index": i + 1, "kind": "question", "parentIndex": None,
             "targetSkills": ["nodejs"] if i % 2 else ["rest-api"]} for i in range(PLANNED_TOPICS)]
    assert new_topic_skills(many, plan, required) == ["mongodb"]


async def test_the_mock_planner_targets_the_assigned_skills():
    slots = question_plan_slots(req("nodejs", "rest-api"))
    inp = {"slots": slots, "candidate": {"resumeContext": {"projects": []}}}
    out = (await create_mock_adapters()["question_plan"].run(inp, None)).output
    assert [q["targetSkills"] for q in out["questions"]] == [s["targetSkills"] for s in slots]


def test_the_always_reached_topics_follow_from_the_limits():
    per_topic = INTERVIEW_LIMITS["maxFollowUpDepth"] + 1
    # Every topic before the last guaranteed one can use all its follow-ups and the budget
    # still opens the last one.
    assert (GUARANTEED_TOPICS - 1) * per_topic < INTERVIEW_LIMITS["maxQuestions"]
    assert GUARANTEED_TOPICS == 4


# ------------------------------------------------------------------ integration
async def test_the_prepared_plan_targets_every_required_skill(build_iv):
    spy = Spy()
    fl = await invited(build_iv, ai=spy.registry)
    await fl.f.seed_resume("asha")
    await fl.f.accept(fl.asha, fl.iid)
    await fl.f.idle()
    rec = await fl.f.record(fl.iid)
    required = rec["briefFull"]["requiredSkills"]
    assert {s["skillId"] for s in required} == {"nodejs", "rest-api"}
    assert uncovered_required_skills(rec["questionPlan"], required) == []
    sent = spy.calls("question_plan")[0]["slots"]
    assert {sid for s in sent for sid in s["targetSkills"]} == {"nodejs", "rest-api"}


async def test_a_plan_without_target_skills_is_repaired_not_rejected(build_iv):
    async def no_skills(inp, ctx):
        out = await mock_run("question_plan")(inp, ctx)
        for q in out.output["questions"]:
            q["targetSkills"] = []
        return out

    fl = await invited(build_iv, ai=Spy({"question_plan": no_skills}).registry)
    f = fl.f
    # A brief requiring eight skills (the maximum): still all targeted.
    stored = await f.record(fl.iid)
    eight = [{"skillId": s, "level": 3, "importance": 1 + i % 5, "mandatory": i == 0}
             for i, s in enumerate(SKILL_IDS[:8])]
    await f.put_record({**stored, "briefFull": {**stored["briefFull"], "requiredSkills": eight}})
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    assert (await fl.view())["readiness"]["questions"]["status"] == "ready"
    rec = await f.record(fl.iid)
    assert uncovered_required_skills(rec["questionPlan"], eight) == []
    assert rec["questionPlan"][0]["targetSkills"] == []


async def test_a_live_replacement_topic_keeps_the_slot_skills(build_iv):
    fl = await invited(build_iv)
    f = fl.f
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    stored = await f.record(fl.iid)
    plan = stored["questionPlan"]
    # The second topic repeats the first question, so the live interviewer writes it instead.
    await f.put_record({**stored, "questionPlan": [
        {**q, "prompt": plan[0]["prompt"]} if i == 1 else q for i, q in enumerate(plan)
    ]})
    _, cid = await f.start(fl.asha, fl.iid)
    v = await f.answer(fl.asha, fl.iid, cid, 1, "", skip=True)
    assert v["turns"][2]["prompt"] != plan[0]["prompt"]
    rec = await f.record(fl.iid)
    assert rec["turns"][2]["targetSkills"][:len(plan[1]["targetSkills"])] == plan[1]["targetSkills"]
    assert rec["turns"][2]["generatedBy"]["promptVersion"] == "interview-turn-v3"


async def test_every_required_skill_is_asked_even_when_every_topic_uses_all_follow_ups(build_iv):
    """Conversation level (reviewer finding): the mock interviewer follows up a strong answer
    until the depth limit, so the 10-question budget opens only four topics (3+3+3+1). All
    eight required skills must still be targeted by questions actually asked."""
    fl = await invited(build_iv)
    f = fl.f
    stored = await f.record(fl.iid)
    eight = [{"skillId": s, "level": 3, "importance": 1 + i % 5, "mandatory": i == 0}
             for i, s in enumerate(SKILL_IDS[:8])]
    await f.put_record({**stored, "briefFull": {**stored["briefFull"], "requiredSkills": eight}})
    await f.seed_resume("asha")
    await f.accept(fl.asha, fl.iid)
    await f.idle()
    _, cid = await f.start(fl.asha, fl.iid)
    v = await f.get(fl.asha, fl.iid, cid)
    while v["status"] == "in_progress":
        v = await f.answer(fl.asha, fl.iid, cid, v["currentTurnIndex"], STRONG)
    assert v["status"] == "coding"
    rec = await f.record(fl.iid)
    questions = [t for t in rec["turns"] if t["kind"] == "question"]
    assert len(questions) == INTERVIEW_LIMITS["maxQuestions"]
    topics = [t for t in questions if t.get("parentIndex") is None]
    assert len(topics) == GUARANTEED_TOPICS  # every topic used both follow-ups
    asked = {s for t in questions for s in t.get("targetSkills") or []}
    assert asked == {s["skillId"] for s in eight}
