"""Participant projections (port of apps/server/src/interviews/view.ts). Rules:

* Hidden fields (expected concepts, hidden tests, resume text/context, client ids) never leave
  the server.
* The founder sees progress only until submission; afterwards the transcript, code and report
  unless the candidate withdrew assessment consent.
* ``allowedActions`` is computed here so clients never infer permissions from status alone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from ..ai._js import js_stringify
from ..coding import find_task
from ..core.models import iso
from ..shared import INTERVIEW_LIMITS, LIVE_STATUSES, public_reason
from .policy import answered_count, covered_types, question_turns
from .records import PRE_SUBMIT_STATUSES

L = INTERVIEW_LIMITS
ViewerRole = Literal["founder", "candidate"]


def viewer_role(user: Any, rec: dict[str, Any]) -> ViewerRole | None:
    if user.id == rec["candidateUserId"]:
        return "candidate"
    if user.id == rec["founderUserId"]:
        return "founder"
    return None


def consent_active(rec: dict[str, Any]) -> bool:
    c = rec.get("consent")
    return bool(c) and c.get("withdrawnAt") is None


def founder_may_see_content(rec: dict[str, Any]) -> bool:
    """Founder access to answers, code and report: after submission, consent active, no block."""
    return rec["status"] == "submitted" and consent_active(rec) and not rec.get("blockedAt")


def allowed_actions(
    rec: dict[str, Any], role: ViewerRole, now: datetime, *, active_elsewhere: bool,
    retry_allowed: bool,
) -> list[str]:
    out: list[str] = []
    unexpired = now < rec["expiresAt"]
    status = rec["status"]
    if role == "candidate":
        if status == "invited":
            out.append("view_brief" if rec.get("briefAccessAt") else "acknowledge_brief")
            if rec.get("briefAccessAt") and unexpired:
                out.append("accept")
            out.append("decline")
        elif status == "accepted":
            out.append("view_brief")
            if unexpired:
                out += ["prepare", "start"]
            out += ["cancel", "withdraw_consent"]
        elif status == "in_progress":
            out.append("view_brief")
            out.append("resume" if active_elsewhere else "answer")
            if not active_elsewhere and answered_count(rec["turns"]) > 0:
                out.append("finish_conversation")
            out += ["cancel", "withdraw_consent"]
        elif status == "coding":
            out.append("view_brief")
            if active_elsewhere:
                out.append("resume")
            elif rec.get("coding"):
                out += ["code", "submit_code"]
            out += ["cancel", "withdraw_consent"]
        elif status == "submitted":
            out += ["view_brief", "view_report"]
            if retry_allowed:
                out.append("retry_evaluation")
            if consent_active(rec):
                out.append("withdraw_consent")
    else:
        if status in PRE_SUBMIT_STATUSES:
            out.append("cancel")
        out.append("view_brief")
        if founder_may_see_content(rec):
            out.append("view_report")
            if retry_allowed:
                out.append("retry_evaluation")
    return out


def recordings_used(t: dict[str, Any]) -> int:
    """Recording attempts used for a question: every attempt that passed request validation,
    including recordings the server or the speech service refused (``recordingAttempts``); on
    documents written before attempts were counted, the draft's count."""
    return max(int(t.get("recordingAttempts") or 0),
               int((t.get("draft") or {}).get("recordingsUsed") or 0))


def turn_view(t: dict[str, Any], role: ViewerRole) -> dict[str, Any]:
    a = t.get("answer")
    d = t.get("draft")
    return {
        "index": t["index"],
        "kind": t["kind"],
        "questionType": t.get("questionType"),
        "topic": t.get("topic"),
        "intent": t.get("intent"),
        "difficulty": t.get("difficulty"),
        "prompt": t["prompt"],
        "parentIndex": t.get("parentIndex"),
        "resumeEvidence": t.get("resumeEvidence"),
        "askedAt": t["askedAt"],
        "answer": {
            "text": a["text"],
            "inputMode": a["inputMode"],
            "transcriptOriginal": a.get("transcriptOriginal"),
            "transcriptConfidence": a.get("transcriptConfidence"),
            "uncertainSegments": a.get("uncertainSegments", 0),
            "edited": a.get("edited", False),
            "editRatio": a.get("editRatio"),
            "skipped": a["skipped"],
            "skipReason": a.get("skipReason"),
            "submittedAt": a["submittedAt"],
        }
        if a
        else None,
        "draft": {
            "text": d["text"],
            "segments": d["segments"],
            "confidence": d["confidence"],
            "noSpeech": d["noSpeech"],
            "durationSec": d["durationSec"],
            "recordingsUsed": d["recordingsUsed"],
        }
        if role == "candidate" and d and not a
        else None,
        # Candidate only: recording attempts used for this question (refused ones included),
        # so the room can show the remaining re-recordings even without a draft.
        "recordingsUsed": recordings_used(t) if role == "candidate" and t["kind"] == "question"
        else None,
    }


def coding_view(
    c: dict[str, Any], role: ViewerRole, execution: dict[str, Any]
) -> dict[str, Any] | None:
    task = find_task(c["taskId"])
    if task is None:
        return None
    return {
        "task": {
            "taskId": task.id,
            "taskVersion": task.version,
            "title": task.title,
            "kind": task.kind,
            "prompt": task.prompt,
            "functionName": dict(task.function_name),
            "starterCode": dict(task.starter_code),
            "visibleTests": [
                {"name": t.name, "input": js_stringify(t.args), "expected": js_stringify(t.expected)}
                for t in task.visible_tests
            ],
            "hiddenTestCount": len(task.hidden_tests) + (1 if task.performance else 0),
            "selectionReason": c["selection"]["reason"],
        },
        "startedAt": c["startedAt"],
        "deadline": c["deadline"],
        "draft": c.get("draft") if role == "candidate" else None,
        "runs": [dict(r) for r in c.get("runs", [])] if role == "candidate" else [],
        "runsRemaining": max(0, L["codeRunsPerSession"] - c.get("runCount", 0)),
        "execution": execution,
        "submission": c.get("submission"),
    }


def party_of(user: Any | None) -> dict[str, Any]:
    return {
        "displayName": user.display_name if user is not None else "Former user",
        "demoAccount": user is not None and user.account_mode == "demo",
    }


def to_summary(
    rec: dict[str, Any], role: ViewerRole, parties: dict[str, Any], now: datetime,
    retry_allowed: bool,
) -> dict[str, Any]:
    return {
        "id": rec["id"],
        "briefId": rec["briefId"],
        "briefVersion": rec["briefVersion"],
        "briefTitle": rec["briefPreview"]["title"],
        "status": rec["status"],
        "evaluationStatus": rec["evaluationStatus"],
        "candidateUserId": rec["candidateUserId"],
        "founderUserId": rec["founderUserId"],
        "candidate": party_of(parties.get("candidate")),
        "founder": party_of(parties.get("founder")),
        "invitedAt": iso(rec["invitedAt"]),
        "expiresAt": iso(rec["expiresAt"]),
        "submittedAt": iso(rec.get("submittedAt")),
        "allowedActions": allowed_actions(
            rec, role, now, active_elsewhere=False, retry_allowed=retry_allowed
        ),
    }


def to_session_view(
    rec: dict[str, Any],
    role: ViewerRole,
    *,
    parties: dict[str, Any],
    now: datetime,
    client_id: str | None,
    readiness: dict[str, Any] | None,
    execution: dict[str, Any],
    current_profile_revision: int | None,
    retry_allowed: bool,
    report_available: bool,
) -> dict[str, Any]:
    status = rec["status"]
    active_elsewhere = (
        role == "candidate"
        and status in LIVE_STATUSES
        and rec.get("activeClientId") is not None
        and client_id != rec.get("activeClientId")
    )
    show_content = role == "candidate" or founder_may_see_content(rec)
    turns = rec.get("turns") or []
    questions = question_turns(turns)
    last = turns[-1] if turns else None
    current = (
        last["index"]
        if status in LIVE_STATUSES and last and last["kind"] == "question" and not last.get("answer")
        else None
    )
    stage = {"in_progress": "conversation", "coding": "coding", "submitted": "done"}.get(
        status, "not_started"
    )
    full_brief_visible = role == "founder" or rec.get("briefAccessAt") is not None
    g = rec["generation"]
    founder_preparing = role == "founder" and status == "accepted"
    return {
        **to_summary(rec, role, parties, now, retry_allowed),
        "allowedActions": allowed_actions(
            rec, role, now, active_elsewhere=active_elsewhere, retry_allowed=retry_allowed
        ),
        "viewerRole": role,
        "serverNow": iso(now),
        "brief": rec["briefPreview"],
        "fullBrief": rec["briefFull"] if full_brief_visible else None,
        "briefAccessAcknowledgedAt": iso(rec.get("briefAccessAt")),
        "acceptedAt": iso(rec.get("acceptedAt")),
        "startedAt": iso(rec.get("startedAt")),
        "conversationDeadline": iso(rec.get("conversationDeadline")),
        "codingDeadline": iso(rec.get("codingDeadline")),
        "globalDeadline": iso(rec.get("globalDeadline")),
        "consent": rec.get("consent"),
        "cancellationReason": public_reason(rec["cancellationReason"])
        if rec.get("cancellationReason")
        else None,
        "readiness": readiness if role == "candidate" else None,
        "progress": {
            "stage": stage,
            "questionsAsked": len(questions),
            "questionsAnswered": answered_count(turns),
            "maxQuestions": L["maxQuestions"],
            "minQuestions": L["minQuestions"],
            "topicsCovered": covered_types(turns),
        },
        "turns": [turn_view(t, role) for t in turns] if show_content else [],
        "currentTurnIndex": current if role == "candidate" else None,
        # The founder does not see the candidate's preparation activity before the interview.
        "generation": {
            "status": "idle" if founder_preparing else g["status"],
            "message": "The AI interviewer could not prepare the next step. Retry in a moment."
            if not founder_preparing and g["status"] == "failed"
            else None,
        },
        "coding": coding_view(rec["coding"], role, execution)
        if rec.get("coding") and (role == "candidate" or founder_may_see_content(rec))
        else None,
        "activeElsewhere": active_elsewhere,
        "currentProfileRevision": current_profile_revision if role == "candidate" else None,
        "reportAvailable": report_available
        and (role == "candidate" or founder_may_see_content(rec)),
    }
