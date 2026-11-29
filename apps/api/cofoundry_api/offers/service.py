"""Founder–contributor compensation offers and negotiation.

    founder creates offer ─► awaiting_contributor ◄──counter──┐
                                │  accept / reject / counter  │
                                ▼                             │
                      awaiting_founder ──counter─────────────┘
                       │ accept            (reject / withdraw / expire → closed)
                       ▼
                    agreed ─(Berry held in escrow)─► funded ─► submitted ─► completed (paid)
                       │                               │           │ (founder accepts, or the
                       └─ cancelled                    │           │  review window passes)
                                                       │           └► disputed ─► resolved (admin)
                         contributor cancels: returned ┤                ▲
                                                       │ contributor    │ contributor claims
                                                       ├─ disputes ─────┤ payment for work done
                             founder cancels ─► cancellation_pending ───┘
                                  (Berry stays held; claim window)
                                        │ contributor accepts, or no claim by claimDeadline
                                        ▼
                                   cancelled (Berry returned to the founder)

* No pricing algorithm: amounts are whatever the two people agree (whole Berry, 1 Berry = ₹1).
  ``OfferRules`` is the extension point for the compensation rules being defined separately.
* Turn-taking: only the party whose turn it is may respond, and must name the round they are
  answering (``expectedRound``) — so nobody accepts an amount that changed under them. After
  ``MAX_ROUNDS`` only accept or decline remain (views say so: ``canCounter``).
* No unpaid work: work only starts once the agreed Berry is HELD in escrow (``funded``).
  Accepting work, or the founder's silence for ``WORK_AUTO_RELEASE_DAYS`` after submission,
  pays the contributor. A CONTRIBUTOR cancelling before submission returns the Berry. Once work
  has started the FOUNDER cannot take the Berry back at will: a founder cancel (or a founder's
  block, or the founder's suspension) opens a claim window of ``WORK_CANCEL_CLAIM_DAYS`` during
  which the Berry stays held and the contributor either accepts the cancellation (Berry
  returned) or claims payment for the work done (``dispute`` → an administrator splits the
  Berry). Without a claim by ``claimDeadline`` the sweep returns the Berry. The contributor may
  also dispute funded work directly. After submission only an administrator can split a
  disputed payment.
* Blocks and suspensions (Section 21) settle every open offer between the pair the way trial
  sprints are settled (``terminate_pair_in_tx`` / ``on_user_suspended``): negotiations and
  unfunded agreements close; funded work is returned (contributor side) or enters the claim
  window (founder side); submitted work is paid (founder side) or held for an administrator
  (contributor side). Accept, counter, fund, submit and complete re-check blocks and account
  status, so nobody moves Berry for or to a blocked or suspended person.
* Only parties see an offer (others get 404). A founder may make offers only to contributors
  they have a genuine relationship with (interviewed, matched or recently recommended), and
  never across a block; ``eligible_contributors`` lists exactly those.
* The person who has to act next is emailed (``notify.py``); ``summary`` counts what waits for
  the viewer (navigation badge).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument

from ..core.audit import AuditLog
from ..core.canonical import canonical_json, sha256_hex
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import iso, utcnow
from ..core.pagination import PageRequest
from ..db.mongo import Mongo
from ..db.transactions import TransactionRunner, Tx
from ..shared import UNAVAILABLE_NOTICE
from ..wallet.escrow import EscrowService
from .notify import OfferNotifier
from .views import (  # noqa: F401 — re-exported: OfferView & co. used to live here
    EligibleContributorView,
    OfferAction,
    OfferStatus,
    OfferSummaryView,
    OfferView,
    Party,
    PartyView,
    RoundView,
)

OFFERS = "offers"
MAX_ROUNDS = 12
log = get_logger("offers")

NEGOTIATING = ("awaiting_contributor", "awaiting_founder")
#: Statuses a block or a suspension must settle (everything not final and not with an admin).
OPEN_STATUSES = (*NEGOTIATING, "agreed", "funded", "cancellation_pending", "submitted")
#: Closing reasons shown to participants only as "unavailable" (Section 21).
HIDDEN_REASONS = ("blocked", "account_suspended")
#: Forward actions that need both people active and no block between them.
FORWARD_ACTIONS = ("accept", "counter", "fund", "submit", "complete")
#: Text of a payment CoFoundry holds for review (shown to both parties).
SYSTEM_HOLD_REASON = "CoFoundry is reviewing this payment because the collaboration ended."
ELIGIBLE_PRIORITY = ("matched", "interviewed", "recommended")
ELIGIBLE_MAX = 100
#: Deferred email, sent once the change it describes is committed.
Notice = Callable[[], Awaitable[None]]


class OfferRules:
    """Compensation-rule extension point. The default only bounds the amount; plug real rules
    (minimums per scope, rate cards...) in here once they are decided."""

    min_berry = 1
    max_berry = 10_000_000

    def issues(self, *, amount: int, offer: dict[str, Any] | None) -> dict[str, list[str]]:
        if not self.min_berry <= amount <= self.max_berry:
            return {"body.amountBerry": [f"Use {self.min_berry}-{self.max_berry} Berry."]}
        return {}


def _turn_party(status: str) -> Party | None:
    return {"awaiting_contributor": "contributor", "awaiting_founder": "founder"}.get(status)  # type: ignore[return-value]


def _other(party: str) -> Party:
    return "contributor" if party == "founder" else "founder"  # type: ignore[return-value]


def public_closed_reason(reason: str | None) -> str | None:
    """Blocks and suspensions are never named to participants (Section 21)."""
    return "unavailable" if reason in HIDDEN_REASONS else reason


def unavailable() -> AppError:
    return AppError("INVALID_STATE", UNAVAILABLE_NOTICE)


def not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


class OfferService:
    def __init__(self, *, mongo: Mongo, runner: TransactionRunner, escrow: EscrowService,
                 audit: AuditLog, identity, settings, container=None, rules: OfferRules | None = None,
                 now=utcnow, email=None):
        self.mongo = mongo
        self.col = mongo.db[OFFERS]
        self.runner = runner
        self.escrow = escrow
        self.audit = audit
        self.identity = identity
        self.settings = settings
        self.container = container
        self.rules = rules or OfferRules()
        self._now = now
        sender = email if email is not None else getattr(container, "email", None)
        self.notify = OfferNotifier(email=sender, identity=identity, settings=settings)

    async def dispatch(self, notices: list[Notice]) -> None:
        """Sends deferred emails (after the transaction that produced them committed)."""
        for n in notices:
            try:
                await n()
            except Exception:  # noqa: BLE001
                log.warning("offer notification failed", exc_info=True)

    # ------------------------------------------------------------------ helpers
    def _party(self, doc: dict[str, Any], user_id: str) -> Party:
        if str(doc["founderUserId"]) == user_id:
            return "founder"
        if str(doc["contributorUserId"]) == user_id:
            return "contributor"
        raise AppError("NOT_FOUND", "The requested resource was not found.")

    async def get_for(self, user_id: str, offer_id: str) -> tuple[dict[str, Any], Party]:
        try:
            doc = await self.col.find_one({"_id": ObjectId(offer_id)})
        except Exception:  # noqa: BLE001
            doc = None
        if doc is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        return doc, self._party(doc, user_id)

    async def get(self, offer_id: str) -> dict[str, Any]:
        """Any offer by id (administration): NOT_FOUND when there is none."""
        try:
            doc = await self.col.find_one({"_id": ObjectId(offer_id)})
        except Exception:  # noqa: BLE001
            doc = None
        if doc is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        return doc

    def _claim_open(self, doc: dict[str, Any]) -> bool:
        """A founder cancellation is waiting for the contributor and the window is still open."""
        deadline = (doc.get("agreement") or {}).get("claimDeadline")
        return doc["status"] == "cancellation_pending" and deadline is not None \
            and self._now() < deadline

    def actions_for(self, doc: dict[str, Any], me: str, *, available: bool) -> list[str]:
        """What ``me`` may do now (the same rules the transitions enforce)."""
        status = doc["status"]
        out: list[str] = []
        if status in NEGOTIATING:
            live = not (doc.get("respondBy") and doc["respondBy"] <= self._now())
            if live and _turn_party(status) == me:
                out += ["accept", "reject"]
                if len(doc["rounds"]) < MAX_ROUNDS:
                    out.append("counter")
            if live and me == "founder":
                out.append("withdraw")
        elif status == "agreed":
            out += ["fund", "cancel"] if me == "founder" else ["cancel"]
        elif status == "funded":
            out += ["cancel"] if me == "founder" else ["submit", "cancel", "dispute"]
        elif status == "cancellation_pending":
            if me == "contributor" and self._claim_open(doc):
                out += ["accept_cancellation", "dispute"]
        elif status == "submitted":
            out += ["complete", "dispute"] if me == "founder" else ["dispute"]
        if not available:
            out = [a for a in out if a not in FORWARD_ACTIONS]
        return out

    async def view(self, doc: dict[str, Any], user_id: str, *, as_admin: bool = False) -> OfferView:
        # Administrators read disputes they resolve; they never act as a party.
        me = "admin" if as_admin else self._party(doc, user_id)
        fid, kid = str(doc["founderUserId"]), str(doc["contributorUserId"])
        users = {u.id: u for u in await self.identity.find_users_by_ids([fid, kid])}

        def pv(oid) -> PartyView:
            u = users.get(str(oid))
            return PartyView(id=str(oid), display_name=u.display_name if u else "Former member")

        ag = doc.get("agreement") or {}
        status = doc["status"]
        actions: list[str] = []
        if me != "admin" and status in OPEN_STATUSES:
            available = all(users.get(u) is not None and users[u].status == "active"
                            for u in (fid, kid)) and not await self._blocked(fid, kid)
            actions = self.actions_for(doc, me, available=available)
        closed = doc.get("closedReason")
        cancelled_by = ag.get("cancelledBy")
        return OfferView(
            id=str(doc["_id"]), status=status, my_role=me, founder=pv(doc["founderUserId"]),
            contributor=pv(doc["contributorUserId"]),
            brief_id=str(doc["briefId"]) if doc.get("briefId") else None, title=doc["title"],
            description=doc["description"], deliverables=doc.get("deliverables", []),
            due_date=doc.get("dueDate"), current_amount_berry=doc["currentAmount"],
            round=len(doc["rounds"]), your_turn=_turn_party(status) == me,
            max_rounds=MAX_ROUNDS, can_counter="counter" in actions,
            allowed_actions=actions,  # type: ignore[arg-type]
            rounds=[RoundView(number=i + 1, by=r["by"], action=r["action"],
                              amount_berry=r.get("amount"), message=r.get("message", ""), at=r["at"])
                    for i, r in enumerate(doc["rounds"])],
            respond_by=doc.get("respondBy") if status in NEGOTIATING else None,
            agreed_amount_berry=ag.get("amount"), terms_hash=ag.get("termsHash"),
            agreed_at=ag.get("agreedAt"), funded_at=ag.get("fundedAt"),
            submitted_at=ag.get("submittedAt"), submission_note=ag.get("submissionNote"),
            submission_link=ag.get("submissionLink"), auto_release_at=ag.get("autoReleaseAt"),
            completed_at=ag.get("completedAt"),
            closed_reason=closed if me == "admin" else public_closed_reason(closed),
            cancelled_by=cancelled_by if cancelled_by in ("founder", "contributor") else None,
            cancel_reason=ag.get("cancelReason") or None,
            cancel_requested_at=ag.get("cancelRequestedAt"), claim_deadline=ag.get("claimDeadline"),
            dispute_reason=ag.get("disputeReason"), disputed_by=ag.get("disputedBy"),
            disputed_at=ag.get("disputedAt"), resolution=ag.get("resolution"),
            released_berry=ag.get("releasedBerry"),
            created_at=doc["createdAt"], updated_at=doc["updatedAt"],
        )

    async def _has_relationship(self, founder_id: str, contributor_id: str) -> bool:
        db = self.mongo.db
        f, k = ObjectId(founder_id), ObjectId(contributor_id)
        if await db["interview_sessions"].find_one({"founderUserId": f, "candidateUserId": k}, {"_id": 1}):
            return True
        if await db["matches"].find_one({"founderUserId": f, "candidateUserId": k}, {"_id": 1}):
            return True
        recs = getattr(self.container, "recommendations", None)
        fn = getattr(recs, "recently_recommended", None)
        if fn is not None:
            try:
                return bool(await fn(founder_id, contributor_id))
            except Exception:  # noqa: BLE001 — treat as no relationship
                return False
        return False

    async def _blocked(self, a: str, b: str, tx: Tx | None = None) -> bool:
        store = getattr(self.container, "block_store", None)
        if store is not None:
            return bool(await store.exists_either(a, b, tx))
        policy = getattr(self.container, "block_policy", None)
        if policy is None:
            return False
        fn = getattr(policy, "is_blocked", None)
        if fn is not None:
            return bool(await fn(a, b))
        return b in await policy.blocked_among(a, [b])

    async def _assert_available(self, doc: dict[str, Any], tx: Tx | None = None) -> None:
        """Forward steps (accept, counter, fund, submit, complete) need both people active and
        no block between them (Section 21): nobody moves Berry for or to a blocked or
        suspended person. 409 "This collaboration is no longer available." otherwise."""
        fid, kid = str(doc["founderUserId"]), str(doc["contributorUserId"])
        if await self._blocked(fid, kid, tx):
            raise unavailable()
        users = {u.id: u for u in await self.identity.find_users_by_ids([fid, kid])}
        if any(users.get(u) is None or users[u].status != "active" for u in (fid, kid)):
            raise unavailable()

    def _respond_by(self):
        return self._now() + timedelta(days=self.settings.payments.offer_response_days)

    # ------------------------------------------------------------------ create
    async def create(self, founder, *, offer_id: str, contributor_id: str, brief_id: str | None,
                     title: str, description: str, deliverables: list[str], due_date,
                     amount: int, message: str) -> dict[str, Any]:
        existing = await self.col.find_one({"_id": ObjectId(offer_id)})
        if existing is not None:
            return existing
        if issues := self.rules.issues(amount=amount, offer=None):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=issues)
        contributor = await self.identity.find_user_by_id(contributor_id)
        not_found = AppError("NOT_FOUND", "This contributor is not available.")
        if contributor is None or contributor.status != "active" or "candidate" not in contributor.roles \
                or contributor.id == founder.id:
            raise not_found
        if await self._blocked(founder.id, contributor.id) or \
                not await self._has_relationship(founder.id, contributor.id):
            raise not_found
        if brief_id is not None:
            brief = await self.mongo.db["startup_briefs"].find_one({"_id": ObjectId(brief_id)})
            if brief is None or str(brief["founderUserId"]) != founder.id:
                raise AppError("NOT_FOUND", "The requested resource was not found.")
        if due_date is not None and due_date <= self._now():
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.dueDate": ["Choose a date in the future."]})
        now = self._now()
        doc = {
            "_id": ObjectId(offer_id), "founderUserId": ObjectId(founder.id),
            "contributorUserId": ObjectId(contributor.id),
            "briefId": ObjectId(brief_id) if brief_id else None, "title": title, "description": description,
            "deliverables": deliverables, "dueDate": due_date, "status": "awaiting_contributor",
            "currentAmount": amount,
            "rounds": [{"by": "founder", "action": "offer", "amount": amount, "message": message, "at": now}],
            "respondBy": self._respond_by(), "agreement": None, "closedReason": None,
            "createdAt": now, "updatedAt": now, "rev": 0,
        }
        await self.col.insert_one(doc)
        await self.audit.record(actor_id=founder.id, action="offer.created", target_type="offer",
                                target_id=offer_id, metadata={"amount": amount})
        # Block race: a block that committed after the check above (its cascade could not see
        # this offer yet) closes the new offer straight away.
        if await self._blocked(founder.id, contributor.id):
            return await self._transition(doc, None, "cancelled", {"closedReason": "blocked"})
        await self.notify.created(doc)
        return doc

    # ------------------------------------------------------------------ negotiate
    async def respond(self, user, offer_id: str, *, action: str, expected_round: int,
                      amount: int | None, message: str) -> dict[str, Any]:
        doc, me = await self.get_for(user.id, offer_id)
        self._expire_if_due(doc)
        if doc["status"] not in NEGOTIATING:
            raise AppError("INVALID_STATE", "This offer is no longer open.")
        if _turn_party(doc["status"]) != me:
            raise AppError("INVALID_STATE", "It is the other person's turn to respond.")
        if expected_round != len(doc["rounds"]):
            raise AppError("VERSION_CONFLICT", "The offer changed. Review the latest terms.")
        if action in ("accept", "counter"):
            await self._assert_available(doc)  # declining is always possible
        now = self._now()
        entry: dict[str, Any] = {"by": me, "action": action, "message": message, "at": now}
        update: dict[str, Any] = {"updatedAt": now}
        if action == "counter":
            if amount is None:
                raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                               field_errors={"body.amountBerry": ["Enter your proposed amount."]})
            if issues := self.rules.issues(amount=amount, offer=doc):
                raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=issues)
            if amount == doc["currentAmount"]:
                raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors={
                    "body.amountBerry": ["That is the current amount — accept it instead."]})
            if len(doc["rounds"]) >= MAX_ROUNDS:
                raise AppError("INVALID_STATE", "This negotiation has reached its round limit. "
                               "Accept or decline the current amount.")
            entry["amount"] = amount
            update.update({"currentAmount": amount, "respondBy": self._respond_by(),
                           "status": "awaiting_founder" if me == "contributor" else "awaiting_contributor"})
        elif action == "reject":
            update.update({"status": "rejected", "closedReason": f"rejected_by_{me}"})
        elif action == "accept":
            entry["amount"] = doc["currentAmount"]
            terms = {"title": doc["title"], "description": doc["description"],
                     "deliverables": doc.get("deliverables", []), "dueDate": iso(doc.get("dueDate")),
                     "amountBerry": doc["currentAmount"], "currency": "BERRY", "inrPerBerry": 1}
            update.update({"status": "agreed", "agreement": {
                "amount": doc["currentAmount"], "terms": terms,
                "termsHash": sha256_hex(canonical_json(terms)), "agreedAt": now,
                "acceptedBy": me, "fundedAt": None,
            }})
        else:
            raise AppError("BAD_REQUEST", "Unknown action.")
        res = await self.col.find_one_and_update(
            {"_id": doc["_id"], "rev": doc["rev"], "status": doc["status"]},
            {"$set": update, "$push": {"rounds": entry}, "$inc": {"rev": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if res is None:
            raise AppError("VERSION_CONFLICT", "The offer changed. Review the latest terms.")
        await self.audit.record(actor_id=user.id, action=f"offer.{action}", target_type="offer",
                                target_id=offer_id, metadata={"amount": entry.get("amount"), "by": me})
        if action == "accept":
            # Fund straight away when the founder can; otherwise they fund from the offer page.
            try:
                res = await self.fund_by_id(str(doc["founderUserId"]), offer_id, actor=user.id)
            except AppError as e:
                if e.code != "INSUFFICIENT_BALANCE":
                    raise
            await self.notify.agreed(res, me)
        elif action == "counter":
            await self.notify.countered(res, me)
        else:
            await self.notify.declined(res, me)
        return res

    async def withdraw(self, user, offer_id: str) -> dict[str, Any]:
        doc, me = await self.get_for(user.id, offer_id)
        if me != "founder":
            raise AppError("FORBIDDEN", "Only the founder can withdraw an offer.")
        if doc["status"] not in NEGOTIATING:
            raise AppError("INVALID_STATE", "This offer is no longer open.")
        res = await self._transition(doc, user.id, "withdrawn", {"closedReason": "withdrawn"},
                                     round_entry={"by": "founder", "action": "withdraw"})
        await self.notify.withdrawn(res)
        return res

    def _expire_if_due(self, doc: dict[str, Any]) -> None:
        if doc["status"] in NEGOTIATING and doc.get("respondBy") and doc["respondBy"] <= self._now():
            raise AppError("EXPIRED", "This offer expired without a response.")

    async def _transition(self, doc, actor: str | None, status: str, extra: dict[str, Any],
                          round_entry: dict[str, Any] | None = None, tx: Tx | None = None):
        now = self._now()
        update: dict[str, Any] = {"$set": {"status": status, "updatedAt": now, **extra},
                                  "$inc": {"rev": 1}}
        if round_entry:
            update["$push"] = {"rounds": {**round_entry, "message": "", "at": now}}
        res = await self.col.find_one_and_update(
            {"_id": doc["_id"], "rev": doc["rev"], "status": doc["status"]}, update,
            return_document=ReturnDocument.AFTER, **(tx.opt if tx else {}),
        )
        if res is None:
            raise AppError("VERSION_CONFLICT", "The offer changed. Reload and try again.")
        await self.audit.record(actor_id=actor, action=f"offer.{status}", target_type="offer",
                                target_id=str(doc["_id"]), tx=tx)
        return res

    # ------------------------------------------------------------------ agreement & work
    async def fund_by_id(self, founder_id: str, offer_id: str, actor: str) -> dict[str, Any]:
        async def work(tx: Tx):
            doc = await self.col.find_one({"_id": ObjectId(offer_id)}, **tx.opt)
            if doc is None or str(doc["founderUserId"]) != founder_id:
                raise AppError("NOT_FOUND", "The requested resource was not found.")
            if doc["status"] == "funded":
                return doc
            if doc["status"] != "agreed":
                raise AppError("INVALID_STATE", "Only an agreed offer can be funded.")
            # Re-read inside the transaction: a concurrent block (which rewrites this offer)
            # conflicts with this write, so Berry is never held across a block.
            await self._assert_available(doc, tx)
            await self.escrow.hold_in(tx, ref_type="agreement", ref_id=offer_id, payer=founder_id,
                                      payee=str(doc["contributorUserId"]),
                                      amount=doc["agreement"]["amount"], actor=actor)
            return await self._transition(doc, actor, "funded",
                                          {"agreement.fundedAt": self._now()}, tx=tx)

        return await self.runner.run(work)

    async def fund(self, user, offer_id: str):
        doc, me = await self.get_for(user.id, offer_id)
        if me != "founder":
            raise AppError("FORBIDDEN", "Only the founder funds the agreement.")
        res = await self.fund_by_id(user.id, offer_id, actor=user.id)
        if doc["status"] != "funded":
            await self.notify.funded(res)
        return res

    async def submit(self, user, offer_id: str, *, note: str, link: str | None):
        doc, me = await self.get_for(user.id, offer_id)
        if me != "contributor":
            raise AppError("FORBIDDEN", "Only the contributor submits the work.")
        if doc["status"] != "funded":
            raise AppError("INVALID_STATE", "Work can be submitted once the agreement is funded.")
        await self._assert_available(doc)
        now = self._now()
        res = await self._transition(doc, user.id, "submitted", {
            "agreement.submittedAt": now, "agreement.submissionNote": note,
            "agreement.submissionLink": link,
            "agreement.autoReleaseAt": now + timedelta(days=self.settings.payments.work_auto_release_days),
        })
        await self.notify.submitted(res)
        return res

    async def _pay(self, doc, actor: str | None, status: str, extra: dict[str, Any],
                   tx: Tx | None = None):
        offer_id = str(doc["_id"])

        async def work(tx: Tx):
            await self.escrow.release_in(tx, "agreement", offer_id, actor)
            return await self._transition(doc, actor, status,
                                          {"agreement.completedAt": self._now(), **extra}, tx=tx)

        return await work(tx) if tx is not None else await self.runner.run(work)

    async def _return(self, doc, actor: str | None, status: str, extra: dict[str, Any],
                      tx: Tx | None = None):
        """Returns the held Berry to the founder and moves the offer to ``status``."""
        offer_id = str(doc["_id"])

        async def work(tx: Tx):
            await self.escrow.return_in(tx, "agreement", offer_id, actor)
            return await self._transition(doc, actor, status, extra, tx=tx)

        return await work(tx) if tx is not None else await self.runner.run(work)

    async def complete(self, user, offer_id: str):
        doc, me = await self.get_for(user.id, offer_id)
        if me != "founder":
            raise AppError("FORBIDDEN", "Only the founder accepts the work.")
        if doc["status"] != "submitted":
            raise AppError("INVALID_STATE", "There is no submitted work to accept.")
        await self._assert_available(doc)
        res = await self._pay(doc, user.id, "completed", {"agreement.completedBy": "founder"})
        await self.notify.paid(res, automatic=False)
        return res

    def _claim_window(self, *, now, cancelled_by: str | None, reason: str,
                      closed_reason: str) -> dict[str, Any]:
        """``$set`` of a founder-side cancellation of started work: the Berry stays held."""
        return {
            "closedReason": closed_reason, "agreement.cancelledBy": cancelled_by,
            "agreement.cancelReason": reason, "agreement.cancelRequestedAt": now,
            "agreement.claimDeadline": now + timedelta(
                days=self.settings.payments.work_cancel_claim_days),
        }

    async def cancel(self, user, offer_id: str, *, reason: str):
        """Before funding either party cancels freely. Funded work cancelled by the CONTRIBUTOR
        returns the Berry; cancelled by the FOUNDER it opens the claim window (the Berry stays
        held until the contributor accepts, claims payment, or ``claimDeadline`` passes)."""
        doc, me = await self.get_for(user.id, offer_id)
        if doc["status"] == "agreed":
            res = await self._transition(doc, user.id, "cancelled", {
                "closedReason": f"cancelled_by_{me}", "agreement.cancelledBy": me,
                "agreement.cancelReason": reason})
            await self.notify.cancelled(res, me, returned=False)
            return res
        if doc["status"] == "cancellation_pending" and me == "founder":
            return doc  # already cancelled: waiting for the contributor (repeat is harmless)
        if doc["status"] == "cancellation_pending":
            raise AppError("INVALID_STATE", "The founder cancelled this work. Accept the "
                           "cancellation or claim payment for the work you did.")
        if doc["status"] != "funded":
            raise AppError("INVALID_STATE", "This agreement can no longer be cancelled. "
                           "If something went wrong after submission, open a dispute.")
        if me == "contributor":
            res = await self._return(doc, user.id, "cancelled", {
                "closedReason": "cancelled_by_contributor", "agreement.cancelledBy": me,
                "agreement.cancelReason": reason})
            await self.notify.cancelled(res, me, returned=True)
            return res
        res = await self._transition(doc, user.id, "cancellation_pending", self._claim_window(
            now=self._now(), cancelled_by="founder", reason=reason,
            closed_reason="cancelled_by_founder"))
        await self.notify.cancellation_pending(res)
        return res

    async def accept_cancellation(self, user, offer_id: str):
        """The contributor agrees to the founder's cancellation: the Berry goes back now."""
        doc, me = await self.get_for(user.id, offer_id)
        if me != "contributor":
            raise AppError("FORBIDDEN", "Only the contributor answers a cancellation.")
        ag = doc.get("agreement") or {}
        if doc["status"] == "cancelled" and ag.get("cancelOutcome") == "accepted":
            return doc  # repeat
        if doc["status"] != "cancellation_pending":
            raise AppError("INVALID_STATE", "There is no cancellation waiting for you.")
        res = await self._return(doc, user.id, "cancelled", {
            "agreement.cancelOutcome": "accepted", "agreement.cancelSettledAt": self._now()})
        await self.notify.cancellation_closed(res, accepted=True)
        return res

    async def dispute(self, user, offer_id: str, *, reason: str):
        """Submitted work: either party. Funded work, or founder-cancelled work during its claim
        window: the contributor (a claim for the work done). The Berry stays held and an
        administrator splits it (``resolve``)."""
        doc, me = await self.get_for(user.id, offer_id)
        status = doc["status"]
        if status == "cancellation_pending":
            if me != "contributor":
                raise AppError("INVALID_STATE", "The contributor answers this cancellation.")
            if not self._claim_open(doc):
                raise AppError("EXPIRED", "The time to claim payment for this work has passed.")
        elif status == "funded":
            if me != "contributor":
                raise AppError("INVALID_STATE", "Only submitted work can be disputed. To stop "
                               "funded work, cancel it.")
        elif status != "submitted":
            raise AppError("INVALID_STATE", "Only submitted work can be disputed.")
        res = await self._transition(doc, user.id, "disputed", {
            "agreement.disputeReason": reason, "agreement.disputedBy": me,
            "agreement.disputedAt": self._now(), "agreement.disputeStage": status,
            "agreement.autoReleaseAt": None,
            **({"agreement.cancelOutcome": "claimed"} if status == "cancellation_pending" else {}),
        })
        await self.notify.disputed(res, me, claim=status == "cancellation_pending")
        return res

    async def resolve(self, admin, offer_id: str, *, release: int, resolution: str):
        doc = await self.col.find_one({"_id": ObjectId(offer_id)})
        if doc is None:
            raise AppError("NOT_FOUND", "The requested resource was not found.")
        if doc["status"] != "disputed":
            raise AppError("INVALID_STATE", "Only disputed agreements are resolved here.")
        if admin.id in (str(doc["founderUserId"]), str(doc["contributorUserId"])):
            raise AppError("FORBIDDEN", "Ask another administrator to resolve a dispute you are part of.")

        async def work(tx: Tx):
            await self.escrow.split_in(tx, "agreement", offer_id, release, admin.id)
            return await self._transition(doc, admin.id, "resolved", {
                "agreement.resolution": resolution, "agreement.releasedBerry": release,
                "agreement.completedAt": self._now(),
            }, tx=tx)

        res = await self.runner.run(work)
        await self.notify.resolved(res, released=release)
        return res

    # ------------------------------------------------------------------ lists & sweep
    async def list_by_status(self, status: str, limit: int = 100) -> list[dict[str, Any]]:
        return [d async for d in self.col.find({"status": status})
                .sort([("updatedAt", 1), ("_id", 1)]).limit(limit)]

    async def list_for(self, user_id: str, role: str | None, status: str | None) -> list[dict[str, Any]]:
        uid = ObjectId(user_id)
        q: dict[str, Any] = {"founderUserId": uid} if role == "founder" else \
            {"contributorUserId": uid} if role == "contributor" else \
            {"$or": [{"founderUserId": uid}, {"contributorUserId": uid}]}
        if status:
            q["status"] = status
        return [d async for d in self.col.find(q).sort([("updatedAt", -1), ("_id", -1)]).limit(100)]

    async def sweep(self) -> dict[str, int]:
        """60-second job: negotiation expiry, auto-release of reviewed-too-late work, the end of
        claim windows (Berry back to the founder) and the 24-hour expiry reminders."""
        now = self._now()
        out = {"expired": 0, "autoReleased": 0, "heldForReview": 0, "claimWindowsClosed": 0,
               "expiryReminders": 0}
        async for d in self.col.find({"status": {"$in": list(NEGOTIATING)}, "respondBy": {"$lte": now}}).limit(200):
            try:
                await self._transition(d, None, "expired", {"closedReason": "expired"})
                out["expired"] += 1
            except AppError:
                pass
        async for d in self.col.find({"status": "submitted", "agreement.autoReleaseAt": {"$lte": now}}).limit(200):
            try:
                contributor = await self.identity.find_user_by_id(str(d["contributorUserId"]))
                if contributor is None or contributor.status != "active":
                    # Never pay a suspended account automatically: an administrator decides.
                    await self._hold_for_admin(d, "account_suspended")
                    out["heldForReview"] += 1
                    continue
                res = await self._pay(d, None, "completed", {"agreement.completedBy": "auto_release"})
                out["autoReleased"] += 1
                await self.notify.paid(res, automatic=True)
            except AppError:
                pass
        async for d in self.col.find({"status": "cancellation_pending",
                                      "agreement.claimDeadline": {"$lte": now}}).limit(200):
            try:
                res = await self._return(d, None, "cancelled", {
                    "agreement.cancelOutcome": "claim_window_elapsed",
                    "agreement.cancelSettledAt": now})
                out["claimWindowsClosed"] += 1
                await self.notify.cancellation_closed(res, accepted=False)
            except AppError:
                pass
        out["expiryReminders"] = await self._remind_expiring(now)
        return {k: v for k, v in out.items() if v}

    async def _remind_expiring(self, now) -> int:
        """Emails the person whose turn it is once per round, 24 hours before it expires."""
        n = 0
        soon = now + timedelta(hours=24)
        async for d in self.col.find({"status": {"$in": list(NEGOTIATING)},
                                      "respondBy": {"$gt": now, "$lte": soon}}).limit(200):
            due = d["respondBy"]
            last = d["rounds"][-1]["at"] if d.get("rounds") else d["createdAt"]
            if d.get("expiryNoticeFor") == due or due - last <= timedelta(hours=24):
                continue  # already reminded, or the round itself was announced < 24 h ago
            # Claim the reminder without touching ``rev`` (a concurrent answer must not fail).
            claimed = await self.col.update_one(
                {"_id": d["_id"], "status": d["status"], "respondBy": due,
                 "expiryNoticeFor": {"$ne": due}},
                {"$set": {"expiryNoticeFor": due}},
            )
            if claimed.modified_count == 1:
                await self.notify.expiring(d, _turn_party(d["status"]) or "contributor")
                n += 1
        return n

    async def _hold_for_admin(self, doc, cause: str, tx: Tx | None = None):
        """Submitted work CoFoundry must review before paying (contributor blocked the founder
        after submitting, or the contributor's account is suspended): disputed by the system,
        settled by an administrator (``resolve``)."""
        return await self._transition(doc, None, "disputed", {
            "agreement.disputeReason": SYSTEM_HOLD_REASON, "agreement.disputedBy": "system",
            "agreement.disputedAt": self._now(), "agreement.disputeStage": doc["status"],
            "agreement.holdCause": cause, "agreement.autoReleaseAt": None,
        }, tx=tx)

    # ------------------------------------------------------------------ blocks & suspensions
    async def exists_between(self, a: str, b: str) -> bool:
        """Any offer (any status) between the two users: legitimate visibility for blocking and
        reporting (a contributor may block a founder they only know from an offer)."""
        try:
            x, y = ObjectId(a), ObjectId(b)
        except Exception:  # noqa: BLE001
            return False
        return await self.col.find_one({"$or": [{"founderUserId": x, "contributorUserId": y},
                                                {"founderUserId": y, "contributorUserId": x}]},
                                       {"_id": 1}) is not None

    async def open_between(self, a: str, b: str) -> bool:
        """An offer between the two users that a suspension would settle (``OPEN_STATUSES``:
        negotiating, agreed, funded, in a claim window or submitted)."""
        try:
            x, y = ObjectId(a), ObjectId(b)
        except Exception:  # noqa: BLE001
            return False
        return await self.col.find_one({
            "status": {"$in": list(OPEN_STATUSES)},
            "$or": [{"founderUserId": x, "contributorUserId": y},
                    {"founderUserId": y, "contributorUserId": x}],
        }, {"_id": 1}) is not None

    async def _settle_for_safety(self, doc: dict[str, Any], *, cause: str, founder_side: bool,
                                 contributor_suspended: bool, tx: Tx) -> Notice | None:
        """Settles one open offer when the pair is blocked or a party suspended, inside the
        caller's transaction (same table as trial sprints). ``founder_side``: the founder blocked
        the contributor, or the founder is the suspended party. Returns the email to send once
        the transaction commits (blocks themselves are never named to anyone)."""
        status = doc["status"]
        if status in NEGOTIATING or status == "agreed":
            await self._transition(doc, None, "cancelled", {"closedReason": cause}, tx=tx)
            return None
        if status == "funded":
            if founder_side:  # work had started: the contributor may claim payment for it
                res = await self._transition(doc, None, "cancellation_pending", self._claim_window(
                    now=self._now(), cancelled_by=None, reason="", closed_reason=cause), tx=tx)
                return lambda: self.notify.cancellation_pending(res)
            await self._return(doc, None, "cancelled", {"closedReason": cause}, tx=tx)
            return None
        if status == "cancellation_pending":
            if contributor_suspended:  # nobody can claim any more: the Berry goes back
                await self._return(doc, None, "cancelled", {
                    "agreement.cancelOutcome": "contributor_unavailable",
                    "agreement.cancelSettledAt": self._now()}, tx=tx)
            return None
        if status == "submitted":
            if founder_side:  # the work was delivered: the founder cannot claw it back
                res = await self._pay(doc, None, "completed", {"agreement.completedBy": "system"},
                                      tx=tx)
                return lambda: self.notify.paid(res, automatic=False, settled=True)
            await self._hold_for_admin(doc, cause, tx=tx)
        return None

    async def terminate_pair_in_tx(self, blocker_id: str, blocked_id: str, tx: Tx) -> list[Notice]:
        """Block effects on offers (both directions) inside the block's transaction: every open
        offer between the two is settled (``_settle_for_safety``). Returns deferred emails."""
        a, b = ObjectId(blocker_id), ObjectId(blocked_id)
        q = {"status": {"$in": list(OPEN_STATUSES)},
             "$or": [{"founderUserId": a, "contributorUserId": b},
                     {"founderUserId": b, "contributorUserId": a}]}
        notices: list[Notice] = []
        for d in [x async for x in self.col.find(q, **tx.opt).limit(500)]:
            n = await self._settle_for_safety(
                d, cause="blocked", founder_side=str(d["founderUserId"]) == blocker_id,
                contributor_suspended=False, tx=tx)
            if n is not None:
                notices.append(n)
        return notices

    async def on_user_suspended(self, user_id: str) -> int:
        """Suspension effects (Section 21): every open offer of the user is settled, one
        transaction each. Returns the number of offers settled."""
        uid = ObjectId(user_id)
        ids = [d["_id"] async for d in self.col.find(
            {"status": {"$in": list(OPEN_STATUSES)},
             "$or": [{"founderUserId": uid}, {"contributorUserId": uid}]}, {"_id": 1}).limit(1000)]
        n = 0
        for oid in ids:
            async def work(tx: Tx, oid=oid) -> tuple[bool, Notice | None]:
                d = await self.col.find_one({"_id": oid}, **tx.opt)
                if d is None or d["status"] not in OPEN_STATUSES:
                    return False, None
                founder = str(d["founderUserId"]) == user_id
                return True, await self._settle_for_safety(
                    d, cause="account_suspended", founder_side=founder,
                    contributor_suspended=not founder, tx=tx)

            try:
                settled, notice = await self.runner.run(work)
            except AppError:
                log.warning("offer not settled on suspension", offer_id=str(oid))
                continue
            n += int(settled)
            if notice is not None:
                await self.dispatch([notice])
        return n

    # ------------------------------------------------------------------ discovery & summary
    async def _recommended(self, founder_id: str, brief_id: str | None) -> list[tuple[str, str]]:
        """(briefId, candidateUserId) of the latest recommendation batch of each of the
        founder's briefs — exactly what ``recommendations.recently_recommended`` accepts."""
        batches = getattr(self.container, "recommendation_store", None)
        briefs = getattr(self.container, "brief_store", None)
        if batches is None or briefs is None:
            return []
        if brief_id is not None:
            brief_ids = [brief_id]
        else:
            brief_ids = [b.id for b in (await briefs.list_by_founder(
                founder_id, PageRequest(after=None, limit=50)))[:50]]
        out: list[tuple[str, str]] = []
        for bid in brief_ids:
            batch = await batches.find_latest_for_brief(bid)
            if batch is not None and batch.founder_user_id == founder_id:
                out += [(bid, e.candidate_user_id) for e in batch.entries]
        return out

    async def eligible_contributors(self, founder, brief_id: str | None = None
                                    ) -> list[EligibleContributorView]:
        """Contributors the founder may make an offer to right now — the same rule ``create``
        applies: an interview, a match or a recent recommendation, an active contributor
        account and no block in either direction. Optionally limited to one of their briefs."""
        db = self.mongo.db
        if brief_id is not None:
            brief = await db["startup_briefs"].find_one({"_id": ObjectId(brief_id)},
                                                        {"founderUserId": 1})
            if brief is None or str(brief["founderUserId"]) != founder.id:
                raise not_found()
        scope: dict[str, Any] = {"founderUserId": ObjectId(founder.id)}
        if brief_id is not None:
            scope["briefId"] = ObjectId(brief_id)
        found: dict[str, dict[str, str | None]] = {}  # user id -> reason -> brief id

        def add(uid: Any, reason: str, bid: Any) -> None:
            found.setdefault(str(uid), {}).setdefault(reason, str(bid) if bid else None)

        async for d in db["matches"].find(scope, {"candidateUserId": 1, "briefId": 1}) \
                .sort([("createdAt", -1)]).limit(500):
            add(d["candidateUserId"], "matched", d.get("briefId"))
        async for d in db["interview_sessions"].find(scope, {"candidateUserId": 1, "briefId": 1}) \
                .sort([("invitedAt", -1)]).limit(500):
            add(d["candidateUserId"], "interviewed", d.get("briefId"))
        for bid, cid in await self._recommended(founder.id, brief_id):
            add(cid, "recommended", bid)
        found.pop(founder.id, None)
        ids = list(found)
        policy = getattr(self.container, "block_policy", None)
        blocked = await policy.blocked_among(founder.id, ids) if policy is not None and ids else set()
        users = {u.id: u for u in await self.identity.find_users_by_ids(ids)}
        out: list[EligibleContributorView] = []
        for uid, reasons in found.items():
            u = users.get(uid)
            if u is None or u.status != "active" or "candidate" not in u.roles or uid in blocked:
                continue
            ordered = [r for r in ELIGIBLE_PRIORITY if r in reasons]
            out.append(EligibleContributorView(
                user_id=uid, display_name=u.display_name, reason=ordered[0],  # type: ignore[arg-type]
                reasons=ordered, brief_id=reasons[ordered[0]]))  # type: ignore[arg-type]
        out.sort(key=lambda v: (ELIGIBLE_PRIORITY.index(v.reason), v.display_name.lower(), v.user_id))
        return out[:ELIGIBLE_MAX]

    async def summary(self, user_id: str) -> OfferSummaryView:
        """What waits for the viewer across their offers (navigation badge)."""
        uid = ObjectId(user_id)
        now = self._now()
        as_founder = {"founderUserId": uid}
        as_contributor = {"contributorUserId": uid}
        turn = {"$or": [{**as_founder, "status": "awaiting_founder"},
                        {**as_contributor, "status": "awaiting_contributor"}]}
        count = self.col.count_documents
        your_turn = await count({**turn, "respondBy": {"$gt": now}})
        expiring = await count({**turn, "respondBy": {"$gt": now,
                                                      "$lte": now + timedelta(hours=24)}})
        funding = await count({**as_founder, "status": "agreed"})
        review = await count({**as_founder, "status": "submitted"})
        progress = await count({**as_contributor, "status": "funded"})
        pending = await count({**as_contributor, "status": "cancellation_pending",
                               "agreement.claimDeadline": {"$gt": now}})
        return OfferSummaryView(
            your_turn=your_turn, expiring_soon=expiring, awaiting_funding=funding,
            awaiting_review=review, in_progress=progress, cancellation_pending=pending,
            action_required=your_turn + funding + review + pending,
        )
