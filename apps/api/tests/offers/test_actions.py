"""L29: offer views tell the viewer what they may do (``allowedActions``) and whether they can
still counter (``canCounter``: false at the 12-round limit), so the UI never shows an action the
server refuses."""

from __future__ import annotations

from cofoundry_api.offers.service import MAX_ROUNDS

from .support import offer_pair


async def test_counter_disappears_at_the_round_limit(make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.create(100)
    v = await p.view(p.kc, oid)
    assert v["maxRounds"] == MAX_ROUNDS == 12
    assert v["canCounter"] is True and v["allowedActions"] == ["accept", "reject", "counter"]
    clients = [p.kc, p.fc]
    for rnd in range(1, MAX_ROUNDS):
        who = clients[(rnd - 1) % 2]
        r = await who.post(f"/offers/{oid}/respond", {"action": "counter", "expectedRound": rnd,
                                                      "amountBerry": 100 + rnd})
        assert r.status_code == 200, r.text
    # 12 rounds: it is the founder's turn and only accept or decline remain.
    f = await p.view(p.fc, oid)
    assert f["round"] == MAX_ROUNDS and f["yourTurn"] is True
    assert f["canCounter"] is False
    assert f["allowedActions"] == ["accept", "reject", "withdraw"]
    k = await p.view(p.kc, oid)
    assert k["canCounter"] is False and k["allowedActions"] == []
    refused = await p.fc.post(f"/offers/{oid}/respond", {
        "action": "counter", "expectedRound": MAX_ROUNDS, "amountBerry": 500})
    assert refused.status_code == 409
    ok = await p.fc.post(f"/offers/{oid}/respond", {"action": "accept",
                                                    "expectedRound": MAX_ROUNDS})
    assert ok.status_code == 200 and ok.json()["data"]["status"] == "funded"


async def test_allowed_actions_follow_the_state_machine(make_app, api_client_factory,
                                                        create_user):
    p = await offer_pair(make_app, api_client_factory, create_user, berry=1000)

    async def actions(oid: str) -> tuple[list[str], list[str]]:
        return ((await p.view(p.fc, oid))["allowedActions"],
                (await p.view(p.kc, oid))["allowedActions"])

    negotiating = await p.create(100)
    assert await actions(negotiating) == (["withdraw"], ["accept", "reject", "counter"])
    agreed = await p.create(5000)
    await p.kc.post(f"/offers/{agreed}/respond", {"action": "accept", "expectedRound": 1})
    assert await actions(agreed) == (["fund", "cancel"], ["cancel"])
    funded = await p.funded(200)
    assert await actions(funded) == (["cancel"], ["submit", "cancel", "dispute"])
    submitted = await p.submitted(100)
    assert await actions(submitted) == (["complete", "dispute"], ["dispute"])
    await p.fc.post(f"/offers/{submitted}/complete", {})
    assert await actions(submitted) == ([], [])
    # Withdraw needs no extra click on the server, so the view is what the UI must confirm.
    assert (await p.fc.post(f"/offers/{negotiating}/withdraw", {})).status_code == 200
    assert await actions(negotiating) == ([], [])
    # An offer past its answer deadline offers nothing, even before the sweep closes it.
    late = await p.create(50)
    p.clock.advance(days=7)
    await p.relogin()
    assert await actions(late) == ([], [])
    assert (await p.kc.post(f"/offers/{late}/respond", {"action": "accept",
                                                        "expectedRound": 1})).status_code == 409


async def test_administrators_see_no_party_actions(make_app, api_client_factory, create_user):
    p = await offer_pair(make_app, api_client_factory, create_user)
    oid = await p.submitted(100)
    admin = await create_user("root@example.test", ["admin"], container_override=p.c)
    v = await p.c.offers.view(await p.doc(oid), admin.id, as_admin=True)
    assert v.my_role == "admin" and v.allowed_actions == [] and v.can_counter is False
