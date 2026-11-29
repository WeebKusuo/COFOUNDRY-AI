"""Phase 14 — blocking, reports, corrections and moderation (Contract Sections 16, 21, 24, 25).
Port of ``apps/server/src/safety/service.ts``.

- Blocks are directed; either direction stops new interaction. Creating one runs inside a
  transaction with the pair's RelationshipGuard and withdraws pending requests, ends active
  matches/sprints and settles open offers between the pair (``offers.terminate_pair_in_tx``:
  the same Berry rules as sprints, emails sent after commit); pre-submit interviews are
  cancelled and the founder's access to the candidate's assessment ends. Unblocking removes only
  the caller's own record and never revives anything. Suspensions settle the user's offers too.
- Reports and corrections open a SafetyCase visible only to its reporter and, once claimed, the
  assigned moderator. Targets never see cases or reporter identities. A claim is a user claim,
  never a verified finding, until a moderator resolves it.
- Moderators claim, read the minimum evidence (audited), add notes and resolve. They can add an
  attributed display correction, quarantine a report or suspend the case's target user — never
  edit answers, numeric scores or consent history. Nothing is decided automatically.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from ..auth.models import UserRecord
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import iso, new_id
from ..core.pagination import PagePosition, PageRequest
from ..db.transactions import Tx
from ..shared import SAFETY_LIMITS
from .blocks import BlockRecord, BlockStore
from .records import CaseHoldRecord, CaseNoteRecord, CorrectionOverlayRecord, SafetyCaseRecord
from .store import OPEN_CASE_STATUSES, RelationshipGuardStore, SafetyCaseStore

L = SAFETY_LIMITS
log = get_logger("safety")
_HEX = re.compile(r"^[a-f0-9]{24}$")


def _is_hex(v: Any) -> bool:
    return isinstance(v, str) and bool(_HEX.match(v))


def not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def invalid(m: str) -> AppError:
    return AppError("INVALID_STATE", m)


class SafetyService:
    def __init__(self, container: Any, blocks: BlockStore, guards: RelationshipGuardStore,
                 cases: SafetyCaseStore,
                 recently_recommended: Callable[[str, str], Awaitable[bool]]):
        self.c = container
        self.blocks = blocks
        self.guards = guards
        self.cases = cases
        self.recently_recommended = recently_recommended

    def now(self) -> datetime:
        return self.c.now()

    @property
    def tx(self):
        return self.c.tx

    @property
    def identity(self):
        return self.c.identity

    @property
    def collaboration(self):
        return self.c.collaboration

    @property
    def sprints(self):
        return self.c.sprint_store

    @property
    def interviews(self):
        return self.c.interviews

    @property
    def offers(self):
        """The offers service (set up after this module, so looked up at call time)."""
        return getattr(self.c, "offers", None)

    @property
    def audit(self):
        return self.c.audit

    # --- Visibility ----------------------------------------------------------------------------
    async def related(self, user: UserRecord, other_id: str) -> bool:
        """Legitimate visibility of another user: an interview, request, match or offer between
        the two, or (for a founder) the candidate in one of their latest recommendation
        batches."""
        if not _is_hex(other_id) or other_id == user.id:
            return False
        if await self.interviews.sessions_between(user.id, other_id):
            return True
        if await self.collaboration.related(user.id, other_id):
            return True
        if self.offers is not None and await self.offers.exists_between(user.id, other_id):
            return True
        if "founder" in user.roles:
            return bool(await self.recently_recommended(user.id, other_id))
        return False

    async def open_stake(self, a: str, b: str) -> bool:
        """Open business between two users that suspending either of them would settle: a
        pending request or active match (and its running sprint), or an open offer. Staff
        never suspend such a counterparty themselves (they would decide where held Berry goes,
        without the claim window or the founder's review)."""
        if not (_is_hex(a) and _is_hex(b)) or a == b:
            return False
        if b in await self.collaboration.counterparties_of(a):
            return True
        return self.offers is not None and await self.offers.open_between(a, b)

    # --- Blocks --------------------------------------------------------------------------------
    async def block(self, user: UserRecord, target_user_id: str) -> dict[str, Any]:
        if target_user_id == user.id:
            raise AppError("BAD_REQUEST", "You cannot block yourself.")
        target = await self.identity.find_user_by_id(target_user_id) if _is_hex(target_user_id) else None
        if target is None or not await self.related(user, target_user_id):
            raise not_found()
        at = self.now()
        record = BlockRecord(id=new_id(), blocker_user_id=user.id, blocked_user_id=target_user_id,
                             created_at=at)
        offers = self.offers

        async def work(tx: Tx) -> tuple[BlockRecord, list[Any]]:
            await self.guards.touch(user.id, target_user_id, tx)
            b = await self.blocks.insert(record, tx)
            effects = await self.collaboration.terminate_pair_in_tx(user.id, target_user_id,
                                                                    "blocked", tx)
            # Offers between the pair are settled in the same transaction (paid work in
            # progress is returned, kept for a claim or paid exactly like trial sprints).
            notices = await offers.terminate_pair_in_tx(user.id, target_user_id, tx) \
                if offers is not None else []
            await self.audit.record(
                actor_id=user.id, action="block.created", target_type="user",
                target_id=target_user_id,
                metadata={"requestsWithdrawn": effects["requests"],
                          "matchesEnded": effects["matches"]},
                tx=tx,
            )
            return b, notices

        saved, notices = await self.tx.run(work)
        if offers is not None and notices:
            await offers.dispatch(notices)  # emails only once the block has committed
        # Interviews use optimistic per-record writes; they are cancelled after the block commits
        # (every interview action also re-checks the block, so nothing can start in between).
        await self.interviews.on_relationship_blocked(user.id, target_user_id, "blocked")
        return {"targetUserId": target_user_id, "displayName": target.display_name,
                "createdAt": iso(saved.created_at)}

    async def list_blocks(self, user: UserRecord) -> list[dict[str, Any]]:
        rows = await self.blocks.list_by_blocker(user.id)
        users = await self.identity.find_users_by_ids([r.blocked_user_id for r in rows])
        by = {u.id: u for u in users}
        return [{
            "targetUserId": r.blocked_user_id,
            "displayName": by[r.blocked_user_id].display_name if r.blocked_user_id in by
            else "Former user",
            "createdAt": iso(r.created_at),
        } for r in rows]

    async def unblock(self, user: UserRecord, target_user_id: str) -> None:
        """Removes only the caller's own block; cancelled relationships stay cancelled (SAFE-01)."""
        if not _is_hex(target_user_id):
            raise not_found()
        if not await self.blocks.remove(user.id, target_user_id):
            raise not_found()
        await self.guards.touch(user.id, target_user_id)
        await self.audit.record(actor_id=user.id, action="block.removed", target_type="user",
                                target_id=target_user_id)

    # --- Reports and corrections ---------------------------------------------------------------
    async def _resolve_target(self, user: UserRecord, target_type: str, target_id: str
                              ) -> str | None:
        """Resolves a report target and checks the reporter's legitimate visibility of it;
        returns the target user id (None for a report)."""
        if not _is_hex(target_id):
            raise not_found()
        if target_type in ("user", "profile"):
            if target_id == user.id:
                raise AppError("BAD_REQUEST", "Use a correction for your own profile.")
            if not await self.related(user, target_id):
                raise not_found()
            return target_id
        if target_type == "brief":
            brief = await self.c.brief_store.find_by_id(target_id)
            if brief is None or brief.founder_user_id == user.id:
                raise not_found()
            sessions = await self.interviews.sessions_between(user.id, brief.founder_user_id)
            related = any(s.get("briefId") == brief.id for s in sessions) \
                or await self.collaboration.related(user.id, brief.founder_user_id)
            if not related:
                raise not_found()
            return brief.founder_user_id
        if target_type == "report":
            facts = await self.interviews.collaboration_facts(target_id)
            if facts is None or user.id not in (facts["founderUserId"], facts["candidateUserId"]):
                raise not_found()
            return None
        # sprint
        s = await self.sprints.find_by_id(target_id)
        if s is None or user.id not in (s.founder_user_id, s.candidate_user_id):
            raise not_found()
        return s.candidate_user_id if s.founder_user_id == user.id else s.founder_user_id

    async def _open_case(self, user: UserRecord, *, kind: str, category: str | None,
                         target_type: str, target_id: str, target_user_id: str | None, text: str,
                         cid: str) -> tuple[int, dict[str, Any]]:
        same = await self.cases.find_by_id(cid)
        if same is not None:
            if same.reporter_user_id != user.id:
                raise not_found()
            return 201, self.reporter_view(same)
        # Repeated submissions about the same target link to the open case (Section 23).
        dup = await self.cases.find_open_duplicate(user.id, kind, target_type, target_id)
        if dup is not None:
            return 200, {**self.reporter_view(dup), "linked": True}
        now = self.now()
        recent = await self.cases.count_by_reporter_since(user.id, now - timedelta(hours=24))
        if recent >= L["casesPerUserPerDay"]:
            raise AppError(
                "RATE_LIMITED",
                "You can open at most 10 cases per day. Your earlier cases are still being handled.",
                headers={"Retry-After": "3600"},
            )
        record = SafetyCaseRecord(
            id=cid, rev=0, kind=kind, category=category, reporter_user_id=user.id,  # type: ignore[arg-type]
            target_user_id=target_user_id, target_type=target_type, target_id=target_id,  # type: ignore[arg-type]
            text=text.strip(), status="open", opened_at=now, created_at=now, updated_at=now,
        )
        await self.cases.insert(record)
        await self.audit.record(
            actor_id=user.id, action="case.opened", target_type="safety_case", target_id=cid,
            metadata={"kind": kind, "targetType": target_type, "category": category},
        )
        return 201, self.reporter_view((await self.cases.find_by_id(cid)) or record)

    async def report(self, user: UserRecord, body: dict[str, Any], cid: str
                     ) -> tuple[int, dict[str, Any]]:
        target_user_id = await self._resolve_target(user, body["targetType"], body["targetId"])
        out = await self._open_case(
            user, kind="report", category=body["category"], target_type=body["targetType"],
            target_id=body["targetId"], target_user_id=target_user_id, text=body["text"], cid=cid,
        )
        sprint_service = getattr(self.c, "sprints", None)
        if body["targetType"] == "sprint" and sprint_service is not None:
            # Paid sprints: the contributor's report while a payment claim window is open (the
            # founder ended the started sprint) is their claim; the Berry waits for an admin.
            # Never fails the report: an open case keeps the Berry held when the window ends.
            try:
                await sprint_service.on_payment_claim(body["targetId"], user.id)
            except AppError:
                log.warning("sprint payment claim not recorded", sprint_id=body["targetId"])
        return out

    async def correction(self, user: UserRecord, body: dict[str, Any], cid: str
                         ) -> tuple[int, dict[str, Any]]:
        """Corrections: own profile, or own (candidate) interview report only (Section 21)."""
        if not _is_hex(body["targetId"]):
            raise not_found()
        if body["targetType"] == "profile":
            if body["targetId"] != user.id:
                raise not_found()
        else:
            facts = await self.interviews.collaboration_facts(body["targetId"])
            if facts is None or facts["candidateUserId"] != user.id:
                raise not_found()
            if not facts["evaluated"]:
                raise invalid("A correction can be requested once the report is ready.")
        return await self._open_case(
            user, kind="correction",
            category="assessment_error" if body["targetType"] == "report" else None,
            target_type=body["targetType"], target_id=body["targetId"], target_user_id=None,
            text=body["text"], cid=cid,
        )

    async def my_cases(self, user: UserRecord, page: PageRequest):
        rows = await self.cases.list(reporter_user_id=user.id, page=page)
        return self._paged(rows, page, self.reporter_view)

    async def get_my_case(self, user: UserRecord, cid: str) -> dict[str, Any]:
        c = await self.cases.find_by_id(cid) if _is_hex(cid) else None
        if c is None or c.reporter_user_id != user.id:
            raise not_found()
        return self.reporter_view(c)

    # --- Moderation ----------------------------------------------------------------------------
    async def list_cases(self, mod: UserRecord, status: str | None, page: PageRequest):
        rows = await self.cases.list(status=status, page=page)
        return self._paged(rows, page, lambda r: self._summary(r, mod))

    async def _assigned(self, mod: UserRecord, cid: str) -> SafetyCaseRecord:
        c = await self.cases.find_by_id(cid) if _is_hex(cid) else None
        if c is None:
            raise not_found()
        if c.assigned_moderator_id != mod.id:
            raise AppError("FORBIDDEN", "Claim this case before reading its evidence.")
        await self._assert_not_involved(mod, c)
        return c

    async def _assert_not_involved(self, mod: UserRecord, c: SafetyCaseRecord) -> None:
        """Conflict of interest: a moderator who is the reporter, the target or a participant of
        the reported report/sprint cannot handle the case (accounts may hold several roles) —
        and neither can one with any relationship to the target user (an interview, request,
        match, offer or recommendation between them): resolving with ``suspendTarget`` settles
        the pair's open work and escrow, so a party must never decide it."""
        if c.target_user_id and await self.related(mod, c.target_user_id):
            raise AppError("FORBIDDEN",
                           "You have worked with this person; another moderator must handle it.")
        involved = {c.reporter_user_id}
        if c.target_user_id:
            involved.add(c.target_user_id)
        if c.target_type == "report":
            f = await self.interviews.collaboration_facts(c.target_id)
            if f:
                involved |= {f["founderUserId"], f["candidateUserId"]}
        elif c.target_type == "sprint":
            s = await self.sprints.find_by_id(c.target_id)
            if s:
                involved |= {s.founder_user_id, s.candidate_user_id}
        elif c.target_type == "brief":
            b = await self.c.brief_store.find_by_id(c.target_id)
            if b:
                involved.add(b.founder_user_id)
        if mod.id in involved:
            raise AppError("FORBIDDEN",
                           "You are involved in this case; another moderator must handle it.")

    async def case_summary(self, mod: UserRecord, cid: str) -> dict[str, Any]:
        """One case summary for the queue (no content)."""
        c = await self.cases.find_by_id(cid) if _is_hex(cid) else None
        if c is None:
            raise not_found()
        return self._summary(c, mod)

    async def claim(self, mod: UserRecord, cid: str) -> dict[str, Any]:
        """Atomically assigns an unclaimed case to the calling moderator (open -> in_review)."""
        c = await self.cases.find_by_id(cid) if _is_hex(cid) else None
        if c is None:
            raise not_found()
        if c.assigned_moderator_id == mod.id and c.status == "in_review":
            return self._summary(c, mod)
        if c.status != "open" or c.assigned_moderator_id:
            raise invalid("This case was already claimed by another moderator.")
        await self._assert_not_involved(mod, c)
        now = self.now()
        # Only an assigned open case may hold the minimum related evidence (Section 24).
        holdable = c.target_type in ("report", "sprint")
        nxt = c.model_copy(update={
            "status": "in_review",
            "assigned_moderator_id": mod.id,
            "hold": CaseHoldRecord(
                reason="Evidence kept while a moderator reviews this case.",
                scope=c.target_type, set_at=now,
                review_at=now + timedelta(milliseconds=L["holdReviewMs"]), released_at=None,
            ) if holdable else None,
            "updated_at": now,
        })
        saved = await self.cases.replace(nxt, c.rev)
        if saved is None:
            raise invalid("This case was already claimed by another moderator.")
        await self.audit.record(actor_id=mod.id, action="case.claimed", target_type="safety_case",
                                target_id=cid)
        return self._summary(saved, mod)

    async def context(self, mod: UserRecord, cid: str) -> dict[str, Any]:
        """Minimum target evidence and participant ids; assigned moderator only; audited."""
        c = await self._assigned(mod, cid)
        await self.audit.record(actor_id=mod.id, action="case.context_read",
                                target_type="safety_case", target_id=cid,
                                metadata={"targetType": c.target_type})
        participant_ids: dict[str, None] = {c.reporter_user_id: None}
        if c.target_user_id:
            participant_ids[c.target_user_id] = None
        evidence: list[dict[str, str]] = []
        quarantinable = False
        if c.target_type == "report":
            e = await self.interviews.moderator_evidence(c.target_id)
            if e:
                participant_ids[e["founderUserId"]] = None
                participant_ids[e["candidateUserId"]] = None
                evidence.extend(e["evidence"])
                quarantinable = True
        elif c.target_type == "sprint":
            s = await self.sprints.find_by_id(c.target_id)
            if s:
                participant_ids[s.founder_user_id] = None
                participant_ids[s.candidate_user_id] = None
                rv = s.review
                evidence.extend([
                    {"label": "Sprint status", "value": f"{s.status} (version {s.version})"},
                    {"label": "Terms", "value": f"{s.terms['title']}\n{s.terms['scope']}"},
                    {"label": "Acceptance criteria",
                     "value": "\n".join(f"• {x['text']}" for x in s.terms["criteria"])},
                    {"label": "Submission",
                     "value": f"{s.submission.url}\n{s.submission.note}" if s.submission else "None"},
                    {"label": "Review",
                     "value": (rv.overall_outcome + "\n" + "\n".join(
                         f"{r.outcome}: {r.reason}" for r in rv.criteria_results)) if rv else "None"},
                    {"label": "Acknowledgements",
                     "value": "\n".join(
                         f"{'Founder' if a.user_id == s.founder_user_id else 'Candidate'}: "
                         f"{a.disagreement_note or 'no note'}" for a in s.acknowledgements
                     ) or "None"},
                ])
                esc = await self.c.escrow.get("sprint", s.id)
                if esc is not None:
                    # Paid sprints: what is held, so an administrator can settle a dispute.
                    evidence.append({"label": "Payment",
                                     "value": f"{esc.amount} Berry — {esc.status}"})
        elif c.target_type in ("profile", "user"):
            id2 = c.target_id if c.target_type == "profile" else c.target_user_id
            cand = await self.c.profile_store.find_candidate(id2) if id2 else None
            fnd = await self.c.profile_store.find_founder(id2) if id2 else None
            if cand:
                evidence.append({"label": "Candidate profile", "value": f"{cand.headline}\n{cand.bio}"})
            if fnd:
                evidence.append({"label": "Founder profile", "value": fnd.bio})
            if id2:
                participant_ids[id2] = None
        elif c.target_type == "brief":
            b = await self.c.brief_store.find_by_id(c.target_id)
            if b:
                evidence.append({"label": "Brief", "value": f"{b.title}\n{b.teaser}"})
        users = await self.identity.find_users_by_ids(list(participant_ids))
        related = len([x for x in await self.cases.find_for_target(c.target_type, c.target_id)
                       if x.id != c.id and x.status in OPEN_CASE_STATUSES])
        base = self._summary(c, mod)
        h = c.hold
        return {
            "case": {
                **base,
                "text": c.text,
                "reporterUserId": c.reporter_user_id,
                "targetUserId": c.target_user_id,
                "targetId": c.target_id,
                "resolutionText": c.resolution_text,
                "displayCorrection": c.correction_overlay.text if c.correction_overlay else None,
                "hold": {
                    "reason": h.reason, "scope": h.scope, "setAt": iso(h.set_at),
                    "reviewAt": iso(h.review_at), "releasedAt": iso(h.released_at),
                } if h else None,
                "notes": [{"text": n.text, "at": iso(n.at), "by": "moderator"} for n in c.notes],
                "quarantinedReport": c.quarantined_report,
                "suspendedTarget": c.suspended_target,
            },
            "participants": [{
                "userId": u.id,
                "displayName": u.display_name,
                "role": "reporter" if u.id == c.reporter_user_id
                else "target" if u.id == c.target_user_id else "participant",
                "status": u.status,
            } for u in users],
            "evidence": evidence if (quarantinable or evidence)
            else [{"label": "Target", "value": "No longer available"}],
            "relatedOpenCases": related,
        }

    async def add_note(self, mod: UserRecord, cid: str, text: str) -> dict[str, Any]:
        c = await self._assigned(mod, cid)
        if c.status != "in_review":
            raise invalid("Notes can be added while the case is in review.")
        at = self.now()
        saved = await self.cases.replace(c.model_copy(update={
            "notes": [*c.notes, CaseNoteRecord(text=text.strip(), at=at, moderator_id=mod.id)],
            "updated_at": at,
        }), c.rev)
        if saved is None:
            raise AppError("VERSION_CONFLICT", "The case changed. Reload and try again.")
        await self.audit.record(actor_id=mod.id, action="case.note_added",
                                target_type="safety_case", target_id=cid)
        return await self.context(mod, cid)

    async def resolve(self, mod: UserRecord, cid: str, body: dict[str, Any]) -> dict[str, Any]:
        c = await self._assigned(mod, cid)
        if c.status != "in_review":
            raise invalid("Only a case in review can be resolved.")
        fe: dict[str, list[str]] = {}
        correction = body.get("displayCorrection")
        if body["decision"] == "dismissed" and (body["quarantineReport"] or body["suspendTarget"]):
            fe["decision"] = ['Quarantine or suspension requires decision "resolved".']
        if body["quarantineReport"] and c.target_type != "report":
            fe["quarantineReport"] = ["Only an interview report can be quarantined."]
        if body["suspendTarget"] and not c.target_user_id:
            fe["suspendTarget"] = ["This case has no target user to suspend."]
        if body["suspendTarget"] and c.target_user_id:
            target = await self.identity.find_user_by_id(c.target_user_id)
            if target is not None and any(r in ("admin", "moderator") for r in target.roles):
                # Privileged accounts are suspended by an administrator, never through a case.
                fe["suspendTarget"] = ["Staff accounts are suspended by an administrator."]
        if correction is not None and c.target_type != "report":
            fe["displayCorrection"] = ["A display correction applies to an interview report."]
        if correction is not None and body["decision"] != "resolved":
            fe["displayCorrection"] = ['A display correction requires decision "resolved".']
        if fe:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.", field_errors=fe)
        at = self.now()
        nxt = c.model_copy(update={
            "status": body["decision"],
            "resolution_text": body["resolutionText"].strip(),
            "correction_overlay": CorrectionOverlayRecord(text=correction.strip(),
                                                          moderator_id=mod.id, at=at)
            if correction is not None else None,
            "quarantined_report": body["quarantineReport"],
            "suspended_target": body["suspendTarget"],
            "hold": c.hold.model_copy(update={"released_at": at}) if c.hold else None,
            "resolved_at": at,
            "updated_at": at,
        })
        saved = await self.cases.replace(nxt, c.rev)
        if saved is None:
            raise AppError("VERSION_CONFLICT", "The case changed. Reload and try again.")
        if body["quarantineReport"]:
            await self.interviews.set_report_quarantine(c.target_id)
        if body["suspendTarget"] and c.target_user_id:
            await self.suspend_user_cascade(c.target_user_id, actor_id=mod.id)
        await self.audit.record(
            actor_id=mod.id, action="case.resolved", target_type="safety_case", target_id=cid,
            metadata={
                "decision": body["decision"],
                "quarantineReport": body["quarantineReport"],
                "suspendTarget": body["suspendTarget"],
                "displayCorrection": correction is not None,
            },
        )
        return await self.context(mod, cid)

    async def suspend_user_cascade(self, user_id: str, *, actor_id: str | None) -> None:
        """Suspension (Section 21): revokes sessions and applies the deletion termination rules —
        pending requests withdrawn, active matches/sprints ended (held sprint Berry settled),
        open offers settled the same way, pre-submit interviews cancelled — without erasing
        records. Used by moderator case resolution and by the administrator suspend route."""
        await self.identity.suspend_user(user_id)
        await self.identity.delete_sessions_for_user(user_id)
        for other in await self.collaboration.counterparties_of(user_id):
            async def work(tx: Tx, other: str = other) -> None:
                await self.guards.touch(user_id, other, tx)
                await self.collaboration.terminate_pair_in_tx(user_id, other, "account_suspended",
                                                              tx)

            await self.tx.run(work)
        if self.offers is not None:
            # The account is already suspended, so every offer action re-check fails meanwhile.
            await self.offers.on_user_suspended(user_id)
        await self.interviews.on_user_suspended(user_id)
        await self.audit.record(actor_id=actor_id, action="user.suspended", target_type="user",
                                target_id=user_id)

    # --- Overlays and holds used by other services ---------------------------------------------
    async def report_overlays(self, interview_id: str) -> dict[str, Any]:
        rows = await self.cases.find_for_target("report", interview_id)
        return {
            "corrections": [{
                "caseId": r.id,
                "text": r.correction_overlay.text,
                "at": iso(r.correction_overlay.at),
                "by": "CoFoundry moderator",
            } for r in rows if r.status == "resolved" and r.correction_overlay],
            "openCorrections": len([r for r in rows if r.kind == "correction"
                                    and r.status in OPEN_CASE_STATUSES]),
        }

    async def open_corrections(self, interview_id: str) -> int:
        return (await self.report_overlays(interview_id))["openCorrections"]

    async def held_session_ids(self) -> set[str]:
        rows = await self.cases.find_active_holds()
        return {r.target_id for r in rows if r.target_type == "report"}

    async def open_sprint_dispute(self, sprint_id: str, tx: Tx | None = None) -> bool:
        """An open or in-review case about the sprint keeps its held Berry for an administrator."""
        return await self.cases.open_for_target("sprint", sprint_id, tx)

    # --- Views ---------------------------------------------------------------------------------
    def _paged(self, rows: list[SafetyCaseRecord], page: PageRequest, fn):
        page_rows = rows[: page.limit]
        last = page_rows[-1] if page_rows else None
        nxt = PagePosition(last.created_at, last.id) if len(rows) > page.limit and last else None
        return [fn(r) for r in page_rows], nxt

    def reporter_view(self, c: SafetyCaseRecord) -> dict[str, Any]:
        h = c.hold
        return {
            "id": c.id,
            "kind": c.kind,
            "category": c.category,
            "targetType": c.target_type,
            "targetId": c.target_id,
            "text": c.text,
            "status": c.status,
            "verified": c.status == "resolved",
            "resolutionText": c.resolution_text,
            "displayCorrection": c.correction_overlay.text if c.correction_overlay else None,
            "hold": {"reason": h.reason, "scope": h.scope, "reviewAt": iso(h.review_at)}
            if h and not h.released_at else None,
            "openedAt": iso(c.opened_at),
            "resolvedAt": iso(c.resolved_at),
        }

    def _summary(self, c: SafetyCaseRecord, mod: UserRecord) -> dict[str, Any]:
        return {
            "id": c.id,
            "kind": c.kind,
            "category": c.category,
            "targetType": c.target_type,
            "status": c.status,
            "assignedToMe": c.assigned_moderator_id == mod.id,
            "assigned": c.assigned_moderator_id is not None,
            "openedAt": iso(c.opened_at),
            "resolvedAt": iso(c.resolved_at),
        }
