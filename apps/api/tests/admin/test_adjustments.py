"""POST /admin/wallet/adjustments: capped per adjustment (ADMIN_ADJUSTMENT_MAX_BERRY), audited at
warning level in the posting transaction, and announced to the person whose wallet changed."""

from __future__ import annotations

import uuid

from cofoundry_api.wallet.ledger import SYSTEM_ADJUSTMENTS, funds_account

from ._schema import documented

REASON = "Goodwill credit for the outage"


def _notices(c, email: str):
    return [m for m in c.email.sent if m.to == email and m.kind == "wallet_adjustment"]


async def test_adjustments_are_capped_audited_and_announced(make_app, settings_factory,
                                                           create_user, admin_of, audit_levels):
    app, c = make_app(settings=settings_factory(ADMIN_ADJUSTMENT_MAX_BERRY="500"))
    admin, root = await admin_of(app, c)
    target = await create_user("f@example.test", ["founder"], container_override=c)

    # One administrator alone cannot mint more than the cap, in either direction.
    for amount in (501, -501, 1_000_000):
        r = await root.post("/admin/wallet/adjustments",
                            {"userId": target.id, "amountBerry": amount, "reason": REASON},
                            idempotent=True)
        assert r.status_code == 422, r.text
        assert "500" in r.json()["error"]["fieldErrors"]["body.amountBerry"][0]
    assert await c.ledger.balance(funds_account(target.id)) == 0
    assert _notices(c, "f@example.test") == []

    key = str(uuid.uuid4())
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": target.id, "amountBerry": 500, "reason": REASON}, idempotent=key)
    assert r.status_code == 201, r.text
    data = documented(app, r)
    assert data["amountBerry"] == 500 and data["entryId"]
    assert await c.ledger.balance(funds_account(target.id)) == 500
    assert await c.ledger.balance(SYSTEM_ADJUSTMENTS) == -500
    [notice] = _notices(c, "f@example.test")
    assert "added 500 Berry" in notice.text and REASON not in notice.text
    assert "Adjustment by CoFoundry" in notice.text

    # A retried request replays: no second posting and no second email.
    again = await root.post("/admin/wallet/adjustments",
                            {"userId": target.id, "amountBerry": 500, "reason": REASON},
                            idempotent=key)
    assert again.status_code == 201 and again.json()["data"]["entryId"] == data["entryId"]
    assert await c.ledger.balance(funds_account(target.id)) == 500
    assert len(_notices(c, "f@example.test")) == 1

    r = await root.post("/admin/wallet/adjustments",
                        {"userId": target.id, "amountBerry": -200, "reason": "Duplicate credit"},
                        idempotent=True)
    assert r.status_code == 201, r.text
    assert "removed 200 Berry" in _notices(c, "f@example.test")[-1].text

    events = [e for e in await c.audit.list_for_target("user", target.id)
              if e.action == "admin.wallet_adjusted"]
    assert [e.metadata["amount"] for e in events] == [500, -200]
    assert all(e.actor_id == admin.id and e.metadata["entryId"] for e in events)
    assert all(REASON not in str(e.metadata) for e in events)
    assert [lv for a, lv in audit_levels if a == "admin.wallet_adjusted"] == ["warning", "warning"]

    # The cap is shown where adjustments are made (the payments page).
    rec = documented(app, await root.get("/admin/payments/reconciliation"))
    assert rec["adjustmentMaxBerry"] == 500 and rec["ledger"]["ok"] is True


async def test_failed_adjustments_leave_no_trace(make_app, create_user, admin_of):
    app, c = make_app()  # default cap: 10,000 Berry
    admin, root = await admin_of(app, c)
    target = await create_user("f@example.test", ["founder"], container_override=c)
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": target.id, "amountBerry": 10_001, "reason": REASON},
                        idempotent=True)
    assert r.status_code == 422
    # Cannot push a balance negative: nothing is posted, audited or announced.
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": target.id, "amountBerry": -10, "reason": REASON},
                        idempotent=True)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_BALANCE"
    assert not [e for e in await c.audit.list_for_target("user", target.id)
                if e.action == "admin.wallet_adjusted"]
    assert _notices(c, "f@example.test") == []
    # Never your own wallet; never an unknown user.
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": admin.id, "amountBerry": 10, "reason": REASON}, idempotent=True)
    assert r.status_code == 403
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": "a" * 24, "amountBerry": 10, "reason": REASON}, idempotent=True)
    assert r.status_code == 404
    r = await root.post("/admin/wallet/adjustments",
                        {"userId": target.id, "amountBerry": 10_000, "reason": REASON},
                        idempotent=True)
    assert r.status_code == 201


async def test_one_administrator_cannot_keep_minting_berry(make_app, settings_factory,
                                                           create_user, admin_of):
    """Audit L70: the per-adjustment cap alone let one administrator post 10,000 Berry again and
    again (fresh Idempotency-Keys). A rolling 24-hour total per administrator now bounds it, and
    the reconciliation summary shows every recent adjustment."""
    from tests.conftest import FakeClock

    clock = FakeClock()
    app, c = make_app(settings=settings_factory(ADMIN_ADJUSTMENT_MAX_BERRY="500",
                                                ADMIN_ADJUSTMENT_DAILY_MAX_BERRY="1200"),
                      now=clock)
    admin, root = await admin_of(app, c)
    other, root2 = await admin_of(app, c, email="root2@example.test")
    target = await create_user("f@example.test", ["founder"], container_override=c)

    async def adjust(client, amount: int):
        return await client.post("/admin/wallet/adjustments",
                                 {"userId": target.id, "amountBerry": amount, "reason": REASON},
                                 idempotent=True)

    assert (await adjust(root, 500)).status_code == 201
    assert (await adjust(root, -300)).status_code == 201  # debits count too (800 so far)
    r = await adjust(root, 500)
    assert r.status_code == 409 and "800 Berry in the last 24 hours" in r.json()["error"]["message"]
    assert (await adjust(root, 400)).status_code == 201  # exactly 1200
    assert (await adjust(root, 1)).status_code == 409
    assert await c.ledger.balance(funds_account(target.id)) == 600
    assert (await adjust(root2, 500)).status_code == 201  # another administrator's own budget

    rec = documented(app, await root.get("/admin/payments/reconciliation"))
    assert rec["adjustments"] == {"lastDay": {"count": 4, "berry": 1700},
                                  "lastWeek": {"count": 4, "berry": 1700},
                                  "dailyMaxBerry": 1200}
    assert rec["ledger"]["ok"] is True

    clock.advance(hours=25)  # the window rolls on
    await root.login("root@example.test")
    assert (await adjust(root, 500)).status_code == 201
    rec = documented(app, await root.get("/admin/payments/reconciliation"))
    assert rec["adjustments"]["lastDay"] == {"count": 1, "berry": 500}
    assert rec["adjustments"]["lastWeek"] == {"count": 5, "berry": 2200}
    assert other.id != admin.id


def test_the_daily_cap_cannot_be_below_one_adjustment(settings_factory):
    import pytest

    from cofoundry_api.config import ConfigError

    with pytest.raises(ConfigError) as err:
        settings_factory(ADMIN_ADJUSTMENT_MAX_BERRY="5000", ADMIN_ADJUSTMENT_DAILY_MAX_BERRY="100")
    assert any("ADMIN_ADJUSTMENT_DAILY_MAX_BERRY" in p for p in err.value.problems)
