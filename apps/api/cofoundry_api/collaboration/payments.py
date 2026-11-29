"""Paid trial sprints: escrow funding and settlement (product rule: no unpaid trial work).

A trial sprint always offers a whole number of Berry (``compensation.type == "paid"``,
``amountMinor`` a positive multiple of 100 paise; 1 Berry = ₹1). The founder's Berry is HELD in
escrow (``berry_escrows`` ``sprint:<id>``) in the same transaction as the final approval that
makes the sprint ``active``; without enough Berry the approval fails with
``409 INSUFFICIENT_BALANCE`` and nothing is recorded. Every transition that ends the sprint
settles the escrow in its own transaction:

======================================  =====================================================
Sprint ends                             Held Berry
======================================  =====================================================
completed (both acknowledgements)       released to the contributor's earnings
after submission, ended by the         released to the contributor (the work was delivered;
FOUNDER or the system (review/ack       the founder cannot claw it back by cancelling,
timeout, founder cancel/end/block,      ending the match or blocking) — unless a sprint
founder suspended)                      safety case is open (dispute): then it stays held
after submission, ended by the          stays HELD until an administrator resolves it
CONTRIBUTOR (cancel, end match, block)  (``POST /admin/sprints/{id}/resolve`` -> split): the
or the contributor suspended            contributor cannot skip the founder's review by
                                        submitting any link and walking away
before submission, ended by the         stays HELD for ``WORK_CANCEL_CLAIM_DAYS`` (claim
FOUNDER (cancel, end match, block) or   window): the contributor may claim payment for work
the founder suspended                   already done by opening a sprint safety case — then
                                        an administrator splits it; without a claim (and no
                                        open sprint case) the sweep returns it to the founder
before submission, ended by the         returned to the founder's funds — unless a sprint
contributor (cancel, end match, block),  safety case is open (dispute): then it stays held
the deadline missed, or the contributor  for an administrator
suspended
never funded (draft, proposal expired,  nothing to settle
rejected)
======================================  =====================================================

Express-era sprints that started without escrow (``startedAt`` set, no ``berry_escrows`` row)
cannot be funded retroactively and are not cancelled automatically: their payment view says so
(``status: legacy_unpaid`` for non-monetary terms, ``legacy_unfunded`` for monetary terms paid
outside CoFoundry) and ``SprintService.legacy_running`` lists the running ones for operators
(``GET /admin/sprints?legacy=true``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from ..core.errors import AppError
from ..core.models import iso
from ..db.transactions import Tx
from ..shared import TERMINAL_SPRINT_STATUSES
from ..shared._jscompat import is_safe_integer
from .records import TrialSprintRecord

REF_TYPE = "sprint"
MINOR_PER_BERRY = 100

SPRINT_PAYMENT_NOTICE = (
    "Trial sprints are paid. The founder's Berry is held in escrow when the sprint starts and "
    "released to the contributor when the trial is completed (also when submitted work is not "
    "reviewed or acknowledged in time, or the founder ends the sprint after submission). If the "
    "contributor ends the sprint before submitting, or the deadline passes, the Berry returns to "
    "the founder. If the founder ends it before submission, the Berry stays held for a few days "
    "so the contributor can claim payment for work already done (report the sprint); without a "
    "claim it returns to the founder. If the contributor ends it after submitting, CoFoundry "
    "reviews the payment. Payment happens through escrow; the payment due days and method "
    "note are informational."
)
#: Express-era sprints that started before trial sprints were paid through escrow.
LEGACY_UNPAID_NOTICE = (
    "This trial sprint was agreed before trial sprints had to be paid. Its terms promise no "
    "payment and no Berry is held for it, so nothing is paid through CoFoundry when it ends. "
    "You can stop at any time; new trial sprints are always paid in Berry."
)
LEGACY_UNFUNDED_NOTICE = (
    "This trial sprint started before CoFoundry held Berry in escrow. No Berry is held for it: "
    "the payment in its terms (amount, payment due days and method note) is arranged directly "
    "between you, not through CoFoundry."
)
PAID_ONLY_MESSAGE = "Trial sprints are paid: offer an amount in Berry."
WHOLE_BERRY_MESSAGE = "Offer a whole number of Berry (amountMinor in multiples of 100 paise)."

Settlement = str  # "release" | "return" | "keep" | "claim"


def amount_berry(compensation: Any) -> int:
    """The Berry a sprint's compensation promises (0 for legacy non-monetary terms)."""
    if not isinstance(compensation, dict) or compensation.get("type") != "paid":
        return 0
    minor = compensation.get("amountMinor")
    if not is_safe_integer(minor) or minor <= 0:
        return 0
    return int(minor) // MINOR_PER_BERRY


def paid_terms_issues(compensation: Any, prefix: str = "") -> list[dict[str, str]]:
    """The paid-sprint rule: ``paid``, ``amountMinor > 0`` and a whole number of Berry."""
    if not isinstance(compensation, dict) or compensation.get("type") != "paid":
        return [{"field": f"{prefix}compensation.type", "message": PAID_ONLY_MESSAGE}]
    minor = compensation.get("amountMinor")
    if is_safe_integer(minor) and minor > 0 and minor % MINOR_PER_BERRY != 0:
        return [{"field": f"{prefix}compensation.amountMinor", "message": WHOLE_BERRY_MESSAGE}]
    return []


class SprintPayments:
    def __init__(self, container: Any,
                 open_dispute: Callable[[str, Tx | None], Awaitable[bool]] | None = None):
        self.c = container
        self._open_dispute = open_dispute

    def attach_disputes(self, open_dispute: Callable[[str, Tx | None], Awaitable[bool]]) -> None:
        """Late binding: the safety module answers whether a sprint dispute case is open."""
        self._open_dispute = open_dispute

    @property
    def escrow(self):
        return self.c.escrow

    async def get(self, sprint_id: str, tx: Tx | None = None):
        return await self.escrow.get(REF_TYPE, sprint_id, tx)

    # --- funding -------------------------------------------------------------------------------
    async def fund_in(self, tx: Tx, s: TrialSprintRecord, *, actor_id: str, actor_role: str):
        """Holds the founder's Berry for the sprint (same transaction as the activation)."""
        if paid_terms_issues(s.terms.get("compensation")):
            raise AppError("VALIDATION_FAILED", PAID_ONLY_MESSAGE,
                           field_errors={"compensation.type": [PAID_ONLY_MESSAGE]})
        amount = amount_berry(s.terms.get("compensation"))
        try:
            return await self.escrow.hold_in(
                tx, ref_type=REF_TYPE, ref_id=s.id, payer=s.founder_user_id,
                payee=s.contributor_user_id, amount=amount, actor=actor_id,
            )
        except AppError as err:
            if err.code != "INSUFFICIENT_BALANCE":
                raise
            if actor_role == "founder":
                raise AppError(
                    "INSUFFICIENT_BALANCE",
                    f"Add Berry to your wallet first: this trial sprint holds {amount} Berry in "
                    "escrow when it starts. The contributor's approval is kept; approve again "
                    "after topping up.",
                ) from None
            raise AppError(
                "INSUFFICIENT_BALANCE",
                "The founder has not added enough Berry to fund this trial sprint yet, so it "
                "cannot start. Your approval was not recorded: approve again once the founder "
                "has added Berry.",
            ) from None

    # --- settlement ----------------------------------------------------------------------------
    async def plan(self, tx: Tx, before: TrialSprintRecord, after: TrialSprintRecord, *,
                   suspended_user_id: str | None = None,
                   initiator_user_id: str | None = None) -> Settlement | None:
        """What the transition ``before -> after`` does with the held Berry (None: nothing)."""
        if after.status not in TERMINAL_SPRINT_STATUSES or before.status in TERMINAL_SPRINT_STATUSES:
            return None
        esc = await self.get(after.id, tx)
        if esc is None or esc.status != "held":
            return None
        if after.status == "completed":
            return "release"
        if before.submitted_at is None:
            # The work had started (the Berry is held). The founder ending it — cancel, match
            # end, block, or the founder's own suspension — cannot take the Berry back at will:
            # it stays held for the claim window so the contributor can claim for work done.
            founder = after.founder_user_id
            if founder in (initiator_user_id, suspended_user_id):
                return "claim"
            # A sprint case opened while the work was in progress (a dispute) leaves the decision
            # to an administrator instead of an automatic refund.
            if self._open_dispute is not None and await self._open_dispute(after.id, tx):
                return "keep"
            return "return"
        # Work was delivered. A suspended contributor or an open sprint dispute leaves the
        # decision to an administrator; otherwise the contributor is paid.
        if suspended_user_id is not None and suspended_user_id == after.contributor_user_id:
            return "keep"
        # The contributor ending the sprint after submitting (cancel, match end, block) must not
        # turn an unreviewed submission into an instant payout: an administrator decides.
        if initiator_user_id is not None and initiator_user_id == after.contributor_user_id:
            return "keep"
        if self._open_dispute is not None and await self._open_dispute(after.id, tx):
            return "keep"
        return "release"

    @property
    def claim_days(self) -> int:
        return self.c.settings.payments.work_cancel_claim_days

    def event_for(self, action: Settlement, s: TrialSprintRecord) -> str:
        n = amount_berry(s.terms.get("compensation"))
        if action == "release":
            return f"{n} Berry released to the contributor"
        if action == "return":
            return f"{n} Berry returned to the founder"
        if action == "claim":
            return (f"{n} Berry stays held for {self.claim_days} days so the contributor can claim "
                    "payment for work already done; without a claim it returns to the founder")
        return f"{n} Berry stays held in escrow while CoFoundry reviews this sprint"

    async def apply(self, tx: Tx, s: TrialSprintRecord, action: Settlement | None,
                    actor_id: str | None) -> None:
        if action == "release":
            await self.escrow.release_in(tx, REF_TYPE, s.id, actor_id)
        elif action == "return":
            await self.escrow.return_in(tx, REF_TYPE, s.id, actor_id)
        # "keep" and "claim": the Berry stays held (an administrator or the claim sweep settles)

    async def finalize(self, tx: Tx, before: TrialSprintRecord, after: TrialSprintRecord, *,
                       at: Any, suspended_user_id: str | None = None,
                       initiator_user_id: str | None = None,
                       ) -> tuple[TrialSprintRecord, Settlement | None]:
        """Plans the settlement and adds its timeline event to ``after`` (write it, then
        ``apply``). A ``claim`` also opens the claim window on the record."""
        from .records import with_event

        action = await self.plan(tx, before, after, suspended_user_id=suspended_user_id,
                                 initiator_user_id=initiator_user_id)
        if action is None:
            return after, None
        extra: dict[str, Any] = {}
        if action == "claim":
            extra = {"payment_claim_deadline": at + timedelta(days=self.claim_days),
                     "payment_claim_state": "open"}
        return with_event(after, self.event_for(action, after), "system", at, **extra), action

    async def claim_blocked_by_case(self, sprint_id: str, tx: Tx | None = None) -> bool:
        """At the end of a claim window: an open or in-review sprint case keeps the Berry."""
        return self._open_dispute is not None and await self._open_dispute(sprint_id, tx)

    # --- view ----------------------------------------------------------------------------------
    async def view(self, s: TrialSprintRecord, viewer_role: str) -> dict[str, Any]:
        esc = await self.get(s.id)
        amount = esc.amount if esc else amount_berry(s.terms.get("compensation"))
        funds_available: bool | None = None
        if esc is None and viewer_role == "founder" and s.status not in TERMINAL_SPRINT_STATUSES \
                and amount > 0 and s.started_at is None:
            from ..wallet.ledger import funds_account

            funds_available = await self.c.ledger.balance(funds_account(s.founder_user_id)) >= amount
        settled = esc is not None and esc.status != "held"
        status = esc.status if esc else "not_funded"
        notice = SPRINT_PAYMENT_NOTICE
        if esc is None and s.started_at is not None:
            # Started without escrow: an Express-era sprint (activation always holds Berry now).
            unpaid = amount == 0  # unpaid / credit_reference terms promise no money
            status = "legacy_unpaid" if unpaid else "legacy_unfunded"
            notice = LEGACY_UNPAID_NOTICE if unpaid else LEGACY_UNFUNDED_NOTICE
        return {
            "amountBerry": amount,
            "status": status,
            "heldAt": iso(esc.held_at) if esc else None,
            "settledAt": iso(esc.settled_at) if esc and esc.settled_at else None,
            "releasedBerry": esc.released_amount if settled else 0,
            "returnedBerry": esc.returned_amount if settled else 0,
            "fundsAvailable": funds_available,
            "resolution": s.payment_resolution,
            "claimDeadline": iso(s.payment_claim_deadline),
            "claimState": s.payment_claim_state,
            "notice": notice,
        }
