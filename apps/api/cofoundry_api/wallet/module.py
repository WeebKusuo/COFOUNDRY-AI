"""Berry wallet: balances and transaction history (the ledger lives in ``ledger.py``).

Every history row names what it belongs to: ``referenceLabel`` is a short human reference
(the receipt number of a top-up, the offer title of an agreement, the scope of a trial sprint,
the payout destination of a withdrawal) and ``referencePath`` the app page for THIS viewer
(``/founder/wallet/receipts/{orderId}``, ``/{founder|candidate}/offers/{offerId}``,
``/{founder|candidate}/matches/{matchId}``), or null when there is no page.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Literal

from bson import ObjectId
from fastapi import APIRouter, Request

from ..core.deps import Ctr, CurrentUser
from ..core.models import ApiModel, Envelope, ListEnvelope, UtcDateTime, is_object_id
from ..core.pagination import CursorParam, LimitParam, PagePosition, encode_cursor, page_request
from ..core.respond import send_data, send_list
from .escrow import EscrowService
from .ledger import JournalEntry, Ledger, earnings_account, funds_account

router = APIRouter(tags=["wallet"])

BERRY_SYMBOL = "🍓"

KIND_LABELS = {
    "topup": "Berry added",
    "topup_refund": "Top-up refunded",
    "topup_refund_reversal": "Refund reversed",
    "escrow_hold": "Held for agreed work",
    "escrow_release": "Payment for work",
    "escrow_return": "Held Berry returned",
    "escrow_settle": "Dispute settled",
    "withdrawal": "Withdrawal",
    "withdrawal_settle": "Withdrawal paid out",
    "withdrawal_reversal": "Withdrawal returned",
    "adjustment": "Adjustment by CoFoundry",
}


def setup(container) -> None:
    container.ledger = Ledger(container.mongo, container.tx, now=container.now)
    container.escrow = EscrowService(container.mongo, container.ledger, container.tx,
                                     container.audit, now=container.now)

    async def integrity():
        report = await container.ledger.verify_integrity()
        return None if report["ok"] else report

    container.add_periodic("ledger_integrity", 3600, integrity)


class WalletView(ApiModel):
    currency: Literal["BERRY"] = "BERRY"
    symbol: str = BERRY_SYMBOL
    inr_per_berry: int = 1
    funds: int
    earnings: int
    available: int
    held: int
    incoming: int
    withdrawable: int
    withdrawals_enabled: bool
    payments_enabled: bool
    topup_min: int
    topup_max: int


class TransactionView(ApiModel):
    id: str
    kind: str
    label: str
    amount: int
    direction: Literal["in", "out", "internal"]
    reference_type: str
    reference_id: str
    created_at: UtcDateTime
    #: Receipt number / offer title / sprint scope / payout destination (null: none).
    reference_label: str | None = None
    #: App page for this viewer (null: no page, e.g. adjustments).
    reference_path: str | None = None


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _side(doc: dict[str, Any], user_id: str, founder_field: str, other_field: str) -> str | None:
    if str(doc.get(founder_field)) == user_id:
        return "founder"
    if str(doc.get(other_field)) == user_id:
        return "candidate"
    return None


async def references(c, user_id: str, entries: list[JournalEntry]) -> dict[tuple[str, str], tuple[str | None, str | None]]:
    """(referenceType, referenceId) → (label, path) for one page of history, one query per
    referenced collection. Only objects the viewer is a party to are described."""
    from ..payments.service import receipt_number  # payments is set up after the wallet

    wanted: dict[str, set[str]] = defaultdict(set)
    for e in entries:
        if is_object_id(e.reference_id):
            wanted[e.reference_type].add(e.reference_id)
    db = c.mongo.db
    out: dict[tuple[str, str], tuple[str | None, str | None]] = {}

    def oids(kind: str) -> list[ObjectId]:
        return [ObjectId(i) for i in wanted.get(kind, ())]

    if wanted.get("payment_order"):
        async for d in db["payment_orders"].find({"_id": {"$in": oids("payment_order")},
                                                  "userId": ObjectId(user_id)}, {"createdAt": 1}):
            oid = str(d["_id"])
            out[("payment_order", oid)] = (f"Receipt {receipt_number(oid, d['createdAt'])}",
                                           f"/founder/wallet/receipts/{oid}")
    if wanted.get("agreement"):
        async for d in db["offers"].find({"_id": {"$in": oids("agreement")}},
                                         {"title": 1, "founderUserId": 1, "contributorUserId": 1}):
            side = _side(d, user_id, "founderUserId", "contributorUserId")
            if side is not None:
                oid = str(d["_id"])
                out[("agreement", oid)] = (_clip(d.get("title") or "Agreement", 80),
                                           f"/{side}/offers/{oid}")
    if wanted.get("sprint"):
        async for d in db["trial_sprints"].find({"_id": {"$in": oids("sprint")}},
                                                {"terms.scope": 1, "matchId": 1, "founderUserId": 1,
                                                 "candidateUserId": 1}):
            side = _side(d, user_id, "founderUserId", "candidateUserId")
            if side is not None:
                scope = str((d.get("terms") or {}).get("scope") or "").strip()
                label = f"Trial sprint: {_clip(scope, 70)}" if scope else "Trial sprint"
                path = f"/{side}/matches/{d['matchId']}" if d.get("matchId") else None
                out[("sprint", str(d["_id"]))] = (label, path)
    if wanted.get("withdrawal"):
        rows = [d async for d in db["withdrawals"].find(
            {"_id": {"$in": oids("withdrawal")}, "userId": ObjectId(user_id)}, {"fundAccountId": 1})]
        accounts = {a["fundAccountId"]: a.get("display") async for a in db["payout_accounts"].find(
            {"userId": ObjectId(user_id), "fundAccountId": {"$in": [r.get("fundAccountId") for r in rows]}},
            {"fundAccountId": 1, "display": 1})}
        for r in rows:
            display = accounts.get(r.get("fundAccountId"))
            out[("withdrawal", str(r["_id"]))] = (f"To {display}" if display else None, None)
    return out


@router.get("/wallet", response_model=Envelope[WalletView])
async def wallet(request: Request, user: CurrentUser, c: Ctr):
    b = await c.ledger.balances([funds_account(user.id), earnings_account(user.id)])
    funds, earnings = b[funds_account(user.id)], b[earnings_account(user.id)]
    p = c.settings.payments
    return send_data(request, WalletView(
        funds=funds, earnings=earnings, available=funds + earnings,
        held=await c.escrow.held_by_payer(user.id),
        incoming=await c.escrow.incoming_for_payee(user.id),
        withdrawable=earnings if p.withdrawals_enabled else 0,
        withdrawals_enabled=p.withdrawals_enabled, payments_enabled=p.enabled,
        topup_min=p.topup_min, topup_max=p.topup_max,
    ))


@router.get("/wallet/transactions", response_model=ListEnvelope[TransactionView])
async def transactions(request: Request, user: CurrentUser, c: Ctr, cursor: CursorParam = None,
                       limit: LimitParam = None):
    page = page_request(cursor, limit)
    mine = [funds_account(user.id), earnings_account(user.id)]
    before = (page.after.created_at, page.after.id) if page.after else None
    rows = await c.ledger.history(mine, limit=page.limit + 1, before=before)
    refs = await references(c, user.id, rows[: page.limit])
    out = []
    for e in rows[: page.limit]:
        amount = sum(ln.amount for ln in e.lines if ln.account in mine)
        ref_label, ref_path = refs.get((e.reference_type, e.reference_id), (None, None))
        out.append(TransactionView(
            id=e.id, kind=e.kind, label=KIND_LABELS.get(e.kind, e.kind), amount=amount,
            direction="in" if amount > 0 else "out" if amount < 0 else "internal",
            reference_type=e.reference_type, reference_id=e.reference_id, created_at=e.created_at,
            reference_label=ref_label, reference_path=ref_path,
        ))
    nxt = encode_cursor(PagePosition(rows[page.limit - 1].created_at, rows[page.limit - 1].id)) \
        if len(rows) > page.limit else None
    return send_list(request, out, nxt)
