"""AI technical interview contracts (Phases 7-10).

Port of ``packages/shared/src/interview.ts``.

This specification supersedes the fixed-anchor text interview of Implementation Contract v3.0
Sections 07-09 and the Phase 4 draft contracts.

  founder invitation -> candidate acceptance (consents) -> readiness check (microphone, voice,
  resume) -> spoken introduction -> adaptive resume-based questions, answered by voice
  (transcribed) or typing -> short coding/debugging task -> durable evaluation -> report.

Fixed rules:
 - NO video analysis. No facial recognition, eye tracking, posture, emotion, nervousness,
   confidence or cheating inference from webcam, video or audio. The optional camera self-view
   is rendered locally in the candidate's browser only: never required, recorded, uploaded,
   sent anywhere or analysed.
 - Raw answer audio is transcribed and discarded; it is never stored.
 - Technical, coding and communication results are separate dimensions. Communication never
   changes technical or coding scores; accent, fluency and transcription errors are not
   penalised.
 - All aggregate scores are computed by the backend from the documented rubric (rubric.py);
   models return bounded per-dimension judgments with evidence.
 - Reports support human review; they never reject a candidate automatically.

The session/turn/coding view interfaces (``InterviewSessionView``, ``TurnView``, ``CodingView``,
``InterviewReadiness``, ...) and request bodies are API models owned by the interview module;
only their enumerations are ported here.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final, Literal, TypedDict

from ._jscompat import js_trim
from .constants import SkillId

__all__ = [
    "INTERVIEW_CONTRACT_VERSION",
    "ResumeRef",
    "INTERVIEW_LIMITS",
    "INTERVIEW_INTRO_TEXT",
    "VOICE_TEST_TEXT",
    "INTERVIEW_STATUSES",
    "InterviewStatus",
    "TERMINAL_PRE_SUBMIT_STATUSES",
    "LIVE_STATUSES",
    "EVALUATION_STATUSES",
    "EvaluationStatus",
    "INTERVIEW_ACTIONS",
    "InterviewAction",
    "CANCELLATION_REASONS",
    "CancellationReason",
    "INTERVIEW_CONSENT_POLICY_VERSION",
    "INTERVIEW_CONSENT_ITEMS",
    "InterviewConsentItem",
    "REQUIRED_INTERVIEW_CONSENTS",
    "missing_interview_consents",
    "INTERVIEW_PRIVACY_NOTICE",
    "PROVIDER_RETENTION_NOTICE",
    "INTERVIEW_REPORT_NOTICE",
    "QUESTION_TYPES",
    "QuestionType",
    "ANSWER_SIGNALS",
    "AnswerSignal",
    "TURN_INTENTS",
    "TurnIntent",
    "QUESTION_TYPE_LABELS",
    "TURN_INTENT_LABELS",
    "AnswerInputMode",
    "SkipReason",
    "TranscriptConfidence",
    "GenerationStatus",
    "QUESTION_PREPARATION_STATUSES",
    "QuestionPreparationStatus",
    "ResumeReadinessReason",
    "resume_readiness_message",
    "CODE_LANGUAGES",
    "CodeLanguage",
    "CODE_LANGUAGE_LABELS",
    "CODING_TASK_KINDS",
    "CodingTaskKind",
    "CODING_TASK_KIND_LABELS",
    "TestOutcome",
    "ExecutionStatus",
    "INTERVIEW_CLIENT_HEADER",
    "INTERVIEW_TURN_HEADER",
    "AUDIO_CONTENT_TYPES",
    "base_content_type",
    "is_supported_audio_type",
    "QuestionSkillTargets",
]

INTERVIEW_CONTRACT_VERSION: Final = "ai-interview-contract-v2"


class ResumeRef(TypedDict):
    """Identifies the exact resume text an interview used (Phase 4).

    Stored on the session at start, so a later replacement or deletion of the resume never
    rewrites what the interview was based on.
    """

    resumeVersion: int
    textSha256: str
    extractorVersion: str


# Server-enforced limits (Phase 7/8). Time values are seconds unless named otherwise.
INTERVIEW_LIMITS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "invitationTtlMs": 7 * 24 * 60 * 60 * 1000,
        "invitationsPerFounderPerDay": 20,
        # Spoken/typed conversation stage.
        "conversationSeconds": 20 * 60,
        # Coding stage.
        "codingSeconds": 20 * 60,
        # From start, including generation and reconnect time; never extended.
        "globalSeconds": 45 * 60,
        "maxQuestions": 10,
        # The conversation may only end early once this many questions were answered.
        "minQuestions": 6,
        # Consecutive follow-ups on one topic before the interviewer must change topic.
        "maxFollowUpDepth": 2,
        "questionMaxChars": 600,
        "answerMaxChars": 4_000,
        "audioMaxBytes": 4 * 1024 * 1024,
        "audioMaxSeconds": 180,
        # A candidate may re-record an answer this many times before submitting.
        "maxRecordingsPerTurn": 3,
        "reasonMaxChars": 500,
        "codeMaxChars": 20_000,
        "explanationMaxChars": 2_000,
        "codeRunsPerSession": 30,
        # Interval of the coding-round autosave (code and explanation).
        "codeAutosaveMs": 10_000,
        # Manual evaluation retries after the automatic budget is exhausted.
        "manualEvaluationRetries": 2,
        # Seconds between client heartbeats; a client that misses three is shown as disconnected.
        "heartbeatSeconds": 15,
    }
)

# Spoken by the AI interviewer at the start of every interview (fixed text, not generated).
INTERVIEW_INTRO_TEXT: Final = (
    "Hello! I'm your AI interviewer. I'll be conducting your initial technical interview based on "
    "your resume, projects and technical experience. We'll also complete a short practical coding "
    "assessment."
)

VOICE_TEST_TEXT: Final = (
    "This is a voice check. If you can hear this clearly, your audio output is working."
)

# --- Statuses and actions -------------------------------------------------------------------

INTERVIEW_STATUSES: Final = (
    "invited",
    "accepted",
    "in_progress",
    "coding",
    "submitted",
    "declined",
    "expired",
    "cancelled",
)
InterviewStatus = Literal[
    "invited",
    "accepted",
    "in_progress",
    "coding",
    "submitted",
    "declined",
    "expired",
    "cancelled",
]

TERMINAL_PRE_SUBMIT_STATUSES: Final[frozenset[InterviewStatus]] = frozenset(
    {"declined", "expired", "cancelled"}
)
# Statuses during which the candidate is actively interviewing.
LIVE_STATUSES: Final[frozenset[InterviewStatus]] = frozenset({"in_progress", "coding"})

EVALUATION_STATUSES: Final = ("none", "queued", "running", "failed", "succeeded")
EvaluationStatus = Literal["none", "queued", "running", "failed", "succeeded"]

INTERVIEW_ACTIONS: Final = (
    "view_brief",
    "acknowledge_brief",
    "accept",
    "decline",
    "cancel",
    "prepare",
    "start",
    "resume",
    "answer",
    "finish_conversation",
    "code",
    "submit_code",
    "view_report",
    "retry_evaluation",
    "withdraw_consent",
)
InterviewAction = Literal[
    "view_brief",
    "acknowledge_brief",
    "accept",
    "decline",
    "cancel",
    "prepare",
    "start",
    "resume",
    "answer",
    "finish_conversation",
    "code",
    "submit_code",
    "view_report",
    "retry_evaluation",
    "withdraw_consent",
]

CANCELLATION_REASONS: Final = (
    "founder_cancelled",
    "candidate_cancelled",
    "brief_closed",
    "consent_withdrawn",
    "blocked",
    "account_suspended",
    # View-only: blocks and suspensions are never named to the other person.
    "unavailable",
)
CancellationReason = Literal[
    "founder_cancelled",
    "candidate_cancelled",
    "brief_closed",
    "consent_withdrawn",
    "blocked",
    "account_suspended",
    "unavailable",
]

# --- Consent --------------------------------------------------------------------------------

INTERVIEW_CONSENT_POLICY_VERSION: Final = "interview-ai-v1"

# Consents shown before acceptance. `assessment` and `external_ai_processing` are required: the
# interview cannot run without AI question generation and evaluation. `speech_transcription` is
# optional; without it every answer is typed and nothing is penalised.
INTERVIEW_CONSENT_ITEMS: Final = ("assessment", "external_ai_processing", "speech_transcription")
InterviewConsentItem = Literal["assessment", "external_ai_processing", "speech_transcription"]
REQUIRED_INTERVIEW_CONSENTS: Final[tuple[InterviewConsentItem, ...]] = (
    "assessment",
    "external_ai_processing",
)


def missing_interview_consents(
    items: Mapping[str, Any] | None,
) -> list[InterviewConsentItem]:
    """Required consent items not granted (``items?.[i] !== true``: only literal True counts)."""
    return [i for i in REQUIRED_INTERVIEW_CONSENTS if items is None or items.get(i) is not True]


INTERVIEW_PRIVACY_NOTICE: Final = (
    "Your resume text (with contact details removed), your answers and your code are sent to the "
    "configured AI provider to generate questions and evaluate answers. Removal of personal "
    "details is best-effort and is not a guarantee of anonymity, so do not include personal "
    "information in your answers. Answer audio is transcribed by our own speech service and "
    "deleted immediately; it is never stored. If you turn on your camera, the picture is shown only "
    "to you on your own screen: it is never recorded, uploaded or analysed. Transcripts, code and the "
    "report are kept for 12 months after the brief closes (at most 18 months after the "
    "invitation) and are shared only with the founder who invited you."
)

PROVIDER_RETENTION_NOTICE: Final = (
    "The AI provider is a separate company with its own terms. Requests already sent to it cannot "
    "be recalled, and its own retention and logging rules apply. See the provider documentation "
    "listed in the interview readiness screen."
)

INTERVIEW_REPORT_NOTICE: Final = (
    "Experimental AI-assisted assessment. It supports human review and is not a hiring decision. "
    "Unaided work and future collaboration success are not verified."
)

# --- Questions and answers ------------------------------------------------------------------

QUESTION_TYPES: Final = (
    "background",
    "resume_project",
    "fundamentals",
    "architecture",
    "problem_solving",
    "scenario",
)
QuestionType = Literal[
    "background",
    "resume_project",
    "fundamentals",
    "architecture",
    "problem_solving",
    "scenario",
]

# How the interviewer reads the last answer — for steering only, never a score.
ANSWER_SIGNALS: Final = (
    "strong",
    "partial",
    "vague",
    "incorrect",
    "unclear_audio",
    "no_answer",
    "not_applicable",
)
AnswerSignal = Literal[
    "strong",
    "partial",
    "vague",
    "incorrect",
    "unclear_audio",
    "no_answer",
    "not_applicable",
]

TURN_INTENTS: Final = (
    "new_topic",
    "go_deeper",
    "focused_follow_up",
    "request_example",
    "check_understanding",
    "implementation_detail",
    "clarify",
)
TurnIntent = Literal[
    "new_topic",
    "go_deeper",
    "focused_follow_up",
    "request_example",
    "check_understanding",
    "implementation_detail",
    "clarify",
]

QUESTION_TYPE_LABELS: Final[Mapping[QuestionType, str]] = MappingProxyType(
    {
        "background": "Background",
        "resume_project": "Resume project",
        "fundamentals": "Fundamentals",
        "architecture": "Architecture & decisions",
        "problem_solving": "Problem solving",
        "scenario": "Scenario",
    }
)

TURN_INTENT_LABELS: Final[Mapping[TurnIntent, str]] = MappingProxyType(
    {
        "new_topic": "New topic",
        "go_deeper": "Going deeper",
        "focused_follow_up": "Follow-up",
        "request_example": "Asking for an example",
        "check_understanding": "Checking understanding",
        "implementation_detail": "Implementation detail",
        "clarify": "Clarifying",
    }
)

AnswerInputMode = Literal["voice", "typed"]
SkipReason = Literal["manual_skip", "conversation_timeout", "session_timeout"]
TranscriptConfidence = Literal["high", "medium", "low"]
GenerationStatus = Literal["idle", "running", "failed"]

# Interview preparation (amendment to Phases 7-8): after acceptance the server reads the resume,
# extracts projects and tech stack, and prepares the opening question of every planned topic in
# advance. Start is enabled only when the plan is ready for the current resume version.
QUESTION_PREPARATION_STATUSES: Final = (
    "waiting_for_resume",
    "not_started",
    "preparing",
    "ready",
    "stale",
    "failed",
)
QuestionPreparationStatus = Literal[
    "waiting_for_resume",
    "not_started",
    "preparing",
    "ready",
    "stale",
    "failed",
]

ResumeReadinessReason = Literal["no_resume", "no_text", "consent_missing"]


def resume_readiness_message(reason: ResumeReadinessReason) -> str:
    """Why an interview cannot start yet, with an action the candidate can take."""
    if reason == "no_resume":
        return (
            "Upload your English resume (PDF) in your profile before starting. "
            "The interview is based on it."
        )
    if reason == "no_text":
        return (
            "Your resume has no extractable text (it may be a scanned image). "
            "Upload a text-based PDF exported from your editor."
        )
    if reason == "consent_missing":
        return (
            "Resume processing consent is missing. "
            "Upload your resume again and agree to the processing notice."
        )
    return None  # type: ignore[return-value]  # TS exhaustive switch falls through to undefined


# --- Coding round ---------------------------------------------------------------------------

CODE_LANGUAGES: Final = ("javascript", "python")
CodeLanguage = Literal["javascript", "python"]
CODE_LANGUAGE_LABELS: Final[Mapping[CodeLanguage, str]] = MappingProxyType(
    {
        "javascript": "JavaScript (Node.js)",
        "python": "Python 3",
    }
)

CODING_TASK_KINDS: Final = (
    "fix_bug",
    "complete_function",
    "improve_efficiency",
    "handle_edge_cases",
)
CodingTaskKind = Literal["fix_bug", "complete_function", "improve_efficiency", "handle_edge_cases"]
CODING_TASK_KIND_LABELS: Final[Mapping[CodingTaskKind, str]] = MappingProxyType(
    {
        "fix_bug": "Fix a bug",
        "complete_function": "Complete a function",
        "improve_efficiency": "Improve inefficient code",
        "handle_edge_cases": "Handle edge cases",
    }
)

TestOutcome = Literal["passed", "failed", "error", "timeout"]
ExecutionStatus = Literal[
    "completed", "compile_error", "runtime_error", "timeout", "memory_limit", "internal_error"
]

# --- Requests -------------------------------------------------------------------------------

INTERVIEW_CLIENT_HEADER: Final = "X-Interview-Client"
INTERVIEW_TURN_HEADER: Final = "X-Interview-Turn"

AUDIO_CONTENT_TYPES: Final = (
    "audio/webm",
    "audio/ogg",
    "audio/wav",
    "audio/mp4",
    "audio/mpeg",
)


def base_content_type(value: str | None) -> str:
    """Content-Type without parameters (e.g. "audio/webm;codecs=opus" -> "audio/webm")."""
    return js_trim((value if value is not None else "").split(";")[0]).lower()


def is_supported_audio_type(value: str | None) -> bool:
    return base_content_type(value) in AUDIO_CONTENT_TYPES


QuestionSkillTargets = list[SkillId]
