"""Phases 12-13 — the trial sprint state machine (Contract Sections 12, 13, 16, 20). Port of
``apps/server/src/collaboration/sprints.ts``, with paid sprints (``payments.py``).

One sprint per match. Terms are versioned; every edit increments the version, recomputes the
canonical terms hash and clears all approvals. A sprint becomes active only when BOTH
participants hold an approval of the same version and hash (the server records the proposer's
at send and the other participant's at approve; identities come from the session, never the
body) AND the founder's Berry is held in escrow in the same transaction. The candidate submits
one HTTPS link (never fetched), the founder reviews every criterion once, and both acknowledge
the outcome to complete it (which releases the Berry). Deadlines and the 7-day review and
acknowledgement windows are enforced in every handler and by the 60-second sweep; a missed
window cancels the sprint, ends the match, settles the escrow and keeps the history.
"""

from __future__ import annotations

import math
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ..auth.models import UserRecord
from ..core.canonical import canonical_json, sha256_hex
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import iso as _iso
from ..db.records import is_duplicate_key
from ..db.transactions import Tx
from ..shared import (
    SPRINT_LIMITS,
    TERMINAL_SPRINT_STATUSES,
    VERSIONS,
    check_submission_url,
    deadline_issue,
    overall_outcome,
    public_reason,
    sprint_proposal_issues,
)
from ..shared._jscompat import js_date_parse, js_trim
from .common import (
    both_active,
    conflict,
    forbidden,
    invalid,
    iso,
    not_found,
    participant_role,
    summary_of,
    timeline_view,
    unavailable,
)
from .payments import SprintPayments, paid_terms_issues
from .records import (
    AcknowledgementRecord,
    ApprovalRecord,
    CriterionResultRecord,
    MatchRecord,
    ReviewRecord,
    SprintVersionRecord,
    SubmissionRecord,
    TimelineRecord,
    TrialSprintRecord,
    with_event,
)
from .requests import cancel_sprint_record
from .store import MatchStore, SprintStore

L = SPRINT_LIMITS
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
log = get_logger("collaboration")
PROPOSAL_FIELDS = ("title", "scope", "deliverables", "criteria", "expectedHours", "deadline",
                   "compensation")


def terms_hash_of(t: dict[str, Any]) -> str:
    """Section 13: hash covers scope, deliverables, criteria, hours, deadline, compensation, IP."""
    return sha256_hex(canonical_json({
        "scope": t["scope"],
        "deliverables": t["deliverables"],
        "criteria": t["criteria"],
        "expectedHours": t["expectedHours"],
        "deadline": t["deadline"],
        "compensation": t["compensation"],
        "ipPolicyVersion": t["ipPolicyVersion"],
    }))


def _criterion_id() -> str:
    return f"c_{secrets.token_hex(4)}"


def field_errors(issues: list[dict[str, str]]) -> AppError:
    fe: dict[str, list[str]] = {}
    for i in issues:
        fe.setdefault(i["field"], []).append(i["message"])
    return AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=fe)


def _ms_to_iso(t: float) -> str:
    return _iso(EPOCH + timedelta(milliseconds=t)) or ""


def normalize_input(inp: dict[str, Any]) -> dict[str, Any]:
    t = js_date_parse(inp["deadline"]) if isinstance(inp["deadline"], str) else math.nan
    deadline = inp["deadline"]
    if math.isfinite(t):
        try:
            deadline = _ms_to_iso(t)
        except (OverflowError, ValueError):
            pass
    return {
        "title": js_trim(inp["title"]),
        "scope": js_trim(inp["scope"]),
        "deliverables": [js_trim(d) for d in inp["deliverables"]],
        "criteria": [js_trim(c) for c in inp["criteria"]],
        "expectedHours": inp["expectedHours"],
        "deadline": deadline,
        "compensation": inp["compensation"],
    }


def terms_from(inp: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    # Unchanged criterion text at the same position keeps its id; anything new gets a fresh id.
    criteria = []
    prev_criteria = (previous or {}).get("criteria") or []
    for i, text in enumerate(inp["criteria"]):
        prev = prev_criteria[i] if i < len(prev_criteria) else None
        criteria.append({"id": prev["id"] if prev and prev["text"] == text else _criterion_id(),
                         "text": text})
    return {
        "title": inp["title"],
        "scope": inp["scope"],
        "deliverables": inp["deliverables"],
        "criteria": criteria,
        "expectedHours": inp["expectedHours"],
        "deadline": inp["deadline"],
        "compensation": inp["compensation"],
        "ipPolicyVersion": VERSIONS["ipPolicy"],
    }


def input_of(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": t["title"],
        "scope": t["scope"],
        "deliverables": t["deliverables"],
        "criteria": [c["text"] for c in t["criteria"]],
        "expectedHours": t["expectedHours"],
        "deadline": t["deadline"],
        "compensation": t["compensation"],
    }


def proposal_issues(inp: dict[str, Any], minimum: dict[str, Any], now: datetime
                    ) -> list[dict[str, str]]:
    """Section 13 proposal rules plus the paid-sprint rule (no unpaid trial work)."""
    return [*sprint_proposal_issues(inp, minimum, now), *paid_terms_issues(inp.get("compensation"))]


def check_url(raw: str) -> str:
    r = check_submission_url(raw)
    if not r["ok"]:
        raise AppError("VALIDATION_FAILED", r["message"], field_errors={"url": [r["message"]]})
    return r["url"]


@dataclass
class Change:
    next: TrialSprintRecord
    match: Callable[[MatchRecord], MatchRecord | None] | None = None


ChangeFn = Callable[[TrialSprintRecord, str, datetime, Tx], Awaitable[Change | None]]


#: Versions a sprint proposal may go through (history lives in the sprint document).
MAX_SPRINT_VERSIONS = 20

class SprintService:
    def __init__(self, container: Any, sprints: SprintStore, matches: MatchStore, guards: Any,
                 payments: SprintPayments):
        self.c = container
        self.sprints = sprints
        self.matches = matches
        self.guards = guards
        self.payments = payments

    def now(self) -> datetime:
        return self.c.now()

    @property
    def tx(self):
        return self.c.tx

    @property
    def identity(self):
        return self.c.identity

    @property
    def blocks(self):
        return self.c.block_store

    @property
    def audit(self):
        return self.c.audit

    def _role_of(self, s: TrialSprintRecord, user: UserRecord) -> str | None:
        return participant_role(s, user)

    def participant(self, s: TrialSprintRecord, role: str) -> str:
        """The participant's user id with the given role."""
        return s.founder_user_id if role == "founder" else s.candidate_user_id

    # --- Create / read -------------------------------------------------------------------------
    async def create(self, user: UserRecord, match_id: str, raw: dict[str, Any], sid: str
                     ) -> dict[str, Any]:
        same = await self.sprints.find_by_id(sid)
        if same is not None:
            if not self._role_of(same, user):
                raise not_found()
            return await self.view(user, same)
        match = await self.matches.find_by_id(match_id)
        role = participant_role(match, user) if match else None
        if match is None or not role:
            raise not_found()
        if match.status != "active":
            raise invalid("A sprint can be proposed only on an active match.")
        if match.sprint_id:
            raise invalid("This match already has its one trial sprint.")
        await self._assert_pair_available(match)
        inp = normalize_input(raw)
        issues = proposal_issues(inp, match.terms_snapshot["compensation"], self.now())
        if issues:
            raise field_errors(issues)
        now = self.now()
        terms = terms_from(inp, None)
        terms_hash = terms_hash_of(terms)
        record = TrialSprintRecord(
            id=sid,
            rev=0,
            match_id=match.id,
            founder_user_id=match.founder_user_id,
            candidate_user_id=match.candidate_user_id,
            proposer_user_id=user.id,
            contributor_user_id=match.candidate_user_id,
            reviewer_user_id=match.founder_user_id,
            version=1,
            terms_hash=terms_hash,
            terms=terms,
            minimum_compensation=match.terms_snapshot["compensation"],
            approvals=[],
            history=[SprintVersionRecord(version=1, terms=terms, terms_hash=terms_hash,
                                         changed_at=now, changed_by=user.id)],
            status="proposed",
            timeline=[TimelineRecord(at=now, event="Proposal drafted (version 1)", actor=role)],
            created_at=now,
            updated_at=now,
        )

        async def work(tx: Tx) -> TrialSprintRecord:
            await self.guards.touch(match.founder_user_id, match.candidate_user_id, tx)
            await self._assert_pair_available(match, tx)
            m = await self.matches.find_by_id(match.id, tx)
            if m is None or m.status != "active":
                raise invalid("This match is no longer active.")
            if m.sprint_id:
                raise invalid("This match already has its one trial sprint.")
            ins = await self.sprints.insert(record, tx)
            if ins == "duplicate":
                raise invalid("This match already has its one trial sprint.")
            linked = await self.matches.replace(
                with_event(m, "Trial sprint proposed", role, now, sprint_id=sid, updated_at=now),
                m.rev, tx,
            )
            if linked is None:
                raise conflict("The match changed. Try again.")
            await self._audit(user, "sprint.created", sid, tx)
            saved = await self.sprints.find_by_id(sid, tx)
            assert saved is not None
            return saved

        try:
            saved = await self.tx.run(work)
            return await self.view(user, saved)
        except Exception as err:
            if not is_duplicate_key(err):
                raise
            again = await self.sprints.find_by_id(sid)
            if again is not None and self._role_of(again, user):
                return await self.view(user, again)
            raise invalid("This match already has its one trial sprint.") from None

    async def get(self, user: UserRecord, sid: str) -> dict[str, Any]:
        s = await self.sprints.find_by_id(sid)
        if s is None or not self._role_of(s, user):
            raise not_found()
        return await self.view(user, await self._reconciled(s))

    async def _assert_pair_available(self, m: MatchRecord, tx: Tx | None = None) -> None:
        if await self.blocks.exists_either(m.founder_user_id, m.candidate_user_id, tx):
            raise unavailable()
        f = await self.identity.find_user_by_id(m.founder_user_id)
        cnd = await self.identity.find_user_by_id(m.candidate_user_id)
        if not both_active(f, cnd):
            raise unavailable()

    # --- Time rules ----------------------------------------------------------------------------
    def _due_cancellation(self, s: TrialSprintRecord, now: datetime) -> str | None:
        """The cancellation a passed deadline or window requires now, or None."""
        deadline = js_date_parse(s.terms.get("deadline") or "")
        if s.status in ("proposed", "awaiting_approval") and now >= _deadline_dt(deadline):
            return "proposal_expired"
        if s.status == "active" and now >= _deadline_dt(deadline):
            return "deadline_missed"
        if s.status == "submitted" and s.submitted_at \
                and now >= s.submitted_at + timedelta(milliseconds=L["reviewWindowMs"]):
            return "review_timeout"
        if s.status == "reviewed" and s.reviewed_at \
                and now >= s.reviewed_at + timedelta(milliseconds=L["acknowledgementWindowMs"]):
            return "acknowledgement_timeout"
        return None

    async def _reconciled(self, s: TrialSprintRecord) -> TrialSprintRecord:
        """Applies a due cancellation (and ends the match) in its own transaction."""
        if not self._due_cancellation(s, self.now()):
            return s

        async def work(tx: Tx) -> TrialSprintRecord | None:
            await self.guards.touch(s.founder_user_id, s.candidate_user_id, tx)
            cur = await self.sprints.find_by_id(s.id, tx)
            if cur is None:
                return None
            due = self._due_cancellation(cur, self.now())
            if not due:
                return cur
            return await self._cancel_in_tx(cur, due, None, "system", tx)

        try:
            out = await self.tx.run(work)
        except Exception:  # noqa: BLE001
            out = None
        return out or (await self.sprints.find_by_id(s.id)) or s

    async def _cancel_in_tx(self, s: TrialSprintRecord, reason: str, note: str | None, actor: str,
                            tx: Tx) -> TrialSprintRecord:
        now = self.now()
        nxt = cancel_sprint_record(s, reason, note, actor, now)
        nxt, action = await self.payments.finalize(tx, s, nxt, at=now)
        saved = await self.sprints.replace(nxt, s.rev, tx)
        if saved is None:
            raise conflict("The sprint changed. Try again.")
        await self.payments.apply(tx, saved, action, None)
        m = await self.matches.find_by_id(s.match_id, tx)
        if m is not None and m.status == "active":
            rejected = reason == "rejected"
            ended = with_event(
                m, "Match ended: proposal rejected" if rejected else "Match ended: sprint cancelled",
                actor, now,  # type: ignore[arg-type]
                status="ended", ended_at=now,
                end_reason="sprint_rejected" if rejected else "sprint_cancelled", end_note=None,
                updated_at=now,
            )
            if await self.matches.replace(ended, m.rev, tx) is None:
                raise conflict("The match changed. Try again.")
        return saved

    async def sweep(self) -> int:
        """60-second job: proposal expiry, missed deadlines, review and acknowledgement timeouts."""
        now = self.now()
        ids = await self.sprints.find_due_ids(
            now,
            now - timedelta(milliseconds=L["reviewWindowMs"]),
            now - timedelta(milliseconds=L["acknowledgementWindowMs"]),
            200,
        )
        n = 0
        for sid in ids:
            s = await self.sprints.find_by_id(sid)
            if s is None:
                continue
            after = await self._reconciled(s)
            if after.status == "cancelled" and s.status != "cancelled":
                n += 1
        await self.sweep_claims()
        return n

    # --- Payment claim windows (founder ended started work before submission) ------------------
    async def sweep_claims(self) -> dict[str, int]:
        """Ends passed claim windows: without a claim the held Berry returns to the founder; an
        open or in-review sprint case keeps it for an administrator (``admin_resolve``)."""
        out = {"returned": 0, "adminReview": 0}
        for sid in await self.sprints.find_claim_due_ids(self.now(), 200):
            async def work(tx: Tx, sid: str = sid) -> str | None:
                s = await self.sprints.find_by_id(sid, tx)
                now = self.now()
                if s is None or s.payment_claim_state != "open" or s.payment_claim_deadline is None \
                        or s.payment_claim_deadline > now:
                    return None
                esc = await self.payments.get(sid, tx)
                if esc is None or esc.status != "held":
                    nxt, outcome = s.model_copy(update={"payment_claim_state": "settled",
                                                        "updated_at": now}), None
                elif await self.payments.claim_blocked_by_case(sid, tx):
                    nxt, outcome = with_event(s, self.payments.event_for("keep", s), "system", now,
                                              payment_claim_state="admin_review",
                                              updated_at=now), "adminReview"
                else:
                    nxt, outcome = with_event(s, self.payments.event_for("return", s), "system",
                                              now, payment_claim_state="returned",
                                              updated_at=now), "returned"
                if await self.sprints.replace(nxt, s.rev, tx) is None:
                    raise conflict("The sprint changed. Try again.")
                if outcome == "returned":
                    await self.payments.escrow.return_in(tx, "sprint", sid, None)
                await self.audit.record(actor_id=None, action="sprint.claim_window_closed",
                                        target_type="sprint", target_id=sid,
                                        metadata={"outcome": outcome or "settled"}, tx=tx)
                return outcome

            try:
                outcome = await self.tx.run(work)
            except Exception:  # noqa: BLE001 — retried by the next sweep
                log.warning("sprint claim window not closed", sprint_id=sid, exc_info=True)
                continue
            if outcome:
                out[outcome] += 1
        if any(out.values()):
            log.info("sprint claim windows closed", **out)
        return out

    async def on_payment_claim(self, sprint_id: str, user_id: str) -> bool:
        """The contributor opened a sprint safety case while the claim window is open: that is
        their claim for work done. The Berry stays held until an administrator settles it."""
        s = await self.sprints.find_by_id(sprint_id)
        if s is None or s.contributor_user_id != user_id or s.payment_claim_state != "open":
            return False

        async def work(tx: Tx) -> bool:
            cur = await self.sprints.find_by_id(sprint_id, tx)
            now = self.now()
            if cur is None or cur.payment_claim_state != "open" or cur.payment_claim_deadline is None \
                    or now >= cur.payment_claim_deadline:
                return False
            nxt = with_event(cur, "The contributor claimed payment for work done; CoFoundry will "
                                  "settle the held Berry", "system", now,
                             payment_claim_state="claimed", updated_at=now)
            if await self.sprints.replace(nxt, cur.rev, tx) is None:
                raise conflict("The sprint changed. Try again.")
            await self.audit.record(actor_id=user_id, action="sprint.payment_claimed",
                                    target_type="sprint", target_id=sprint_id, tx=tx)
            return True

        return await self.tx.run(work)

    async def legacy_running(self, limit: int = 200) -> list[dict[str, Any]]:
        """Operator report: running Express-era sprints that started without escrow (no Berry
        can be held for them retroactively; see COLLABORATION_AND_SAFETY.md)."""
        out: list[dict[str, Any]] = []
        for s in await self.sprints.find_started(("active", "submitted", "reviewed"), limit):
            if await self.payments.get(s.id) is None:
                view = await self.payments.view(s, "admin")
                out.append({"id": s.id, "matchId": s.match_id, "status": s.status,
                            "paymentStatus": view["status"],
                            "compensationType": (s.terms.get("compensation") or {}).get("type"),
                            "startedAt": iso(s.started_at)})
        return out

    # --- Transitions ---------------------------------------------------------------------------
    async def _transition(self, user: UserRecord, sid: str, action: str, change: ChangeFn
                          ) -> dict[str, Any]:
        """Runs one transition: reconciles time rules first (committed on their own), then — in a
        transaction guarded by the pair's RelationshipGuard — re-reads the sprint, checks the pair
        is still available and applies ``change``. ``change`` returns the next record, or None
        for an idempotent repeat. Activation holds the founder's Berry and a terminal transition
        settles it, both in the same transaction."""
        pre = await self.sprints.find_by_id(sid)
        role = self._role_of(pre, user) if pre else None
        if pre is None or not role:
            raise not_found()
        s0 = await self._reconciled(pre)
        if s0.status == "cancelled" and pre.status != "cancelled" \
                and s0.terminal_reason != "participant_cancelled":
            raise AppError("EXPIRED", "This sprint’s deadline or review window has passed.")

        async def work(tx: Tx) -> TrialSprintRecord:
            await self.guards.touch(s0.founder_user_id, s0.candidate_user_id, tx)
            s = await self.sprints.find_by_id(sid, tx)
            if s is None:
                raise not_found()
            now = self.now()
            if self._due_cancellation(s, now):
                raise AppError("EXPIRED", "This sprint’s deadline or review window has passed.")
            out = await change(s, role, now, tx)
            if out is None:
                return s  # idempotent repeat of an already-reached state
            if s.status not in TERMINAL_SPRINT_STATUSES:
                m = await self.matches.find_by_id(s.match_id, tx)
                if m is None:
                    raise not_found()
                if out.next.status != "cancelled":
                    if m.status != "active":
                        raise invalid("This match is no longer active.")
                    if await self.blocks.exists_either(s.founder_user_id, s.candidate_user_id, tx):
                        raise unavailable()
            nxt = out.next
            if nxt.status == "active" and s.status != "active":
                # Paid sprints: the founder's Berry is held as the sprint starts (same tx).
                esc = await self.payments.fund_in(tx, nxt, actor_id=user.id, actor_role=role)
                nxt = with_event(nxt, f"{esc.amount} Berry held in escrow until the trial ends",
                                 "system", now)
            nxt, settlement = await self.payments.finalize(tx, s, nxt, at=now,
                                                           initiator_user_id=user.id)
            written = await self.sprints.replace(nxt, s.rev, tx)
            if written is None:
                raise conflict("The sprint changed. Reload and try again.")
            await self.payments.apply(tx, written, settlement, user.id)
            if out.match is not None:
                m = await self.matches.find_by_id(s.match_id, tx)
                m_next = out.match(m) if m else None
                if m is not None and m_next is not None \
                        and await self.matches.replace(m_next, m.rev, tx) is None:
                    raise conflict("The match changed. Try again.")
            await self._audit(user, action, sid, tx, {"version": written.version})
            return written

        return await self.view(user, await self.tx.run(work))

    async def patch(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        """Revises the proposal (proposer only), at most ``MAX_SPRINT_VERSIONS`` versions."""
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change:
            if s.proposer_user_id != user.id:
                raise forbidden("Only the proposer can edit the terms.")
            if s.status not in ("proposed", "awaiting_approval"):
                raise invalid("Terms can no longer be edited.")
            if body["expectedVersion"] != s.version:
                raise conflict("The terms changed. Review the latest version.")
            if s.version >= MAX_SPRINT_VERSIONS:
                # Every version is kept in the sprint document: an unbounded history could push it
                # to MongoDB's 16 MB limit and make cancelling or blocking fail.
                raise invalid(f"These terms have been revised {MAX_SPRINT_VERSIONS} times. Send "
                              "them, or cancel and propose a new sprint.")
            inp = normalize_input({**input_of(s.terms), **body["changes"]})
            issues = proposal_issues(inp, s.minimum_compensation, now)
            if issues:
                raise field_errors(issues)
            terms = terms_from(inp, s.terms)
            terms_hash = terms_hash_of(terms)
            version = s.version + 1
            return Change(next=with_event(
                s, f"Terms revised (version {version}); earlier approvals no longer count", role,
                now, version=version, terms=terms, terms_hash=terms_hash,
                # Any change invalidates every earlier approval (SPR-01).
                approvals=[], status="proposed",
                history=[*s.history, SprintVersionRecord(version=version, terms=terms,
                                                         terms_hash=terms_hash, changed_at=now,
                                                         changed_by=user.id)],
                updated_at=now,
            ))

        return await self._transition(user, sid, "sprint.revised", change)

    async def send(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change | None:
            if s.proposer_user_id != user.id:
                raise forbidden("Only the proposer can send the proposal.")
            if s.status == "awaiting_approval" and body["expectedVersion"] == s.version:
                return None
            if s.status != "proposed":
                raise invalid("Only a draft proposal can be sent.")
            if body["expectedVersion"] != s.version:
                raise conflict("The terms changed. Review the latest version.")
            issues = proposal_issues(input_of(s.terms), s.minimum_compensation, now)
            if issues:
                raise field_errors(issues)
            _reject_unpaid_ack(body.get("acknowledgeUnpaid"))
            return Change(next=with_event(
                s, f"Version {s.version} sent and approved by the proposer", role, now,
                status="awaiting_approval", sent_at=now,
                approvals=[ApprovalRecord(user_id=user.id, version=s.version,
                                          terms_hash=s.terms_hash, approved_at=now)],
                updated_at=now,
            ))

        return await self._transition(user, sid, "sprint.sent", change)

    async def approve(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change | None:
            if s.proposer_user_id == user.id:
                raise forbidden("Your approval was recorded when you sent the proposal.")
            if s.status == "active" and any(
                a.user_id == user.id and a.version == body["expectedVersion"]
                and a.terms_hash == body["termsHash"] for a in s.approvals
            ):
                return None
            if s.status != "awaiting_approval":
                raise invalid("There is no proposal waiting for approval.")
            if body["expectedVersion"] != s.version or body["termsHash"] != s.terms_hash:
                raise conflict(
                    "These are not the current terms. Review the latest version before approving."
                )
            d = deadline_issue(s.terms["deadline"], now)
            if d:
                raise invalid(f"The proposal can no longer be approved: {d['message']}")
            _reject_unpaid_ack(body.get("acknowledgeUnpaid"))
            paid = paid_terms_issues(s.terms.get("compensation"))
            if paid:
                raise field_errors(paid)
            approvals = [*(a for a in s.approvals if a.user_id != user.id),
                         ApprovalRecord(user_id=user.id, version=s.version,
                                        terms_hash=s.terms_hash, approved_at=now)]
            # Both participants must hold an approval of exactly this version and hash.
            both = all(
                any(a.user_id == uid and a.version == s.version and a.terms_hash == s.terms_hash
                    for a in approvals)
                for uid in (s.founder_user_id, s.candidate_user_id)
            )
            if not both:
                raise conflict("The proposer’s approval is not for these terms.")
            return Change(next=with_event(
                s, f"Version {s.version} approved by both — sprint active", role, now,
                approvals=approvals, status="active", started_at=now, updated_at=now,
            ))

        return await self._transition(user, sid, "sprint.approved", change)

    async def reject(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change | None:
            if s.proposer_user_id == user.id:
                raise forbidden("The proposer cannot reject; cancel instead.")
            if s.status == "rejected":
                return None
            if s.status != "awaiting_approval":
                raise invalid("Only a sent proposal can be rejected.")
            if body["expectedVersion"] != s.version:
                raise conflict("The terms changed. Review the latest version.")

            def match(m: MatchRecord) -> MatchRecord | None:
                if m.status != "active":
                    return None
                return with_event(m, "Match ended: proposal rejected", role, now,  # type: ignore[arg-type]
                                  status="ended", ended_at=now, end_reason="sprint_rejected",
                                  updated_at=now)

            return Change(next=with_event(
                s, "Proposal rejected", role, now,  # type: ignore[arg-type]
                status="rejected", terminal_reason="rejected",
                terminal_note=js_trim(body["reason"]), approvals=[], cancelled_at=now,
                updated_at=now,
            ), match=match)

        return await self._transition(user, sid, "sprint.rejected", change)

    async def cancel(self, user: UserRecord, sid: str, reason: str) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change | None:
            if s.status == "cancelled" and s.terminal_reason == "participant_cancelled":
                return None
            if s.status in TERMINAL_SPRINT_STATUSES:
                raise invalid("This sprint has already ended.")

            def match(m: MatchRecord) -> MatchRecord | None:
                if m.status != "active":
                    return None
                return with_event(m, "Match ended: sprint cancelled", role, now,  # type: ignore[arg-type]
                                  status="ended", ended_at=now, end_reason="sprint_cancelled",
                                  updated_at=now)

            return Change(next=cancel_sprint_record(s, "participant_cancelled", js_trim(reason),
                                                    role, now), match=match)

        return await self._transition(user, sid, "sprint.cancelled", change)

    async def submit(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change | None:
            if s.contributor_user_id != user.id:
                raise forbidden("Only the contributor submits work.")
            if s.status == "submitted" and s.submission and s.submission.url == check_url(body["url"]):
                return None
            if s.status != "active":
                raise invalid("Work can be submitted only while the sprint is active.")
            if body.get("sharePermissionAcknowledged") is not True:
                raise AppError("VALIDATION_FAILED", "Confirm the founder may view this link.",
                               field_errors={"sharePermissionAcknowledged": ["Required."]})
            url = check_url(body["url"])
            return Change(next=with_event(
                s, "Work submitted", role, now,  # type: ignore[arg-type]
                status="submitted", submitted_at=now,
                submission=SubmissionRecord(url=url, note=js_trim(body.get("note") or ""),
                                            share_permission_acknowledged=True, submitted_at=now),
                updated_at=now,
            ))

        return await self._transition(user, sid, "sprint.submitted", change)

    async def review(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change:
            if s.reviewer_user_id != user.id:
                raise forbidden("Only the founder reviews the submission.")
            if s.status != "submitted":
                if s.review is not None:
                    raise invalid("The submission was already reviewed; a review is final.")
                raise invalid("There is no submission to review.")
            ids = [c["id"] for c in s.terms["criteria"]]
            seen: set[str] = set()
            fe: dict[str, list[str]] = {}
            for i, r in enumerate(body["criteriaResults"]):
                if r["criterionId"] not in ids:
                    fe[f"criteriaResults.{i}.criterionId"] = ["Unknown criterion."]
                elif r["criterionId"] in seen:
                    fe[f"criteriaResults.{i}.criterionId"] = ["Reviewed twice."]
                seen.add(r["criterionId"])
            for cid in ids:
                if cid not in seen:
                    fe["criteriaResults"] = ["Review every acceptance criterion exactly once."]
            if fe:
                raise AppError("VALIDATION_FAILED", "Review every acceptance criterion exactly once.",
                               field_errors=fe)
            results = []
            for cid in ids:
                r = next(x for x in body["criteriaResults"] if x["criterionId"] == cid)
                results.append({"criterionId": cid, "outcome": r["outcome"],
                                "reason": js_trim(r["reason"])})
            return Change(next=with_event(
                s, "Founder reviewed the submission", role, now,  # type: ignore[arg-type]
                status="reviewed", reviewed_at=now,
                review=ReviewRecord(
                    version=1,
                    criteria_results=[CriterionResultRecord.model_validate(r) for r in results],
                    overall_outcome=overall_outcome(results),
                    summary=js_trim(body.get("summary") or ""),
                    reviewed_at=now,
                ),
                updated_at=now,
            ))

        return await self._transition(user, sid, "sprint.reviewed", change)

    async def acknowledge(self, user: UserRecord, sid: str, body: dict[str, Any]) -> dict[str, Any]:
        async def change(s: TrialSprintRecord, role: str, now: datetime, _tx: Tx) -> Change | None:
            if any(a.user_id == user.id for a in s.acknowledgements):
                return None  # one each, final
            if s.status != "reviewed":
                raise invalid("There is no review to acknowledge.")
            if s.review is None or body["reviewVersion"] != s.review.version:
                raise conflict("Acknowledge the current review.")
            acks = [*s.acknowledgements, AcknowledgementRecord(
                user_id=user.id, review_version=s.review.version,
                disagreement_note=js_trim(body.get("disagreementNote") or ""), at=now,
            )]
            complete = all(any(a.user_id == uid for a in acks)
                           for uid in (s.founder_user_id, s.candidate_user_id))
            nxt = with_event(
                s, f"{'Founder' if role == 'founder' else 'Candidate'} acknowledged the outcome",
                role, now, acknowledgements=acks, updated_at=now,  # type: ignore[arg-type]
            )
            if not complete:
                return Change(next=nxt)
            nxt = with_event(nxt, "Trial completed", "system", now, status="completed",
                             completed_at=now, terminal_reason="completed")

            def match(m: MatchRecord) -> MatchRecord | None:
                if m.status != "active":
                    return None
                return with_event(m, "Match completed", "system", now, status="completed",
                                  ended_at=now, updated_at=now)

            return Change(next=nxt, match=match)

        return await self._transition(user, sid, "sprint.acknowledged", change)

    # --- Administrator dispute resolution (paid sprints) ---------------------------------------
    async def admin_resolve(self, admin: UserRecord, sid: str, *, release: int, resolution: str
                            ) -> dict[str, Any]:
        """Settles Berry still held for an ENDED sprint (an open dispute or a suspended
        contributor kept it): ``release`` Berry to the contributor, the rest back to the founder."""
        pre = await self.sprints.find_by_id(sid)
        if pre is None:
            raise not_found()
        if admin.id in (pre.founder_user_id, pre.candidate_user_id, pre.contributor_user_id):
            # No self-dealing: another administrator must settle a sprint you are part of.
            raise forbidden("Ask another administrator to settle a sprint you are part of.")

        async def work(tx: Tx) -> TrialSprintRecord:
            s = await self.sprints.find_by_id(sid, tx)
            if s is None:
                raise not_found()
            if s.status not in TERMINAL_SPRINT_STATUSES:
                raise invalid("This sprint is still running; resolve it once it has ended.")
            esc = await self.payments.get(sid, tx)
            if esc is None or esc.status != "held":
                raise invalid("This sprint has no Berry held.")
            if not 0 <= release <= esc.amount:
                raise AppError("VALIDATION_FAILED", "The split must be within the held amount.",
                               field_errors={"body.releaseBerry": [f"Use 0-{esc.amount}."]})
            now = self.now()
            nxt = with_event(
                s, f"CoFoundry settled the held Berry: {release} to the contributor, "
                   f"{esc.amount - release} back to the founder", "moderator", now,
                payment_resolution=resolution.strip(), updated_at=now,
                # A claim window (if any) ends with the administrator's settlement.
                **({"payment_claim_state": "settled"} if s.payment_claim_state else {}),
            )
            written = await self.sprints.replace(nxt, s.rev, tx)
            if written is None:
                raise conflict("The sprint changed. Reload and try again.")
            await self.payments.escrow.split_in(tx, "sprint", sid, release, admin.id)
            await self.audit.record(actor_id=admin.id, action="admin.sprint_payment_resolved",
                                    target_type="sprint", target_id=sid,
                                    metadata={"released": release,
                                              "returned": esc.amount - release},
                                    tx=tx, level="warning")
            return written

        s = await self.tx.run(work)
        esc = await self.payments.get(sid)
        return {"id": s.id, "status": s.status, "resolution": resolution,
                "payment": await self.payments.view(s, "admin") if esc else None}

    async def _audit(self, user: UserRecord, action: str, sid: str, tx: Tx,
                     metadata: dict[str, Any] | None = None) -> None:
        await self.audit.record(actor_id=user.id, action=action, target_type="sprint",
                                target_id=sid, metadata=metadata or {}, tx=tx)

    # --- View ----------------------------------------------------------------------------------
    async def view(self, user: UserRecord, s: TrialSprintRecord) -> dict[str, Any]:
        role = self._role_of(s, user)
        users = await self.identity.find_users_by_ids([s.founder_user_id, s.candidate_user_id])
        by = {u.id: u for u in users}
        blocked = await self.blocks.exists_either(s.founder_user_id, s.candidate_user_id)
        match = await self.matches.find_by_id(s.match_id)
        live = (not blocked and both_active(by.get(s.founder_user_id), by.get(s.candidate_user_id))
                and match is not None and match.status == "active")

        def role_of_user(uid: str) -> str:
            return "founder" if uid == s.founder_user_id else "candidate"

        actions: list[str] = []
        is_proposer = s.proposer_user_id == user.id
        if live:
            if s.status == "proposed":
                if is_proposer:
                    actions += ["edit", "send"]
                actions.append("cancel")
            elif s.status == "awaiting_approval":
                actions += ["edit"] if is_proposer else ["approve", "reject"]
                actions.append("cancel")
            elif s.status == "active":
                if role == "candidate":
                    actions.append("submit")
                actions.append("cancel")
            elif s.status == "submitted":
                if role == "founder":
                    actions.append("review")
                actions.append("cancel")
            elif s.status == "reviewed":
                if not any(a.user_id == user.id for a in s.acknowledgements):
                    actions.append("acknowledge")
                actions.append("cancel")
        if role == "candidate" and s.payment_claim_state == "open" and s.payment_claim_deadline \
                and self.now() < s.payment_claim_deadline:
            # The founder ended the started sprint: claim payment for work done (a sprint report,
            # ``POST /reports`` with targetType "sprint") before the Berry returns.
            actions.append("claim_payment")
        sub = s.submission
        rev = s.review
        return {
            "id": s.id,
            "matchId": s.match_id,
            "status": s.status,
            "viewerRole": role,
            "proposerRole": role_of_user(s.proposer_user_id),
            "version": s.version,
            "termsHash": s.terms_hash,
            "terms": s.terms,
            "minimumCompensation": s.minimum_compensation,
            "approvals": [{"role": role_of_user(a.user_id), "version": a.version,
                           "termsHash": a.terms_hash, "approvedAt": iso(a.approved_at)}
                          for a in s.approvals],
            "history": [{"version": h.version, "terms": h.terms, "termsHash": h.terms_hash,
                         "changedAt": iso(h.changed_at), "changedBy": role_of_user(h.changed_by)}
                        for h in s.history],
            "createdAt": iso(s.created_at),
            "sentAt": iso(s.sent_at),
            "startedAt": iso(s.started_at),
            "submittedAt": iso(s.submitted_at),
            "reviewedAt": iso(s.reviewed_at),
            "completedAt": iso(s.completed_at),
            "cancelledAt": iso(s.cancelled_at),
            "submission": {"url": sub.url, "note": sub.note, "sharePermissionAcknowledged": True,
                           "submittedAt": iso(sub.submitted_at)} if sub else None,
            "review": {
                "version": rev.version,
                "criteriaResults": [{"criterionId": r.criterion_id, "outcome": r.outcome,
                                     "reason": r.reason} for r in rev.criteria_results],
                "overallOutcome": rev.overall_outcome,
                "summary": rev.summary,
                "reviewedAt": iso(rev.reviewed_at),
            } if rev else None,
            "acknowledgements": [{"role": role_of_user(a.user_id), "reviewVersion": a.review_version,
                                  "disagreementNote": a.disagreement_note, "at": iso(a.at)}
                                 for a in s.acknowledgements],
            "terminalReason": public_reason(s.terminal_reason) if s.terminal_reason else None,
            "terminalNote": s.terminal_note,
            "reviewDueAt": iso(s.submitted_at + timedelta(milliseconds=L["reviewWindowMs"]))
            if s.submitted_at else None,
            "acknowledgementDueAt": iso(
                s.reviewed_at + timedelta(milliseconds=L["acknowledgementWindowMs"]))
            if s.reviewed_at else None,
            "timeline": timeline_view(s.timeline),
            "allowedActions": actions,
            "founder": summary_of(by.get(s.founder_user_id), s.founder_user_id),
            "candidate": summary_of(by.get(s.candidate_user_id), s.candidate_user_id),
            "payment": await self.payments.view(s, role or ""),
            "serverNow": iso(self.now()),
        }


def _deadline_dt(t: float) -> datetime:
    """``Date.parse`` result as a datetime (an unparsable deadline never comes due — NaN)."""
    if not math.isfinite(t):
        return datetime.max.replace(tzinfo=UTC)
    try:
        return EPOCH + timedelta(milliseconds=t)
    except OverflowError:
        return datetime.max.replace(tzinfo=UTC)


def _reject_unpaid_ack(ack: Any) -> None:
    """Trial sprints are always paid: ``acknowledgeUnpaid`` is accepted for compatibility but
    must not be true."""
    if ack is True:
        raise AppError(
            "VALIDATION_FAILED", "Trial sprints are paid; there is nothing to acknowledge.",
            field_errors={"acknowledgeUnpaid": ["Leave this unset: trial sprints are paid."]},
        )
