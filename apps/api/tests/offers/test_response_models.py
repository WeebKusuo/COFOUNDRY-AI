"""M1: every offer route documents its real response model, and live responses match those
models field for field (negotiation, funding, claim window, dispute, summary, discovery)."""

from __future__ import annotations

from cofoundry_api.core.models import Envelope
from cofoundry_api.offers.module import router
from cofoundry_api.offers.views import EligibleContributorView, OfferSummaryView, OfferView
from tests.collaboration.contract import assert_model, operation_count, schema_gaps

from .support import offer_pair


def test_every_offer_operation_documents_a_response_schema():
    assert operation_count(router) == 13
    assert schema_gaps(router) == []


async def test_offer_responses_match_their_models(make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=2000)
    one = Envelope[OfferView]
    created = await p.fc.post("/offers", {
        "contributorUserId": p.k.id, "title": "Build the payments webhook",
        "description": "Implement and test the Razorpay webhook handler.",
        "deliverables": ["Handler with tests"], "amountBerry": 300,
        "dueDate": "2099-01-01T00:00:00.000Z", "message": "Hi"}, idempotent=True)
    assert created.status_code == 201, created.text
    assert_model(one, created.json())
    oid = created.json()["data"]["id"]
    countered = await p.kc.post(f"/offers/{oid}/respond", {
        "action": "counter", "expectedRound": 1, "amountBerry": 350, "message": "More tests"})
    assert_model(one, countered.json())
    accepted = await p.fc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 2})
    assert accepted.json()["data"]["status"] == "funded"
    assert_model(one, accepted.json())
    submitted = await p.kc.post(f"/offers/{oid}/submit", {
        "note": "Merged", "link": "https://github.com/x/y/pull/1"})
    assert_model(one, submitted.json())
    disputed = await p.fc.post(f"/offers/{oid}/dispute", {"reason": "Tests are missing."})
    assert_model(one, disputed.json())
    for client in (p.fc, p.kc):
        listed = await client.get("/offers")
        assert listed.status_code == 200
        assert_model(Envelope[list[OfferView]], listed.json())
        assert_model(one, (await client.get(f"/offers/{oid}")).json())

    pending = await p.funded(200)
    cancelled = await p.fc.post(f"/offers/{pending}/cancel", {"reason": "Not needed"})
    assert cancelled.json()["data"]["claimDeadline"] is not None
    assert_model(one, cancelled.json())
    assert_model(one, (await p.kc.post(f"/offers/{pending}/accept-cancellation", {})).json())
    agreed = await p.create(5000)
    unfunded = await p.kc.post(f"/offers/{agreed}/respond", {"action": "accept", "expectedRound": 1})
    assert unfunded.json()["data"]["status"] == "agreed"
    assert_model(one, unfunded.json())
    await p.topup(5000)
    assert_model(one, (await p.fc.post(f"/offers/{agreed}/fund", {})).json())
    done = await p.submitted(100)
    assert_model(one, (await p.fc.post(f"/offers/{done}/complete", {})).json())
    open_offer = await p.create(50)
    assert_model(one, (await p.fc.post(f"/offers/{open_offer}/withdraw", {})).json())
    declined = await p.create(60)
    assert_model(one, (await p.kc.post(f"/offers/{declined}/respond", {
        "action": "reject", "expectedRound": 1})).json())

    summary = await p.kc.get("/offers/summary")
    assert_model(Envelope[OfferSummaryView], summary.json())
    eligible = await p.fc.get("/offers/eligible-contributors")
    assert [e["userId"] for e in eligible.json()["data"]] == [p.k.id]
    assert_model(Envelope[list[EligibleContributorView]], eligible.json())
