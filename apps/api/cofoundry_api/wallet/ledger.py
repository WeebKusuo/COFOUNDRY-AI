"""Berry (🍓) double-entry ledger.

1 Berry represents ₹1 INR. Berry is an INTERNAL accounting unit: it is not automatically a
withdrawable or transferable cash balance (withdrawals are off until settlement rules are
final — ``BERRY_WITHDRAWALS_ENABLED``).

Design
------
* Every movement is ONE journal entry whose lines sum to zero (double entry). Balances are
  never edited directly: ``berry_accounts.balance`` is a materialised sum of journal lines,
  updated in the SAME MongoDB transaction as the journal insert.
* Debits use a conditional ``$inc`` (``balance >= amount``) so a user balance can never go
  negative, even under concurrent requests: two transactions touching one account
  write-conflict, one retries and re-evaluates the condition.
* Every entry has a unique ``key`` (idempotency): posting the same key twice returns the first
  entry and moves nothing — duplicate webhooks/confirmations can never double-credit.
* ``verify_integrity`` recomputes every balance from the journal (reconciliation).

Accounts (``_id`` is the account key):

  ``user:<id>:funds``     Berry bought with money (spendable on offers/sprints; refundable)
  ``user:<id>:earnings``  Berry received for completed work (withdrawable only when enabled)
  ``escrow:<type>:<id>``  Berry held for one agreement or sprint
  ``system:gateway``      counterparty of top-ups and refunds (negative = money received)
  ``system:payouts``      counterparty of settled withdrawals
  ``system:payouts_pending`` withdrawals in flight
  ``system:adjustments``  audited administrative corrections
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import ApiModel, UtcDateTime, iso, utcnow
from ..db.mongo import Mongo
from ..db.transactions import TransactionRunner, Tx

log = get_logger("ledger")

ACCOUNTS = "berry_accounts"
JOURNAL = "berry_journal"

EntryKind = Literal[
    "topup",
    "topup_refund",
    "topup_refund_reversal",
    "escrow_hold",
    "escrow_release",
    "escrow_return",
    "escrow_settle",
    "withdrawal",
    "withdrawal_settle",
    "withdrawal_reversal",
    "adjustment",
]

SYSTEM_GATEWAY = "system:gateway"
SYSTEM_PAYOUTS = "system:payouts"
SYSTEM_PAYOUTS_PENDING = "system:payouts_pending"
SYSTEM_ADJUSTMENTS = "system:adjustments"
SYSTEM_ACCOUNTS = (SYSTEM_GATEWAY, SYSTEM_PAYOUTS, SYSTEM_PAYOUTS_PENDING, SYSTEM_ADJUSTMENTS)
MAX_ENTRY_BERRY = 10_000_000


def funds_account(user_id: str) -> str:
    return f"user:{user_id}:funds"


def earnings_account(user_id: str) -> str:
    return f"user:{user_id}:earnings"


def escrow_account(ref_type: str, ref_id: str) -> str:
    return f"escrow:{ref_type}:{ref_id}"


def _account_meta(key: str) -> dict[str, Any]:
    if key.startswith("user:"):
        _, uid, sub = key.split(":")
        return {"type": f"user_{sub}", "ownerUserId": ObjectId(uid), "allowNegative": False}
    if key.startswith("escrow:"):
        return {"type": "escrow", "ownerUserId": None, "allowNegative": False}
    if key in SYSTEM_ACCOUNTS:
        return {"type": "system", "ownerUserId": None, "allowNegative": True}
    raise ValueError(f"unknown ledger account {key!r}")


class JournalLine(ApiModel):
    account: str
    amount: int


class JournalEntry(ApiModel):
    id: str
    key: str
    kind: EntryKind
    lines: list[JournalLine]
    reference_type: str
    reference_id: str
    actor_user_id: str | None
    memo: str
    created_at: UtcDateTime


@dataclass(frozen=True)
class Posting:
    """A movement request; lines are (account key, signed Berry amount)."""

    key: str
    kind: EntryKind
    lines: tuple[tuple[str, int], ...]
    reference_type: str
    reference_id: str
    actor_user_id: str | None = None
    memo: str = ""


def _entry_from_doc(d: dict[str, Any]) -> JournalEntry:
    return JournalEntry(
        id=str(d["_id"]),
        key=d["key"],
        kind=d["kind"],
        lines=[JournalLine(account=ln["account"], amount=ln["amount"]) for ln in d["lines"]],
        reference_type=d["reference"]["type"],
        reference_id=d["reference"]["id"],
        actor_user_id=str(d["actorUserId"]) if d.get("actorUserId") else None,
        memo=d.get("memo", ""),
        created_at=d["createdAt"],
    )


class Ledger:
    def __init__(self, mongo: Mongo, tx: TransactionRunner, now=utcnow):
        self.mongo = mongo
        self.accounts = mongo.db[ACCOUNTS]
        self.journal = mongo.db[JOURNAL]
        self.runner = tx
        self._now = now

    @staticmethod
    def _validate(p: Posting) -> None:
        if not p.lines or len(p.lines) > 10:
            raise ValueError("a journal entry needs 1-10 lines")
        if sum(a for _, a in p.lines) != 0:
            raise ValueError("journal lines must sum to zero")
        for acct, amount in p.lines:
            if not isinstance(amount, int) or isinstance(amount, bool) or amount == 0:
                raise ValueError("line amounts must be non-zero integers")
            if abs(amount) > MAX_ENTRY_BERRY:
                raise ValueError("line amount too large")
            _account_meta(acct)
        if len({a for a, _ in p.lines}) != len(p.lines):
            raise ValueError("an account may appear once per entry")

    async def find_entry(self, key: str, tx: Tx | None = None) -> JournalEntry | None:
        d = await self.journal.find_one({"key": key}, **(tx.opt if tx else {}))
        return _entry_from_doc(d) if d else None

    async def post_in(self, tx: Tx, p: Posting) -> tuple[JournalEntry, bool]:
        """Posts inside an existing transaction. Returns (entry, created)."""
        self._validate(p)
        existing = await self.find_entry(p.key, tx)
        if existing is not None:
            return existing, False
        now = self._now()
        # Apply debits first so an insufficient balance fails before anything else is written.
        for acct, amount in sorted(p.lines, key=lambda ln: ln[1]):
            meta = _account_meta(acct)
            if amount < 0 and not meta["allowNegative"]:
                res = await self.accounts.update_one(
                    {"_id": acct, "balance": {"$gte": -amount}},
                    {"$inc": {"balance": amount}, "$set": {"updatedAt": now}},
                    **tx.opt,
                )
                if res.modified_count != 1:
                    raise AppError(
                        "INSUFFICIENT_BALANCE",
                        "Not enough Berry for this. Add Berry to your wallet and try again.",
                    )
            else:
                await self.accounts.update_one(
                    {"_id": acct},
                    {
                        "$inc": {"balance": amount},
                        "$set": {"updatedAt": now},
                        "$setOnInsert": {**meta, "createdAt": now},
                    },
                    upsert=True,
                    **tx.opt,
                )
        doc = {
            "_id": ObjectId(),
            "key": p.key,
            "kind": p.kind,
            "lines": [{"account": a, "amount": amt} for a, amt in p.lines],
            "accounts": [a for a, _ in p.lines],
            "reference": {"type": p.reference_type, "id": p.reference_id},
            "actorUserId": ObjectId(p.actor_user_id) if p.actor_user_id else None,
            "memo": p.memo[:200],
            "createdAt": now,
        }
        await self.journal.insert_one(doc, **tx.opt)
        return _entry_from_doc(doc), True

    async def post(self, p: Posting) -> tuple[JournalEntry, bool]:
        """Posts in its own transaction; idempotent on ``p.key``."""
        try:
            return await self.runner.run(lambda tx: self.post_in(tx, p))
        except DuplicateKeyError:
            # A concurrent request committed the same key first: the movement happened once.
            existing = await self.find_entry(p.key)
            if existing is None:
                raise
            return existing, False

    # ------------------------------------------------------------------ reads
    async def balance(self, account: str, tx: Tx | None = None) -> int:
        d = await self.accounts.find_one({"_id": account}, {"balance": 1}, **(tx.opt if tx else {}))
        return int(d["balance"]) if d else 0

    async def balances(self, accounts: list[str]) -> dict[str, int]:
        out = {a: 0 for a in accounts}
        async for d in self.accounts.find({"_id": {"$in": accounts}}, {"balance": 1}):
            out[d["_id"]] = int(d["balance"])
        return out

    async def history(
        self, accounts: list[str], *, limit: int, before: tuple[datetime, str] | None = None
    ) -> list[JournalEntry]:
        q: dict[str, Any] = {"accounts": {"$in": accounts}}
        if before is not None:
            created, oid = before
            q["$or"] = [
                {"createdAt": {"$lt": created}},
                {"createdAt": created, "_id": {"$lt": ObjectId(oid)}},
            ]
        cursor = self.journal.find(q).sort([("createdAt", -1), ("_id", -1)]).limit(limit)
        return [_entry_from_doc(d) async for d in cursor]

    async def adjustments_since(self, since: datetime, *, actor_user_id: str | None = None,
                                tx: Tx | None = None) -> dict[str, int]:
        """``{"count", "berry"}`` of administrative adjustments posted since ``since`` (Berry
        counted in either direction), optionally by one administrator. Uses the
        ``accounts_createdAt`` index (every adjustment has a ``system:adjustments`` line)."""
        match: dict[str, Any] = {"accounts": SYSTEM_ADJUSTMENTS, "createdAt": {"$gte": since}}
        if actor_user_id:
            match["actorUserId"] = ObjectId(actor_user_id)
        out = {"count": 0, "berry": 0}
        async for row in await self.journal.aggregate([
            {"$match": match},
            {"$unwind": "$lines"},
            {"$match": {"lines.account": SYSTEM_ADJUSTMENTS}},
            {"$group": {"_id": None, "count": {"$sum": 1},
                        "berry": {"$sum": {"$abs": "$lines.amount"}}}},
        ], **(tx.opt if tx else {})):
            out = {"count": int(row["count"]), "berry": int(row["berry"])}
        return out

    async def verify_integrity(self) -> dict[str, Any]:
        """Recomputes every account from the journal and compares (reconciliation)."""
        computed: dict[str, int] = {}
        async for row in await self.journal.aggregate([
            {"$unwind": "$lines"},
            {"$group": {"_id": "$lines.account", "sum": {"$sum": "$lines.amount"}}},
        ]):
            computed[row["_id"]] = int(row["sum"])
        mismatches = []
        stored_total = 0
        async for d in self.accounts.find({}, {"balance": 1}):
            stored_total += int(d["balance"])
            if computed.get(d["_id"], 0) != int(d["balance"]):
                mismatches.append({"account": d["_id"], "stored": int(d["balance"]),
                                   "journal": computed.get(d["_id"], 0)})
        for acct, total in computed.items():
            if total != 0 and not await self.accounts.find_one({"_id": acct}, {"_id": 1}):
                mismatches.append({"account": acct, "stored": None, "journal": total})
        negative_user = await self.accounts.count_documents(
            {"allowNegative": False, "balance": {"$lt": 0}}
        )
        ok = not mismatches and stored_total == 0 and negative_user == 0
        if not ok:
            log.critical("ledger integrity check FAILED", mismatches=len(mismatches),
                         total=stored_total, negative=negative_user)
        return {"ok": ok, "mismatches": mismatches[:50], "sumOfBalances": stored_total,
                "negativeUserAccounts": negative_user, "checkedAt": iso(self._now())}
