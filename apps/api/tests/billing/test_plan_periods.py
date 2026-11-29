"""Founder plan: the per-period allowance is per PAID period (renewing early never loses
requests), the benefits list only names real plan differences, and giving a request back is
idempotent for any interview id."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from bson import ObjectId

from cofoundry_api.core.errors import AppError
from tests.admin._schema import documented
from tests.conftest import FakeClock
from tests.payments.test_berry import founder_client, pay


async def subscribe(client, c):
    r = await client.post("/billing/subscription/checkout", {}, idempotent=True)
    assert r.status_code == 201
    r, _ = await pay(client, c, r.json()["data"])
    assert r.json()["data"]["status"] == "paid"


async def plan(client) -> dict:
    r = await client.get("/billing/plan")
    assert r.status_code == 200
    return r.json()["data"]


async def charge(c, user, n=1) -> list[str]:
    out = []
    for _ in range(n):
        out.append(await c.billing.consume_interview_request(user.id, str(ObjectId())))
    return out


async def test_renewing_early_with_a_cap_gives_the_next_period_its_own_requests(
        make_app, api_client_factory, create_user, settings_factory):
    clock = FakeClock()
    client, c, user, _ = await founder_client(
        make_app, api_client_factory, create_user, now=clock,
        settings=settings_factory(SUBSCRIPTION_INTERVIEW_QUOTA="2"))
    assert await charge(c, user, 3) == ["free"] * 3
    await subscribe(client, c)
    assert await charge(c, user, 2) == ["subscription"] * 2
    p = await plan(client)
    assert p["remainingRequests"] == 0 and p["blockedReason"] == "period_quota_used"
    assert p["periodResetsAt"] is None  # the plan ends before another period begins
    with pytest.raises(AppError) as err:
        await charge(c, user)
    assert err.value.status == 402 and "included in this period" in err.value.message
    assert "Subscribe" not in err.value.message  # an active subscriber is not told to subscribe
    first_end = p["subscription"]["currentPeriodEnd"]

    clock.advance(days=10)
    await client.login("f@example.test")
    await subscribe(client, c)  # renewal while active: one more period after the current end
    p = await plan(client)
    assert p["subscription"]["currentPeriodEnd"] > first_end
    assert p["periodResetsAt"] == first_end  # the paid period starts when the current one ends
    with pytest.raises(AppError) as err:
        await charge(c, user)  # this period's requests are used up
    assert "More become available on" in err.value.message

    clock.advance(days=21)  # day 31: inside the second paid period
    await client.login("f@example.test")
    p = await plan(client)
    assert p["periodUsed"] == 0 and p["remainingRequests"] == 2 and p["canRequestInterview"]
    assert await charge(c, user, 2) == ["subscription"] * 2
    assert (await plan(client))["remainingRequests"] == 0
    clock.advance(days=30)  # day 61: the plan ended
    await client.login("f@example.test")
    p = await plan(client)
    assert p["plan"] == "free" and p["blockedReason"] == "subscription_required"


async def test_unlimited_plan_counts_per_period_and_renewal_extends(make_app, api_client_factory,
                                                                   create_user):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    await charge(c, user, 3)
    await subscribe(client, c)
    assert await charge(c, user, 5) == ["subscription"] * 5
    p = await plan(client)
    assert p["remainingRequests"] is None and p["periodQuota"] is None and p["periodUsed"] == 5
    clock.advance(days=20)
    await client.login("f@example.test")
    await subscribe(client, c)
    clock.advance(days=15)  # day 35: second period
    await client.login("f@example.test")
    p = await plan(client)
    assert p["plan"] == "subscribed" and p["periodUsed"] == 0 and p["canRequestInterview"]
    assert await charge(c, user) == ["subscription"]


async def test_legacy_plan_documents_count_from_the_activation(make_app, api_client_factory,
                                                               create_user, settings_factory):
    """Plans written before per-period counting have no ``periodWindowStart``."""
    clock = FakeClock()
    client, c, user, _ = await founder_client(
        make_app, api_client_factory, create_user, now=clock,
        settings=settings_factory(SUBSCRIPTION_INTERVIEW_QUOTA="2"))
    start = clock() - timedelta(days=10)
    await c.mongo.db["founder_plans"].insert_one({
        "_id": ObjectId(user.id), "freeUsed": 3, "periodUsed": 2, "appliedOrderIds": [],
        "subscription": {"periodStart": start, "periodEnd": start + timedelta(days=60), "lastOrderId": None},
        "createdAt": start, "updatedAt": start})
    assert (await plan(client))["remainingRequests"] == 0  # same period: the 2 used still count
    with pytest.raises(AppError):
        await charge(c, user)
    clock.advance(days=21)  # day 31 of the subscription: the next period
    await client.login("f@example.test")
    assert (await plan(client))["remainingRequests"] == 2
    assert await charge(c, user) == ["subscription"]


def test_benefits_only_name_real_plan_differences(settings_factory):
    from cofoundry_api.billing.service import BillingService

    def benefits(**env):
        svc = object.__new__(BillingService)  # benefits() only reads the plan configuration
        svc.config = settings_factory(**env).plan
        return svc.benefits()

    default = benefits()
    assert default == ["Unlimited interview requests after your 3 free requests",
                       "30 days of access per payment, renewed manually (no automatic charges)"]
    capped = benefits(SUBSCRIPTION_INTERVIEW_QUOTA="5", SUBSCRIPTION_PERIOD_DAYS="14",
                      FREE_INTERVIEW_QUOTA="1")
    assert capped == ["5 interview requests every 14 days after your 1 free request",
                      "14 days of access per payment, renewed manually (no automatic charges)"]
    text = " ".join(default + capped).lower()
    assert "priority" not in text and "support" not in text and "review" not in text


async def test_plan_route_benefits_follow_the_configuration(make_app, api_client_factory, create_user,
                                                            settings_factory):
    client, c, *_ = await founder_client(make_app, api_client_factory, create_user,
                                         settings=settings_factory(SUBSCRIPTION_INTERVIEW_QUOTA="4"))
    p = await plan(client)
    assert p["benefits"][0] == "4 interview requests every 30 days after your 3 free requests"
    assert len(p["benefits"]) == 2


# ---------------------------------------------------------------- returning requests (C3)
async def test_release_is_idempotent_for_any_interview_id(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    iid = str(ObjectId())
    assert await c.billing.consume_interview_request(user.id, iid) == "free"
    assert (await plan(client))["freeRemaining"] == 2
    assert await c.billing.release_interview_request(iid) is True
    assert await c.billing.release_interview_request(iid) is False  # never twice
    assert await c.billing.release_interview_request(str(ObjectId())) is False  # never charged
    assert (await plan(client))["freeRemaining"] == 3
    returned = [e for e in await c.audit.list_for_target("interview", iid)
                if e.action == "billing.interview_request_returned"]
    assert len(returned) == 1 and returned[0].metadata["source"] == "free"
    # Charging the same interview again after a release is a new charge.
    assert await c.billing.consume_interview_request(user.id, iid) == "free"


async def test_concurrent_releases_return_one_request(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    ids = [str(ObjectId()) for _ in range(2)]
    for i in ids:
        await c.billing.consume_interview_request(user.id, i)
    results = await asyncio.gather(*(c.billing.release_interview_request(ids[0]) for _ in range(5)),
                                   return_exceptions=True)
    assert sum(1 for r in results if r is True) == 1
    assert all(r in (True, False) for r in results)
    assert (await plan(client))["freeRemaining"] == 2  # 3 - 2 charged + 1 returned


async def test_release_inside_a_caller_transaction(make_app, api_client_factory, create_user):
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user)
    iid = str(ObjectId())
    await c.billing.consume_interview_request(user.id, iid)
    assert await c.tx.run(lambda tx: c.billing.release_interview_request(iid, tx)) is True
    assert await c.tx.run(lambda tx: c.billing.release_interview_request(iid, tx)) is False
    assert (await plan(client))["freeRemaining"] == 3


async def test_release_of_a_request_from_an_ended_period_does_not_inflate_the_current_one(
        make_app, api_client_factory, create_user, settings_factory):
    clock = FakeClock()
    client, c, user, _ = await founder_client(
        make_app, api_client_factory, create_user, now=clock,
        settings=settings_factory(SUBSCRIPTION_INTERVIEW_QUOTA="2"))
    await charge(c, user, 3)
    await subscribe(client, c)
    old = str(ObjectId())
    assert await c.billing.consume_interview_request(user.id, old) == "subscription"
    clock.advance(days=5)
    await client.login("f@example.test")
    await subscribe(client, c)  # second period from day 30
    clock.advance(days=26)  # day 31
    assert await charge(c, user, 2) == ["subscription"] * 2
    assert await c.billing.release_interview_request(old) is True  # the row goes
    await client.login("f@example.test")
    p = await plan(client)
    assert p["periodUsed"] == 2 and p["remainingRequests"] == 0  # not 3 requests this period


async def test_concurrent_admin_grants_are_both_applied(make_app, api_client_factory, create_user):
    clock = FakeClock()
    client, c, user, _ = await founder_client(make_app, api_client_factory, create_user, now=clock)
    admin_id = str(ObjectId())
    results = await asyncio.gather(
        c.billing.grant_days(founder_id=user.id, days=10, grant_id=str(ObjectId()), admin_id=admin_id,
                             reason="goodwill"),
        c.billing.grant_days(founder_id=user.id, days=5, grant_id=str(ObjectId()), admin_id=admin_id,
                             reason="goodwill"))
    assert [applied for _, applied in results] == [True, True]
    p = await c.billing.plan(user.id)
    assert p.plan == "subscribed" and p.subscription.days_left == 15


@pytest.mark.parametrize(("mode", "enabled"), [("mock", True), ("disabled", False)])
async def test_the_plan_says_whether_this_server_can_take_the_payment(
        make_app, api_client_factory, create_user, settings_factory, mode, enabled):
    """``paymentsEnabled`` (same value as GET /wallet): with RAZORPAY_MODE=disabled the plan
    cannot be bought (checkout 503), while the free allowance keeps working."""
    client, c, user, app = await founder_client(
        make_app, api_client_factory, create_user, settings=settings_factory(RAZORPAY_MODE=mode))
    p = documented(app, await client.get("/billing/plan"))
    assert p["paymentsEnabled"] is enabled
    assert (await client.get("/wallet")).json()["data"]["paymentsEnabled"] is enabled
    assert p["canRequestInterview"] is True and p["blockedReason"] is None
    r = await client.post("/billing/subscription/checkout", {}, idempotent=True)
    assert r.status_code == (201 if enabled else 503), r.text
    assert (await c.billing.admin_snapshot(user.id))["view"].payments_enabled is enabled
