"""Persisted interview documents (port of apps/server/src/interviews/records.ts).

Records are plain dicts with the camelCase field names of the TS interfaces and the MongoDB
documents, so documents written by the Express server read back unchanged:

* ``InterviewRecord`` (``interview_sessions``): one document per brief/candidate pair. Top-level
  timestamps (``invitedAt``, ``expiresAt``, ``startedAt``, deadlines, ...) are timezone-aware
  ``datetime``; nested values (turns, generation lease, coding, consent) use ISO strings exactly
  like TS. Ids are 24-hex strings in Python (``id``, ``briefId``, ``candidateUserId``,
  ``founderUserId``, ``recommendationBatchId``) and ObjectIds in MongoDB. Every mutation is a
  conditional replace on ``rev`` (optimistic concurrency).
* ``TurnRecord`` (``turns[]``): ``index, kind ('intro'|'question'), questionType, topic, intent,
  difficulty, prompt, parentIndex, resumeEvidence, targetSkills, expectedConcepts`` (hidden from
  every DTO; evaluator only), ``askedAt, steeringSignal, generatedBy, draft, answer``.
* ``AnswerRecord``: ``text, inputMode, transcriptOriginal, transcriptConfidence,
  uncertainSegments, edited, editRatio, skipped, skipReason, submittedAt, injectionSuspected``.
* ``GenerationState``: ``status ('idle'|'running'|'failed'), purpose ('preparation'|'question'|
  'coding_setup'), token, leaseUntil (ISO), failures, lastErrorCode, failedAt?``.
* ``CodingRecord``: ``taskId, taskVersion, selection, startedAt, deadline, draft, runs,
  runCount, submission``.
* Optional fields absent on older documents (read with ``.get``): ``questionPlan``,
  ``preparedAt``, ``blockedAt``, ``reportQuarantinedAt``, ``generation.failedAt``,
  ``coding.draft.explanation``.
* ``EvaluationJobRecord`` (``evaluation_jobs``) and ``ReportRecord`` (``interview_reports``,
  immutable versions; ``data`` is the computed report).
"""

from __future__ import annotations

from typing import Any

InterviewRecord = dict[str, Any]
TurnRecord = dict[str, Any]
EvaluationJobRecord = dict[str, Any]
ReportRecord = dict[str, Any]

IDLE_GENERATION: dict[str, Any] = {
    "status": "idle",
    "purpose": None,
    "token": None,
    "leaseUntil": None,
    "failures": 0,
    "lastErrorCode": None,
}


def idle_generation(**over: Any) -> dict[str, Any]:
    return {**IDLE_GENERATION, **over}


def empty_steps() -> dict[str, Any]:
    return {"answers": {}, "communication": None, "codeGrade": None, "codeReview": None}


PRE_SUBMIT_STATUSES: tuple[str, ...] = ("invited", "accepted", "in_progress", "coding")
