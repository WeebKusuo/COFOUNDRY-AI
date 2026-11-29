"""M1: every safety and moderation route documents its real response model (DELETE /blocks is a
bodiless 204), and live responses match those models field for field."""

from __future__ import annotations

from cofoundry_api.core.models import Envelope, ListEnvelope
from cofoundry_api.safety.routes import router
from cofoundry_api.safety.views import (
    BlockView,
    CaseContextView,
    CaseSummaryView,
    ReporterCaseView,
)
from tests.collaboration.contract import assert_model, operation_count, schema_gaps


def test_every_safety_operation_documents_a_response_schema():
    assert operation_count(router) == 13
    assert schema_gaps(router) == []


async def test_safety_responses_match_their_models(cf):
    fx = await cf()
    founder = fx.founder
    await fx.f.search(founder)  # Isha becomes a legitimately visible (recommended) candidate
    isha = fx.users["isha"].id
    report = {"targetType": "user", "targetId": isha, "category": "harassment_or_abuse",
              "text": "Abusive messages sent after the search results."}
    first = await founder.post("/reports", report, idempotent=True)
    assert first.status_code == 201, first.text
    assert_model(Envelope[ReporterCaseView], first.json())
    linked = await founder.post("/reports", report, idempotent=True)
    assert linked.status_code == 200 and linked.json()["data"]["linked"] is True
    assert_model(Envelope[ReporterCaseView], linked.json())
    asha = await fx.as_("asha")
    correction = await asha.post("/corrections", {
        "targetType": "profile", "targetId": fx.users["asha"].id,
        "text": "My availability changed to twenty hours per week."}, idempotent=True)
    assert correction.status_code == 201, correction.text
    assert_model(Envelope[ReporterCaseView], correction.json())
    assert_model(ListEnvelope[ReporterCaseView], (await founder.get("/cases")).json())
    cid = first.json()["data"]["id"]
    assert_model(Envelope[ReporterCaseView], (await founder.get(f"/cases/{cid}")).json())

    mod = await fx.as_("moderator")
    queue = await mod.get("/admin/cases")
    assert queue.status_code == 200 and len(queue.json()["data"]) == 2
    assert_model(ListEnvelope[CaseSummaryView], queue.json())
    assert_model(Envelope[CaseSummaryView], (await mod.get(f"/admin/cases/{cid}")).json())
    assert_model(Envelope[CaseSummaryView], (await mod.post(f"/admin/cases/{cid}/claim", {})).json())
    assert_model(Envelope[CaseContextView], (await mod.get(f"/admin/cases/{cid}/context")).json())
    noted = await mod.post(f"/admin/cases/{cid}/notes", {"text": "Checked the profile."})
    assert_model(Envelope[CaseContextView], noted.json())
    resolved = await mod.post(f"/admin/cases/{cid}/resolve", {
        "decision": "dismissed", "resolutionText": "No abuse found in the evidence.",
        "quarantineReport": False, "suspendTarget": False}, idempotent=True)
    assert resolved.status_code == 200, resolved.text
    assert_model(Envelope[CaseContextView], resolved.json())

    blocked = await founder.post("/blocks", {"targetUserId": isha}, idempotent=True)
    assert blocked.status_code == 201, blocked.text
    assert_model(Envelope[BlockView], blocked.json())
    assert_model(Envelope[list[BlockView]], (await founder.get("/blocks")).json())
    removed = await founder.delete(f"/blocks/{isha}")
    assert removed.status_code == 204 and removed.content == b""


async def test_a_sprint_case_context_matches_its_model(cf):
    fx = await cf()
    m = await fx.matched()
    s = await fx.active(m)
    await fx.submit(m["candidate"], s)
    case = (await m["candidate"].post("/reports", {
        "targetType": "sprint", "targetId": s["id"], "category": "sprint_dispute",
        "text": "The founder asked for work outside the agreed scope."}, idempotent=True)).json()
    mod = await fx.as_("moderator")
    await mod.post(f"/admin/cases/{case['data']['id']}/claim", {})
    ctx = await mod.get(f"/admin/cases/{case['data']['id']}/context")
    assert ctx.status_code == 200 and ctx.json()["data"]["case"]["hold"] is not None
    assert_model(Envelope[CaseContextView], ctx.json())
