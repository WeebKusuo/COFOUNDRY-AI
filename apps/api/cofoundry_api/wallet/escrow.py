"""Escrow: Berry held for one agreement (negotiated offer) or one paid trial sprint.

Contributors are never expected to work unpaid: the work a contributor agrees to can only
START once the founder's Berry is held here. The hold is released to the contributor when the
founder accepts the work (or automatically after the configured review window), returned to
the founder when work is cancelled before submission, and split only by an administrator
resolving a dispute.

``berry_escrows`` (``_id`` = ``<refType>:<refId>``) records the state; every transition is a
compare-and-set on ``status`` in the same transaction as its ledger entry, so an escrow can be
settled exactly once.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from bson import ObjectId

from ..core.audit import AuditLog
from ..core.errors import AppError
from ..core.models import ApiModel, UtcDateTime, utcnow
from ..db.mongo import Mongo
from ..db.transactions import TransactionRunner, Tx
from .ledger import Ledger, Posting, earnings_account, escrow_account, funds_account

ESCROWS = "berry_escrows"
EscrowStatus = Literal["held", "released", "returned", "split"]
RefType = Literal["agreement", "sprint"]


class EscrowRecord(ApiModel):
    id: str
    ref_type: RefType
    ref_id: str
    payer_user_id: str
    payee_user_id: str
    amount: int
    status: EscrowStatus
    held_at: UtcDateTime
    settled_at: UtcDateTime | None = None
    released_amount: int = 0
    returned_amount: int = 0


def _from(d: dict[str, Any]) -> EscrowRecord:
    return EscrowRecord(
        id=d["_id"], ref_type=d["refType"], ref_id=d["refId"],
        payer_user_id=str(d["payerUserId"]), payee_user_id=str(d["payeeUserId"]),
        amount=d["amount"], status=d["status"], held_at=d["heldAt"],
        settled_at=d.get("settledAt"), released_amount=d.get("releasedAmount", 0),
        returned_amount=d.get("returnedAmount", 0),
    )


class EscrowService:
    def __init__(self, mongo: Mongo, ledger: Ledger, runner: TransactionRunner, audit: AuditLog,
                 now=utcnow):
        self.col = mongo.db[ESCROWS]
        self.ledger = ledger
        self.runner = runner
        self.audit = audit
        self._now = now
        #: ``async (payer_id, tx)`` raising when the payer's wallet is on hold (a disputed
        #: payment, Berry owed for a returned one). Set by the payments module.
        self.spend_guard: Callable[[str, Tx], Awaitable[None]] | None = None

    async def get(self, ref_type: RefType, ref_id: str, tx: Tx | None = None) -> EscrowRecord | None:
        d = await self.col.find_one({"_id": f"{ref_type}:{ref_id}"}, **(tx.opt if tx else {}))
        return _from(d) if d else None

    async def hold_in(self, tx: Tx, *, ref_type: RefType, ref_id: str, payer: str, payee: str,
                      amount: int, actor: str) -> EscrowRecord:
        """Moves ``amount`` from the payer's funds into escrow (INSUFFICIENT_BALANCE if short)."""
        if amount <= 0:
            raise AppError("VALIDATION_FAILED", "The amount must be at least 1 Berry.",
                           field_errors={"body.amountBerry": ["Must be at least 1."]})
        existing = await self.get(ref_type, ref_id, tx)
        if existing is not None:
            if existing.amount != amount or existing.payer_user_id != payer:
                raise AppError("INVALID_STATE", "This work is already funded with other terms.")
            return existing
        if self.spend_guard is not None:
            await self.spend_guard(payer, tx)
        now = self._now()
        await self.ledger.post_in(tx, Posting(
            key=f"escrow_hold:{ref_type}:{ref_id}", kind="escrow_hold",
            lines=((funds_account(payer), -amount), (escrow_account(ref_type, ref_id), amount)),
            reference_type=ref_type, reference_id=ref_id, actor_user_id=actor,
            memo="Berry held for agreed work",
        ))
        doc = {"_id": f"{ref_type}:{ref_id}", "refType": ref_type, "refId": ref_id,
               "payerUserId": ObjectId(payer), "payeeUserId": ObjectId(payee), "amount": amount,
               "status": "held", "heldAt": now, "settledAt": None, "createdAt": now}
        await self.col.insert_one(doc, **tx.opt)
        await self.audit.record(actor_id=actor, action="berry.escrow_held", target_type=ref_type,
                                target_id=ref_id, metadata={"amount": amount}, tx=tx)
        return _from(doc)

    async def _settle_in(self, tx: Tx, ref_type: RefType, ref_id: str, *, release: int,
                         actor: str | None, kind: str, action: str, memo: str) -> EscrowRecord:
        esc = await self.get(ref_type, ref_id, tx)
        if esc is None:
            raise AppError("INVALID_STATE", "This work has no Berry held.")
        if esc.status != "held":
            return esc  # already settled: idempotent
        if not 0 <= release <= esc.amount:
            raise AppError("VALIDATION_FAILED", "The split must be within the held amount.",
                           field_errors={"body.releaseBerry": [f"Use 0-{esc.amount}."]})
        give_back = esc.amount - release
        lines: list[tuple[str, int]] = [(escrow_account(ref_type, ref_id), -esc.amount)]
        if release:
            lines.append((earnings_account(esc.payee_user_id), release))
        if give_back:
            lines.append((funds_account(esc.payer_user_id), give_back))
        await self.ledger.post_in(tx, Posting(
            key=f"{kind}:{ref_type}:{ref_id}", kind=kind,  # type: ignore[arg-type]
            lines=tuple(lines), reference_type=ref_type, reference_id=ref_id,
            actor_user_id=actor, memo=memo,
        ))
        status = "released" if give_back == 0 else "returned" if release == 0 else "split"
        now = self._now()
        res = await self.col.update_one(
            {"_id": esc.id, "status": "held"},
            {"$set": {"status": status, "settledAt": now, "releasedAmount": release,
                      "returnedAmount": give_back}},
            **tx.opt,
        )
        if res.modified_count != 1:
            raise AppError("VERSION_CONFLICT", "This payment changed meanwhile. Reload.")
        await self.audit.record(actor_id=actor, action=action, target_type=ref_type,
                                target_id=ref_id,
                                metadata={"released": release, "returned": give_back}, tx=tx)
        return esc.model_copy(update={"status": status, "settled_at": now,
                                      "released_amount": release, "returned_amount": give_back})

    async def release_in(self, tx: Tx, ref_type: RefType, ref_id: str, actor: str | None):
        return await self._settle_in(tx, ref_type, ref_id, release=(await self._amount(tx, ref_type, ref_id)),
                                     actor=actor, kind="escrow_release",
                                     action="berry.escrow_released",
                                     memo="Payment for accepted work")

    async def return_in(self, tx: Tx, ref_type: RefType, ref_id: str, actor: str | None):
        return await self._settle_in(tx, ref_type, ref_id, release=0, actor=actor,
                                     kind="escrow_return", action="berry.escrow_returned",
                                     memo="Held Berry returned")

    async def split_in(self, tx: Tx, ref_type: RefType, ref_id: str, release: int, actor: str):
        return await self._settle_in(tx, ref_type, ref_id, release=release, actor=actor,
                                     kind="escrow_settle", action="berry.escrow_split",
                                     memo="Dispute resolution")

    async def _amount(self, tx: Tx, ref_type: RefType, ref_id: str) -> int:
        esc = await self.get(ref_type, ref_id, tx)
        return esc.amount if esc else 0

    async def held_refs(self, ref_type: RefType, limit: int) -> list[str]:
        """Ids of the ``ref_type`` objects whose Berry is still held, oldest hold first."""
        cursor = self.col.find({"refType": ref_type, "status": "held"}, {"refId": 1}) \
            .sort([("heldAt", 1), ("_id", 1)]).limit(limit)
        return [str(d["refId"]) async for d in cursor]

    async def held_by_payer(self, user_id: str) -> int:
        total = 0
        async for d in self.col.find({"payerUserId": ObjectId(user_id), "status": "held"},
                                     {"amount": 1}):
            total += d["amount"]
        return total

    async def incoming_for_payee(self, user_id: str) -> int:
        total = 0
        async for d in self.col.find({"payeeUserId": ObjectId(user_id), "status": "held"},
                                     {"amount": 1}):
            total += d["amount"]
        return total
