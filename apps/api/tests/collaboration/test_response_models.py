"""M1: every collaboration route documents its real response model, and live responses match
those models field for field (requests, matches and the full paid sprint lifecycle)."""

from __future__ import annotations

from cofoundry_api.collaboration.routes import router
from cofoundry_api.collaboration.views import (
    AcceptRequestView,
    MatchRequestView,
    MatchView,
    SprintView,
)
from cofoundry_api.core.models import Envelope, ListEnvelope

from .contract import assert_model, operation_count, schema_gaps


def test_every_collaboration_operation_documents_a_response_schema():
    assert operation_count(router) == 19
    assert schema_gaps(router) == []


async def test_collaboration_responses_match_their_models(cf):
    fx = await cf()
    iid = await fx.evaluated_interview("asha")
    sent = await fx.send_request(iid, "asha")
    assert sent.status_code == 201, sent.text
    assert_model(Envelope[MatchRequestView], sent.json())
    rid = sent.json()["data"]["id"]
    asha = await fx.as_("asha")
    for client, box in ((fx.founder, "sent"), (asha, "inbox")):
        listed = await client.get("/match-requests", params={"box": box})
        assert listed.status_code == 200 and len(listed.json()["data"]) == 1
        assert_model(ListEnvelope[MatchRequestView], listed.json())
    assert_model(Envelope[MatchRequestView], (await asha.get(f"/match-requests/{rid}")).json())
    accepted = await asha.post(f"/match-requests/{rid}/accept", {}, idempotent=True)
    assert accepted.status_code == 200, accepted.text
    assert_model(Envelope[AcceptRequestView], accepted.json())
    mid = accepted.json()["data"]["match"]["id"]
    matches = await fx.founder.get("/matches", params={"role": "founder"})
    assert_model(ListEnvelope[MatchView], matches.json())
    m = await fx.founder.get(f"/matches/{mid}")
    assert_model(Envelope[MatchView], m.json())

    await fx.fund("founder", 5000)
    proposed = await fx.founder.post(f"/matches/{mid}/sprints", fx.proposal(), idempotent=True)
    assert proposed.status_code == 201, proposed.text
    assert_model(Envelope[SprintView], proposed.json())
    s = proposed.json()["data"]
    patched = await fx.founder.patch(f"/sprints/{s['id']}", {
        "expectedVersion": 1, "changes": {"expectedHours": 5}})
    assert patched.status_code == 200, patched.text
    assert_model(Envelope[SprintView], patched.json())
    s = patched.json()["data"]
    sent_sprint = await fx.send(fx.founder, s)
    assert_model(Envelope[SprintView], sent_sprint.json())
    approved = await fx.approve(asha, sent_sprint.json()["data"])
    assert approved.status_code == 200, approved.text
    assert_model(Envelope[SprintView], approved.json())
    submitted = await fx.submit(asha, s)
    assert_model(Envelope[SprintView], submitted.json())
    criteria = submitted.json()["data"]["terms"]["criteria"]
    reviewed = await fx.founder.post(f"/sprints/{s['id']}/review", {
        "criteriaResults": [{"criterionId": c["id"], "outcome": "met", "reason": "Done well."}
                            for c in criteria],
        "summary": "Solid work."}, idempotent=True)
    assert reviewed.status_code == 200, reviewed.text
    assert_model(Envelope[SprintView], reviewed.json())
    for client in (fx.founder, asha):
        ack = await client.post(f"/sprints/{s['id']}/acknowledge", {"reviewVersion": 1},
                                idempotent=True)
        assert ack.status_code == 200, ack.text
        assert_model(Envelope[SprintView], ack.json())
    done = await fx.founder.get(f"/sprints/{s['id']}")
    assert done.json()["data"]["status"] == "completed"
    assert done.json()["data"]["payment"]["status"] == "released"
    assert_model(Envelope[SprintView], done.json())
    assert_model(Envelope[MatchView], (await asha.get(f"/matches/{mid}")).json())


async def test_ended_and_cancelled_shapes_match_their_models(cf):
    fx = await cf()
    m = await fx.matched()
    s = await fx.active(m)
    cancelled = await fx.founder.post(f"/sprints/{s['id']}/cancel", {"reason": "Plans changed"},
                                      idempotent=True)
    assert_model(Envelope[SprintView], cancelled.json())  # claim window fields set
    assert cancelled.json()["data"]["payment"]["claimState"] == "open"
    ended = await fx.founder.get(f"/matches/{m['match']['id']}")
    assert ended.json()["data"]["status"] == "ended"
    assert_model(Envelope[MatchView], ended.json())
