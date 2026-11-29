"""Phase 11 — collaboration requests and matches (Contract Sections 11, 16, 20, 25). Port of
``apps/server/src/collaboration/requests.ts``.

One request per (brief, candidate) for the lifetime of the brief; accepting it creates exactly
one Match in the same transaction. Every paired mutation writes the RelationshipGuard row
first and re-reads block and account state inside the transaction, so a concurrent block or
suspension can never leave an active post-block relationship (SAFE-01). Expiry is enforced
synchronously in every handler and by the 60-second sweep; frontend timers are display only.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..auth.models import UserRecord
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import new_id
from ..core.pagination import PagePosition, PageRequest
from ..db.records import is_duplicate_key
from ..db.transactions import Tx
from ..recommendations.matching import evaluate_candidate, prepare_brief
from ..recommendations.service import VisibleCandidate, to_match_brief, to_match_candidate
from ..shared import (
    COLLABORATION_LIMITS,
    TERMINAL_SPRINT_STATUSES,
    TRIAL_CAP_HOURS,
    VERSIONS,
    public_reason,
)
from .common import (
    NO_REPORT_SAFETY,
    ReportSafetyPort,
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
from .payments import SprintPayments
from .records import (
    MatchRecord,
    MatchRequestRecord,
    ProfileSnapshot,
    ProfileSnapshots,
    TimelineRecord,
    TrialSprintRecord,
    with_event,
)
from .store import MatchRequestStore, MatchStore, SprintStore

L = COLLABORATION_LIMITS
PENDING = "pending"
log = get_logger("collaboration")


def duplicate_pair() -> AppError:
    return AppError(
        "DUPLICATE_PAIR",
        "A collaboration request already exists for this candidate and brief. Each pair gets one.",
    )


def expired_error() -> AppError:
    return AppError("EXPIRED", "This request has expired.")


class CollaborationService:
    def __init__(self, container: Any, requests: MatchRequestStore, matches: MatchStore,
                 sprints: SprintStore, guards: Any, payments: SprintPayments):
        self.c = container
        self.requests = requests
        self.matches = matches
        self.sprints = sprints
        self.guards = guards
        self.payments = payments
        self._report_safety: ReportSafetyPort = NO_REPORT_SAFETY

    def attach_report_safety(self, port: ReportSafetyPort) -> None:
        """Late binding: the safety service is constructed after this one."""
        self._report_safety = port

    # --- dependencies (read lazily so tests can swap container attributes) ---------------------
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
    def brief_store(self):
        return self.c.brief_store

    @property
    def profiles(self):
        return self.c.profile_store

    @property
    def interviews(self):
        return self.c.interviews

    @property
    def audit(self):
        return self.c.audit

    async def _facts(self, interview_id: str) -> dict[str, Any] | None:
        return await self.interviews.collaboration_facts(interview_id)

    # --- Requests ------------------------------------------------------------------------------
    async def create_request(self, founder: UserRecord, body: dict[str, Any], rid: str
                             ) -> dict[str, Any]:
        same = await self.requests.find_by_id(rid)
        if same is not None:
            if same.founder_user_id != founder.id:
                raise not_found()
            return await self.request_view(founder, same)
        if body["candidateUserId"] == founder.id:
            raise AppError("BAD_REQUEST", "You cannot send a request to yourself.")
        brief = await self.brief_store.find_by_id(body["briefId"])
        # Ownership first: another founder's brief must not reveal anything about its pairs.
        if brief is None or brief.founder_user_id != founder.id:
            raise not_found()
        facts = await self._facts(body["interviewId"])
        if (
            facts is None
            or facts["founderUserId"] != founder.id
            or facts["briefId"] != body["briefId"]
            or facts["candidateUserId"] != body["candidateUserId"]
        ):
            raise not_found()
        if brief.status != "open":
            raise invalid("The brief is closed; no new requests can be sent.")
        if not facts["consentActive"] or facts["blocked"]:
            raise unavailable()
        if not facts["evaluated"] or facts["reportVersion"] is None:
            raise invalid("Send a request after the interview report is complete.")
        if facts["quarantined"]:
            raise invalid("This report is under moderator review and cannot support a new request.")
        candidate = await self.identity.find_user_by_id(body["candidateUserId"])
        if (
            not both_active(founder, candidate)
            or candidate.cohort_id != founder.cohort_id  # type: ignore[union-attr]
            or "candidate" not in candidate.roles  # type: ignore[union-attr]
        ):
            raise unavailable()
        assert candidate is not None
        if await self.blocks.exists_either(founder.id, candidate.id):
            raise unavailable()
        await self._assert_gates(brief, candidate)
        if await self.requests.find_by_pair(body["briefId"], body["candidateUserId"]):
            raise duplicate_pair()
        now = self.now()
        sent = await self.requests.count_created_since(founder.id, now - timedelta(hours=24))
        if sent >= L["requestsPerFounderPerDay"]:
            raise AppError("RATE_LIMITED", "You can send at most 20 collaboration requests per day.",
                           headers={"Retry-After": "3600"})
        candidate_profile = await self.profiles.find_candidate(candidate.id)
        founder_profile = await self.profiles.find_founder(founder.id)
        record = MatchRequestRecord(
            id=rid,
            rev=0,
            brief_id=brief.id,
            candidate_user_id=candidate.id,
            founder_user_id=founder.id,
            interview_id=facts["interviewId"],
            report_version=facts["reportVersion"],
            report_score=facts["overallScore"],
            report_evidence_level=facts["evidenceLevel"],
            message=body["message"].strip(),
            terms_snapshot=terms_of(brief),
            profile_snapshots=ProfileSnapshots(
                candidate=ProfileSnapshot(
                    user_id=candidate.id, display_name=candidate.display_name,
                    revision=candidate_profile.revision if candidate_profile else None,
                    headline=candidate_profile.headline if candidate_profile else None,
                ),
                founder=ProfileSnapshot(
                    user_id=founder.id, display_name=founder.display_name,
                    revision=founder_profile.revision if founder_profile else None,
                    headline=None,
                ),
            ),
            status=PENDING,
            expires_at=now + timedelta(milliseconds=L["requestTtlMs"]),
            timeline=[TimelineRecord(at=now, event="Request sent", actor="founder")],
            created_at=now,
            updated_at=now,
        )

        async def work(tx: Tx) -> MatchRequestRecord:
            await self.guards.touch(founder.id, candidate.id, tx)
            if await self.blocks.exists_either(founder.id, candidate.id, tx):
                raise unavailable()
            res = await self.requests.insert(record, tx)
            if res == "duplicate":
                raise duplicate_pair()
            await self.audit.record(
                actor_id=founder.id, action="match_request.created", target_type="match_request",
                target_id=rid, metadata={"briefId": brief.id, "interviewId": facts["interviewId"]},
                tx=tx,
            )
            saved = await self.requests.find_by_id(rid, tx)
            assert saved is not None
            return saved

        try:
            created = await self.tx.run(work)
        except Exception as err:
            if not is_duplicate_key(err):
                raise
            again = await self.requests.find_by_id(rid)
            if again is not None and again.founder_user_id == founder.id:
                return await self.request_view(founder, again)
            raise duplicate_pair() from None
        # Brief-close race (REQ-03): the close hook withdraws pending requests it can see; a
        # request committed after that listing is withdrawn here instead.
        latest = await self.brief_store.find_by_id(brief.id)
        if latest is None or latest.status != "open":
            created = (await self._withdraw_auto(created.id, "brief_closed")) or created
        return await self.request_view(founder, created)

    async def _assert_gates(self, brief: Any, candidate: UserRecord) -> None:
        profile = await self.profiles.find_candidate(candidate.id)
        mc = to_match_candidate(VisibleCandidate(user=candidate, profile=profile)) if profile else None
        if (
            mc is None
            or "contributor" not in mc.opportunity_types
            or not evaluate_candidate(prepare_brief(to_match_brief(brief)), mc).passed
        ):
            raise AppError(
                "GATE_CHANGED",
                "The candidate’s current profile no longer meets this brief’s requirements.",
            )

    async def list_requests(self, user: UserRecord, box: str, *, status: str | None,
                            interview_id: str | None, page: PageRequest
                            ) -> tuple[list[dict[str, Any]], PagePosition | None]:
        if box == "sent" and "founder" not in user.roles:
            raise forbidden("Only founders send collaboration requests.")
        if box == "inbox" and "candidate" not in user.roles:
            raise forbidden("Only candidates receive collaboration requests.")
        rows = await self.requests.list(
            founder_user_id=user.id if box == "sent" else None,
            candidate_user_id=user.id if box == "inbox" else None,
            status=status, interview_id=interview_id, page=page,
        )
        page_rows = rows[: page.limit]
        items = [await self.request_view(user, await self._reconciled(r)) for r in page_rows]
        last = page_rows[-1] if page_rows else None
        nxt = PagePosition(last.created_at, last.id) if len(rows) > page.limit and last else None
        return items, nxt

    async def get_request(self, user: UserRecord, rid: str) -> dict[str, Any]:
        rec = await self.requests.find_by_id(rid)
        if rec is None or not participant_role(rec, user):
            raise not_found()
        return await self.request_view(user, await self._reconciled(rec))

    async def _reconciled(self, rec: MatchRequestRecord) -> MatchRequestRecord:
        """Synchronous expiry (Section 11): pending -> expired when now >= expiresAt."""
        if rec.status != PENDING or self.now() < rec.expires_at:
            return rec
        return (await self._expire(rec.id)) or rec

    async def _expire(self, rid: str) -> MatchRequestRecord | None:
        cur = await self.requests.find_by_id(rid)
        if cur is None or cur.status != PENDING or self.now() < cur.expires_at:
            return cur
        at = self.now()
        nxt = with_event(cur, "Request expired after 7 days", "system", at,
                         status="expired", updated_at=at)
        return (await self.requests.replace(nxt, cur.rev)) or await self.requests.find_by_id(rid)

    async def accept(self, user: UserRecord, rid: str) -> dict[str, Any]:
        pre = await self.requests.find_by_id(rid)
        role = participant_role(pre, user) if pre else None
        if pre is None or not role:
            raise not_found()
        if role != "candidate":
            raise forbidden("Only the candidate can accept this request.")
        # Retry after success (or after a crash between the two writes) returns/repairs the match.
        if pre.status == "accepted":
            match = await self._ensure_match(pre)
            return {"request": await self.request_view(user, pre),
                    "match": await self.match_view(user, match)}
        rec = await self._reconciled(pre)
        if rec.status == "expired":
            raise expired_error()
        if rec.status != PENDING:
            raise invalid("This request is no longer pending.")
        founder = await self.identity.find_user_by_id(rec.founder_user_id)
        brief = await self.brief_store.find_by_id(rec.brief_id)
        if brief is None or brief.status != "open":
            raise invalid("The brief has closed; this request can no longer be accepted.")
        if not both_active(founder, user):
            raise unavailable()
        facts = await self._facts(rec.interview_id)
        if facts is None or not facts["consentActive"] or facts["blocked"]:
            raise unavailable()
        await self._assert_gates(brief, user)
        match_id = new_id()

        async def work(tx: Tx) -> tuple[MatchRequestRecord, MatchRecord]:
            await self.guards.touch(rec.founder_user_id, rec.candidate_user_id, tx)
            # Re-read everything after the guard write (Section 25).
            cur = await self.requests.find_by_id(rid, tx)
            if cur is None:
                raise not_found()
            now = self.now()
            if cur.status == "accepted" and cur.match_id:
                m = await self.matches.find_by_id(cur.match_id, tx)
                if m is not None:
                    return cur, m
            if cur.status != PENDING:
                raise invalid("This request is no longer pending.")
            if now >= cur.expires_at:
                raise expired_error()
            if await self.blocks.exists_either(cur.founder_user_id, cur.candidate_user_id, tx):
                raise unavailable()
            b = await self.brief_store.find_by_id(cur.brief_id)
            if b is None or b.status != "open":
                raise invalid("The brief has closed; this request can no longer be accepted.")
            f = await self.identity.find_user_by_id(cur.founder_user_id)
            cnd = await self.identity.find_user_by_id(cur.candidate_user_id)
            if not both_active(f, cnd):
                raise unavailable()
            accepted = with_event(cur, "Accepted by the candidate — match created", "candidate",
                                  now, status="accepted", responded_at=now, match_id=match_id,
                                  updated_at=now)
            saved = await self.requests.replace(accepted, cur.rev, tx)
            if saved is None:
                # Without transactions a concurrent accept can win the compare-and-set: return
                # its match (created with the id it stored) instead of an error.
                winner = await self.requests.find_by_id(rid, tx)
                if winner is not None and winner.status == "accepted":
                    return winner, await self._ensure_match(winner)
                raise conflict("The request changed. Try again.")
            match = new_match(saved, match_id, now)
            ins = await self.matches.insert(match, tx)
            if ins == "duplicate":
                raise invalid("A match already exists for this pair.")
            await self.audit.record(actor_id=user.id, action="match_request.accepted",
                                    target_type="match_request", target_id=rid,
                                    metadata={"matchId": match_id}, tx=tx)
            return saved, (await self.matches.find_by_id(match_id, tx)) or match

        try:
            req_rec, match_rec = await self.tx.run(work)
        except Exception as err:
            if not is_duplicate_key(err):
                raise
            # A concurrent accept won: return the match it created to this participant (REQ-01).
            after = await self.requests.find_by_id(rid)
            if after is not None and after.status == "accepted":
                match = await self._ensure_match(after)
                return {"request": await self.request_view(user, after),
                        "match": await self.match_view(user, match)}
            raise
        # Brief-close race (REQ-03): a close that committed while this accept ran ends the match.
        latest = await self.brief_store.find_by_id(req_rec.brief_id)
        if latest is None or latest.status != "open":
            match_rec = (await self._end_race_created_match(match_rec.id)) or match_rec
        return {"request": await self.request_view(user, req_rec),
                "match": await self.match_view(user, match_rec)}

    async def _end_race_created_match(self, match_id: str) -> MatchRecord | None:
        async def work(tx: Tx) -> MatchRecord | None:
            m = await self.matches.find_by_id(match_id, tx)
            if m is None or m.status != "active":
                return m
            await self.guards.touch(m.founder_user_id, m.candidate_user_id, tx)
            return await self.end_match_in_tx(match_id, "brief_closed", "system", None, tx)

        try:
            return await self.tx.run(work)
        except Exception:  # noqa: BLE001
            return None

    async def _ensure_match(self, req: MatchRequestRecord) -> MatchRecord:
        """The match for an accepted request; recreated if a non-atomic crash lost it."""
        existing = await self.matches.find_by_request(req.id)
        if existing is not None:
            return existing
        at = self.now()
        match = new_match(req, req.match_id or new_id(), at)
        res = await self.matches.insert(match)
        if res == "created" and req.match_id != match.id:
            await self.requests.replace(req.model_copy(update={"match_id": match.id, "updated_at": at}),
                                        req.rev)
        return (await self.matches.find_by_request(req.id)) or match

    async def decline(self, user: UserRecord, rid: str, reason: str) -> dict[str, Any]:
        def change(cur: MatchRequestRecord, now: datetime) -> MatchRequestRecord:
            return with_event(cur, "Declined by the candidate", "candidate", now,
                              status="declined", responded_at=now,
                              response_reason=reason.strip() or None, updated_at=now)

        return await self._respond(user, rid, "candidate", change, "match_request.declined")

    async def withdraw(self, user: UserRecord, rid: str, reason: str) -> dict[str, Any]:
        def change(cur: MatchRequestRecord, now: datetime) -> MatchRequestRecord:
            return with_event(cur, "Withdrawn by the founder", "founder", now,
                              status="withdrawn", responded_at=now,
                              response_reason=reason.strip() or None,
                              withdraw_reason="founder_withdrew", updated_at=now)

        return await self._respond(user, rid, "founder", change, "match_request.withdrawn")

    async def _respond(self, user: UserRecord, rid: str, actor_role: str, change, action: str
                       ) -> dict[str, Any]:
        pre = await self.requests.find_by_id(rid)
        role = participant_role(pre, user) if pre else None
        if pre is None or not role:
            raise not_found()
        if role != actor_role:
            raise forbidden(
                "Only the candidate can decline this request." if actor_role == "candidate"
                else "Only the founder can withdraw this request."
            )
        rec = await self._reconciled(pre)
        target = "declined" if action == "match_request.declined" else "withdrawn"
        if rec.status == target:
            return await self.request_view(user, rec)  # repeated by the same actor
        if rec.status == "expired":
            raise expired_error()
        if rec.status != PENDING:
            raise invalid("This request is no longer pending.")

        async def work(tx: Tx) -> MatchRequestRecord:
            await self.guards.touch(rec.founder_user_id, rec.candidate_user_id, tx)
            cur = await self.requests.find_by_id(rid, tx)
            if cur is None or cur.status != PENDING:
                raise invalid("This request is no longer pending.")
            now = self.now()
            if now >= cur.expires_at:
                raise expired_error()
            out = await self.requests.replace(change(cur, now), cur.rev, tx)
            if out is None:
                raise conflict("The request changed. Try again.")
            await self.audit.record(actor_id=user.id, action=action, target_type="match_request",
                                    target_id=rid, tx=tx)
            return out

        return await self.request_view(user, await self.tx.run(work))

    async def _withdraw_auto(self, rid: str, reason: str, tx: Tx | None = None
                             ) -> MatchRequestRecord | None:
        """Automatic withdrawal (brief close, block, suspension). None when not pending."""
        for _ in range(3):
            cur = await self.requests.find_by_id(rid, tx)
            if cur is None or cur.status != PENDING:
                return None
            now = self.now()
            nxt = with_event(
                cur,
                "Withdrawn: the brief closed" if reason == "brief_closed"
                else "Withdrawn: no longer available",
                "system", now, status="withdrawn", responded_at=now, withdraw_reason=reason,
                updated_at=now,
            )
            saved = await self.requests.replace(nxt, cur.rev, tx)
            if saved is not None:
                return saved
        return None

    async def on_brief_closed(self, brief_id: str) -> int:
        """Brief close (Section 11): pending requests for it are withdrawn. A match that an accept
        created after the close committed (race) is ended too; earlier matches continue."""
        n = 0
        for r in await self.requests.find_pending_for_brief(brief_id):
            if await self._withdraw_auto(r.id, "brief_closed"):
                n += 1
        brief = await self.brief_store.find_by_id(brief_id)
        if brief is not None and brief.closed_at is not None:
            for m in await self.matches.find_active_for_brief(brief_id):
                if m.started_at >= brief.closed_at and await self._end_race_created_match(m.id):
                    n += 1
        return n

    # --- Matches -------------------------------------------------------------------------------
    async def list_matches(self, user: UserRecord, role: str, *, status: str | None,
                           page: PageRequest) -> tuple[list[dict[str, Any]], PagePosition | None]:
        if role not in user.roles:
            raise forbidden("You do not have this role.")
        rows = await self.matches.list(user_id=user.id, role=role, status=status, page=page)
        page_rows = rows[: page.limit]
        items = [await self.match_view(user, m) for m in page_rows]
        last = page_rows[-1] if page_rows else None
        nxt = PagePosition(last.created_at, last.id) if len(rows) > page.limit and last else None
        return items, nxt

    async def get_match(self, user: UserRecord, mid: str) -> dict[str, Any]:
        m = await self.matches.find_by_id(mid)
        if m is None or not participant_role(m, user):
            raise not_found()
        return await self.match_view(user, m)

    async def end_match(self, user: UserRecord, mid: str, reason: str) -> dict[str, Any]:
        """Match end (Section 11): either participant from active; cancels an unfinished sprint."""
        pre = await self.matches.find_by_id(mid)
        role = participant_role(pre, user) if pre else None
        if pre is None or not role:
            raise not_found()
        if pre.status == "ended" and pre.end_reason == "participant_ended":
            return await self.match_view(user, pre)
        if pre.status != "active":
            raise invalid("This match is no longer active.")

        async def work(tx: Tx) -> MatchRecord:
            await self.guards.touch(pre.founder_user_id, pre.candidate_user_id, tx)
            out = await self.end_match_in_tx(pre.id, "participant_ended", role, reason.strip(), tx,
                                             actor_id=user.id)
            if out is None:
                raise invalid("This match is no longer active.")
            await self.audit.record(actor_id=user.id, action="match.ended", target_type="match",
                                    target_id=mid, tx=tx)
            return out

        return await self.match_view(user, await self.tx.run(work))

    async def end_match_in_tx(self, match_id: str, reason: str, actor: str, note: str | None,
                              tx: Tx | None = None, *, actor_id: str | None = None,
                              suspended_user_id: str | None = None,
                              initiator_user_id: str | None = None) -> MatchRecord | None:
        """Ends an active match and cancels its unfinished sprint (approvals of a sprint that never
        started are cleared; held Berry is settled). Used by match end, block and suspension.
        None when not active."""
        m = await self.matches.find_by_id(match_id, tx)
        if m is None or m.status != "active":
            return None
        now = self.now()
        if m.sprint_id:
            s = await self.sprints.find_by_id(m.sprint_id, tx)
            if s is not None and s.status not in TERMINAL_SPRINT_STATUSES:
                sprint_reason = reason if reason in ("blocked", "account_suspended") else "match_ended"
                cancelled = cancel_sprint_record(s, sprint_reason, None, actor, now)
                cancelled, action = await self.payments.finalize(
                    tx, s, cancelled, at=now, suspended_user_id=suspended_user_id,
                    initiator_user_id=initiator_user_id or actor_id)  # type: ignore[arg-type]
                if await self.sprints.replace(cancelled, s.rev, tx) is None:
                    raise conflict("The sprint changed. Try again.")
                await self.payments.apply(tx, cancelled, action, actor_id)  # type: ignore[arg-type]
        ended = with_event(
            m, "Match ended" if reason == "participant_ended" else "Match ended automatically",
            actor, now, status="ended", ended_at=now, end_reason=reason, end_note=note or None,
            updated_at=now,
        )
        saved = await self.matches.replace(ended, m.rev, tx)
        if saved is None:
            raise conflict("The match changed. Try again.")
        return saved

    # --- Safety cascades (Phase 14) ------------------------------------------------------------
    async def terminate_pair_in_tx(self, a: str, b: str, reason: str, tx: Tx
                                   ) -> dict[str, int]:
        """Block/suspension effects between a pair inside the caller's transaction: pending
        requests are withdrawn and active matches ended (their sprints cancelled). Records stay
        readable as minimal history; nothing is revived by unblocking. For a suspension ``a`` is
        the suspended user."""
        requests = 0
        matches = 0
        for r in await self.requests.find_pending_involving(a, b, tx):
            if await self._withdraw_auto(r.id, reason, tx):
                requests += 1
        suspended = a if reason == "account_suspended" else None
        # For a block ``a`` is the blocker: it decides how a submitted sprint's Berry settles.
        blocker = a if reason == "blocked" else None
        for m in await self.matches.find_active_involving(a, b, tx):
            if await self.end_match_in_tx(m.id, reason, "system", None, tx,
                                          suspended_user_id=suspended,
                                          initiator_user_id=blocker):
                matches += 1
        return {"requests": requests, "matches": matches}

    async def counterparties_of(self, user_id: str) -> list[str]:
        """Every counterparty of ``user_id`` with a pending request or active match."""
        out: dict[str, None] = {}
        for r in await self.requests.find_pending_involving(user_id):
            out[r.candidate_user_id if r.founder_user_id == user_id else r.founder_user_id] = None
        for m in await self.matches.find_active_involving(user_id):
            out[m.candidate_user_id if m.founder_user_id == user_id else m.founder_user_id] = None
        return list(out)

    async def related(self, a: str, b: str) -> bool:
        """Whether the two users share a request or match (legitimate visibility for safety)."""
        if await self.matches.exists_between(a, b):
            return True
        one = PageRequest(after=None, limit=1)
        if await self.requests.list(founder_user_id=a, candidate_user_id=b, page=one):
            return True
        return len(await self.requests.list(founder_user_id=b, candidate_user_id=a, page=one)) > 0

    # --- Sweeps --------------------------------------------------------------------------------
    async def sweep(self) -> dict[str, int]:
        """60-second job: request expiry, accepted-without-match repair, dormant matches."""
        now = self.now()
        expired = 0
        for rid in await self.requests.find_expired_pending_ids(now, 200):
            r = await self._expire(rid)
            if r is not None and r.status == "expired":
                expired += 1
        repaired = 0
        # Accepted requests from the last day whose match is missing (non-transactional crash).
        for rid in await self.requests.find_recently_accepted_ids(now - timedelta(hours=24), 200):
            if await self.matches.find_by_request(rid):
                continue
            r = await self.requests.find_by_id(rid)
            if r is not None and r.status == "accepted":
                await self._ensure_match(r)
                repaired += 1
        dormant = 0
        cutoff = now - timedelta(milliseconds=L["dormantMatchMs"])
        for mid in await self.matches.find_dormant_ids(cutoff, 100):
            async def work(tx: Tx, mid: str = mid) -> MatchRecord | None:
                m = await self.matches.find_by_id(mid, tx)
                if m is None or m.status != "active" or m.sprint_id or m.started_at > cutoff:
                    return None
                await self.guards.touch(m.founder_user_id, m.candidate_user_id, tx)
                return await self.end_match_in_tx(mid, "inactivity", "system", None, tx)

            try:
                ended = await self.tx.run(work)
            except Exception:  # noqa: BLE001
                ended = None
            if ended is not None:
                dormant += 1
        return {"expired": expired, "repaired": repaired, "dormant": dormant}

    # --- Views ---------------------------------------------------------------------------------
    async def _names(self, rec: Any) -> dict[str, Any]:
        users = await self.identity.find_users_by_ids([rec.founder_user_id, rec.candidate_user_id])
        by = {u.id: u for u in users}
        return {
            "founder": summary_of(by.get(rec.founder_user_id), rec.founder_user_id),
            "candidate": summary_of(by.get(rec.candidate_user_id), rec.candidate_user_id),
            "founderUser": by.get(rec.founder_user_id),
            "candidateUser": by.get(rec.candidate_user_id),
        }

    async def request_view(self, user: UserRecord, r: MatchRequestRecord) -> dict[str, Any]:
        role = participant_role(r, user)
        n = await self._names(r)
        blocked = await self.blocks.exists_either(r.founder_user_id, r.candidate_user_id)
        facts = await self._facts(r.interview_id)
        now = self.now()
        live = r.status == PENDING and now < r.expires_at
        # Withdrawn assessment consent or a block ends the founder's access to assessment facts.
        assessment_hidden = facts is None or not facts["consentActive"] or facts["blocked"] or blocked
        unavailable_now = (
            blocked
            or not both_active(n["founderUser"], n["candidateUser"])
            or r.withdraw_reason == "blocked"
            or (live and assessment_hidden)
        )
        brief = await self.brief_store.find_by_id(r.brief_id) if live else None
        actions: list[str] = []
        if live and not unavailable_now:
            if role == "candidate":
                if brief is not None and brief.status == "open":
                    actions.append("accept")
                actions.append("decline")
            else:
                actions.append("withdraw")
        if r.status == "accepted" and r.match_id:
            actions.append("view_match")
        hide = role == "founder" and assessment_hidden
        return {
            "id": r.id,
            "status": r.status,
            "viewerRole": role,
            "briefId": r.brief_id,
            "briefTitle": r.terms_snapshot.get("title"),
            "interviewId": r.interview_id,
            "reportVersion": r.report_version,
            "message": r.message,
            "terms": r.terms_snapshot,
            "founder": n["founder"],
            "candidate": n["candidate"],
            "createdAt": iso(r.created_at),
            "expiresAt": iso(r.expires_at),
            "respondedAt": iso(r.responded_at),
            "responseReason": r.response_reason,
            "withdrawReason": public_reason(r.withdraw_reason) if r.withdraw_reason else None,
            "matchId": r.match_id,
            "report": {
                "interviewId": r.interview_id,
                "reportVersion": r.report_version,
                "overallScore": None if hide else r.report_score,
                "evidenceLevel": None if hide else r.report_evidence_level,
                "openCorrections": await self._report_safety.open_corrections(r.interview_id),
                "quarantined": bool(facts and facts["quarantined"]),
            },
            "timeline": timeline_view(r.timeline),
            "allowedActions": actions,
            "unavailable": unavailable_now,
            "serverNow": iso(now),
        }

    async def match_view(self, user: UserRecord, m: MatchRecord) -> dict[str, Any]:
        role = participant_role(m, user)
        n = await self._names(m)
        blocked = await self.blocks.exists_either(m.founder_user_id, m.candidate_user_id)
        sprint = await self.sprints.find_by_id(m.sprint_id) if m.sprint_id else None
        unavailable_now = (
            blocked
            or not both_active(n["founderUser"], n["candidateUser"])
            or m.end_reason in ("blocked", "account_suspended")
        )
        actions: list[str] = []
        if m.status == "active" and not unavailable_now:
            actions.append("end")
            if sprint is None:
                actions.append("propose_sprint")
        return {
            "id": m.id,
            "requestId": m.request_id,
            "status": m.status,
            "viewerRole": role,
            "briefId": m.brief_id,
            "briefTitle": m.terms_snapshot.get("title"),
            "terms": m.terms_snapshot,
            "founder": n["founder"],
            "candidate": n["candidate"],
            "interviewId": m.interview_id,
            "startedAt": iso(m.started_at),
            "endedAt": iso(m.ended_at),
            "endReason": public_reason(m.end_reason) if m.end_reason else None,
            "endNote": m.end_note,
            "sprint": sprint_summary(sprint) if sprint else None,
            "allowedActions": actions,
            "unavailable": unavailable_now,
            "serverNow": iso(self.now()),
        }


def terms_of(brief: Any) -> dict[str, Any]:
    if brief.compensation is None or brief.hours_required_per_week is None \
            or brief.commitment_months is None:
        raise invalid("The brief terms are incomplete.")
    comp = brief.compensation
    if comp.type == "paid":
        compensation: dict[str, Any] = {
            "type": "paid",
            "amountMinor": comp.amount_minor if comp.amount_minor is not None else 0,
            "currency": "INR",
            "payer": "founder",
            "paymentDueDays": comp.payment_due_days if comp.payment_due_days is not None else 0,
            "methodNote": comp.method_note,
        }
    elif comp.type == "credit_reference":
        compensation = {"type": "credit_reference", "benefitDescription": comp.benefit_description}
    else:
        compensation = {"type": "unpaid"}
    return {
        "briefId": brief.id,
        "briefVersion": brief.version,
        "title": brief.title,
        "hoursRequiredPerWeek": brief.hours_required_per_week,
        "commitmentMonths": brief.commitment_months,
        "compensation": compensation,
        "ipPolicyVersion": VERSIONS["ipPolicy"],
        "trialCapHours": TRIAL_CAP_HOURS,
    }


def new_match(req: MatchRequestRecord, mid: str, at: datetime) -> MatchRecord:
    return MatchRecord(
        id=mid,
        rev=0,
        request_id=req.id,
        brief_id=req.brief_id,
        founder_user_id=req.founder_user_id,
        candidate_user_id=req.candidate_user_id,
        interview_id=req.interview_id,
        status="active",
        terms_snapshot=req.terms_snapshot,
        started_at=at,
        timeline=[TimelineRecord(at=at, event="Match created", actor="candidate")],
        created_at=at,
        updated_at=at,
    )


def sprint_summary(s: TrialSprintRecord) -> dict[str, Any]:
    return {
        "id": s.id,
        "status": s.status,
        "version": s.version,
        "title": s.terms.get("title"),
        "deadline": s.terms.get("deadline"),
    }


def cancel_sprint_record(s: TrialSprintRecord, reason: str, note: str | None, actor: str,
                         at: datetime) -> TrialSprintRecord:
    """Cancels a non-terminal sprint record (pure); unstarted approvals no longer count."""
    unstarted = s.status in ("proposed", "awaiting_approval")
    return with_event(
        s, f"Cancelled ({public_reason(reason).replace('_', ' ')})", actor, at,  # type: ignore[arg-type]
        status="cancelled", cancelled_at=at, terminal_reason=reason, terminal_note=note,
        approvals=[] if unstarted else s.approvals, updated_at=at,
    )
