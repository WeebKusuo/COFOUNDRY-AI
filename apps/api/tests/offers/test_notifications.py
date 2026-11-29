"""L28: the person whose turn it is hears about it outside the Offers page (emails), and
``GET /offers/summary`` counts what waits for the viewer (navigation badge).

Emails carry only titles, amounts, dates and a link — never messages, descriptions, notes,
reasons or the other person's name."""

from __future__ import annotations

from .support import add_match, offer_pair

SECRET = "PRIVATE-TEXT-7f3a"


def kinds(mails) -> list[str]:
    return [m.kind for m in mails]


async def test_each_step_emails_the_person_who_acts_next(make_app, api_client_factory,
                                                         create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.create(400, message=f"Hello {SECRET}",
                         description=f"Implement the webhook handler. {SECRET}")
    created = p.emails_to(p.k)
    assert kinds(created) == ["offer_created"]
    assert "400 Berry" in created[0].text and "Build the payments webhook" in created[0].text
    assert f"/candidate/offers/{oid}" in created[0].text
    r = await p.kc.post(f"/offers/{oid}/respond", {"action": "counter", "expectedRound": 1,
                                                   "amountBerry": 600, "message": SECRET})
    assert r.status_code == 200
    assert kinds(p.emails_to(p.f)) == ["offer_countered"]
    assert "600 Berry" in p.emails_to(p.f)[0].text
    assert f"/founder/offers/{oid}" in p.emails_to(p.f)[0].text
    await p.fc.post(f"/offers/{oid}/respond", {"action": "accept", "expectedRound": 2})
    assert kinds(p.emails_to(p.k)) == ["offer_created", "offer_agreed"]
    assert "you can start" in p.emails_to(p.k)[-1].text
    await p.kc.post(f"/offers/{oid}/submit", {"note": f"Delivered {SECRET}"})
    assert kinds(p.emails_to(p.f)) == ["offer_countered", "offer_submitted"]
    await p.fc.post(f"/offers/{oid}/complete", {})
    assert kinds(p.emails_to(p.k))[-1] == "offer_paid"
    for m in p.c.email.sent:
        assert SECRET not in m.text and SECRET not in m.subject
        assert "Rohan" not in m.text.replace("Hi Rohan,", "")  # never the other person's name
        assert "Dev" not in m.text.replace("Hi Dev,", "")
        assert "token" not in m.text.lower()


async def test_cancellation_and_claim_window_emails(make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.funded(300)
    p.c.email.sent.clear()
    await p.fc.post(f"/offers/{oid}/cancel", {"reason": SECRET})
    [pending] = p.emails_to(p.k)
    assert pending.kind == "offer_cancellation_pending" and "claim payment" in pending.text
    assert SECRET not in pending.text
    await p.kc.post(f"/offers/{oid}/accept-cancellation", {})
    assert kinds(p.emails_to(p.f)) == ["offer_cancellation_closed"]
    assert "back in your wallet" in p.emails_to(p.f)[0].text


async def test_a_reminder_goes_out_once_24_hours_before_an_offer_expires(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.create(300)
    p.c.email.sent.clear()
    p.clock.advance(days=5, hours=23)
    await p.c.offers.sweep()
    assert p.c.email.sent == []  # more than 24 hours left
    p.clock.advance(hours=2)
    out = await p.c.offers.sweep()
    assert out.get("expiryReminders") == 1
    assert kinds(p.emails_to(p.k)) == ["offer_expiring"]
    await p.c.offers.sweep()
    assert len(p.c.email.sent) == 1  # once per round
    # A counter starts a new round: the founder is reminded about that one in time.
    await p.relogin()
    await p.kc.post(f"/offers/{oid}/respond", {"action": "counter", "expectedRound": 1,
                                               "amountBerry": 350})
    p.clock.advance(days=6, hours=1)
    await p.c.offers.sweep()
    assert kinds(p.emails_to(p.f))[-1] == "offer_expiring"


async def test_suspended_and_unverified_accounts_get_no_offer_email(
        make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    pilot = await create_user("pilot@example.test", ["candidate"], container_override=p.c,
                              account_mode="pilot")  # sign-up address never verified
    await add_match(p.c, p.f, pilot)
    r = await p.fc.post("/offers", {"contributorUserId": pilot.id, "title": "Small fix",
                                    "description": "Fix the retry bug in the worker.",
                                    "deliverables": ["Patch"], "amountBerry": 50},
                        idempotent=True)
    assert r.status_code == 201, r.text
    assert p.emails_to(pilot) == []
    oid = await p.create(100)
    await p.c.identity.suspend_user(p.k.id)
    p.c.email.sent.clear()
    await p.fc.post(f"/offers/{oid}/withdraw", {})
    assert p.emails_to(p.k) == []


async def test_summary_counts_what_waits_for_the_viewer(make_app, api_client_factory,
                                                        create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=1000)

    async def summary(client):
        r = await client.get("/offers/summary")
        assert r.status_code == 200, r.text
        return r.json()["data"]

    zero = {"yourTurn": 0, "expiringSoon": 0, "awaitingFunding": 0, "awaitingReview": 0,
            "inProgress": 0, "cancellationPending": 0, "actionRequired": 0}
    assert await summary(p.fc) == zero and await summary(p.kc) == zero
    waiting = await p.create(100)
    assert (await summary(p.kc))["yourTurn"] == 1 and (await summary(p.fc))["yourTurn"] == 0
    await p.kc.post(f"/offers/{waiting}/respond", {"action": "counter", "expectedRound": 1,
                                                   "amountBerry": 150})
    assert (await summary(p.fc))["yourTurn"] == 1 and (await summary(p.kc))["yourTurn"] == 0
    unfunded = await p.create(5000)
    await p.kc.post(f"/offers/{unfunded}/respond", {"action": "accept", "expectedRound": 1})
    await p.funded(200)
    pending = await p.funded(300)
    await p.fc.post(f"/offers/{pending}/cancel", {})
    await p.submitted(100)
    f = await summary(p.fc)
    k = await summary(p.kc)
    assert f == {**zero, "yourTurn": 1, "awaitingFunding": 1, "awaitingReview": 1,
                 "actionRequired": 3}
    assert k == {**zero, "inProgress": 1, "cancellationPending": 1, "actionRequired": 1}
    # The founder's counter expires within the day: still their turn, and expiring soon.
    p.clock.advance(days=6, hours=1)
    await p.relogin()
    assert (await summary(p.fc))["expiringSoon"] == 1
    p.clock.advance(hours=23)
    await p.relogin()
    f = await summary(p.fc)
    assert f["yourTurn"] == 0 and f["expiringSoon"] == 0  # expired offers never count
