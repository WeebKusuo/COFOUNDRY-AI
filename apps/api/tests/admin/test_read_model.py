"""The admin routers stay thin (L5): collection reads and view assembly live in the read model
(``cofoundry_api/admin/queries.py``), so persistence details never leak into HTTP code — in
``admin/module.py`` and in ``admin/billing.py`` alike. The read model itself reads through the
owning services' methods, never through their collection handles."""

from __future__ import annotations

import inspect
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest

from cofoundry_api.admin import billing, module, queries
from cofoundry_api.core.models import utcnow

ROUTERS = [module, billing]

RAW_ACCESS = [
    (r"\.mongo\b", "the database handle"),
    (r"\.db\[", "a collection by name"),
    (r"\.col\b", "a service's collection"),
    (r"\.orders\b", "the payment orders collection"),
    (r"\bfind(_one)?\(", "a MongoDB query"),
    (r"\baggregate\(", "a MongoDB aggregation"),
    (r"\bObjectId\(", "an ObjectId (document ids are a persistence detail)"),
    # a collection name as a string (``list_extra_payment_orders`` is a service method)
    (r"[\"'](?:berry_escrows|payment_orders|withdrawals|payout_accounts|offers)[\"']",
     "a collection name"),
]


@pytest.mark.parametrize("router", ROUTERS, ids=lambda m: m.__name__)
def test_the_admin_routers_have_no_persistence_code(router):
    source = inspect.getsource(router)
    found = [f"{why}: {m.group(0)!r}" for pattern, why in RAW_ACCESS
             for m in re.finditer(pattern, source)]
    assert not found, found


@pytest.mark.parametrize("router", ROUTERS, ids=lambda m: m.__name__)
def test_the_routers_build_no_views_themselves(router):
    # View models are defined (and assembled) in the read model only. (Pydantic registers the
    # parametrized ``Envelope[...]`` documentation models in the module that creates them.)
    own = [name for name, obj in vars(router).items()
           if inspect.isclass(obj) and obj.__module__ == router.__name__
           and not name.endswith("Body") and "[" not in name]
    assert own == [], own
    assembled = [name for name, obj in vars(router).items()
                 if inspect.isfunction(obj) and name.endswith("_view")]
    assert assembled == [], assembled


def test_the_read_model_uses_service_methods_not_collection_handles():
    source = inspect.getsource(queries)
    found = [f"{why}: {m.group(0)!r}" for pattern, why in RAW_ACCESS
             for m in re.finditer(pattern, source)]
    assert not found, found
    assert not re.search(r"\.(col|orders|withdrawals|accounts|usage)\.find", source)


def _sprint(status: str, timeline: list[tuple[str, str]], **fields):
    at = utcnow()
    return SimpleNamespace(
        status=status, cancelled_at=fields.get("cancelled_at", at),
        timeline=[SimpleNamespace(at=at, event=e, actor=a) for e, a in timeline],
    )


def test_ended_by_finds_the_ending_event_even_when_timestamps_are_equal():
    # Every event of one request (and of a frozen test clock) carries the same timestamp.
    s = _sprint("cancelled", [
        ("Proposal drafted (version 1)", "founder"), ("Work submitted", "candidate"),
        ("Cancelled (participant cancelled)", "candidate"),
        ("2000 Berry stays held in escrow while CoFoundry reviews this sprint", "system"),
        ("CoFoundry settled the held Berry: 1500 to the contributor, 500 back to the founder",
         "moderator"),
    ])
    assert queries.ended_by(s) == "candidate"
    timeout = _sprint("cancelled", [("Work submitted", "candidate"),
                                    ("Cancelled (review timeout)", "system"),
                                    ("2000 Berry released to the contributor", "system")])
    assert queries.ended_by(timeout) == "system"
    rejected = _sprint("rejected", [("Version 1 sent", "candidate"),
                                    ("Proposal rejected", "founder")])
    assert queries.ended_by(rejected) == "founder"
    assert queries.ended_by(_sprint("completed", [("Trial completed", "system")])) == "system"
    assert queries.ended_by(_sprint("active", [("Work started", "system")])) is None
    later = utcnow() + timedelta(days=1)
    assert queries.ended_by(_sprint("cancelled", [("Something else", "founder")],
                                    cancelled_at=later)) is None
