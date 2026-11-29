"""Response models of the interview routes (audit gap M1). Port of the TypeScript contract in
packages/shared/src/interview.ts and report.ts.

The routes keep returning ``send_data(...)`` dicts built by view.py / report.py / trust.py /
reviews.py; these models document them in OpenAPI (``response_model=Envelope[...]``) and the
contract tests (tests/interviews/test_response_models.py) validate real responses against them,
so a drift between the dict views and the documented contract fails a test.

Most objects use camelCase keys (``ApiModel``). Maps keyed by fixed snake_case names on the
wire (consent items, rubric dimensions, weights, code by language) use ``WireKeys``, which keeps
the field names as the keys.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from ..briefs.models import BriefPreview, StartupBriefData
from ..core.models import ApiModel, UtcDateTime
from ..shared import (
    CancellationReason,
    CodeLanguage,
    CodingTaskKind,
    EvaluationStatus,
    EvidenceLevel,
    InterviewAction,
    InterviewStatus,
    QuestionPreparationStatus,
    QuestionType,
    SkipReason,
    TechnicalDimension,
    TestOutcome,
    TranscriptConfidence,
    TurnIntent,
)

Score = float


class WireKeys(BaseModel):
    """Fixed snake_case keys on the wire (field name = key)."""

    model_config = ConfigDict(populate_by_name=True)


# ------------------------------------------------------------------ session and summary
class InterviewParty(ApiModel):
    display_name: str
    demo_account: bool


class InterviewSummary(ApiModel):
    """List item of ``GET /interviews``; also the head of every session view."""

    id: str
    brief_id: str
    brief_version: int
    brief_title: str
    status: InterviewStatus
    evaluation_status: EvaluationStatus
    candidate_user_id: str
    founder_user_id: str
    candidate: InterviewParty
    founder: InterviewParty
    invited_at: UtcDateTime
    expires_at: UtcDateTime
    submitted_at: UtcDateTime | None
    #: Computed by the server; clients never infer permissions from the status alone.
    allowed_actions: list[InterviewAction]


class ConsentItems(WireKeys):
    assessment: bool
    external_ai_processing: bool
    speech_transcription: bool


class InterviewConsentView(ApiModel):
    policy_version: str
    items: ConsentItems
    granted_at: UtcDateTime
    #: Provider labels disclosed at consent time (e.g. "groq:llama-3.3-70b-versatile").
    disclosed_providers: list[str]
    withdrawn_at: UtcDateTime | None


class ResumeReady(ApiModel):
    ready: Literal[True]
    resume_version: int


class ResumeNotReady(ApiModel):
    ready: Literal[False]
    reason: Literal["no_resume", "no_text", "consent_missing"]
    message: str


class PreparationBasedOn(ApiModel):
    projects: list[str]
    technologies: list[str]


class QuestionPreparationView(ApiModel):
    status: QuestionPreparationStatus
    planned_count: int
    based_on: PreparationBasedOn | None
    resume_version: int | None
    message: str | None


class ServiceAvailability(ApiModel):
    available: bool
    message: str | None


class InterviewerAvailability(ServiceAvailability):
    providers: list[str]


class InterviewReadinessView(ApiModel):
    resume: ResumeReady | ResumeNotReady
    #: Start requires status "ready".
    questions: QuestionPreparationView
    speech_to_text: ServiceAvailability
    text_to_speech: ServiceAvailability
    interviewer: InterviewerAvailability
    code_execution: ServiceAvailability
    approximate_minutes: int


class InterviewProgressView(ApiModel):
    stage: Literal["not_started", "conversation", "coding", "done"]
    questions_asked: int
    questions_answered: int
    max_questions: int
    min_questions: int
    topics_covered: list[QuestionType]


class AnswerView(ApiModel):
    text: str
    input_mode: Literal["voice", "typed"]
    #: The unedited speech-to-text output (voice answers only).
    transcript_original: str | None
    transcript_confidence: TranscriptConfidence | None
    uncertain_segments: int
    edited: bool
    #: Share of words changed by the candidate, 0-1 (voice answers only).
    edit_ratio: float | None
    skipped: bool
    skip_reason: SkipReason | None
    submitted_at: UtcDateTime


class TranscriptSegmentView(ApiModel):
    text: str
    start_sec: float
    end_sec: float
    uncertain: bool
    dropped: bool


class TranscriptDraftView(ApiModel):
    text: str
    segments: list[TranscriptSegmentView]
    confidence: TranscriptConfidence
    no_speech: bool
    duration_sec: float
    recordings_used: int


class TurnView(ApiModel):
    index: int
    kind: Literal["intro", "question"]
    question_type: QuestionType | None
    topic: str | None
    intent: TurnIntent | None
    difficulty: int | None
    prompt: str
    parent_index: int | None
    resume_evidence: str | None
    asked_at: UtcDateTime
    answer: AnswerView | None
    #: Candidate only: the latest unsubmitted transcript.
    draft: TranscriptDraftView | None
    #: Candidate only (null otherwise and for the intro): recording attempts used for this
    #: question, refused recordings included.
    recordings_used: int | None


class GenerationView(ApiModel):
    status: Literal["idle", "running", "failed"]
    message: str | None


class CodeByLanguage(WireKeys):
    javascript: str
    python: str


class VisibleTestView(ApiModel):
    name: str
    input: str
    expected: str


class CodingTaskView(ApiModel):
    task_id: str
    task_version: str
    title: str
    kind: CodingTaskKind
    prompt: str
    function_name: CodeByLanguage
    starter_code: CodeByLanguage
    #: Visible tests only; hidden tests never leave the server.
    visible_tests: list[VisibleTestView]
    hidden_test_count: int
    selection_reason: str


class TestResultView(ApiModel):
    __test__ = False  # not a pytest class

    name: str
    outcome: TestOutcome
    expected: str | None
    actual: str | None
    message: str | None


class CodeRunView(ApiModel):
    at: UtcDateTime
    language: CodeLanguage
    status: Literal["completed", "compile_error", "runtime_error", "timeout", "memory_limit",
                    "internal_error"]
    results: list[TestResultView]
    passed: int
    total: int
    #: Bounded compiler/runtime output, candidate only.
    diagnostics: str | None


class CodeDraftView(ApiModel):
    language: CodeLanguage
    code: str
    explanation: str | None = None
    saved_at: UtcDateTime


class CodeSubmissionView(ApiModel):
    language: CodeLanguage
    code: str
    explanation: str
    submitted_at: UtcDateTime
    auto_submitted: bool


class CodingView(ApiModel):
    task: CodingTaskView
    started_at: UtcDateTime
    deadline: UtcDateTime
    draft: CodeDraftView | None
    runs: list[CodeRunView]
    runs_remaining: int
    execution: ServiceAvailability
    submission: CodeSubmissionView | None


class InterviewSessionView(InterviewSummary):
    """``GET /interviews/{id}`` and every action on an interview."""

    viewer_role: Literal["founder", "candidate"]
    server_now: UtcDateTime
    #: Teaser/terms snapshot frozen at invitation.
    brief: BriefPreview
    #: Full confidential brief: the founder, or the candidate after the acknowledgement.
    full_brief: StartupBriefData | None
    brief_access_acknowledged_at: UtcDateTime | None
    accepted_at: UtcDateTime | None
    started_at: UtcDateTime | None
    conversation_deadline: UtcDateTime | None
    coding_deadline: UtcDateTime | None
    global_deadline: UtcDateTime | None
    consent: InterviewConsentView | None
    cancellation_reason: CancellationReason | None
    #: Candidate only, before and during the interview.
    readiness: InterviewReadinessView | None
    progress: InterviewProgressView
    #: Candidate: own turns. Founder: only after submission (consent active, not blocked).
    turns: list[TurnView]
    current_turn_index: int | None
    generation: GenerationView
    coding: CodingView | None
    active_elsewhere: bool
    current_profile_revision: int | None
    report_available: bool


class HeartbeatData(ApiModel):
    server_now: UtcDateTime
    active_elsewhere: bool


class EvaluationRetryData(ApiModel):
    evaluation_status: Literal["queued"]


class InterviewAvailability(ApiModel):
    """``GET /interviews/availability``."""

    #: False when the AI interviewer is not configured: ``POST /interviews`` answers 503 then.
    interviews_available: bool
    message: str | None
    providers: list[str]
    code_execution: ServiceAvailability
    #: Invitations that end without the interview starting give their request back.
    refunds_unstarted_invitations: bool


# ------------------------------------------------------------------ report
class DimensionJudgment(ApiModel):
    level: int | None
    rationale: str
    #: Exact quotes from the answer that support the level.
    evidence: list[str]


class TechnicalDimensions(WireKeys):
    correctness: DimensionJudgment
    relevance: DimensionJudgment
    reasoning: DimensionJudgment
    practical_understanding: DimensionJudgment
    specificity: DimensionJudgment
    consistency: DimensionJudgment


class CommunicationDimensions(WireKeys):
    clarity: DimensionJudgment
    structure: DimensionJudgment
    technical_explanation: DimensionJudgment
    reasoning_communication: DimensionJudgment
    grammar: DimensionJudgment


class CodeReviewDimensions(WireKeys):
    readability: DimensionJudgment
    approach: DimensionJudgment
    edge_case_handling: DimensionJudgment


class ProvenanceView(ApiModel):
    provider: str
    model: str | None
    prompt_version: str
    evaluated_at: UtcDateTime


class ReportAnswerView(ApiModel):
    text: str
    input_mode: Literal["voice", "typed"]
    #: The unedited speech-to-text output (voice answers only), to compare with an edited text.
    transcript_original: str | None
    transcript_confidence: TranscriptConfidence | None
    uncertain_segments: int
    edited: bool
    edit_ratio: float | None
    skipped: bool
    skip_reason: SkipReason | None


class IncorrectStatementView(ApiModel):
    quote: str
    issue: str


class StrengthView(ApiModel):
    point: str
    evidence: str


class GapView(ApiModel):
    point: str
    kind: Literal["incorrect", "missing_evidence"]


class UncertaintyView(ApiModel):
    level: Literal["low", "medium", "high"]
    reasons: list[str]


class QuestionEvaluationView(ApiModel):
    index: int
    question_type: QuestionType | None
    topic: str | None
    intent: TurnIntent | None
    difficulty: int | None
    prompt: str
    resume_evidence: str | None
    answer: ReportAnswerView | None
    status: Literal["evaluated", "skipped", "not_assessed"]
    not_assessed_reason: str | None
    score: Score | None
    dimensions: TechnicalDimensions | None
    concepts_demonstrated: list[str]
    concepts_missing: list[str]
    incorrect_statements: list[IncorrectStatementView]
    strengths: list[StrengthView]
    gaps: list[GapView]
    uncertainty: UncertaintyView | None
    transcription_issues_suspected: bool
    provenance: ProvenanceView | None


class CommunicationReportView(ApiModel):
    status: Literal["evaluated", "not_assessed"]
    not_assessed_reason: str | None
    score: Score | None
    dimensions: CommunicationDimensions | None
    overall_feedback: str
    strengths: list[str]
    suggestions: list[str]
    provenance: ProvenanceView | None
    notice: str


class ReportTaskView(ApiModel):
    task_id: str
    task_version: str
    title: str
    kind: CodingTaskKind
    prompt: str
    selection_reason: str


class ExecutionView(ApiModel):
    status: Literal["executed", "unavailable", "failed", "not_run"]
    message: str | None
    compile_error: bool
    #: Bounded compiler/runtime output of the graded run (e.g. the compile error).
    diagnostics: str | None


class ReportTestView(ApiModel):
    name: str
    category: Literal["visible", "hidden", "performance"]
    outcome: TestOutcome


class CodeIssueView(ApiModel):
    #: 1-based line in the submitted code, or null.
    line: int | None
    comment: str


class CodeReviewView(ApiModel):
    status: Literal["evaluated", "not_assessed"]
    not_assessed_reason: str | None
    dimensions: CodeReviewDimensions | None
    explanation_feedback: str
    improvements: list[str]
    issues: list[CodeIssueView]
    summary: str
    provenance: ProvenanceView | None


class CodingReportView(ApiModel):
    task: ReportTaskView
    submission: CodeSubmissionView | None
    execution: ExecutionView
    tests: list[ReportTestView]
    tests_passed: int
    tests_total: int
    functional_score: Score | None
    efficiency_score: Score | None
    review: CodeReviewView
    quality_score: Score | None
    score: Score | None


class OverallView(ApiModel):
    score: Score | None
    #: The band of the AI-computed overall SCORE (>= 75 / >= 50 / below, or "insufficient"
    #: under the coverage minimum) — NOT evidence strength; see ``reliability``.
    evidence_level: EvidenceLevel = Field(
        description="AI score band (not evidence strength): strong >= 75, moderate >= 50, "
                    "limited below, insufficient when coverage is under the minimum.")
    basis: list[Literal["technical", "coding"]]


class TypeScoreView(ApiModel):
    question_type: QuestionType
    count: int
    score: Score | None


class DimensionMeanView(ApiModel):
    dimension: TechnicalDimension
    mean_level: float | None


class TechnicalView(ApiModel):
    score: Score | None
    asked: int
    assessed: int
    coverage: float
    by_type: list[TypeScoreView]
    by_dimension: list[DimensionMeanView]


class ResumeUnderstandingView(ApiModel):
    project_questions: int
    mean_score: Score | None
    notes: list[str]


class ReportStrengthView(StrengthView):
    question_index: int


class ReportGapView(GapView):
    question_index: int


class TechnicalWeights(WireKeys):
    correctness: float
    relevance: float
    reasoning: float
    practical_understanding: float
    specificity: float
    consistency: float


class CodingWeights(WireKeys):
    functional: float
    efficiency: float
    quality: float


class OverallWeights(WireKeys):
    technical: float
    coding: float


class ScoreBands(WireKeys):
    strong: int
    moderate: int


class MethodologyView(ApiModel):
    technical_weights: TechnicalWeights
    coding_weights: CodingWeights
    overall_weights: OverallWeights
    #: Thresholds of the AI score bands of ``overall.evidenceLevel``.
    evidence_bands: ScoreBands
    min_coverage: float
    explanation: list[str]


class InjectionFlagView(ApiModel):
    source: Literal["resume", "answer", "code"]
    question_index: int | None


class CorrectionView(ApiModel):
    case_id: str
    text: str
    at: UtcDateTime
    by: Literal["CoFoundry moderator"]


class QuarantineView(ApiModel):
    at: UtcDateTime
    notice: str


class SkillBreakdownEntry(ApiModel):
    id: str
    kind: Literal["role_skill", "question_type"]
    label: str
    required: bool
    questions_asked: int
    question_indexes: list[int]
    assessed_answers: int
    mean_score: Score | None
    evidence_quotes: int
    strength_question_indexes: list[int]
    gap_question_indexes: list[int]
    status: Literal["assessed", "partially_assessed", "not_assessed"]


class SkillBreakdownView(ApiModel):
    basis: str
    skills: list[SkillBreakdownEntry]


class ReliabilityMeasures(ApiModel):
    questions_asked: int
    evaluated_answers: int
    not_assessed_answers: int
    skipped_questions: int
    technical_coverage: float
    judgments_with_quotes: int
    judgments_total: int
    code_executed: bool


class MissingEvidenceView(ApiModel):
    question_index: int | None
    #: technical | coding | communication | skill:<id>
    area: str
    reason: str


class CautionView(ApiModel):
    question_index: int | None
    kind: str
    message: str


class ReliabilityView(ApiModel):
    """How much evidence the assessment rests on. NEVER a probability that the candidate is
    competent."""

    evidence_strength: Literal["strong", "moderate", "limited", "insufficient"]
    basis: list[str]
    measures: ReliabilityMeasures
    missing_evidence: list[MissingEvidenceView]
    cautions: list[CautionView]
    rules: list[str]
    notice: str


class AreaReviewView(ApiModel):
    #: technical | coding | communication | overall | skill:<skillBreakdown id>
    area: str
    verdict: Literal["agree", "disagree", "unsure"]
    human_score: int | None
    note: str
    ai_score: Score | None


class AnswerFlagView(ApiModel):
    question_index: int
    concern: Literal["score_too_high", "score_too_low", "evidence_misread", "transcription_error",
                     "question_unfair", "other"]
    note: str
    ai_score: Score | None


class HumanReviewView(ApiModel):
    """One saved revision of the founder's private review (``PUT /interviews/{id}/review``)."""

    interview_id: str
    revision: int
    report_version: int
    report_changed_since_review: bool
    area_reviews: list[AreaReviewView]
    answer_flags: list[AnswerFlagView]
    overall_note: str
    decision: Literal["advance", "hold", "decline"] | None
    saved_at: UtcDateTime
    notice: str


class InterviewReportView(ApiModel):
    interview_id: str
    report_version: int
    rubric_version: str
    generated_at: UtcDateTime
    evaluation_status: EvaluationStatus
    retry_allowed: bool
    candidate: InterviewParty
    brief_title: str
    brief_version: int
    summary: str
    overall: OverallView
    technical: TechnicalView
    questions: list[QuestionEvaluationView]
    resume_understanding: ResumeUnderstandingView
    strengths: list[ReportStrengthView]
    knowledge_gaps: list[ReportGapView]
    communication: CommunicationReportView
    coding: CodingReportView | None
    methodology: MethodologyView
    limitations: list[str]
    review_recommendations: list[str]
    injection_flags: list[InjectionFlagView]
    notice: str
    corrections: list[CorrectionView]
    open_corrections: int
    quarantine: QuarantineView | None
    skill_breakdown: SkillBreakdownView
    reliability: ReliabilityView
    #: Founder only (absent for the candidate): the latest private review, or null.
    human_review: HumanReviewView | None = None


class PendingReportView(ApiModel):
    interview_id: str
    evaluation_status: EvaluationStatus
    retry_allowed: bool
    message: str


class ReadyReport(ApiModel):
    state: Literal["ready"]
    report: InterviewReportView


class PendingReport(ApiModel):
    state: Literal["pending"]
    pending: PendingReportView


class ReportResponse(RootModel[Annotated[ReadyReport | PendingReport, Field(discriminator="state")]]):
    """``GET /interviews/{id}/report``: ``{state: 'ready', report}`` or ``{state: 'pending',
    pending}``."""


class ReviewData(ApiModel):
    """``GET /interviews/{id}/review`` (founder only)."""

    interview_id: str
    report_version: int
    #: Latest revision (0 = none yet); send it back as ``expectedRevision``.
    revision: int
    review: HumanReviewView | None
    #: Earlier revisions, newest first.
    history: list[HumanReviewView]
    allowed_areas: list[str]
    question_indexes: list[int]


__all__ = [
    "EvaluationRetryData",
    "HeartbeatData",
    "HumanReviewView",
    "InterviewAvailability",
    "InterviewReportView",
    "InterviewSessionView",
    "InterviewSummary",
    "PendingReport",
    "ReadyReport",
    "ReportResponse",
    "ReviewData",
]
