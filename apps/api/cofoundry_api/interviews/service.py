"""Interview lifecycle (Phase 7) and live interview (Phases 8-9): invitations, consent,
readiness, the explicit conversation state machine, transcription, coding round and submission.
Port of apps/server/src/interviews/service.ts. The evaluation worker and report live in
evaluation.py / report.py; read-time trust sections in trust.py; founder reviews in reviews.py.

Background work (question preparation, next-question generation, coding-task setup) runs as
``asyncio`` tasks started after the commit that granted their generation token; references are
kept so ``await idle()`` (alias ``drain()``) waits for them deterministically and ``shutdown()``
cancels them. A late result is discarded by the token check, never applied.
"""

from __future__ import annotations

import asyncio
import copy
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, Protocol

from bson import ObjectId

from ..ai import (
    REPEAT_SIMILARITY_THRESHOLD,
    RetryPolicy,
    check_question_plan,
    check_task_selection,
    check_turn_policy,
    coding_task_selection_schema,
    filter_resume_context,
    interview_turn_output_schema,
    invoke_capability,
    normalize_for_quote,
    prompt_similarity,
    question_plan_output_schema,
    resume_context_schema,
    worst_case_call_ms,
)
from ..ai._js import js_trim
from ..ai.abort import AbortSignal
from ..briefs.service import to_brief_data
from ..coding import CODING_TASKS, JudgeUnavailableError, find_task, rule_based_task, run_visible_tests
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import iso, new_id, parse_iso
from ..profiles.models import ConsentKey
from ..recommendations.matching import evaluate_candidate, prepare_brief
from ..recommendations.service import VisibleCandidate, to_match_brief, to_match_candidate
from ..shared import (
    INTERVIEW_CONSENT_POLICY_VERSION,
    INTERVIEW_CONTRACT_VERSION,
    INTERVIEW_INTRO_TEXT,
    INTERVIEW_LIMITS,
    LIVE_STATUSES,
    ROLE_KEY,
    VERSIONS,
    VOICE_TEST_TEXT,
    base_content_type,
    is_supported_audio_type,
    looks_like_prompt_injection,
    missing_interview_consents,
    redact_for_ai,
)
from ..shared._jscompat import js_number_to_string, js_round
from ..speech import SpeechError, analyse_transcript, edit_ratio
from .policy import (
    answered_count,
    compute_turn_policy,
    conversation_must_end,
    history_for_prompt,
    merge_skills,
    new_topic_skills,
    opened_topics,
    question_plan_slots,
    question_turns,
    repair_plan_targets,
    uncovered_required_skills,
)
from .audio_probe import probe_audio
from .records import PRE_SUBMIT_STATUSES, idle_generation
from .report import SCORE_BAND_PHRASES, current_wording, with_original_transcripts
from .resume import prepare_resume_for_interview, readiness_of
from .store import EvaluationJobStore, InterviewStore, ReportStore
from .view import (
    consent_active,
    party_of,
    recordings_used,
    to_session_view,
    to_summary,
    viewer_role,
)

L = INTERVIEW_LIMITS
log = get_logger("interviews")
_OBJECT_ID = re.compile(r"^[a-f0-9]{24}$")


def not_found() -> AppError:
    return AppError("NOT_FOUND", "The requested resource was not found.")


def invalid(message: str) -> AppError:
    return AppError("INVALID_STATE", message)


class InterviewSafetyHooks(Protocol):
    """Phase 14 hooks (attached by the safety module): block checks at action boundaries, report
    overlays (corrections, quarantine), dispute holds that pause retention for the held session,
    and the audit trail for founder report reads."""

    async def is_blocked(self, a: str, b: str) -> bool: ...

    async def report_overlays(self, interview_id: str) -> dict[str, Any]: ...

    async def held_session_ids(self) -> set[str]: ...

    async def audit_report_read(self, actor_id: str, interview_id: str) -> None: ...


class DefaultSafetyHooks:
    """Used until the safety module attaches its own: blocks from the block store, no overlays
    or holds, founder report reads audited."""

    def __init__(self, container: Any):
        self._c = container

    async def is_blocked(self, a: str, b: str) -> bool:
        store = getattr(self._c, "block_store", None)
        return bool(store and await store.exists_either(a, b))

    async def report_overlays(self, interview_id: str) -> dict[str, Any]:  # noqa: ARG002
        return {"corrections": [], "openCorrections": 0}

    async def held_session_ids(self) -> set[str]:
        return set()

    async def audit_report_read(self, actor_id: str, interview_id: str) -> None:
        await self._c.audit.record(actor_id=actor_id, action="report.read",
                                   target_type="interview", target_id=interview_id)


QUARANTINE_NOTICE = (
    "A moderator quarantined this report after a dispute. The AI-written narrative is hidden and "
    "the report cannot support new collaboration requests; the source answers, code and numbers "
    "remain visible."
)


def _blank_dims(d: dict[str, Any] | None) -> dict[str, Any] | None:
    if not d:
        return d
    return {k: {**v, "rationale": "", "evidence": []} for k, v in d.items()}


def without_narrative(r: dict[str, Any]) -> dict[str, Any]:
    """Removes AI-written narrative from a quarantined report (answers, code and numbers stay)."""
    out = {
        **r,
        "questions": [
            {
                **q,
                "dimensions": _blank_dims(q.get("dimensions")),
                "conceptsDemonstrated": [],
                "conceptsMissing": [],
                "incorrectStatements": [],
                "strengths": [],
                "gaps": [],
                "uncertainty": None,
            }
            for q in r["questions"]
        ],
        "resumeUnderstanding": {**r["resumeUnderstanding"], "notes": []},
        "strengths": [],
        "knowledgeGaps": [],
        "communication": {
            **r["communication"],
            "dimensions": _blank_dims(r["communication"].get("dimensions")),
            "overallFeedback": "",
            "strengths": [],
            "suggestions": [],
        },
    }
    if r.get("coding"):
        out["coding"] = {
            **r["coding"],
            "review": {
                **r["coding"]["review"],
                "dimensions": _blank_dims(r["coding"]["review"].get("dimensions")),
                "explanationFeedback": "",
                "improvements": [],
                "issues": [],
                "summary": "",
            },
        }
    return out


#: Shown when the AI interviewer (every AI capability) is not configured on this server.
INTERVIEWER_UNAVAILABLE_MESSAGE = (
    "The AI interviewer is not configured on this server, so interviews cannot be requested "
    "right now. No interview request was used."
)

#: Statuses an invitation can end in without the interview ever starting, and the statuses it
#: ends from (an interview that started is never refunded).
UNSTARTED_STATUSES: tuple[str, ...] = ("invited", "accepted")
ENDED_STATUSES: tuple[str, ...] = ("declined", "expired", "cancelled")

#: Fallback generation lease when no AI timing is known (reconcile callers outside the service).
DEFAULT_GENERATION_LEASE_MS = 120_000
EVALUATION_MAX_ATTEMPTS = 4
#: Failed preparations in a row before retries pause for PREPARATION_COOLDOWN (AI cost bound).
MAX_PREPARATION_FAILURES = 10
PREPARATION_COOLDOWN = timedelta(minutes=60)

Mutator = Callable[[dict[str, Any], datetime], dict[str, Any] | None]


def _ms(n: float) -> timedelta:
    return timedelta(milliseconds=n)


def start_generation(rec: dict[str, Any], purpose: str, now: datetime, lease_ms: float) -> dict[str, Any]:
    return {
        **rec,
        "generation": {
            "status": "running",
            "purpose": purpose,
            "token": str(uuid.uuid4()),
            "leaseUntil": iso(now + _ms(lease_ms)),
            "failures": rec["generation"].get("failures", 0),
            "lastErrorCode": None,
        },
    }


def skip_open_question(turns: list[dict[str, Any]], reason: str, now: datetime) -> list[dict[str, Any]]:
    """Marks the open question (if any) skipped; returns a new turns list."""
    return [
        {
            **t,
            "draft": None,
            "answer": {
                "text": "",
                "inputMode": "typed",
                "transcriptOriginal": None,
                "transcriptConfidence": None,
                "uncertainSegments": 0,
                "edited": False,
                "editRatio": None,
                "skipped": True,
                "skipReason": reason,
                "submittedAt": iso(now),
                "injectionSuspected": False,
            },
        }
        if t["kind"] == "question" and not t.get("answer")
        else t
        for t in turns
    ]


def submitted(rec: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        **rec,
        "status": "submitted",
        "submittedAt": now,
        "evaluationStatus": "queued",
        "generation": idle_generation(),
    }


def coding_record_for(rec: dict[str, Any], task_id: str, task_version: str, now: datetime,
                      selection: dict[str, Any]) -> dict[str, Any]:
    deadline = min(now + timedelta(seconds=L["codingSeconds"]), rec["globalDeadline"])
    return {
        "taskId": task_id,
        "taskVersion": task_version,
        "selection": selection,
        "startedAt": iso(now),
        "deadline": iso(deadline),
        "draft": None,
        "runs": [],
        "runCount": 0,
        "submission": None,
    }


def rule_based_coding(rec: dict[str, Any], now: datetime) -> dict[str, Any]:
    task = rule_based_task([s["skillId"] for s in rec["briefFull"]["requiredSkills"]])
    return coding_record_for(rec, task.id, task.version, now, {
        "method": "rule_based",
        "reason": "Chosen by skill overlap with the role because the AI task selection was unavailable.",
        "provider": None,
        "model": None,
    })


def same_resume(a: dict[str, Any] | None, b: dict[str, Any]) -> bool:
    return (
        bool(a)
        and a["resumeVersion"] == b["resumeVersion"]
        and a["textSha256"] == b["textSha256"]
        and a["extractorVersion"] == b["extractorVersion"]
    )


def preparation_failure_message(code: str | None) -> str:
    if code == "consent_missing":
        return "Interview consent is no longer active, so questions cannot be prepared."
    if code == "resume_missing":
        return "Your resume could not be read. Upload it again and retry."
    if code == "rate_limited":
        return "The AI provider is busy right now. Retry in a minute."
    if code in ("timeout", "interrupted"):
        return "Preparing the questions took too long. Retry in a moment."
    if code == "invalid_output":
        return "The AI returned questions that did not pass our checks. Retry to prepare them again."
    return "The questions could not be prepared. Retry in a moment."


def preparation_of(rec: dict[str, Any], prepared: dict[str, Any]) -> dict[str, Any]:
    """Candidate-facing state of the question plan for the current resume."""
    plan = rec.get("questionPlan")
    ctx = rec.get("resumeContext")
    based_on = None
    if plan and ctx:
        techs: list[str] = []
        for t in [x for p in ctx["projects"] for x in p["technologies"]] + list(ctx["skills"]):
            if t not in techs:
                techs.append(t)
        based_on = {"projects": [p["name"] for p in ctx["projects"]][:8], "technologies": techs[:16]}
    base = {
        "plannedCount": len(plan) if plan else 0,
        "basedOn": based_on,
        "resumeVersion": (rec.get("resumeRef") or {}).get("resumeVersion") if plan else None,
    }
    if rec["status"] in LIVE_STATUSES:
        return {"status": "ready", **base, "message": None}
    if not prepared["ready"]:
        return {
            "status": "waiting_for_resume",
            "plannedCount": 0,
            "basedOn": None,
            "resumeVersion": None,
            "message": "Add your resume first: the interview questions are prepared from it.",
        }
    g = rec["generation"]
    if g.get("purpose") == "preparation" and g["status"] == "running":
        return {
            "status": "preparing",
            **base,
            "message": "Reading your resume and preparing questions from your projects and tech stack…",
        }
    if plan and same_resume(rec.get("resumeRef"), prepared["ref"]):
        return {"status": "ready", **base, "message": None}
    if plan:
        return {
            "status": "stale",
            **base,
            "message": "Your resume changed after the questions were prepared, so they need preparing again.",
        }
    if g.get("purpose") == "preparation" and g["status"] == "failed":
        return {"status": "failed", **base, "message": preparation_failure_message(g.get("lastErrorCode"))}
    return {"status": "not_started", **base, "message": "The questions have not been prepared yet."}


def _lease_expired(g: dict[str, Any], now: datetime) -> bool:
    return g["status"] == "running" and bool(g.get("leaseUntil")) and now >= parse_iso(g["leaseUntil"])


def reconcile_record(rec: dict[str, Any], now: datetime,
                     generation_lease_ms: float = DEFAULT_GENERATION_LEASE_MS) -> dict[str, Any] | None:
    """Deadline and lease reconciliation (v3.0 Section 07 timing, superseded flow). Called before
    every read and mutation and by the 15-second sweeper; disconnect time never extends anything.
    Returns None when nothing changes."""
    status = rec["status"]
    if status in ("invited", "accepted") and now >= rec["expiresAt"]:
        return {**rec, "status": "expired", "activeClientId": None, "generation": idle_generation()}
    if status == "accepted":
        # An interrupted preparation (process restart) becomes a retryable failure.
        g = rec["generation"]
        if _lease_expired(g, now):
            return {
                **rec,
                "generation": {
                    **g,
                    "status": "failed",
                    "token": None,
                    "leaseUntil": None,
                    "failures": g.get("failures", 0) + 1,
                    "lastErrorCode": "interrupted",
                    "failedAt": iso(now),
                },
            }
        return None
    if status == "in_progress":
        glob = rec["globalDeadline"]
        conv = rec["conversationDeadline"]
        if now >= glob or now >= conv:
            reason = "session_timeout" if now >= glob else "conversation_timeout"
            turns = skip_open_question(rec["turns"], reason, now)
            if now >= glob:
                return submitted({**rec, "turns": turns}, now)
            coding = start_generation(
                {**rec, "turns": turns, "status": "coding", "coding": None},
                "coding_setup", now, generation_lease_ms,
            )
            return {**coding, "codingDeadline": None}
        g = rec["generation"]
        if _lease_expired(g, now):
            return {
                **rec,
                "generation": {
                    **g,
                    "status": "failed",
                    "token": None,
                    "leaseUntil": None,
                    "failures": g.get("failures", 0) + 1,
                    "lastErrorCode": "interrupted",
                },
            }
        return None
    if status == "coding":
        nxt = None
        cur = rec
        g = cur["generation"]
        if not cur.get("coding") and _lease_expired(g, now):
            coding = rule_based_coding(cur, now)
            cur = {**cur, "coding": coding, "codingDeadline": parse_iso(coding["deadline"]),
                   "generation": idle_generation()}
            nxt = cur
        deadline = cur.get("codingDeadline")
        if now >= cur["globalDeadline"] or (deadline is not None and now >= deadline):
            c = cur.get("coding")
            if c:
                sub = c.get("submission")
                if sub is None and c.get("draft"):
                    d = c["draft"]
                    sub = {
                        "language": d["language"],
                        "code": d["code"],
                        "explanation": d.get("explanation") or "",
                        "submittedAt": iso(now),
                        "autoSubmitted": True,
                    }
                c = {**c, "submission": sub}
            return submitted({**cur, "coding": c}, now)
        return nxt
    if status == "submitted" and rec["evaluationStatus"] == "none":
        return {**rec, "evaluationStatus": "queued"}
    return None


class InterviewService:
    def __init__(self, container: Any, store: InterviewStore, jobs: EvaluationJobStore,
                 reports: ReportStore):
        self.c = container
        self.store = store
        self.jobs = jobs
        self.reports = reports
        self.now: Callable[[], datetime] = container.now
        self._sleep = container.overrides.get("interview_sleep")
        self._pending: set[asyncio.Task] = set()
        self._health_cache: tuple[float, Any] | None = None
        self._tts_cache: dict[str, tuple[float, bytes]] = {}
        self._safety: Any = DefaultSafetyHooks(container)
        container.resumes.on_changed(self.on_resume_changed)

    # --- dependencies (read lazily so tests can swap container attributes) -------------------
    @property
    def ai(self):
        return self.c.ai

    @property
    def speech_services(self):
        return self.c.speech

    @property
    def judge(self):
        return self.c.judge

    @property
    def profiles(self):
        return self.c.profile_store

    def attach_safety(self, hooks: InterviewSafetyHooks) -> None:
        self._safety = hooks

    async def _is_blocked(self, rec: dict[str, Any]) -> bool:
        return bool(await self._safety.is_blocked(rec["founderUserId"], rec["candidateUserId"]))

    async def _assert_not_blocked(self, rec: dict[str, Any]) -> None:
        if rec.get("blockedAt") or await self._is_blocked(rec):
            raise invalid("This collaboration is no longer available.")

    async def on_resume_changed(self, candidate_user_id: str) -> None:
        """The candidate replaced or deleted their resume: accepted (not yet started) interviews
        drop everything prepared from the previous version — resume text, context and question
        plan — and stop a running preparation (its late result is discarded by the token check).
        The readiness screen then prepares again from the current resume, if there is one."""
        after: tuple[datetime, str] | None = None
        for _ in range(20):
            batch = await self.store.list(
                {"candidateUserId": candidate_user_id, "status": "accepted"}, after, 50
            )
            for r in batch:
                def fn(cur, _now):
                    if cur["status"] != "accepted" or (
                        not cur.get("resumeTextForAi") and cur["generation"]["status"] != "running"
                    ):
                        return None
                    return {
                        **cur,
                        "resumeRef": None,
                        "resumeTextForAi": None,
                        "resumeContext": None,
                        "resumeInjectionSuspected": False,
                        "questionPlan": None,
                        "preparedAt": None,
                        "generation": idle_generation(failures=cur["generation"].get("failures", 0)),
                    }
                try:
                    await self._mutate(r["id"], fn)
                except Exception:  # noqa: BLE001
                    log.warning("resume change cascade failed for an interview", interview=r["id"],
                                exc_info=True)
            if len(batch) < 50:
                return
            last = batch[-1]
            after = (last["invitedAt"], last["id"])

    # --- Phase 11 / 14 integration -----------------------------------------------------------
    async def collaboration_facts(self, interview_id: str) -> dict[str, Any] | None:
        """Facts the collaboration request flow needs (never answer or report content)."""
        if not isinstance(interview_id, str) or not _OBJECT_ID.match(interview_id):
            return None
        rec = await self.store.find_by_id(interview_id)
        if rec is None:
            return None
        evaluated = (
            rec["status"] == "submitted" and rec["evaluationStatus"] == "succeeded"
            and bool(rec.get("reportId"))
        )
        stored = await self.reports.find_latest(rec["id"]) if evaluated else None
        data = (stored or {}).get("data") or {}
        return {
            "interviewId": rec["id"],
            "founderUserId": rec["founderUserId"],
            "candidateUserId": rec["candidateUserId"],
            "briefId": rec["briefId"],
            "evaluated": evaluated and stored is not None,
            "consentActive": consent_active(rec),
            "quarantined": bool(rec.get("reportQuarantinedAt")),
            "blocked": bool(rec.get("blockedAt")),
            "reportVersion": stored["version"] if stored else None,
            "overallScore": (data.get("overall") or {}).get("score") if stored else None,
            "evidenceLevel": (data.get("overall") or {}).get("evidenceLevel") if stored else None,
        }

    async def sessions_between(self, a: str, b: str) -> list[dict[str, Any]]:
        """Interview records between two users (either may be the founder)."""
        out: list[dict[str, Any]] = []
        for f, c in ((a, b), (b, a)):
            out += await self.store.list({"founderUserId": f, "candidateUserId": c}, None, 100)
        return out

    async def on_relationship_blocked(self, a: str, b: str, reason: str = "blocked") -> int:
        """Block (or suspension) between a pair: pre-submit interviews are cancelled and the
        founder's access to submitted assessment content ends. Records remain for the candidate
        and for retention; unblocking does not restore anything."""
        n = 0
        for r in await self.sessions_between(a, b):
            before: dict[str, str] = {}

            def fn(cur, now, before=before):
                pre = cur["status"] in PRE_SUBMIT_STATUSES
                if not pre and (cur.get("blockedAt") or reason == "account_suspended"):
                    return None
                base = {**cur, "blockedAt": cur.get("blockedAt") or now} if reason == "blocked" else cur
                before["status"] = cur["status"] if pre else ""
                return self._cancelled(base, reason, None, now) if pre else base
            try:
                _, changed = await self._mutate_changed(r["id"], fn)
                if changed and before.get("status"):
                    await self._system_cancelled(r["id"], reason, before["status"])
            except Exception:  # noqa: BLE001
                log.warning("block cascade failed for an interview", interview=r["id"], exc_info=True)
            n += 1
        return n

    async def on_user_suspended(self, user_id: str) -> int:
        """Suspension (Section 21): the user's pre-submit interviews are cancelled."""
        n = 0
        for key in ("founderUserId", "candidateUserId"):
            after: tuple[datetime, str] | None = None
            while True:
                rows = await self.store.list({key: user_id}, after, 100)
                for r in rows[:100]:
                    if r["status"] not in PRE_SUBMIT_STATUSES:
                        continue

                    before: dict[str, str] = {}

                    def fn(cur, now, before=before):
                        if cur["status"] not in PRE_SUBMIT_STATUSES:
                            return None
                        before["status"] = cur["status"]
                        return self._cancelled(cur, "account_suspended", None, now)
                    try:
                        _, changed = await self._mutate_changed(r["id"], fn)
                        if changed:
                            await self._system_cancelled(r["id"], "account_suspended", before.get("status"))
                    except Exception:  # noqa: BLE001
                        log.warning("suspension cascade failed for an interview", interview=r["id"],
                                    exc_info=True)
                    n += 1
                last = rows[min(len(rows), 100) - 1] if rows else None
                if len(rows) <= 100 or last is None:
                    break
                after = (last["invitedAt"], last["id"])
        return n

    async def set_report_quarantine(self, interview_id: str) -> bool:
        """Moderator decision (Section 21): quarantine prevents new requests and hides AI narrative."""
        if not _OBJECT_ID.match(interview_id or ""):
            return False
        rec = await self.store.find_by_id(interview_id)
        if rec is None or rec["status"] != "submitted":
            return False
        await self._mutate(interview_id, lambda cur, now: None if cur.get("reportQuarantinedAt")
                           else {**cur, "reportQuarantinedAt": now})
        return True

    async def moderator_evidence(self, interview_id: str) -> dict[str, Any] | None:
        """Minimal evidence for an assigned moderator (no AI narrative needed to triage)."""
        if not isinstance(interview_id, str) or not _OBJECT_ID.match(interview_id):
            return None
        rec = await self.store.find_by_id(interview_id)
        if rec is None:
            return None
        stored = await self.reports.find_latest(rec["id"]) if rec.get("reportId") else None
        data = stored["data"] if stored else None
        evidence = [
            {"label": "Interview status",
             "value": f"{rec['status']} / evaluation {rec['evaluationStatus']}"},
            {"label": "Brief", "value": (rec.get("briefPreview") or {}).get("title") or rec["briefId"]},
        ]
        if data:
            score = data["overall"]["score"]
            band = SCORE_BAND_PHRASES.get(data["overall"]["evidenceLevel"], data["overall"]["evidenceLevel"])
            evidence.append({
                "label": "Overall (rubric-computed)",
                "value": f"{'none' if score is None else js_number_to_string(score)} — {band}",
            })
            for q in data["questions"]:
                a = q.get("answer")
                ans = "[skipped]" if a and a.get("skipped") else (a or {}).get("text", "")
                sc = "" if q["score"] is None else f" ({js_number_to_string(q['score'])})"
                evidence.append({
                    "label": f"Q{q['index']} {q['status']}{sc}",
                    "value": f"{q['prompt']}\nAnswer: {ans}",
                })
        return {"founderUserId": rec["founderUserId"], "candidateUserId": rec["candidateUserId"],
                "evidence": evidence}

    async def idle(self) -> None:
        """Resolves when background generation started by earlier calls has finished (tests)."""
        while self._pending:
            tasks = list(self._pending)
            await asyncio.gather(*tasks, return_exceptions=True)
            # gather() completes without yielding when every task is already done, and the
            # done callbacks that remove them from _pending run only once the loop gets
            # control: drop the finished tasks here, or this loop would spin forever.
            self._pending.difference_update(tasks)

    drain = idle

    async def shutdown(self) -> None:
        """Cancels background generation (application shutdown); leases make it retryable."""
        tasks = list(self._pending)
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._pending.clear()

    # --- helpers -----------------------------------------------------------------------------
    def _retry_policy(self) -> RetryPolicy:
        return RetryPolicy(attempts=self.c.ai_call.max_attempts, base_delay_ms=1_000, max_delay_ms=20_000)

    def generation_lease_ms(self) -> float:
        """Question generation makes up to two AI calls (resume context, then the turn) plus
        storage round-trips; the lease covers their worst case with a margin."""
        return 2 * worst_case_call_ms(self.c.ai_call.timeout_ms, self._retry_policy()) + 30_000

    def _common(self, proof: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {
            "timeout_ms": self.c.ai_call.timeout_ms,
            "logger": log,
            "consent": proof,
            "retry": self._retry_policy(),
        }
        if self._sleep is not None:
            out["sleep"] = self._sleep
        return out

    async def load(self, rid: str) -> dict[str, Any]:
        if not isinstance(rid, str) or not _OBJECT_ID.match(rid):
            raise not_found()
        rec = await self.store.find_by_id(rid)
        if rec is None:
            raise not_found()
        return rec

    async def access(self, user: Any, rid: str) -> tuple[dict[str, Any], str]:
        rec = await self.load(rid)
        role = viewer_role(user, rec)
        if role is None:
            raise not_found()
        return await self.reconciled(rec), role

    participant_record = access

    async def reconciled(self, rec: dict[str, Any]) -> dict[str, Any]:
        """Applies due transitions, retrying on concurrent writes."""
        current = rec
        for _ in range(5):
            nxt = reconcile_record(current, self.now(), self.generation_lease_ms())
            if nxt is None:
                return current
            saved = await self.store.replace(self._with_refund_marker(current, nxt), current["rev"])
            if saved is not None:
                await self._after_commit(current, saved)
                current = saved
                continue
            current = await self.load(rec["id"])
        return current

    async def _mutate(self, rid: str, fn: Mutator) -> dict[str, Any]:
        """Read-reconcile-modify-write with optimistic concurrency. ``fn`` returns the next record
        or None for "no change"; it may raise AppError to reject. Conflicts re-run ``fn`` on
        fresh state."""
        for _ in range(6):
            current = await self.reconciled(await self.load(rid))
            nxt = fn(copy.deepcopy(current), self.now())
            if nxt is None:
                return current
            saved = await self.store.replace(
                self._with_refund_marker(current, {**nxt, "updatedAt": self.now()}), current["rev"])
            if saved is not None:
                await self._after_commit(current, saved)
                return saved
        raise AppError("VERSION_CONFLICT", "The interview changed at the same time. Try again.")

    mutate = _mutate

    async def _after_commit(self, prev: dict[str, Any], nxt: dict[str, Any]) -> None:
        if (
            nxt["status"] == "submitted" and nxt["evaluationStatus"] == "queued"
            and prev["status"] != "submitted"
        ):
            await self.enqueue_evaluation(nxt)
        if prev["status"] != "submitted" and nxt["status"] == "submitted":
            log.info("interview submitted", interview=nxt["id"])
            sub = (nxt.get("coding") or {}).get("submission")
            if sub is None or sub.get("autoSubmitted"):
                # Deadline-driven submission (the manual one is audited by submit_code).
                await self._audit(None, "interview.auto_submitted", nxt["id"], {
                    "fromStatus": prev["status"],
                    "codeSubmitted": sub is not None,
                    "reason": "session_timeout" if self.now() >= nxt["globalDeadline"] else "coding_deadline",
                })
        if prev["status"] in UNSTARTED_STATUSES and nxt["status"] in ENDED_STATUSES:
            await self._refund_unstarted(prev["status"], nxt)
        g = nxt["generation"]
        if g["status"] == "running" and g.get("token") and g["token"] != prev["generation"].get("token"):
            purpose = g.get("purpose")
            if purpose == "coding_setup":
                self._background(self._run_coding_setup(nxt["id"], g["token"]))
            elif purpose == "preparation":
                self._background(self._run_preparation(nxt["id"], g["token"]))
            else:
                self._background(self._run_question_generation(nxt["id"], g["token"]))

    async def enqueue_evaluation(self, rec: dict[str, Any]) -> None:
        at = self.now()
        await self.jobs.enqueue({
            "id": new_id(),
            "sessionId": rec["id"],
            "founderUserId": rec["founderUserId"],
            "status": "queued",
            "attempts": 0,
            "maxAttempts": EVALUATION_MAX_ATTEMPTS,
            "nextRunAt": at,
            "leaseOwner": None,
            "leaseUntil": None,
            "lastErrorCode": None,
            "steps": {"answers": {}, "communication": None, "codeGrade": None, "codeReview": None},
            "createdAt": at,
            "updatedAt": at,
            "finishedAt": None,
        })

    def _refunds_on(self) -> bool:
        return (bool(getattr(self.c.settings.plan, "refund_unstarted_invites", False))
                and getattr(self.c, "billing", None) is not None)

    def _with_refund_marker(self, prev: dict[str, Any], nxt: dict[str, Any]) -> dict[str, Any]:
        """An invitation ending without ever starting is marked ``requestRefundPending`` (the
        status it ended from) IN THE SAME conditional replace as the ended status, so the
        refund survives a failed release or a crash right after the commit: the sweeper retries
        it until billing has answered (reviewer finding on gap L62)."""
        if (prev["status"] in UNSTARTED_STATUSES and nxt["status"] in ENDED_STATUSES
                and self._refunds_on()):
            return {**nxt, "requestRefundPending": prev["status"]}
        return nxt

    async def _refund_unstarted(self, from_status: str, nxt: dict[str, Any]) -> None:
        """An invitation that ended without the interview ever starting (declined, expired,
        cancelled by either side, brief closed, block or suspension, consent withdrawn before
        start) gives its interview request back when ``PLAN.refund_unstarted_invites`` is on
        (``REFUND_UNSTARTED_INTERVIEW_REQUESTS``, default true). The release is idempotent per
        interview id (billing never refunds twice) and audited. A failure is logged, never
        raised, because the status change is already committed; the session keeps its
        ``requestRefundPending`` marker and ``sweep`` retries the release."""
        if not self._refunds_on():
            if nxt.get("requestRefundPending"):
                await self.store.clear_request_refund(nxt["id"])  # switched off meanwhile
            return
        try:
            released = await self.c.billing.release_interview_request(nxt["id"])
        except Exception:  # noqa: BLE001
            log.error("interview request refund failed; the sweeper retries it",
                      interview=nxt["id"], exc_info=True)
            self.c.report_exception()
            return
        if released:
            await self._audit(None, "interview.request_refunded", nxt["id"], {
                "founderUserId": nxt["founderUserId"],
                "fromStatus": from_status,
                "endStatus": nxt["status"],
                "reason": nxt.get("cancellationReason") or nxt["status"],
            })
        try:
            await self.store.clear_request_refund(nxt["id"])
        except Exception:  # noqa: BLE001 - the marker only causes one more idempotent release
            log.warning("could not clear the refund marker", interview=nxt["id"], exc_info=True)

    async def retry_request_refunds(self, limit: int = 100) -> int:
        """Sweeper step: releases the requests of ended, never-started invitations whose
        refund failed or was interrupted (``requestRefundPending``). Idempotent."""
        ids = await self.store.find_pending_request_refunds(limit)
        for rid in ids:
            rec = await self.store.find_by_id(rid)
            if rec is None:
                continue
            if not rec.get("requestRefundPending") or rec.get("startedAt"):
                await self.store.clear_request_refund(rid)
                continue
            await self._refund_unstarted(str(rec["requestRefundPending"]), rec)
        return len(ids)

    async def _audit(self, actor_id: str | None, action: str, rid: str,
                     metadata: dict[str, Any] | None = None, *, level: str = "info") -> None:
        """Domain event (ids and non-content metadata only). The state change it records is
        already committed, so a failed audit write is logged at ERROR instead of failing the
        request."""
        try:
            await self.c.audit.record(actor_id=actor_id, action=action, target_type="interview",
                                      target_id=rid, metadata=metadata or {}, level=level)
        except Exception:  # noqa: BLE001
            log.error("interview audit write failed", action=action, interview=rid, exc_info=True)
            self.c.report_exception()

    async def _mutate_changed(self, rid: str, fn: Mutator) -> tuple[dict[str, Any], bool]:
        """``_mutate`` that also says whether ``fn`` made the committed change (False when it
        returned None: a replay of an action already applied)."""
        changed = {"v": False}

        def tracked(cur: dict[str, Any], now: datetime) -> dict[str, Any] | None:
            nxt = fn(cur, now)
            changed["v"] = nxt is not None
            return nxt
        rec = await self._mutate(rid, tracked)
        return rec, changed["v"]

    def _background(self, coro: Awaitable[None]) -> None:
        async def run() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                # A crash here is a bug (expected failures become generation failures): keep the
                # redacted stack, count it (cofoundry_job_failures_total{job=
                # "interview_background"}) and report it.
                log.error("interview background task crashed", exc_info=True)
                metrics = getattr(self.c, "metrics", None)
                if metrics is not None:
                    metrics.job_failed("interview_background")
                self.c.report_exception()

        task = asyncio.create_task(run(), name="interview-background")
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    def _proof_of(self, rec: dict[str, Any]) -> dict[str, Any] | None:
        if not consent_active(rec) or not rec.get("consentRecordId"):
            return None
        return {
            "purpose": "assessment",
            "consentRecordId": rec["consentRecordId"],
            "policyVersion": rec["consent"]["policyVersion"],
        }

    async def consent_still_active(self, rec: dict[str, Any]) -> bool:
        """Consent re-checked against the durable ConsentRecord before dispatch and before commit."""
        if not consent_active(rec):
            return False
        return await self.profiles.has_active_consent(
            ConsentKey(user_id=rec["candidateUserId"], purpose="assessment", target_id=rec["id"])
        )

    @staticmethod
    def _require_live_client(rec: dict[str, Any], client_id: str | None) -> None:
        if not client_id or rec.get("activeClientId") != client_id:
            raise AppError(
                "ACTIVE_ELSEWHERE",
                "This interview is open in another window or device. Continue it here to take over.",
            )

    async def _parties(self, rec: dict[str, Any]) -> dict[str, Any]:
        users = await self.c.identity.find_users_by_ids([rec["candidateUserId"], rec["founderUserId"]])
        return {
            "candidate": next((u for u in users if u.id == rec["candidateUserId"]), None),
            "founder": next((u for u in users if u.id == rec["founderUserId"]), None),
        }

    async def retry_allowed(self, rec: dict[str, Any]) -> bool:
        return (
            rec["status"] == "submitted"
            and rec["evaluationStatus"] == "failed"
            and rec.get("manualRetriesUsed", 0) < L["manualEvaluationRetries"]
            and consent_active(rec)
        )

    def execution_status(self) -> dict[str, Any]:
        return {"available": self.judge.available, "message": self.judge.unavailable_reason}

    def availability(self) -> dict[str, Any]:
        """GET /interviews/availability: whether interviews can be requested at all (the AI
        interviewer is configured), so the invite action can be disabled up front instead of
        failing with 503. Never consumes anything."""
        ok = self.ai.all_enabled()
        return {
            "interviewsAvailable": ok,
            "message": None if ok else INTERVIEWER_UNAVAILABLE_MESSAGE,
            "providers": self.ai.disclosed_providers(),
            "codeExecution": self.execution_status(),
            "refundsUnstartedInvitations": bool(
                getattr(self.c.settings.plan, "refund_unstarted_invites", False)
            ),
        }

    async def readiness(self, rec: dict[str, Any], candidate: Any) -> dict[str, Any]:
        prepared = await prepare_resume_for_interview(
            self.c.resumes, rec["candidateUserId"], [candidate.display_name]
        )
        health = await self._speech_health()
        sp = self.speech_services
        stt_ok = bool(sp.stt.configured and health and health["stt"]["ready"])
        tts_ok = bool(sp.tts.configured and health and health["tts"]["ready"])
        ai_ok = self.ai.all_enabled()
        if stt_ok:
            stt_msg = None
        elif not sp.stt.configured:
            stt_msg = "Voice answers are not set up on this server (the speech service is off). You will type your answers."
        elif health:
            stt_msg = "The speech-to-text model is not loaded on the speech service (check its log; the model downloads on first start). You can type your answers."
        else:
            stt_msg = "The speech service is not responding right now. You can still type your answers."
        if tts_ok:
            tts_msg = None
        elif not sp.tts.configured:
            tts_msg = "The server voice is not set up on this server."
        elif health:
            tts_msg = "The speech service has no voice loaded (PIPER_VOICE)."
        else:
            tts_msg = "The server voice is not responding right now."
        return {
            "resume": readiness_of(prepared),
            "questions": preparation_of(rec, prepared),
            "speechToText": {"available": stt_ok, "message": stt_msg},
            "textToSpeech": {"available": tts_ok, "message": tts_msg},
            "interviewer": {
                "available": ai_ok,
                "message": None if ai_ok else
                "The AI interviewer is not configured on this server, so the interview cannot start yet.",
                "providers": self.ai.disclosed_providers(),
            },
            "codeExecution": self.execution_status(),
            "approximateMinutes": int(js_round((L["conversationSeconds"] + L["codingSeconds"]) / 60)),
        }

    async def _speech_health(self) -> Any:
        now = time.monotonic()
        if self._health_cache and now - self._health_cache[0] < 30:
            return self._health_cache[1]
        try:
            value = await self.speech_services.health(AbortSignal.timeout(3_000))
        except Exception:  # noqa: BLE001
            value = None
        self._health_cache = (now, value)
        return value

    async def view(self, user: Any, rec: dict[str, Any], role: str, client_id: str | None) -> dict[str, Any]:
        # A live block hides assessment content from the founder even if the post-block hook
        # that stamps blockedAt has not run (yet).
        if role == "founder" and not rec.get("blockedAt") and await self._is_blocked(rec):
            rec = {**rec, "blockedAt": self.now()}
        parties = await self._parties(rec)
        readiness = (
            await self.readiness(rec, user)
            if role == "candidate" and rec["status"] in PRE_SUBMIT_STATUSES
            else None
        )
        profile = (
            await self.profiles.find_candidate(rec["candidateUserId"])
            if role == "candidate" and rec["status"] == "invited"
            else None
        )
        report = await self.reports.find_latest(rec["id"]) if rec.get("reportId") else None
        return to_session_view(
            rec, role,  # type: ignore[arg-type]
            parties=parties,
            now=self.now(),
            client_id=client_id,
            readiness=readiness,
            execution=self.execution_status(),
            current_profile_revision=profile.revision if profile else None,
            retry_allowed=await self.retry_allowed(rec),
            report_available=report is not None,
        )

    # --- Phase 7: invitations ----------------------------------------------------------------
    async def create(self, founder: Any, body: dict[str, str], rid: str) -> dict[str, Any]:
        """POST /interviews. Every validation and gate runs first; the interview request is
        charged against the founder's plan last, in the same transaction as the insert, so a
        rejected or failed invitation is never charged (402 SUBSCRIPTION_REQUIRED when the
        allowance is used up, and no invitation is created)."""
        existing_same = await self.store.find_by_id(rid)
        if existing_same is not None:
            if existing_same["founderUserId"] != founder.id:
                raise not_found()
            return await self.view(founder, await self.reconciled(existing_same), "founder", None)
        brief_id, candidate_id, batch_id = body["briefId"], body["candidateUserId"], body["batchId"]
        if candidate_id == founder.id:
            raise AppError("BAD_REQUEST", "You cannot invite yourself.")
        # Ownership first: another founder's brief must not reveal whether a pair exists.
        owned = await self.c.brief_store.find_by_id(brief_id)
        if owned is None or owned.founder_user_id != founder.id:
            raise not_found()
        if await self.store.find_by_pair(brief_id, candidate_id) is not None:
            raise AppError(
                "DUPLICATE_PAIR",
                "This candidate was already invited for this brief. Each pair gets one interview.",
            )
        now = self.now()
        sent = await self.store.count_invited_since(founder.id, now - timedelta(hours=24))
        if sent >= L["invitationsPerFounderPerDay"]:
            raise AppError("RATE_LIMITED", "You can send at most 20 interview invitations per day.",
                           headers={"Retry-After": "3600"})
        # MAT-08 boundary: fresh batch, listed and still-visible candidate, same revision, gates.
        resolved = await self.c.recommendations.resolve_for_invitation(
            founder, brief_id=brief_id, batch_id=batch_id, candidate_user_id=candidate_id
        )
        brief = await self.c.brief_store.find_by_id(brief_id)
        if brief is None or brief.status != "open":
            raise AppError("STALE_RECOMMENDATION", "The brief is no longer open.")
        # Never charge for an invitation the platform cannot run: without the AI interviewer
        # the candidate could neither accept nor prepare it (checked last among the gates, before
        # the charge, so every other validation keeps its own answer).
        if not self.ai.all_enabled():
            raise AppError("SERVICE_UNAVAILABLE", INTERVIEWER_UNAVAILABLE_MESSAGE)
        preview = await self.c.briefs.preview(brief, founder)
        record = {
            "id": rid,
            "rev": 0,
            "briefId": brief.id,
            "briefVersion": resolved.brief_version,
            "candidateUserId": candidate_id,
            "founderUserId": founder.id,
            "recommendationBatchId": batch_id,
            "status": "invited",
            "evaluationStatus": "none",
            "invitedAt": now,
            "expiresAt": now + _ms(L["invitationTtlMs"]),
            "briefPreview": preview.model_dump(by_alias=True, mode="json"),
            "briefFull": to_brief_data(brief).model_dump(by_alias=True, mode="json"),
            "briefAccessAt": None,
            "acceptedAt": None,
            "declinedAt": None,
            "declineReason": None,
            "cancelledAt": None,
            "cancellationReason": None,
            "cancellationNote": None,
            "consent": None,
            "consentRecordId": None,
            "profileSnapshot": None,
            "resumeRef": None,
            "resumeTextForAi": None,
            "resumeContext": None,
            "resumeInjectionSuspected": False,
            "startedAt": None,
            "conversationDeadline": None,
            "globalDeadline": None,
            "codingDeadline": None,
            "submittedAt": None,
            "turns": [],
            "generation": idle_generation(),
            "coding": None,
            "activeClientId": None,
            "lastHeartbeatAt": None,
            "manualRetriesUsed": 0,
            "reportId": None,
            "minimizedAt": None,
            "createdAt": now,
            "updatedAt": now,
        }
        outcome = await self._insert_charged(founder.id, record)
        if outcome == "duplicate_pair":
            raise AppError(
                "DUPLICATE_PAIR",
                "This candidate was already invited for this brief. Each pair gets one interview.",
            )
        stored = await self.store.find_by_id(rid)
        assert stored is not None
        return await self.view(founder, stored, "founder", None)

    async def _insert_charged(self, founder_id: str, record: dict[str, Any]) -> str:
        """Charges the interview request and stores the invitation atomically. Returns the store
        outcome ('created' | 'exists' | 'duplicate_pair'). Idempotent per interview id: a retry
        of the same invitation is never charged twice (one usage row per id), and anything that
        prevents storing the session gives the request back unless it had already been charged
        for this same interview."""
        billing = getattr(self.c, "billing", None)
        charged: dict[str, str | None] = {"source": None}

        async def write(tx) -> str:
            charged["source"] = None
            if billing is not None:
                charged["source"] = await billing.consume_interview_request(founder_id, record["id"], tx)
            return await self.store.insert(record, tx)

        try:
            outcome = await self.c.tx.run(write)
        except Exception as err:
            await self._release(charged["source"], record["id"])
            from pymongo.errors import DuplicateKeyError

            if not isinstance(err, DuplicateKeyError):
                raise
            # The insert lost inside the transaction: same id (a concurrent retry) or the pair.
            same = await self.store.find_by_id(record["id"])
            return "exists" if same is not None else "duplicate_pair"
        if outcome != "created":
            await self._release(charged["source"], record["id"])
        return outcome

    async def _release(self, source: str | None, interview_id: str) -> None:
        billing = getattr(self.c, "billing", None)
        if billing is None or source in (None, "already"):
            return
        if await self.store.find_by_id(interview_id) is not None:
            return  # stored after all (concurrent identical retry): the charge stands
        try:
            await billing.release_interview_request(interview_id)
        except Exception:  # noqa: BLE001
            log.warning("interview request release failed", interview=interview_id)

    async def list(self, user: Any, role: str, *, brief_id: str | None, status: str | None,
                   after: tuple[datetime, str] | None, limit: int) -> tuple[list[dict[str, Any]], tuple[datetime, str] | None]:
        filt: dict[str, Any] = {"founderUserId": user.id} if role == "founder" else {"candidateUserId": user.id}
        if brief_id:
            filt["briefId"] = brief_id
        if status:
            filt["status"] = status
        records = await self.store.list(filt, after, limit)
        page = records[:limit]
        reconciled = [await self.reconciled(r) for r in page]
        ids = list(dict.fromkeys(x for r in reconciled for x in (r["candidateUserId"], r["founderUserId"])))
        users = {u.id: u for u in await self.c.identity.find_users_by_ids(ids)}
        now = self.now()
        items = [
            to_summary(r, role, {"candidate": users.get(r["candidateUserId"]),  # type: ignore[arg-type]
                                 "founder": users.get(r["founderUserId"])}, now,
                       await self.retry_allowed(r))
            for r in reconciled
        ]
        last = page[-1] if page else None
        nxt = (last["invitedAt"], last["id"]) if len(records) > limit and last else None
        return items, nxt

    async def get(self, user: Any, rid: str, client_id: str | None) -> dict[str, Any]:
        rec, role = await self.access(user, rid)
        return await self.view(user, rec, role, client_id)

    async def _live_candidate(self, user: Any, rid: str) -> dict[str, Any]:
        """Candidate actions inside a live interview also re-check blocks (Phase 14 boundary)."""
        rec = await self._as_candidate(user, rid)
        await self._assert_not_blocked(rec)
        return rec

    async def _as_candidate(self, user: Any, rid: str) -> dict[str, Any]:
        rec, role = await self.access(user, rid)
        if role != "candidate":
            raise AppError("FORBIDDEN", "Only the invited candidate can do this.")
        return rec

    async def acknowledge_brief(self, user: Any, rid: str) -> dict[str, Any]:
        """Confidentiality acknowledgement (v3.0 Section 06) — releases the full brief."""
        await self._as_candidate(user, rid)

        def fn(r, now):
            if r.get("briefAccessAt"):
                return None
            if r["status"] != "invited":
                raise invalid("This invitation is no longer open.")
            return {**r, "briefAccessAt": now}
        rec = await self._mutate(rid, fn)
        await self.profiles.grant_consent(
            ConsentKey(user_id=user.id, purpose="brief_access", target_id=rec["briefId"]),
            VERSIONS["confidentialityNotice"], self.now(),
        )
        return await self.view(user, rec, "candidate", None)

    async def accept(self, user: Any, rid: str, body: dict[str, Any]) -> dict[str, Any]:
        pre = await self._as_candidate(user, rid)
        if pre["status"] == "accepted":
            return await self.view(user, pre, "candidate", None)
        if pre["status"] != "invited":
            raise invalid("This invitation can no longer be accepted.")
        await self._assert_not_blocked(pre)
        if not pre.get("briefAccessAt"):
            raise invalid("Read and acknowledge the full brief before accepting.")
        if body["briefVersion"] != pre["briefVersion"]:
            raise AppError("VERSION_CONFLICT", "The brief version does not match this invitation.")
        consent = body["consent"]
        if consent["policyVersion"] != INTERVIEW_CONSENT_POLICY_VERSION:
            raise AppError("VALIDATION_FAILED", "Review the current consent notice.",
                           field_errors={"consent.policyVersion": ["Outdated consent notice."]})
        missing = missing_interview_consents(consent["items"])
        if missing:
            raise AppError("VALIDATION_FAILED", "Required consents are missing.", field_errors={
                f"consent.items.{m}": ["Required to take the interview."] for m in missing
            })
        if not self.ai.all_enabled():
            raise AppError("SERVICE_UNAVAILABLE", "The AI interviewer is not configured on this server yet.")
        brief = await self.c.brief_store.find_by_id(pre["briefId"])
        if brief is None or brief.status != "open" or brief.version != pre["briefVersion"]:
            raise invalid("The brief closed or changed; this invitation can no longer be accepted.")
        profile = await self.profiles.find_candidate(user.id)
        if profile is None or profile.revision != body["profileRevision"]:
            raise AppError("VERSION_CONFLICT",
                           "Your profile changed. Review the profile you will share and accept again.")
        candidate = to_match_candidate(VisibleCandidate(user=user, profile=profile))
        if candidate is None or not evaluate_candidate(prepare_brief(to_match_brief(brief)), candidate).passed:
            raise AppError(
                "GATE_CHANGED",
                "Your profile no longer meets a mandatory requirement of this brief. Update your profile or decline.",
            )
        providers = self.ai.disclosed_providers()

        def fn(r, now):
            if r["status"] == "accepted":
                return None
            if r["status"] != "invited":
                raise invalid("This invitation can no longer be accepted.")
            return {
                **r,
                "status": "accepted",
                "acceptedAt": now,
                "consent": {
                    "policyVersion": INTERVIEW_CONSENT_POLICY_VERSION,
                    "items": dict(consent["items"]),
                    "grantedAt": iso(now),
                    "disclosedProviders": providers,
                    "withdrawnAt": None,
                },
                "consentRecordId": f"{user.id}:assessment:{r['id']}",
                "profileSnapshot": {
                    "revision": profile.revision,
                    "headline": profile.headline,
                    "skills": [{"skillId": s.skill_id, "level": s.level} for s in profile.skills],
                    "projects": [
                        {"title": p.title, "description": p.description, "skillTags": list(p.skill_tags)}
                        for p in profile.projects
                    ],
                    "availableHoursPerWeek": profile.available_hours_per_week,
                    "commitmentMonths": profile.commitment_months,
                },
            }
        rec, changed = await self._mutate_changed(rid, fn)
        await self.profiles.grant_consent(
            ConsentKey(user_id=user.id, purpose="assessment", target_id=rec["id"]),
            INTERVIEW_CONSENT_POLICY_VERSION, self.now(),
        )
        if changed:
            await self._audit(user.id, "interview.accepted", rec["id"], {
                "briefId": rec["briefId"],
                "briefVersion": rec["briefVersion"],
                "policyVersion": INTERVIEW_CONSENT_POLICY_VERSION,
                "speechTranscription": bool(consent["items"].get("speech_transcription")),
            })
        # Start preparing the questions right away when the resume is ready (best-effort: the
        # readiness screen can always start or retry it).
        try:
            prepared = await self._begin_preparation(user, rec["id"])
        except Exception:  # noqa: BLE001
            prepared = rec
        return await self.view(user, prepared, "candidate", None)

    # --- Preparation: resume context and question plan before start --------------------------
    async def prepare(self, user: Any, rid: str) -> dict[str, Any]:
        """POST /interviews/{id}/prepare — idempotent. Starts preparing the question plan from
        the current resume unless a plan for that resume already exists or one is running."""
        pre = await self._as_candidate(user, rid)
        if pre["status"] != "accepted":
            if pre["status"] in LIVE_STATUSES:
                return await self.view(user, pre, "candidate", None)
            raise invalid("Accept the invitation before preparing the interview.")
        await self._assert_not_blocked(pre)
        if not self.ai.all_enabled():
            raise AppError("SERVICE_UNAVAILABLE",
                           "The AI interviewer is not configured on this server, so questions cannot be prepared.")
        if not await self.consent_still_active(pre):
            raise invalid("Interview consent is no longer active.")
        rec = await self._begin_preparation(user, rid)
        return await self.view(user, rec, "candidate", None)

    async def _begin_preparation(self, user: Any, rid: str) -> dict[str, Any]:
        prepared = await prepare_resume_for_interview(self.c.resumes, user.id, [user.display_name])
        if not prepared["ready"]:
            r = readiness_of(prepared)
            raise AppError("RESUME_REQUIRED", "Resume required." if r["ready"] else r["message"])
        if not self.ai.all_enabled():
            return await self.load(rid)

        def fn(r, now):
            if r["status"] != "accepted":
                return None
            if r["generation"]["status"] == "running":
                return None
            if r.get("questionPlan") and same_resume(r.get("resumeRef"), prepared["ref"]):
                return None
            # Bound AI cost after repeated failures, but never lock the candidate out for good.
            failures = r["generation"].get("failures", 0)
            if failures >= MAX_PREPARATION_FAILURES:
                failed_at = r["generation"].get("failedAt")
                last = parse_iso(failed_at) if failed_at else None
                if last is not None and now - last < PREPARATION_COOLDOWN:
                    raise AppError(
                        "RATE_LIMITED",
                        "Preparing the questions failed several times. Try again in about an hour.",
                        headers={"Retry-After": "3600"},
                    )
                failures = 0
            return start_generation(
                {
                    **r,
                    "generation": {**r["generation"], "failures": failures},
                    "resumeRef": prepared["ref"],
                    "resumeTextForAi": prepared["text"],
                    "resumeInjectionSuspected": prepared["injectionSuspected"],
                    "resumeContext": None,
                    "questionPlan": None,
                    "preparedAt": None,
                },
                "preparation", now, self.generation_lease_ms(),
            )
        return await self._mutate(rid, fn)

    async def _preparation_problem(self, rid: str, token: str) -> str | None:
        """None when the preparation still owns the record, consent is active and the resume is
        unchanged; otherwise the failure code."""
        cur = await self.store.find_by_id(rid)
        if cur is None or cur["status"] != "accepted" or cur["generation"].get("token") != token:
            return "superseded"
        if not await self.consent_still_active(cur):
            return "consent_missing"
        candidate = await self.c.identity.find_user_by_id(cur["candidateUserId"])
        prepared = await prepare_resume_for_interview(
            self.c.resumes, cur["candidateUserId"], [candidate.display_name] if candidate else []
        )
        return None if prepared["ready"] and same_resume(cur.get("resumeRef"), prepared["ref"]) else "resume_missing"

    def _resume_context_input(self, resume_text: str) -> dict[str, Any]:
        return {
            "contractVersion": INTERVIEW_CONTRACT_VERSION,
            "roleKey": ROLE_KEY,
            "language": "en",
            "resumeText": resume_text,
            "truncated": False,
        }

    @staticmethod
    def _role(rec: dict[str, Any]) -> dict[str, Any]:
        return {
            "requiredSkills": [
                {"skillId": s["skillId"], "level": s["level"], "importance": s["importance"]}
                for s in rec["briefFull"]["requiredSkills"]
            ]
        }

    async def _run_preparation(self, rid: str, token: str) -> None:
        rec = await self.store.find_by_id(rid)
        if rec is None or rec["generation"].get("token") != token or rec["status"] != "accepted":
            return
        proof = self._proof_of(rec)
        if proof is None or not await self.consent_still_active(rec):
            return await self._fail_generation(rid, token, "consent_missing")
        resume_text = rec.get("resumeTextForAi")
        if not resume_text:
            return await self._fail_generation(rid, token, "resume_missing")
        common = self._common(proof)
        ctx_res = await invoke_capability(
            self.ai, "resume_context", self._resume_context_input(resume_text),
            output_schema=resume_context_schema, **common,
        )
        if not ctx_res.ok:
            return await self._fail_generation(rid, token, ctx_res.error.code)
        # Consent withdrawn, interview cancelled or resume replaced/deleted meanwhile: stop before
        # sending anything else to the provider.
        problem = await self._preparation_problem(rid, token)
        if problem:
            return await self._fail_generation(rid, token, problem)
        resume_context = filter_resume_context(ctx_res.value, resume_text)
        required = rec["briefFull"]["requiredSkills"]
        inp = {
            "contractVersion": INTERVIEW_CONTRACT_VERSION,
            "roleKey": ROLE_KEY,
            "language": "en",
            "role": self._role(rec),
            "candidate": {"skills": (rec.get("profileSnapshot") or {}).get("skills") or [],
                          "resumeContext": resume_context},
            # Every required skill is assigned to at least one slot by the server.
            "slots": question_plan_slots(required),
        }
        plan_res = await invoke_capability(
            self.ai, "question_plan", inp, output_schema=question_plan_output_schema,
            validate=lambda v: check_question_plan(v, inp, resume_text), **common,
        )
        if not plan_res.ok:
            return await self._fail_generation(rid, token, plan_res.error.code)
        late = await self._preparation_problem(rid, token)
        if late:
            return await self._fail_generation(rid, token, late)
        generated_by = {
            "provider": plan_res.meta.provider_id,
            "model": plan_res.meta.model,
            "promptVersion": plan_res.meta.prompt_version,
        }
        # Each question targets (at least) its slot's assigned skills, whatever the model put
        # in targetSkills, so every required skill of the brief is targeted by the plan.
        questions = repair_plan_targets(plan_res.value["questions"], inp["slots"])
        missing = uncovered_required_skills(questions, required)
        if missing:  # cannot happen with the assignment above; never silently accept it
            log.error("question plan leaves required skills untargeted", interview=rid,
                      missing=len(missing))
            return await self._fail_generation(rid, token, "invalid_output")
        plan = [{**q, "generatedBy": dict(generated_by)} for q in questions]
        await self._commit_if_token(rid, token, lambda r, at: {
            **r,
            "resumeContext": resume_context,
            "questionPlan": plan,
            "preparedAt": at,
            "generation": idle_generation(),
        })

    async def decline(self, user: Any, rid: str, reason: str) -> dict[str, Any]:
        await self._as_candidate(user, rid)

        def fn(r, now):
            if r["status"] == "declined":
                return None
            if r["status"] != "invited":
                raise invalid("Only an open invitation can be declined.")
            return {**r, "status": "declined", "declinedAt": now, "declineReason": reason or None}
        rec, changed = await self._mutate_changed(rid, fn)
        if changed:
            # Never the reason text: only whether one was given.
            await self._audit(user.id, "interview.declined", rec["id"], {"reasonGiven": bool(reason)})
        return await self.view(user, rec, "candidate", None)

    async def cancel(self, user: Any, rid: str, note: str) -> dict[str, Any]:
        _, role = await self.access(user, rid)
        reason = "founder_cancelled" if role == "founder" else "candidate_cancelled"

        before: dict[str, str] = {}

        def fn(r, now):
            if r["status"] == "cancelled":
                return None
            if r["status"] not in PRE_SUBMIT_STATUSES:
                raise invalid("This interview can no longer be cancelled.")
            if role == "candidate" and r["status"] == "invited":
                raise invalid("Decline the invitation instead.")
            before["status"] = r["status"]
            return self._cancelled(r, reason, note, now)
        rec, changed = await self._mutate_changed(rid, fn)
        if changed:
            await self._audit(user.id, "interview.cancelled", rec["id"], {
                "reason": reason, "fromStatus": before.get("status"), "byRole": role,
            })
        return await self.view(user, rec, role, None)

    @staticmethod
    def _cancelled(r: dict[str, Any], reason: str, note: str | None, now: datetime) -> dict[str, Any]:
        return {
            **r,
            "status": "cancelled",
            "cancelledAt": now,
            "cancellationReason": reason,
            "cancellationNote": note or None,
            "activeClientId": None,
            "generation": idle_generation(),
        }

    async def on_brief_closed(self, brief_id: str) -> int:
        """v3.0: closing a brief cancels its invited/accepted/in-progress interviews."""
        n = 0
        for r in await self.store.find_pre_submit_for_brief(brief_id):
            before: dict[str, str] = {}

            def fn(cur, now, before=before):
                if cur["status"] not in PRE_SUBMIT_STATUSES:
                    return None
                before["status"] = cur["status"]
                return self._cancelled(cur, "brief_closed", None, now)
            _, changed = await self._mutate_changed(r["id"], fn)
            if changed:
                await self._system_cancelled(r["id"], "brief_closed", before.get("status"))
            n += 1
        return n

    async def _system_cancelled(self, rid: str, reason: str, from_status: str | None) -> None:
        await self._audit(None, "interview.cancelled", rid, {
            "reason": reason, "fromStatus": from_status, "byRole": "system",
        })

    async def withdraw_consent(self, user: Any, rid: str) -> dict[str, Any]:
        """Withdraw assessment consent. Before submission the interview is cancelled; afterwards
        the founder immediately loses access to answers and report, pending AI jobs are
        cancelled, and the candidate keeps their own access until retention removes it."""
        await self._as_candidate(user, rid)
        before: dict[str, Any] = {}

        def fn(r, now):
            if not r.get("consent") or r["consent"].get("withdrawnAt"):
                return None
            before["status"] = r["status"]
            before["evaluationStopped"] = False
            consent = {**r["consent"], "withdrawnAt": iso(now)}
            if r["status"] in ("accepted", "in_progress", "coding"):
                return {**self._cancelled(r, "consent_withdrawn", None, now), "consent": consent}
            # After submission, an unfinished evaluation stops for good: it must not look "in
            # progress" forever (the worker cancels the job; retries require active consent).
            stopped = (
                {"evaluationStatus": "failed"}
                if r["status"] == "submitted" and r["evaluationStatus"] != "succeeded" else {}
            )
            before["evaluationStopped"] = bool(stopped)
            return {**r, "consent": consent, "generation": idle_generation(), **stopped}
        rec, changed = await self._mutate_changed(rid, fn)
        await self.profiles.withdraw_consent(
            ConsentKey(user_id=user.id, purpose="assessment", target_id=rec["id"]), self.now()
        )
        await self.jobs.cancel(rec["id"], self.now())
        if changed:
            # Privacy- and dispute-relevant: the founder loses access from now on.
            await self._audit(user.id, "interview.consent_withdrawn", rec["id"], {
                "fromStatus": before.get("status"),
                "interviewCancelled": rec["status"] == "cancelled",
                "evaluationStopped": bool(before.get("evaluationStopped")),
            }, level="warning")
        return await self.view(user, rec, "candidate", None)

    # --- Phase 7: start, reconnect -----------------------------------------------------------
    async def start(self, user: Any, rid: str, client_id: str) -> dict[str, Any]:
        pre = await self._as_candidate(user, rid)
        if pre["status"] in LIVE_STATUSES:
            return await self.attach(user, rid, client_id)
        if pre["status"] != "accepted":
            raise invalid("Accept the invitation before starting.")
        await self._assert_not_blocked(pre)
        brief = await self.c.brief_store.find_by_id(pre["briefId"])
        if brief is None or brief.status != "open":
            raise invalid("The brief has closed; this interview cannot start.")
        if not self.ai.all_enabled():
            raise AppError("SERVICE_UNAVAILABLE",
                           "The AI interviewer is not configured on this server, so the interview cannot start.")
        if not await self.consent_still_active(pre):
            raise invalid("Interview consent is no longer active.")
        prepared = await prepare_resume_for_interview(self.c.resumes, user.id, [user.display_name])
        if not prepared["ready"]:
            r = readiness_of(prepared)
            raise AppError("RESUME_REQUIRED", "Resume required." if r["ready"] else r["message"])

        def fn(r, now):
            if r["status"] in LIVE_STATUSES:
                return {**r, "activeClientId": client_id, "lastHeartbeatAt": now}
            if r["status"] != "accepted":
                raise invalid("Accept the invitation before starting.")
            if preparation_of(r, prepared)["status"] != "ready":
                raise AppError(
                    "PREPARATION_REQUIRED",
                    "Your interview questions are not ready yet. Wait until they are prepared from your resume.",
                )
            intro = {
                "index": 0,
                "kind": "intro",
                "questionType": None,
                "topic": None,
                "intent": None,
                "difficulty": None,
                "prompt": INTERVIEW_INTRO_TEXT,
                "parentIndex": None,
                "resumeEvidence": None,
                "targetSkills": [],
                "expectedConcepts": [],
                "askedAt": iso(now),
                "steeringSignal": None,
                "generatedBy": None,
                "draft": None,
                "answer": None,
            }
            return start_generation(
                {
                    **r,
                    "status": "in_progress",
                    "startedAt": now,
                    "conversationDeadline": now + timedelta(seconds=L["conversationSeconds"]),
                    "globalDeadline": now + timedelta(seconds=L["globalSeconds"]),
                    "generation": idle_generation(),
                    "turns": [intro],
                    "activeClientId": client_id,
                    "lastHeartbeatAt": now,
                },
                "question", now, self.generation_lease_ms(),
            )
        started = {"v": False}

        def starting(r, now):
            started["v"] = r["status"] == "accepted"
            return fn(r, now)
        rec = await self._mutate(rid, starting)
        if started["v"]:
            await self._audit(user.id, "interview.started", rec["id"], {
                "plannedQuestions": len(rec.get("questionPlan") or []),
                "resumeVersion": (rec.get("resumeRef") or {}).get("resumeVersion"),
            })
        return await self.view(user, rec, "candidate", client_id)

    async def attach(self, user: Any, rid: str, client_id: str) -> dict[str, Any]:
        """Reconnect or take over from another window: the newest client becomes the active one."""
        await self._as_candidate(user, rid)

        def fn(r, now):
            if r["status"] not in LIVE_STATUSES:
                raise invalid("This interview is not in progress.")
            return {**r, "activeClientId": client_id, "lastHeartbeatAt": now}
        rec = await self._mutate(rid, fn)
        return await self.view(user, rec, "candidate", client_id)

    async def heartbeat(self, user: Any, rid: str, client_id: str) -> dict[str, Any]:
        rec = await self._as_candidate(user, rid)
        live = rec["status"] in LIVE_STATUSES
        if not live or rec.get("activeClientId") != client_id:
            return {"serverNow": iso(self.now()), "activeElsewhere": live}
        await self._mutate(rid, lambda r, now: {**r, "lastHeartbeatAt": now}
                           if r.get("activeClientId") == client_id else None)
        return {"serverNow": iso(self.now()), "activeElsewhere": False}

    async def retry_generation(self, user: Any, rid: str, client_id: str | None) -> dict[str, Any]:
        """Retry preparing the next question after a failure (or an interrupted generation)."""
        await self._live_candidate(user, rid)

        def fn(r, now):
            self._require_live_client(r, client_id)
            if r["status"] != "in_progress":
                return None
            if r["generation"]["status"] == "running":
                return None
            last = r["turns"][-1] if r["turns"] else None
            if last and last["kind"] == "question" and not last.get("answer"):
                return None  # a question is open
            return start_generation(r, "question", now, self.generation_lease_ms())
        rec = await self._mutate(rid, fn)
        return await self.view(user, rec, "candidate", client_id)

    # --- Phase 8: conversation ---------------------------------------------------------------
    @staticmethod
    def _redact_answer(names: list[str]) -> Callable[[str], str]:
        return lambda text: redact_for_ai(text, known_names=names)["text"]

    async def _run_question_generation(self, rid: str, token: str) -> None:
        rec = await self.store.find_by_id(rid)
        if rec is None or rec["generation"].get("token") != token or rec["status"] != "in_progress":
            return
        proof = self._proof_of(rec)
        if proof is None or not await self.consent_still_active(rec):
            return await self._fail_generation(rid, token, "consent_missing")
        candidate = await self.c.identity.find_user_by_id(rec["candidateUserId"])
        names = [candidate.display_name] if candidate else []
        common = self._common(proof)
        resume_text = rec.get("resumeTextForAi") or ""
        if not rec.get("resumeContext"):
            res = await invoke_capability(
                self.ai, "resume_context", self._resume_context_input(resume_text),
                output_schema=resume_context_schema, **common,
            )
            if not res.ok:
                return await self._fail_generation(rid, token, res.error.code)
            context = filter_resume_context(res.value, resume_text)
            saved = await self._commit_if_token(rid, token, lambda r, _at: {**r, "resumeContext": context})
            if saved is None:
                return
            rec = saved
        now = self.now()
        deadline = rec["conversationDeadline"]
        if conversation_must_end(rec["turns"], now, deadline):
            await self._commit_if_token(rid, token, self._enter_coding)
            return
        last_answered = next((t for t in reversed(question_turns(rec["turns"])) if t.get("answer")), None)
        # The prepared question for the next topic (absent on interviews prepared before plans).
        plan = rec.get("questionPlan") or []
        # Skills the next new topic must assess (server-assigned, see policy.new_topic_skills).
        topic_skills = new_topic_skills(rec["turns"], plan, rec["briefFull"]["requiredSkills"])
        policy = {**compute_turn_policy(rec["turns"], now, deadline),
                  "newTopicTargetSkills": topic_skills}
        opened = opened_topics(rec["turns"])
        candidate_planned = plan[opened] if opened < len(plan) else None
        # Used only if it still fits: expected type, topic not covered, not a repeat of anything
        # already asked (otherwise the live interviewer writes the next topic question).
        planned = (
            candidate_planned
            if candidate_planned is not None
            and candidate_planned["type"] == policy["newTopicType"]
            and not any(
                normalize_for_quote(t) == normalize_for_quote(candidate_planned["topic"])
                for t in policy["coveredTopics"]
            )
            and not any(
                prompt_similarity(t["prompt"], candidate_planned["prompt"]) >= REPEAT_SIMILARITY_THRESHOLD
                for t in rec["turns"]
            )
            else None
        )
        # A new topic is required (first question, after a skip, or follow-ups exhausted): ask
        # the prepared question straight away — no model call between answer and question.
        if planned is not None and policy["mustChangeTopic"]:
            await self._commit_if_token(
                rid, token, lambda r, at: self._ask_planned(r, planned, at, None, topic_skills))
            return
        inp = {
            "contractVersion": INTERVIEW_CONTRACT_VERSION,
            "roleKey": ROLE_KEY,
            "language": "en",
            "role": self._role(rec),
            "candidate": {
                "skills": (rec.get("profileSnapshot") or {}).get("skills") or [],
                "resumeContext": rec["resumeContext"],
            },
            "history": history_for_prompt(rec["turns"], self._redact_answer(names)),
            "lastAnswerIndex": last_answered["index"] if last_answered else None,
            "policy": policy,
            "plannedNext": {"type": planned["type"], "topic": planned["topic"], "prompt": planned["prompt"]}
            if planned is not None else None,
        }

        # When a prepared question exists, a new-topic output is replaced by it, so only the
        # follow-up / end parts of the output need to pass the policy check.
        def opens_planned(v: dict[str, Any]) -> bool:
            return (
                planned is not None and v["decision"] == "ask" and v.get("question") is not None
                and v["question"].get("followsUp") is None
            )

        res = await invoke_capability(
            self.ai, "interview_turn", inp, output_schema=interview_turn_output_schema,
            validate=lambda v: None if opens_planned(v) else check_turn_policy(v, inp, resume_text),
            **common,
        )
        if not res.ok:
            return await self._fail_generation(rid, token, res.error.code)
        if not await self.consent_still_active(rec):
            return await self._fail_generation(rid, token, "consent_missing")
        out = res.value
        if out["decision"] == "end" or not out.get("question"):
            await self._commit_if_token(rid, token, self._enter_coding)
            return
        if planned is not None and out["question"].get("followsUp") is None:
            signal = out["assessment"]["signal"] if last_answered else None
            steering = {"index": last_answered["index"], "signal": signal} if last_answered else None
            await self._commit_if_token(
                rid, token, lambda r, at: self._ask_planned(r, planned, at, steering, topic_skills))
            return
        q = out["question"]
        meta = res.meta
        # A new topic written live assesses the skills assigned to it (model additions kept);
        # a follow-up keeps its own targets and otherwise inherits its thread's.
        q_skills = merge_skills(topic_skills, q["targetSkills"]) if q["followsUp"] is None \
            else list(q["targetSkills"])

        def apply(r, at):
            turns = [
                {**t, "steeringSignal": out["assessment"]["signal"]}
                if last_answered and t["index"] == last_answered["index"] else t
                for t in r["turns"]
            ]
            turns.append({
                "index": len(turns),
                "kind": "question",
                "questionType": q["type"],
                "topic": q["topic"],
                "intent": q["intent"],
                "difficulty": q["difficulty"],
                "prompt": q["prompt"],
                "parentIndex": q["followsUp"],
                "resumeEvidence": q["resumeEvidence"],
                "targetSkills": q_skills,
                "expectedConcepts": q["expectedConcepts"],
                "askedAt": iso(at),
                "steeringSignal": None,
                "generatedBy": {"provider": meta.provider_id, "model": meta.model,
                                "promptVersion": meta.prompt_version},
                "draft": None,
                "answer": None,
            })
            return {**r, "turns": turns, "generation": idle_generation()}
        await self._commit_if_token(rid, token, apply)

    @staticmethod
    def _ask_planned(r: dict[str, Any], planned: dict[str, Any], at: datetime,
                     steering: dict[str, Any] | None,
                     skills: list[str] | None = None) -> dict[str, Any]:
        """Appends a prepared topic question as the next turn (targeting ``skills``: the slot's
        assigned skills, also for plans prepared before skills were assigned)."""
        turns = [
            {**t, "steeringSignal": steering["signal"]}
            if steering and t["index"] == steering["index"] else t
            for t in r["turns"]
        ]
        turns.append({
            "index": len(turns),
            "kind": "question",
            "questionType": planned["type"],
            "topic": planned["topic"],
            "intent": "new_topic",
            "difficulty": planned["difficulty"],
            "prompt": planned["prompt"],
            "parentIndex": None,
            "resumeEvidence": planned.get("resumeEvidence"),
            "targetSkills": merge_skills(skills or [], planned.get("targetSkills") or []),
            "expectedConcepts": planned.get("expectedConcepts") or [],
            "askedAt": iso(at),
            "steeringSignal": None,
            "generatedBy": dict(planned["generatedBy"]),
            "draft": None,
            "answer": None,
        })
        return {**r, "turns": turns, "generation": idle_generation()}

    def _enter_coding(self, r: dict[str, Any], now: datetime) -> dict[str, Any]:
        turns = skip_open_question(r["turns"], "manual_skip", now)
        return start_generation(
            {**r, "turns": turns, "status": "coding", "coding": None, "codingDeadline": None},
            "coding_setup", now, self.generation_lease_ms(),
        )

    async def _fail_generation(self, rid: str, token: str, code: str) -> None:
        await self._commit_if_token(rid, token, lambda r, _at: {
            **r,
            "generation": {
                **r["generation"],
                "status": "failed",
                "token": None,
                "leaseUntil": None,
                "failures": r["generation"].get("failures", 0) + 1,
                "lastErrorCode": code,
                "failedAt": iso(self.now()),
            },
        })

    async def _commit_if_token(self, rid: str, token: str,
                               fn: Callable[[dict[str, Any], datetime], dict[str, Any]]) -> dict[str, Any] | None:
        applied = {"v": False}

        def guarded(r, now):
            applied["v"] = False
            g = r["generation"]
            if g.get("token") != token or g["status"] != "running":
                return None
            applied["v"] = True
            return fn(r, now)
        try:
            saved = await self._mutate(rid, guarded)
            return saved if applied["v"] else None
        except AppError:
            return None

    async def _run_coding_setup(self, rid: str, token: str) -> None:
        rec = await self.store.find_by_id(rid)
        if rec is None or rec["generation"].get("token") != token or rec["status"] != "coding":
            return
        proof = self._proof_of(rec)
        role_skills = [s["skillId"] for s in rec["briefFull"]["requiredSkills"]]
        coding: dict[str, Any] | None = None
        if proof is not None and await self.consent_still_active(rec):
            inp = {
                "contractVersion": INTERVIEW_CONTRACT_VERSION,
                "roleKey": ROLE_KEY,
                "language": "en",
                "roleSkills": role_skills,
                "candidateSkills": (rec.get("profileSnapshot") or {}).get("skills") or [],
                "conversation": [
                    {"questionType": t["questionType"], "topic": t["topic"],
                     "signal": t.get("steeringSignal") or "not_applicable"}
                    for t in question_turns(rec["turns"])
                    if t.get("questionType") and t.get("topic")
                ],
                "tasks": [
                    {"id": t.id, "title": t.title, "kind": t.kind, "skills": list(t.skills),
                     "difficulty": t.difficulty}
                    for t in CODING_TASKS
                ],
            }
            kwargs: dict[str, Any] = {}
            if self._sleep is not None:
                kwargs["sleep"] = self._sleep
            res = await invoke_capability(
                self.ai, "coding_task_selection", inp,
                timeout_ms=min(10_000, self.c.ai_call.timeout_ms), logger=log, consent=proof,
                output_schema=coding_task_selection_schema,
                validate=lambda v: check_task_selection(v, inp), **kwargs,
            )
            if res.ok:
                task = find_task(res.value["taskId"])
                assert task is not None
                coding = coding_record_for(rec, task.id, task.version, self.now(), {
                    "method": "ai",
                    "reason": res.value["reason"],
                    "provider": res.meta.provider_id,
                    "model": res.meta.model,
                })

        def apply(r, now):
            c = {**coding, "startedAt": iso(now)} if coding else rule_based_coding(r, now)
            return {**r, "coding": c, "codingDeadline": parse_iso(c["deadline"]),
                    "generation": idle_generation()}
        await self._commit_if_token(rid, token, apply)

    @staticmethod
    def _open_question(r: dict[str, Any], turn_index: int) -> dict[str, Any]:
        if r["status"] != "in_progress":
            raise AppError("QUESTION_CLOSED", "The conversation stage has ended.")
        turns = r["turns"]
        turn = next((t for t in turns if t["index"] == turn_index), None)
        last = turns[-1] if turns else None
        if turn is None or turn["kind"] != "question" or turn is not last or turn.get("answer"):
            raise AppError("QUESTION_CLOSED", "This question is closed. Reload to see the current question.")
        return turn

    async def transcribe(self, user: Any, rid: str, turn_index: int, client_id: str | None,
                         audio: bytes, content_type: str) -> dict[str, Any]:
        pre = await self._live_candidate(user, rid)
        self._require_live_client(pre, client_id)
        self._open_question(pre, turn_index)
        if not ((pre.get("consent") or {}).get("items") or {}).get("speech_transcription"):
            raise invalid("Voice answers were not enabled for this interview; type your answer instead.")
        if not is_supported_audio_type(content_type):
            raise AppError("VALIDATION_FAILED", "Unsupported audio format.",
                           field_errors={"audio": ["Unsupported audio format."]})
        if len(audio) == 0:
            raise AppError("VALIDATION_FAILED", "The recording was empty.",
                           field_errors={"audio": ["The recording was empty."]})
        # Every attempt that gets past request validation counts toward the per-question limit,
        # reserved BEFORE any processing so parallel uploads cannot exceed it; only speech
        # services that are not configured, or (once per question) unreachable, give the attempt
        # back (audit gap M16).
        reserved = await self._reserve_recording(rid, turn_index, client_id)
        ctype = base_content_type(content_type)
        too_long = (f"Answers can be at most {js_number_to_string(L['audioMaxSeconds'] / 60)} "
                    "minutes long.")
        # Never send audio whose decoded length cannot be bounded, or exceeds the limit, to the
        # speech service (decompression bombs): checked from the container framing alone.
        probe = await asyncio.to_thread(probe_audio, audio, ctype, L["audioMaxSeconds"] + 5)
        if not probe.ok:
            log.warning("recording refused before transcription", interview=rid, turn=turn_index,
                        reason=probe.reason, contentType=ctype, bytes=len(audio),
                        durationBound=probe.duration_bound, attempts=reserved)
            raise AppError(
                "VALIDATION_FAILED",
                too_long if probe.reason == "too_long"
                else "This recording could not be processed. Record again or type your answer.",
                field_errors={"audio": [too_long if probe.reason == "too_long"
                                        else "Unreadable or unsupported recording."]},
            )
        try:
            raw = await self.speech_services.stt.transcribe(
                audio, ctype, AbortSignal.timeout(120_000)
            )
        except Exception as err:  # noqa: BLE001
            code = err.code if isinstance(err, SpeechError) else "unavailable"
            log.warning("transcription failed", interview=rid, code=code, attempts=reserved)
            if code in ("unavailable", "disabled"):
                # The service did not process this recording: the attempt is given back. An
                # "unavailable" result cannot tell a refused connection from a service that
                # crashed or reset the connection while decoding THIS upload, so it is given
                # back only once per question: a recording that crashes the service cannot be
                # retried without limit.
                await self._release_recording(rid, turn_index, once=code == "unavailable")
            raise AppError(
                "VALIDATION_FAILED" if code == "rejected" else "SERVICE_UNAVAILABLE",
                "This recording could not be processed. Record again or type your answer."
                if code == "rejected"
                else "Transcription is unavailable right now. Try again or type your answer.",
            ) from None
        if raw["durationSec"] > L["audioMaxSeconds"] + 5:
            raise AppError("VALIDATION_FAILED", too_long)
        analysed = analyse_transcript(raw)

        def fn(r, now):
            self._require_live_client(r, client_id)
            t = self._open_question(r, turn_index)
            recordings = max(recordings_used(t), reserved)
            text = analysed["text"][: L["answerMaxChars"]]
            return {
                **r,
                "turns": [
                    {
                        **x,
                        "draft": {
                            "text": text,
                            "original": text,
                            "segments": analysed["segments"],
                            "confidence": analysed["confidence"],
                            "noSpeech": analysed["noSpeech"],
                            "durationSec": analysed["durationSec"],
                            "uncertainSegments": analysed["uncertainSegments"],
                            "recordingsUsed": recordings,
                            "model": raw["model"],
                            "createdAt": iso(now),
                        },
                        "recordingAttempts": recordings,
                    }
                    if x["index"] == turn_index else x
                    for x in r["turns"]
                ],
            }
        rec = await self._mutate(rid, fn)
        return await self.view(user, rec, "candidate", client_id)

    async def _reserve_recording(self, rid: str, turn_index: int, client_id: str | None) -> int:
        """Counts one recording attempt for the open question (409 once the limit is used up);
        returns the attempts used including this one."""
        used: dict[str, int] = {}

        def fn(r, _now):
            self._require_live_client(r, client_id)
            t = self._open_question(r, turn_index)
            n = recordings_used(t)
            if n >= L["maxRecordingsPerTurn"]:
                raise invalid(
                    f"You can record at most {L['maxRecordingsPerTurn']} times per question. "
                    "Edit or type the transcript instead."
                )
            used["n"] = n + 1
            return {**r, "turns": [{**x, "recordingAttempts": n + 1} if x["index"] == turn_index
                                   else x for x in r["turns"]]}
        await self._mutate(rid, fn)
        return used["n"]

    async def _release_recording(self, rid: str, turn_index: int, *, once: bool = False) -> None:
        """Gives one reserved recording attempt back. ``once``: at most one such give-back per
        question (``turns[].recordingReleases``, never shown to anyone)."""
        def fn(r, _now):
            if r["status"] != "in_progress":
                return None
            t = next((x for x in r["turns"] if x["index"] == turn_index), None)
            if t is None or t.get("answer") or not t.get("recordingAttempts"):
                return None
            releases = int(t.get("recordingReleases") or 0)
            if once and releases >= 1:
                return None
            draft_used = (t.get("draft") or {}).get("recordingsUsed", 0)
            n = max(draft_used, t["recordingAttempts"] - 1)
            changed = {"recordingAttempts": n, **({"recordingReleases": releases + 1} if once else {})}
            return {**r, "turns": [{**x, **changed} if x["index"] == turn_index
                                   else x for x in r["turns"]]}
        try:
            await self._mutate(rid, fn)
        except AppError:
            pass

    async def submit_answer(self, user: Any, rid: str, turn_index: int, client_id: str | None,
                            body: dict[str, Any]) -> dict[str, Any]:
        await self._live_candidate(user, rid)

        def fn(r, now):
            self._require_live_client(r, client_id)
            turn = self._open_question(r, turn_index)
            draft = turn.get("draft")
            if body.get("skip"):
                answer = {
                    "text": "",
                    "inputMode": body["inputMode"],
                    "transcriptOriginal": draft["original"] if draft else None,
                    "transcriptConfidence": draft["confidence"] if draft else None,
                    "uncertainSegments": 0,
                    "edited": False,
                    "editRatio": None,
                    "skipped": True,
                    "skipReason": "manual_skip",
                    "submittedAt": iso(now),
                    "injectionSuspected": False,
                }
            else:
                text = js_trim(body["text"])
                if len(text) == 0:
                    raise AppError("VALIDATION_FAILED", "Answer the question or choose Skip.",
                                   field_errors={"text": ["Required."]})
                if body["inputMode"] == "voice" and not draft:
                    raise AppError("VALIDATION_FAILED", "Record your answer first, or switch to typing.",
                                   field_errors={"inputMode": ["No recording."]})
                voice = body["inputMode"] == "voice" and bool(draft)
                answer = {
                    "text": text,
                    "inputMode": body["inputMode"],
                    "transcriptOriginal": draft["original"] if voice else None,
                    "transcriptConfidence": draft["confidence"] if voice else None,
                    "uncertainSegments": draft["uncertainSegments"] if voice else 0,
                    "edited": text != draft["text"] if voice else False,
                    "editRatio": edit_ratio(draft["text"], text) if voice else None,
                    "skipped": False,
                    "skipReason": None,
                    "submittedAt": iso(now),
                    "injectionSuspected": looks_like_prompt_injection(text),
                }
            turns = [{**t, "draft": None, "answer": answer} if t["index"] == turn_index else t
                     for t in r["turns"]]
            return start_generation({**r, "turns": turns}, "question", now, self.generation_lease_ms())
        rec = await self._mutate(rid, fn)
        return await self.view(user, rec, "candidate", client_id)

    async def finish_conversation(self, user: Any, rid: str, client_id: str | None) -> dict[str, Any]:
        await self._live_candidate(user, rid)

        def fn(r, now):
            self._require_live_client(r, client_id)
            if r["status"] == "coding":
                return None
            if r["status"] != "in_progress":
                raise invalid("The conversation is not in progress.")
            # Same rule as the offered action: finishing early needs at least one real answer.
            if answered_count(r["turns"]) == 0:
                raise invalid("Answer at least one question before finishing the conversation.")
            return self._enter_coding(r, now)
        rec = await self._mutate(rid, fn)
        return await self.view(user, rec, "candidate", client_id)

    async def speech(self, user: Any, rid: str, turn_index: int | str) -> bytes:
        """Text-to-speech of a question the candidate has been asked (or the voice check)."""
        rec = await self._as_candidate(user, rid)
        if turn_index == "voice-test":
            if rec["status"] not in ("accepted", "in_progress", "coding"):
                raise invalid("Voice check is available after accepting.")
            text = VOICE_TEST_TEXT
        else:
            if rec["status"] not in LIVE_STATUSES:
                raise invalid("The interview is not in progress.")
            turn = next((t for t in rec["turns"] if t["index"] == turn_index), None)
            if turn is None:
                raise not_found()
            text = turn["prompt"]
        tts = self.speech_services.tts
        if not tts.configured:
            raise AppError("SERVICE_UNAVAILABLE", "Spoken questions are not available; read the question on screen.")
        cached = self._tts_cache.get(text)
        if cached and time.monotonic() - cached[0] < 600:
            return cached[1]
        try:
            wav = await tts.synthesize(text, AbortSignal.timeout(30_000))
        except Exception:  # noqa: BLE001
            raise AppError(
                "SERVICE_UNAVAILABLE",
                "Spoken questions are not available right now; read the question on screen.",
            ) from None
        self._tts_cache[text] = (time.monotonic(), wav)
        if len(self._tts_cache) > 100:
            self._tts_cache.pop(next(iter(self._tts_cache)))
        return wav

    # --- Phase 9: coding round ---------------------------------------------------------------
    @staticmethod
    def _coding_open(r: dict[str, Any]) -> dict[str, Any]:
        if r["status"] != "coding" or not r.get("coding"):
            raise invalid("The coding task is not open.")
        if r["coding"].get("submission"):
            raise invalid("The solution was already submitted.")
        return r["coding"]

    async def save_code(self, user: Any, rid: str, client_id: str | None, language: str, code: str,
                        explanation: str | None = None) -> dict[str, Any]:
        await self._live_candidate(user, rid)

        def fn(r, now):
            self._require_live_client(r, client_id)
            c = self._coding_open(r)
            draft = {
                "language": language,
                "code": code,
                "explanation": explanation if explanation is not None
                else ((c.get("draft") or {}).get("explanation") or ""),
                "savedAt": iso(now),
            }
            return {**r, "coding": {**c, "draft": draft}}
        rec = await self._mutate(rid, fn)
        return await self.view(user, rec, "candidate", client_id)

    async def run_code(self, user: Any, rid: str, client_id: str | None, language: str,
                       code: str) -> dict[str, Any]:
        await self._live_candidate(user, rid)
        if not self.judge.available:
            raise AppError("SERVICE_UNAVAILABLE", self.judge.unavailable_reason or "Code execution is unavailable.")

        # Reserve the run first so parallel requests cannot exceed the per-session budget.
        def reserve(r, now):
            self._require_live_client(r, client_id)
            c = self._coding_open(r)
            if c.get("runCount", 0) >= L["codeRunsPerSession"]:
                raise invalid("You have used every test run for this task.")
            return {**r, "coding": {
                **c,
                "runCount": c.get("runCount", 0) + 1,
                "draft": {"language": language, "code": code,
                          "explanation": (c.get("draft") or {}).get("explanation") or "",
                          "savedAt": iso(now)},
            }}
        reserved = await self._mutate(rid, reserve)
        task = find_task(reserved["coding"]["taskId"])
        assert task is not None
        started = time.monotonic()
        try:
            graded = await run_visible_tests(self.judge, task, language, code, AbortSignal.timeout(60_000))
        except JudgeUnavailableError:
            graded = None
        judge_ms = int((time.monotonic() - started) * 1000)
        if graded is None or graded.status == "internal_error":
            log.warning("code run failed in the sandbox", interview=rid, task=task.id,
                        language=language, judge=self.judge.provider_id, judgeMs=judge_ms,
                        outcome="unavailable" if graded is None else "internal_error")
            # A sandbox fault is not the candidate's run: give the reserved run back.
            await self._mutate(rid, lambda r, _n: {**r, "coding": {**r["coding"], "runCount": r["coding"]["runCount"] - 1}}
                               if r["status"] == "coding" and r.get("coding") and r["coding"].get("runCount", 0) > 0
                               else None)
            raise AppError(
                "SERVICE_UNAVAILABLE",
                "The code execution sandbox failed to run your code. This did not use up a run; try again shortly.",
            )

        def record(r, now):
            if r["status"] != "coding" or not r.get("coding"):
                return None
            run = {
                "at": iso(now),
                "language": language,
                "status": graded.status,
                "results": [
                    {"name": t.name, "outcome": t.outcome, "expected": t.expected,
                     "actual": t.actual, "message": t.message}
                    for t in graded.tests
                ],
                "passed": sum(1 for t in graded.tests if t.outcome == "passed"),
                "total": len(graded.tests),
                "diagnostics": graded.diagnostics,
            }
            return {**r, "coding": {**r["coding"], "runs": [*r["coding"].get("runs", []), run][-10:]}}
        rec = await self._mutate(rid, record)
        # Metadata only: never the code, outputs or diagnostics.
        log.info("code run", interview=rid, task=task.id, language=language, status=graded.status,
                 passed=sum(1 for t in graded.tests if t.outcome == "passed"),
                 total=len(graded.tests), judge=self.judge.provider_id, judgeMs=judge_ms,
                 runsUsed=(rec.get("coding") or {}).get("runCount"))
        return await self.view(user, rec, "candidate", client_id)

    async def submit_code(self, user: Any, rid: str, client_id: str | None,
                          body: dict[str, Any]) -> dict[str, Any]:
        await self._live_candidate(user, rid)

        def fn(r, now):
            if r["status"] == "submitted":
                # A repeated manual submission is a harmless replay; after the deadline the
                # autosaved draft was submitted instead, and the candidate must be told.
                if ((r.get("coding") or {}).get("submission") or {}).get("autoSubmitted"):
                    raise invalid(
                        "Time ran out before this submission arrived, so your last autosaved code was submitted instead."
                    )
                return None
            self._require_live_client(r, client_id)
            c = self._coding_open(r)
            coding = {
                **c,
                "draft": {"language": body["language"], "code": body["code"],
                          "explanation": body["explanation"], "savedAt": iso(now)},
                "submission": {"language": body["language"], "code": body["code"],
                               "explanation": body["explanation"], "submittedAt": iso(now),
                               "autoSubmitted": False},
            }
            return submitted({**r, "coding": coding, "activeClientId": None}, now)
        rec, changed = await self._mutate_changed(rid, fn)
        if changed:
            coding = rec.get("coding") or {}
            await self._audit(user.id, "interview.coding_submitted", rec["id"], {
                "taskId": coding.get("taskId"),
                "language": body["language"],
                "autoSubmitted": False,
                "codeChars": len(body["code"]),
                "explanationChars": len(body["explanation"]),
                "runsUsed": coding.get("runCount", 0),
            })
        return await self.view(user, rec, "candidate", client_id)

    # --- Sweepers ----------------------------------------------------------------------------
    async def sweep(self) -> int:
        """15-second job: deadlines, expiry, interrupted generation, missing evaluation jobs,
        pending refunds of unstarted invitations."""
        ids = await self.store.find_ids_needing_reconcile(self.now(), 100)
        for rid in ids:
            rec = await self.store.find_by_id(rid)
            if rec is None:
                continue
            after = await self.reconciled(rec)
            if after["status"] == "submitted" and after["evaluationStatus"] == "queued":
                if await self.jobs.find_by_session(after["id"]) is None:
                    await self.enqueue_evaluation(after)
        # A crash (or a failed insert) between committing the submission and enqueueing its job
        # would otherwise leave "evaluation in progress" forever.
        waiting = await self.store.find_awaiting_evaluation(self.now() - timedelta(seconds=60), 100)
        for rid in waiting:
            if await self.jobs.find_by_session(rid) is not None:
                continue
            rec = await self.store.find_by_id(rid)
            if rec and rec["status"] == "submitted" and rec["evaluationStatus"] == "queued":
                await self.enqueue_evaluation(rec)
        # Interview requests of unstarted invitations whose refund failed or was interrupted.
        refunds = await self.retry_request_refunds()
        return len(ids) + len(waiting) + refunds

    async def purge_retention(self) -> dict[str, int]:
        """Retention (contract Section 24 defaults): declined/expired/cancelled invitations keep
        minimal status only after 30 days; everything is deleted 18 months after invitation."""
        now = self.now()
        held = set(await self._safety.held_session_ids() or set())
        ids = [i for i in await self.store.find_terminal_to_minimize(now - timedelta(days=30), 200)
               if i not in held]
        for rid in ids:
            try:
                await self._mutate(rid, lambda r, at: None if r.get("minimizedAt") else {
                    **r,
                    "turns": [],
                    "coding": None,
                    "profileSnapshot": None,
                    "resumeTextForAi": None,
                    "resumeContext": None,
                    "questionPlan": None,
                    "declineReason": None,
                    "cancellationNote": None,
                    "minimizedAt": at,
                })
            except Exception:  # noqa: BLE001
                pass
        deleted = await self.store.delete_invited_before(now - timedelta(days=548), held)
        reviews = getattr(self.c, "report_review_store", None)
        for rid in deleted:
            await self.jobs.delete_for_session(rid)
            await self.reports.delete_for_session(rid)
            if reviews is not None:
                await reviews.delete_for_session(rid)
        return {"minimized": len(ids), "deleted": len(deleted)}

    async def mark_evaluation(self, rid: str, status: str, report_id: str | None = None) -> None:
        await self._mutate(rid, lambda r, _n: None
                           if r["evaluationStatus"] == status and (report_id is None or r.get("reportId") == report_id)
                           else {**r, "evaluationStatus": status,
                                 **({"reportId": report_id} if report_id is not None else {})})

    async def use_manual_retry(self, user: Any, rid: str) -> dict[str, Any]:
        rec, role = await self.access(user, rid)
        if role == "founder" and (rec.get("blockedAt") or await self._is_blocked(rec)):
            # Same answer as the report: a block ends the founder's access to the assessment.
            raise AppError("FORBIDDEN", "This collaboration is no longer available.")
        current = await self.load(rid)
        if not consent_active(current):
            if role == "founder":
                raise not_found()
            raise invalid("Assessment consent was withdrawn, so this evaluation cannot be retried.")

        def fn(r, _now):
            if not consent_active(r):
                raise invalid("Assessment consent was withdrawn, so this evaluation cannot be retried.")
            if r["status"] != "submitted" or r["evaluationStatus"] != "failed":
                raise invalid("Evaluation can be retried only after it failed.")
            if r.get("manualRetriesUsed", 0) >= L["manualEvaluationRetries"]:
                raise invalid("The retry budget for this evaluation is used up.")
            return {**r, "manualRetriesUsed": r.get("manualRetriesUsed", 0) + 1, "evaluationStatus": "queued"}
        return await self._mutate(rid, fn)

    async def founder_report_access(self, user: Any, rid: str) -> tuple[dict[str, Any], str]:
        """Shared by the report and the review routes: participant check, then the founder's
        consent and block conditions (403 like the report)."""
        rec, role = await self.access(user, rid)
        if rec["status"] != "submitted":
            raise invalid("The report is available after the interview is submitted.")
        if role == "founder" and not consent_active(rec):
            raise AppError(
                "FORBIDDEN",
                "The candidate withdrew assessment consent; this report is no longer available to you.",
            )
        if role == "founder" and (rec.get("blockedAt") or await self._is_blocked(rec)):
            raise AppError("FORBIDDEN", "This collaboration is no longer available.")
        return rec, role

    async def report(self, user: Any, rid: str) -> dict[str, Any]:
        """GET /interviews/{id}/report — both participants; founder only while consent is active.
        Adds the read-time trust sections (skill breakdown, reliability) for both viewers and the
        founder's latest human review for the founder only."""
        from .trust import trust_sections

        rec, role = await self.founder_report_access(user, rid)
        retry = await self.retry_allowed(rec)
        stored = await self.reports.find_latest(rec["id"]) if rec.get("reportId") else None
        if stored is not None and rec["evaluationStatus"] == "succeeded":
            if role == "founder":
                await self._safety.audit_report_read(user.id, rec["id"])
            overlays = await self._safety.report_overlays(rec["id"]) or {
                "corrections": [], "openCorrections": 0}
            data = current_wording(with_original_transcripts(stored["data"], rec))
            quarantined = rec.get("reportQuarantinedAt")
            # Quarantine hides the AI narrative; the trust sections keep the numbers of the full
            # report but take everything that points at hidden narrative from the redacted copy.
            shown = without_narrative(data) if quarantined else data
            report = {
                **shown,
                "evaluationStatus": rec["evaluationStatus"],
                "retryAllowed": retry,
                "corrections": overlays.get("corrections", []),
                "openCorrections": overlays.get("openCorrections", 0),
                "quarantine": {"at": iso(quarantined), "notice": QUARANTINE_NOTICE} if quarantined else None,
                **trust_sections(data, rec, redacted=shown if quarantined else None),
            }
            if role == "founder":
                reviews = getattr(self.c, "report_reviews", None)
                report["humanReview"] = await reviews.latest_view(rec) if reviews is not None else None
            return {"state": "ready", "report": report}
        if not consent_active(rec):
            message = "The evaluation was stopped because assessment consent was withdrawn."
        elif rec["evaluationStatus"] == "failed":
            message = (
                "The evaluation could not be completed because an AI or execution service failed. "
                "The answers are saved; retry when the service is available."
            )
        else:
            message = "The evaluation is in progress. This page updates automatically."
        return {
            "state": "pending",
            "pending": {
                "interviewId": rec["id"],
                "evaluationStatus": rec["evaluationStatus"],
                "retryAllowed": retry,
                "message": message,
            },
        }

    async def retry_evaluation(self, user: Any, rid: str) -> dict[str, str]:
        rec = await self.use_manual_retry(user, rid)
        requeued = await self.jobs.requeue(rec["id"], self.now(), EVALUATION_MAX_ATTEMPTS)
        if requeued is None:
            await self.enqueue_evaluation(rec)
        await self._audit(user.id, "interview.evaluation_retried", rec["id"], {
            "byRole": viewer_role(user, rec),
            "manualRetriesUsed": rec.get("manualRetriesUsed", 0),
            "jobRequeued": requeued is not None,
        })
        return {"evaluationStatus": "queued"}

    async def party_names(self, rec: dict[str, Any]) -> dict[str, Any]:
        p = await self._parties(rec)
        return {"candidate": party_of(p["candidate"]), "founder": party_of(p["founder"]),
                "candidateUser": p["candidate"]}


def object_id_hex() -> str:
    return str(ObjectId())
