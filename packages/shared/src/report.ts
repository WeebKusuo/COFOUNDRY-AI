import type {
  AnswerInputMode,
  CodeLanguage,
  CodingTaskKind,
  EvaluationStatus,
  QuestionType,
  SkipReason,
  TestOutcome,
  TranscriptConfidence,
  TurnIntent,
} from './interview.js';
import type {
  CodeReviewDimension,
  CommunicationDimension,
  EvidenceLevel,
  TechnicalDimension,
} from './rubric.js';

/** Interview report DTOs (Phase 10). Both participants read the same report. */

export interface DimensionJudgment {
  level: number | null;
  rationale: string;
  /** Exact quotes from the answer that support the level. */
  evidence: string[];
}

export interface ProvenanceView {
  provider: string;
  model: string | null;
  promptVersion: string;
  evaluatedAt: string;
}

export interface QuestionEvaluationView {
  index: number;
  questionType: QuestionType | null;
  topic: string | null;
  intent: TurnIntent | null;
  difficulty: number | null;
  prompt: string;
  resumeEvidence: string | null;
  answer: {
    text: string;
    inputMode: AnswerInputMode;
    /**
     * The unedited speech-to-text output (voice answers only), to compare with `text` when the
     * candidate corrected the transcript (`edited`).
     */
    transcriptOriginal: string | null;
    transcriptConfidence: TranscriptConfidence | null;
    uncertainSegments: number;
    edited: boolean;
    editRatio: number | null;
    skipped: boolean;
    skipReason: SkipReason | null;
  } | null;
  status: 'evaluated' | 'skipped' | 'not_assessed';
  /** Why the answer was not assessed (e.g. evaluation failed, unclear audio). */
  notAssessedReason: string | null;
  score: number | null;
  dimensions: Record<TechnicalDimension, DimensionJudgment> | null;
  conceptsDemonstrated: string[];
  conceptsMissing: string[];
  incorrectStatements: Array<{ quote: string; issue: string }>;
  strengths: Array<{ point: string; evidence: string }>;
  gaps: Array<{ point: string; kind: 'incorrect' | 'missing_evidence' }>;
  uncertainty: { level: 'low' | 'medium' | 'high'; reasons: string[] } | null;
  transcriptionIssuesSuspected: boolean;
  provenance: ProvenanceView | null;
}

export interface CommunicationReportView {
  status: 'evaluated' | 'not_assessed';
  notAssessedReason: string | null;
  score: number | null;
  dimensions: Record<CommunicationDimension, DimensionJudgment> | null;
  overallFeedback: string;
  strengths: string[];
  suggestions: string[];
  provenance: ProvenanceView | null;
  notice: string;
}

export interface CodingReportView {
  task: {
    taskId: string;
    taskVersion: string;
    title: string;
    kind: CodingTaskKind;
    prompt: string;
    selectionReason: string;
  };
  submission: {
    language: CodeLanguage;
    code: string;
    explanation: string;
    submittedAt: string;
    autoSubmitted: boolean;
  } | null;
  execution: {
    status: 'executed' | 'unavailable' | 'failed' | 'not_run';
    message: string | null;
    compileError: boolean;
    diagnostics: string | null;
  };
  tests: Array<{
    name: string;
    category: 'visible' | 'hidden' | 'performance';
    outcome: TestOutcome;
  }>;
  testsPassed: number;
  testsTotal: number;
  functionalScore: number | null;
  efficiencyScore: number | null;
  review: {
    status: 'evaluated' | 'not_assessed';
    notAssessedReason: string | null;
    dimensions: Record<CodeReviewDimension, DimensionJudgment> | null;
    explanationFeedback: string;
    improvements: string[];
    issues: Array<{ line: number | null; comment: string }>;
    summary: string;
    provenance: ProvenanceView | null;
  };
  qualityScore: number | null;
  score: number | null;
}

export interface InterviewReportView {
  interviewId: string;
  reportVersion: number;
  rubricVersion: string;
  generatedAt: string;
  evaluationStatus: EvaluationStatus;
  retryAllowed: boolean;
  candidate: { displayName: string; demoAccount: boolean };
  briefTitle: string;
  briefVersion: number;
  summary: string;
  overall: {
    score: number | null;
    evidenceLevel: EvidenceLevel;
    basis: Array<'technical' | 'coding'>;
  };
  technical: {
    score: number | null;
    asked: number;
    assessed: number;
    coverage: number;
    byType: Array<{ questionType: QuestionType; score: number | null; count: number }>;
    byDimension: Array<{ dimension: TechnicalDimension; meanLevel: number | null }>;
  };
  questions: QuestionEvaluationView[];
  resumeUnderstanding: {
    projectQuestions: number;
    meanScore: number | null;
    notes: string[];
  };
  strengths: Array<{ point: string; evidence: string; questionIndex: number }>;
  knowledgeGaps: Array<{
    point: string;
    kind: 'incorrect' | 'missing_evidence';
    questionIndex: number;
  }>;
  communication: CommunicationReportView;
  coding: CodingReportView | null;
  methodology: {
    technicalWeights: Record<TechnicalDimension, number>;
    codingWeights: { functional: number; efficiency: number; quality: number };
    overallWeights: { technical: number; coding: number };
    evidenceBands: { strong: number; moderate: number };
    minCoverage: number;
    explanation: string[];
  };
  limitations: string[];
  reviewRecommendations: string[];
  /** Content resembling instructions to the AI was found in candidate-supplied text. */
  injectionFlags: Array<{ source: 'resume' | 'answer' | 'code'; questionIndex: number | null }>;
  notice: string;
  /**
   * Phase 14 overlays (both participants see them): moderator-attributed correction text, the
   * number of open correction cases (shown, never an automatic rejection) and quarantine. A
   * quarantined report hides the disputed AI narrative; source answers and numbers remain.
   */
  corrections?: Array<{ caseId: string; text: string; at: string; by: 'CoFoundry moderator' }>;
  openCorrections?: number;
  quarantine?: { at: string; notice: string } | null;
  /**
   * Read-time trust sections (FastAPI backend; both participants). Computed from the stored
   * report without changing any number. Optional: older servers do not send them.
   */
  skillBreakdown?: SkillBreakdownView;
  reliability?: ReliabilityView;
  /** Founder only: the latest private human review, or null when none was saved. */
  humanReview?: HumanReviewView | null;
}

// --- Trust sections ----------------------------------------------------------------------------

export type SkillAssessmentStatus = 'assessed' | 'partially_assessed' | 'not_assessed';

export const SKILL_ASSESSMENT_STATUS_LABELS: Readonly<Record<SkillAssessmentStatus, string>> = {
  assessed: 'Assessed',
  partially_assessed: 'Partially assessed',
  not_assessed: 'Not assessed',
};

/** Evaluated answers grouped by targeted skill (or by question type when no skill was targeted). */
export interface SkillBreakdownEntry {
  id: string;
  kind: 'role_skill' | 'question_type';
  label: string;
  /** A required skill of the brief. */
  required: boolean;
  questionsAsked: number;
  questionIndexes: number[];
  assessedAnswers: number;
  /** Same rubric aggregation as the technical score; null when nothing was assessed. */
  meanScore: number | null;
  /** Verbatim quotes behind the technical dimension levels. */
  evidenceQuotes: number;
  strengthQuestionIndexes: number[];
  gapQuestionIndexes: number[];
  status: SkillAssessmentStatus;
}

export interface SkillBreakdownView {
  basis: string;
  skills: SkillBreakdownEntry[];
}

/**
 * How much evidence the assessment rests on. NEVER a probability or confidence that the
 * candidate is competent; the UI must not present any number that way.
 */
export type EvidenceStrength = 'strong' | 'moderate' | 'limited' | 'insufficient';

export const EVIDENCE_STRENGTH_LABELS: Readonly<Record<EvidenceStrength, string>> = {
  strong: 'Strong evidence',
  moderate: 'Moderate evidence',
  limited: 'Limited evidence',
  insufficient: 'Insufficient evidence',
};

export interface ReliabilityView {
  evidenceStrength: EvidenceStrength;
  /** Plain-language reasons for the evidence strength. */
  basis: string[];
  measures: {
    questionsAsked: number;
    evaluatedAnswers: number;
    notAssessedAnswers: number;
    skippedQuestions: number;
    technicalCoverage: number;
    judgmentsWithQuotes: number;
    judgmentsTotal: number;
    codeExecuted: boolean;
  };
  /** What was not assessed. `area` is technical | coding | communication | skill:<id>. */
  missingEvidence: Array<{ questionIndex: number | null; area: string; reason: string }>;
  /** Where the AI may be unreliable. `kind` is a ReliabilityCautionKind (or a newer one). */
  cautions: Array<{ questionIndex: number | null; kind: string; message: string }>;
  rules: string[];
  /** Shown verbatim. */
  notice: string;
}

/** Caution kinds the server sends in `reliability.cautions[].kind` (FastAPI interviews/trust.py). */
export type ReliabilityCautionKind =
  | 'low_transcript_confidence'
  | 'transcription_issues_suspected'
  | 'heavily_edited_transcript'
  | 'very_short_answer'
  | 'evaluator_uncertainty_high'
  | 'prompt_injection_flag'
  | 'ai_only_code_review'
  | 'ai_only_communication'
  | 'provider_fallback'
  | 'coding_task_skill_mismatch'
  | 'test_data_provider';

/**
 * Short labels for the caution kinds; the server's `message` carries the explanation. Kept
 * unexported (display only), so it is not part of the TS/Python constants parity snapshot.
 */
const CAUTION_KIND_LABELS: Readonly<Record<ReliabilityCautionKind, string>> = {
  low_transcript_confidence: 'Uncertain speech recognition',
  transcription_issues_suspected: 'Possible transcription errors',
  heavily_edited_transcript: 'Heavily edited transcript',
  very_short_answer: 'Very short answer',
  evaluator_uncertainty_high: 'Evaluator unsure',
  prompt_injection_flag: 'Text aimed at the AI',
  ai_only_code_review: 'AI-only code review',
  ai_only_communication: 'AI-only communication feedback',
  provider_fallback: 'Rule-based fallback',
  coding_task_skill_mismatch: 'Coding task outside the role skills',
  test_data_provider: 'Test data (mock AI)',
};

/** Label of a caution kind; unknown (newer) kinds are shown in plain words. */
export function cautionKindLabel(kind: string): string {
  if (Object.hasOwn(CAUTION_KIND_LABELS, kind)) {
    return CAUTION_KIND_LABELS[kind as ReliabilityCautionKind];
  }
  const words = kind.replace(/[_-]+/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : 'Caution';
}

// --- Founder human review -----------------------------------------------------------------------

export type ReviewVerdict = 'agree' | 'disagree' | 'unsure';
export const REVIEW_VERDICTS: readonly ReviewVerdict[] = ['agree', 'disagree', 'unsure'];
export const REVIEW_VERDICT_LABELS: Readonly<Record<ReviewVerdict, string>> = {
  agree: 'Agree',
  disagree: 'Disagree',
  unsure: 'Unsure',
};

export const ANSWER_CONCERNS = [
  'score_too_high',
  'score_too_low',
  'evidence_misread',
  'transcription_error',
  'question_unfair',
  'other',
] as const;
export type AnswerConcern = (typeof ANSWER_CONCERNS)[number];
export const ANSWER_CONCERN_LABELS: Readonly<Record<AnswerConcern, string>> = {
  score_too_high: 'Score too high',
  score_too_low: 'Score too low',
  evidence_misread: 'Evidence misread',
  transcription_error: 'Transcription error',
  question_unfair: 'Unfair question',
  other: 'Other',
};

export type ReviewDecision = 'advance' | 'hold' | 'decline';
export const REVIEW_DECISIONS: readonly ReviewDecision[] = ['advance', 'hold', 'decline'];
export const REVIEW_DECISION_LABELS: Readonly<Record<ReviewDecision, string>> = {
  advance: 'Advance',
  hold: 'Hold',
  decline: 'Decline',
};

/** technical | coding | communication | overall | skill:<skillBreakdown id> */
export type ReviewArea = string;

export interface AreaReviewInput {
  area: ReviewArea;
  verdict: ReviewVerdict;
  /** The founder's own 0-100 score, optional. */
  humanScore: number | null;
  note: string;
}

export interface AnswerFlagInput {
  questionIndex: number;
  concern: AnswerConcern;
  note: string;
}

/** PUT /interviews/{id}/review */
export interface SaveReviewRequest {
  /** The latest revision you saw (0 when none exists yet). */
  expectedRevision: number;
  areaReviews: AreaReviewInput[];
  answerFlags: AnswerFlagInput[];
  overallNote: string;
  decision: ReviewDecision | null;
}

/** One saved revision of the founder's review, with the AI number next to each item. */
export interface HumanReviewView {
  interviewId: string;
  revision: number;
  reportVersion: number;
  /** The report was re-evaluated after this review was saved. */
  reportChangedSinceReview: boolean;
  areaReviews: Array<AreaReviewInput & { aiScore: number | null }>;
  answerFlags: Array<AnswerFlagInput & { aiScore: number | null }>;
  overallNote: string;
  decision: ReviewDecision | null;
  savedAt: string;
  notice: string;
}

/** GET /interviews/{id}/review (founder only; 404 for anyone else). */
export interface ReviewData {
  interviewId: string;
  reportVersion: number;
  /** Latest revision (0 = none yet); send it back as expectedRevision. */
  revision: number;
  review: HumanReviewView | null;
  /** Earlier revisions, newest first, read-only. */
  history: HumanReviewView[];
  allowedAreas: ReviewArea[];
  questionIndexes: number[];
}

export const REVIEW_LIMITS = {
  noteMax: 2000,
  overallNoteMax: 4000,
  scoreMin: 0,
  scoreMax: 100,
  areasMax: 40,
  flagsMax: 60,
} as const;

/** A report that is not finished yet: sources are visible, numbers are null. */
export interface PendingReportView {
  interviewId: string;
  evaluationStatus: EvaluationStatus;
  retryAllowed: boolean;
  message: string;
}

export type ReportResponse =
  | { state: 'ready'; report: InterviewReportView }
  | { state: 'pending'; pending: PendingReportView };
