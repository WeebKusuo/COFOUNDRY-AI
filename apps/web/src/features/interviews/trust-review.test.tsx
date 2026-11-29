import { describe, expect, it, vi } from 'vitest';
import { cleanup, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  EVIDENCE_STRENGTH_LABELS,
  type EvidenceStrength,
  type HumanReviewView,
  type InterviewReportView,
  type InterviewSessionView,
  type QuestionEvaluationView,
  type ReviewData,
} from '@cofoundry/shared';
import { renderRoute, renderWithProviders } from '../../test/render';
import { demoUser, installFakeApi } from '../../test/fake-api';
import { ReportView } from './ReportView';
import { reviewAreaLabel } from './HumanReview';

vi.mock('./monaco-setup', () => {
  throw new Error('no monaco in tests');
});

const ID = 'a'.repeat(24);
const NOTICE =
  'This describes how much evidence the assessment rests on. It is NOT a probability that the candidate is competent.';
const ok = (data: unknown, status = 200) => ({ status, body: { data, requestId: 'r' } });

function question(index: number, prompt: string, score: number | null): QuestionEvaluationView {
  return {
    index,
    questionType: 'resume_project',
    topic: 't',
    intent: 'new_topic',
    difficulty: 2,
    prompt,
    resumeEvidence: null,
    answer: {
      text: 'An answer.',
      inputMode: 'typed',
      transcriptOriginal: null,
      transcriptConfidence: null,
      uncertainSegments: 0,
      edited: false,
      editRatio: null,
      skipped: false,
      skipReason: null,
    },
    status: 'evaluated',
    notAssessedReason: null,
    score,
    dimensions: null,
    conceptsDemonstrated: [],
    conceptsMissing: [],
    incorrectStatements: [],
    strengths: [],
    gaps: [],
    uncertainty: null,
    transcriptionIssuesSuspected: false,
    provenance: null,
  };
}

function report(over: Partial<InterviewReportView> = {}): InterviewReportView {
  return {
    interviewId: ID,
    reportVersion: 2,
    rubricVersion: 'rubric-interview-v1',
    generatedAt: '',
    evaluationStatus: 'succeeded',
    retryAllowed: false,
    candidate: { displayName: 'Asha', demoAccount: true },
    briefTitle: 'PayPilot',
    briefVersion: 1,
    summary: 'Asha answered 2 questions.',
    overall: { score: 70, evidenceLevel: 'moderate', basis: ['technical'] },
    technical: { score: 70, asked: 2, assessed: 2, coverage: 1, byType: [], byDimension: [] },
    questions: [
      question(0, 'Walk me through the API.', 75),
      question(3, 'How do retries work?', 65),
    ],
    resumeUnderstanding: { projectQuestions: 2, meanScore: 70, notes: [] },
    strengths: [],
    knowledgeGaps: [],
    communication: {
      status: 'not_assessed',
      notAssessedReason: 'Not assessed.',
      score: null,
      dimensions: null,
      overallFeedback: '',
      strengths: [],
      suggestions: [],
      provenance: null,
      notice: 'Separate.',
    },
    coding: null,
    methodology: {
      technicalWeights: {
        correctness: 0.3,
        relevance: 0.1,
        reasoning: 0.2,
        practical_understanding: 0.15,
        specificity: 0.15,
        consistency: 0.1,
      },
      codingWeights: { functional: 0.6, efficiency: 0.15, quality: 0.25 },
      overallWeights: { technical: 0.6, coding: 0.4 },
      evidenceBands: { strong: 75, moderate: 50 },
      minCoverage: 0.6,
      explanation: [],
    },
    limitations: [],
    reviewRecommendations: [],
    injectionFlags: [],
    notice: 'Experimental AI-assisted assessment.',
    reliability: {
      evidenceStrength: 'limited',
      basis: ['2 of 2 answers were evaluated (fewer than 4).'],
      measures: {
        questionsAsked: 2,
        evaluatedAnswers: 2,
        notAssessedAnswers: 0,
        skippedQuestions: 0,
        technicalCoverage: 1,
        judgmentsWithQuotes: 5,
        judgmentsTotal: 12,
        codeExecuted: false,
      },
      missingEvidence: [
        { questionIndex: null, area: 'coding', reason: 'The coding task was not completed.' },
        {
          questionIndex: null,
          area: 'skill:mongodb',
          reason: 'No question targeted this required skill.',
        },
      ],
      cautions: [
        {
          questionIndex: 3,
          kind: 'very_short_answer',
          message: 'The answer is very short, so there is little to judge it by.',
        },
      ],
      rules: ['limited: otherwise'],
      notice: NOTICE,
    },
    skillBreakdown: {
      basis: 'Questions are grouped by the skills the interviewer targeted.',
      skills: [
        {
          id: 'nodejs',
          kind: 'role_skill',
          label: 'Node.js',
          required: true,
          questionsAsked: 2,
          questionIndexes: [0, 3],
          assessedAnswers: 2,
          meanScore: 70,
          evidenceQuotes: 5,
          strengthQuestionIndexes: [0],
          gapQuestionIndexes: [3],
          status: 'assessed',
        },
        {
          id: 'mongodb',
          kind: 'role_skill',
          label: 'MongoDB',
          required: true,
          questionsAsked: 0,
          questionIndexes: [],
          assessedAnswers: 0,
          meanScore: null,
          evidenceQuotes: 0,
          strengthQuestionIndexes: [],
          gapQuestionIndexes: [],
          status: 'not_assessed',
        },
      ],
    },
    humanReview: null,
    ...over,
  };
}

const founderUser = demoUser(['founder']);

function session(): InterviewSessionView {
  return {
    id: ID,
    briefId: 'b'.repeat(24),
    briefVersion: 1,
    briefTitle: 'PayPilot',
    status: 'submitted',
    evaluationStatus: 'succeeded',
    candidateUserId: 'c'.repeat(24),
    founderUserId: founderUser.id,
    candidate: { displayName: 'Asha', demoAccount: true },
    founder: { displayName: 'Rohan', demoAccount: true },
    invitedAt: new Date().toISOString(),
    expiresAt: new Date().toISOString(),
    submittedAt: new Date().toISOString(),
    allowedActions: ['view_report'],
    viewerRole: 'founder',
    serverNow: new Date().toISOString(),
    brief: null,
    fullBrief: null,
    briefAccessAcknowledgedAt: null,
    acceptedAt: null,
    startedAt: null,
    conversationDeadline: null,
    codingDeadline: null,
    globalDeadline: null,
    consent: null,
    cancellationReason: null,
    readiness: {
      resume: { ready: true, resumeVersion: 1 },
      questions: {
        status: 'ready',
        plannedCount: 7,
        basedOn: { projects: [], technologies: [] },
        resumeVersion: 1,
        message: null,
      },
      speechToText: { available: true, message: null },
      textToSpeech: { available: false, message: null },
      interviewer: { available: true, message: null, providers: [] },
      codeExecution: { available: true, message: null },
      approximateMinutes: 40,
    },
    turns: [],
    currentTurnIndex: null,
    generation: { status: 'idle', message: null },
    coding: null,
    activeElsewhere: false,
    currentProfileRevision: 3,
    reportAvailable: true,
    progress: {
      stage: 'complete',
      questionsAsked: 2,
      questionsAnswered: 2,
      maxQuestions: 10,
      minQuestions: 6,
      topicsCovered: [],
    },
  } as unknown as InterviewSessionView;
}

function saved(revision: number, over: Partial<HumanReviewView> = {}): HumanReviewView {
  return {
    interviewId: ID,
    revision,
    reportVersion: 2,
    reportChangedSinceReview: false,
    areaReviews: [],
    answerFlags: [],
    overallNote: '',
    decision: null,
    savedAt: new Date().toISOString(),
    notice: 'Your private review.',
    ...over,
  };
}

function reviewData(over: Partial<ReviewData> = {}): ReviewData {
  return {
    interviewId: ID,
    reportVersion: 2,
    revision: 0,
    review: null,
    history: [],
    allowedAreas: ['technical', 'communication', 'overall', 'skill:nodejs', 'skill:mongodb'],
    questionIndexes: [0, 3],
    ...over,
  };
}

function founderApi(
  getReview: () => ReviewData,
  put: (body: unknown) => { status: number; body?: unknown },
) {
  const puts: unknown[] = [];
  const routes = (m: string, p: string, body: unknown) => {
    if (p === `/interviews/${ID}`) return ok(session());
    if (p === `/interviews/${ID}/report`) return ok({ state: 'ready', report: report() });
    if (p === `/interviews/${ID}/review` && m === 'GET') return ok(getReview());
    if (p === `/interviews/${ID}/review` && m === 'PUT') {
      puts.push(body);
      return put(body);
    }
    return undefined;
  };
  return { routes, puts };
}

describe('report trust sections (both viewers)', () => {
  it('shows evidence strength, the notice verbatim, cautions linked to questions and skills', async () => {
    installFakeApi();
    renderWithProviders(<ReportView report={report()} />);
    const rel = screen.getByRole('region', { name: /How much evidence this rests on/ });
    expect(within(rel).getByText('Limited evidence')).toBeInTheDocument();
    expect(within(rel).getByText(NOTICE)).toBeInTheDocument();
    expect(within(rel).getByText(/AI scores support human judgement/)).toBeInTheDocument();
    expect(within(rel).getByText('The coding task was not completed.')).toBeInTheDocument();
    const cautions = within(rel).getByRole('list', { name: 'Cautions' });
    // Question index 3 is the second question of the report.
    expect(within(cautions).getByRole('link', { name: 'Question 2' })).toHaveAttribute(
      'href',
      '#question-3',
    );
    expect(document.getElementById('question-3')).not.toBeNull();
    // No number is presented as a confidence or probability.
    expect(rel.textContent).not.toMatch(/confiden|probabilit(y|ies) of/i);

    const skills = screen.getByRole('region', { name: 'Skill-by-skill evidence' });
    expect(within(skills).getByText('1 required skill was not assessed')).toBeInTheDocument();
    const mongo = within(skills)
      .getByRole('rowheader', { name: /MongoDB/ })
      .closest('tr')!;
    expect(mongo).toHaveTextContent('Required skill not assessed');
    expect(mongo).toHaveTextContent('Not assessed');
    const node = within(skills)
      .getByRole('rowheader', { name: /Node\.js/ })
      .closest('tr')!;
    expect(node).toHaveTextContent('2 of 2 assessed');
    expect(node).toHaveTextContent('70.00');
    expect(within(node).getByRole('link', { name: 'Question 1' })).toHaveAttribute(
      'href',
      '#question-0',
    );
  });

  it('never shows the founder review to the candidate', () => {
    installFakeApi();
    renderWithProviders(<ReportView report={report()} />);
    expect(screen.queryByRole('region', { name: /Your review/ })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Question this assessment' }),
    ).not.toBeInTheDocument();
  });
});

describe('report findings per answer', () => {
  function withFindings(): InterviewReportView {
    const first = {
      ...question(0, 'Walk me through the API.', 75),
      strengths: [
        { point: 'Explains idempotent retries', evidence: 'we key every retry by request id' },
      ],
      gaps: [
        { point: 'Says HTTP 500 is always safe to retry', kind: 'incorrect' as const },
        { point: 'Did not cover monitoring', kind: 'missing_evidence' as const },
      ],
      conceptsDemonstrated: ['idempotency keys'],
      conceptsMissing: ['dead-letter queues'],
    };
    return report({
      questions: [first, question(3, 'How do retries work?', 65)],
      strengths: [
        {
          point: 'Explains idempotent retries',
          evidence: 'we key every retry by request id',
          questionIndex: 0,
        },
      ],
      knowledgeGaps: [
        { point: 'Did not cover monitoring', kind: 'missing_evidence', questionIndex: 0 },
      ],
    });
  }

  it('a skill strength link reaches the strength on that question card', async () => {
    installFakeApi();
    renderWithProviders(<ReportView report={withFindings()} />);
    const skills = screen.getByRole('region', { name: 'Skill-by-skill evidence' });
    const node = within(skills)
      .getByRole('rowheader', { name: /Node\.js/ })
      .closest('tr')!;
    // The Strengths column (second to last cell) links to question index 0.
    const cells = within(node).getAllByRole('cell');
    const link = within(cells[cells.length - 2]!).getByRole('link', { name: 'Question 1' });
    const target = document.getElementById(link.getAttribute('href')!.slice(1))!;
    await userEvent.click(link);
    const card = within(target).getByRole('article', { name: 'Question 1' });
    const strength = within(card).getByText(/Explains idempotent retries/);
    expect(strength).toBeVisible();
    expect(strength).toHaveTextContent('we key every retry by request id');
    // Gaps keep the incorrect vs missing-evidence wording.
    expect(within(card).getByText(/Says HTTP 500 is always safe to retry/)).toHaveTextContent(
      '(incorrect)',
    );
    expect(within(card).getByText(/Did not cover monitoring/)).toHaveTextContent(
      'no evidence given — not the same as wrong',
    );
  });

  it('a link to a not-assessed answer lands on its findings, marked as not counted', async () => {
    // The evaluator's correctness quote was not verbatim: the score is withheld, but the answer
    // keeps its quoted strengths and gaps, which the combined lists and skill table link to.
    installFakeApi();
    const withheld: QuestionEvaluationView = {
      ...question(0, 'Walk me through the API.', null),
      status: 'not_assessed',
      notAssessedReason: 'The evaluation could not be verified against the answer.',
      strengths: [{ point: 'Names the retry key', evidence: 'we key every retry by request id' }],
      gaps: [{ point: 'Did not cover monitoring', kind: 'missing_evidence' }],
      conceptsDemonstrated: ['idempotency keys'],
    };
    renderWithProviders(
      <ReportView
        report={report({
          questions: [withheld, question(3, 'How do retries work?', 65)],
          strengths: [
            {
              point: 'Names the retry key',
              evidence: 'we key every retry by request id',
              questionIndex: 0,
            },
          ],
        })}
      />,
    );
    const strengths = screen.getByRole('region', { name: 'Evidence-backed strengths' });
    const link = within(strengths).getByRole('link', { name: 'Question 1' });
    await userEvent.click(link);
    const card = within(document.getElementById('question-0')!).getByRole('article', {
      name: 'Question 1',
    });
    expect(within(card).getByText(/Not assessed:/)).toBeVisible();
    expect(within(card).getByText(/Names the retry key/)).toHaveTextContent(
      'we key every retry by request id',
    );
    expect(within(card).getByText(/Did not cover monitoring/)).toHaveTextContent(
      'no evidence given — not the same as wrong',
    );
    expect(within(card).getByText(/not counted in any score/)).toBeVisible();
    expect(within(card).getByRole('list', { name: 'Concepts demonstrated' })).toHaveTextContent(
      'idempotency keys',
    );
    // Evaluated answers carry no such note.
    const second = screen.getByRole('article', { name: 'Question 2' });
    expect(within(second).queryByText(/not counted in any score/)).not.toBeInTheDocument();
  });

  it('links the combined strengths and gaps to their question and shows concepts', async () => {
    installFakeApi();
    renderWithProviders(<ReportView report={withFindings()} />);
    const strengths = screen.getByRole('region', { name: 'Evidence-backed strengths' });
    expect(within(strengths).getByRole('link', { name: 'Question 1' })).toHaveAttribute(
      'href',
      '#question-0',
    );
    const gaps = screen.getByRole('region', { name: 'Knowledge gaps' });
    expect(within(gaps).getByRole('link', { name: 'Question 1' })).toHaveAttribute(
      'href',
      '#question-0',
    );
    const card = screen.getByRole('article', { name: 'Question 1' });
    await userEvent.click(within(card).getByRole('button', { name: 'Show evaluation' }));
    expect(within(card).getByRole('list', { name: 'Concepts demonstrated' })).toHaveTextContent(
      'idempotency keys',
    );
    expect(within(card).getByRole('list', { name: 'Concepts missing' })).toHaveTextContent(
      'dead-letter queues',
    );
  });

  it('shows coding diagnostics, review comments, explanation feedback and communication strengths', () => {
    installFakeApi();
    const r = report({
      communication: {
        ...report().communication,
        status: 'evaluated',
        notAssessedReason: null,
        score: 60,
        overallFeedback: 'Clear overall.',
        strengths: ['Structured answers'],
        suggestions: ['Slow down a little'],
      },
      coding: {
        task: {
          taskId: 't1',
          taskVersion: '1',
          title: 'Dedupe events',
          kind: 'implement',
          prompt: 'Remove duplicates.',
          selectionReason: 'Matches the brief.',
        },
        submission: null,
        execution: {
          status: 'failed',
          message: 'The solution did not compile.',
          compileError: true,
          diagnostics: 'SyntaxError: Unexpected token (3:4)',
        },
        tests: [],
        testsPassed: 0,
        testsTotal: 4,
        functionalScore: 0,
        efficiencyScore: null,
        review: {
          status: 'evaluated',
          notAssessedReason: null,
          dimensions: null,
          explanationFeedback: 'The explanation matches the code.',
          improvements: ['Handle empty input'],
          issues: [{ line: 3, comment: 'Missing closing bracket.' }],
          summary: 'A reasonable start.',
          provenance: null,
        },
        qualityScore: 40,
        score: 10,
      } as unknown as NonNullable<InterviewReportView['coding']>,
    });
    renderWithProviders(<ReportView report={r} />);
    const coding = screen.getByRole('region', { name: /Coding task: Dedupe events/ });
    expect(within(coding).getByText('SyntaxError: Unexpected token (3:4)')).toBeInTheDocument();
    expect(within(coding).getByText('Missing closing bracket.').closest('li')).toHaveTextContent(
      'Line 3: Missing closing bracket.',
    );
    expect(within(coding).getByText('The explanation matches the code.')).toBeInTheDocument();
    expect(within(coding).getByText('Handle empty input')).toBeInTheDocument();
    const comm = screen.getByRole('region', { name: 'English communication feedback' });
    expect(within(comm).getByText('Structured answers')).toBeInTheDocument();
    expect(within(comm).getByText('Slow down a little')).toBeInTheDocument();
  });
});

describe('labels on the report', () => {
  it('labels the overall tile as an AI score band; evidence wording comes from reliability only', () => {
    installFakeApi();
    renderWithProviders(<ReportView report={report()} />);
    expect(screen.getByText('Middle AI score band')).toBeInTheDocument();
    const rel = screen.getByRole('region', { name: /How much evidence this rests on/ });
    const strengthLabels = screen.getAllByText(/^(Strong|Moderate|Limited|Insufficient) evidence$/);
    // Once on the overall tile and once in the reliability section, always the same label.
    expect(strengthLabels).toHaveLength(2);
    const tile = screen.getByText('Overall technical assessment').parentElement!;
    expect(tile).toContainElement(strengthLabels[0]!);
    expect(rel).toContainElement(strengthLabels[1]!);
    expect(strengthLabels.map((l) => l.textContent)).toEqual([
      'Limited evidence',
      'Limited evidence',
    ]);
    expect(screen.queryByText(/Mixed evidence|Strong evidence in this interview/)).toBeNull();
  });

  it('the overall tile’s evidence label always matches reliability.evidenceStrength', () => {
    const strengths: EvidenceStrength[] = ['strong', 'moderate', 'limited', 'insufficient'];
    for (const strength of strengths) {
      installFakeApi();
      // The band and the evidence strength are independent: keep the band fixed.
      renderWithProviders(
        <ReportView
          report={report({ reliability: { ...report().reliability!, evidenceStrength: strength } })}
        />,
      );
      const tile = screen.getByText('Overall technical assessment').parentElement!;
      expect(tile).toHaveTextContent('Middle AI score band');
      expect(within(tile).getByText(/evidence$/)).toHaveTextContent(
        EVIDENCE_STRENGTH_LABELS[strength],
      );
      const labels = screen.getAllByText(/^(Strong|Moderate|Limited|Insufficient) evidence$/);
      expect(new Set(labels.map((l) => l.textContent))).toEqual(
        new Set([EVIDENCE_STRENGTH_LABELS[strength]]),
      );
      cleanup();
    }
  });

  it('shows no evidence label on the tile when the server sends no reliability section', () => {
    installFakeApi();
    renderWithProviders(<ReportView report={report({ reliability: undefined })} />);
    const tile = screen.getByText('Overall technical assessment').parentElement!;
    expect(tile).toHaveTextContent('Middle AI score band');
    expect(
      within(tile).queryByText(/^(Strong|Moderate|Limited|Insufficient) evidence$/),
    ).toBeNull();
  });

  it('shows catalogue skill labels, not raw ids, in the breakdown, reliability and review', () => {
    installFakeApi();
    const r = report({
      skillBreakdown: {
        basis: 'Grouped by targeted skill.',
        skills: [
          {
            id: 'rest-api',
            kind: 'role_skill',
            label: 'rest-api',
            required: true,
            questionsAsked: 0,
            questionIndexes: [],
            assessedAnswers: 0,
            meanScore: null,
            evidenceQuotes: 0,
            strengthQuestionIndexes: [],
            gapQuestionIndexes: [],
            status: 'not_assessed',
          },
        ],
      },
      reliability: {
        ...report().reliability!,
        missingEvidence: [
          {
            questionIndex: null,
            area: 'skill:rest-api',
            reason: 'No question targeted this required skill.',
          },
        ],
      },
    });
    renderWithProviders(<ReportView report={r} />);
    const skills = screen.getByRole('region', { name: 'Skill-by-skill evidence' });
    expect(within(skills).getByRole('rowheader', { name: /REST APIs/ })).toBeInTheDocument();
    expect(
      within(skills).getByText(/REST APIs: the interview gives no evidence/),
    ).toBeInTheDocument();
    expect(skills).not.toHaveTextContent('rest-api');
    const rel = screen.getByRole('region', { name: /How much evidence this rests on/ });
    expect(within(rel).getByText(/Skill: REST APIs/)).toBeInTheDocument();
    expect(reviewAreaLabel('skill:rest-api', r)).toBe('Skill: REST APIs');
  });
});

describe('edited voice answers', () => {
  function voiceAnswer(over: Partial<NonNullable<QuestionEvaluationView['answer']>>) {
    const q = question(0, 'Walk me through the API.', 75);
    return {
      ...q,
      answer: {
        ...q.answer!,
        text: 'We retry with an idempotency key.',
        inputMode: 'voice' as const,
        transcriptConfidence: 'medium' as const,
        ...over,
      },
    };
  }

  it('lets either participant compare the submitted answer with the original transcript', async () => {
    installFakeApi();
    const r = report({
      questions: [
        voiceAnswer({
          edited: true,
          editRatio: 0.2,
          transcriptOriginal: 'We retry with an idem potency key.',
        }),
      ],
    });
    renderWithProviders(<ReportView report={r} />);
    const card = screen.getByRole('article', { name: 'Question 1' });
    expect(within(card).getByText('We retry with an idempotency key.')).toBeInTheDocument();
    const toggle = within(card).getByRole('button', { name: 'Show original transcript' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(within(card).queryByLabelText('Original transcript')).toBeNull();
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(within(card).getByLabelText('Original transcript')).toHaveTextContent(
      'We retry with an idem potency key.',
    );
    await userEvent.click(within(card).getByRole('button', { name: 'Hide original transcript' }));
    expect(within(card).queryByLabelText('Original transcript')).toBeNull();
  });

  it('offers no toggle for unedited or typed answers', () => {
    installFakeApi();
    const r = report({
      questions: [
        voiceAnswer({ edited: false, transcriptOriginal: 'We retry with an idempotency key.' }),
        question(3, 'How do retries work?', 65),
      ],
    });
    renderWithProviders(<ReportView report={r} />);
    expect(screen.queryByRole('button', { name: 'Show original transcript' })).toBeNull();
  });
});

describe('trust sections under quarantine and caution labels', () => {
  const QUARANTINE_BASIS =
    "This report is quarantined after a dispute: the quoted evidence, the evaluator's rationales and its uncertainty notes are hidden while it is under review. The counts above describe the original evaluation.";

  it('shows the quarantine note apart and leaves out the strength and gap links', () => {
    installFakeApi();
    const base = report();
    const r = report({
      quarantine: {
        at: '2026-11-01T10:00:00.000Z',
        notice: 'Hidden while a moderator reviews it.',
      },
      reliability: { ...base.reliability!, basis: [...base.reliability!.basis, QUARANTINE_BASIS] },
      skillBreakdown: {
        basis: `${base.skillBreakdown!.basis} While the report is quarantined, the quotes behind these counts and the links to strengths and gaps are hidden.`,
        skills: base.skillBreakdown!.skills.map((s) => ({
          ...s,
          strengthQuestionIndexes: [],
          gapQuestionIndexes: [],
        })),
      },
    });
    renderWithProviders(<ReportView report={r} />);
    const rel = screen.getByRole('region', { name: /How much evidence this rests on/ });
    const note = within(rel)
      .getByText('Quoted evidence hidden during moderator review')
      .closest('div')!;
    expect(note).toHaveTextContent(QUARANTINE_BASIS);
    // The other reasons stay in the list; the note is not repeated there.
    const reasons = within(rel).getByText('2 of 2 answers were evaluated (fewer than 4).');
    expect(reasons.closest('ul')).not.toHaveTextContent('quarantined');
    // Numbers and the evidence strength are unchanged.
    expect(within(rel).getByText('Limited evidence')).toBeInTheDocument();

    const skills = screen.getByRole('region', { name: 'Skill-by-skill evidence' });
    expect(within(skills).getByText(/links to strengths and gaps are hidden/)).toBeInTheDocument();
    expect(within(skills).queryByRole('columnheader', { name: 'Strengths' })).toBeNull();
    expect(within(skills).queryByRole('columnheader', { name: 'Gaps' })).toBeNull();
    expect(within(skills).getByRole('columnheader', { name: 'Quotes' })).toBeInTheDocument();
    expect(within(skills).queryByRole('link', { name: /Question/ })).toBeNull();
  });

  it('keeps the strength and gap columns for a report that is not quarantined', () => {
    installFakeApi();
    renderWithProviders(<ReportView report={report()} />);
    const skills = screen.getByRole('region', { name: 'Skill-by-skill evidence' });
    expect(within(skills).getByRole('columnheader', { name: 'Strengths' })).toBeInTheDocument();
    expect(within(skills).getByRole('columnheader', { name: 'Gaps' })).toBeInTheDocument();
    const rel = screen.getByRole('region', { name: /How much evidence this rests on/ });
    expect(within(rel).queryByText('Quoted evidence hidden during moderator review')).toBeNull();
  });

  it('labels each caution by kind, including a coding task outside the role skills', () => {
    installFakeApi();
    const r = report({
      reliability: {
        ...report().reliability!,
        cautions: [
          {
            questionIndex: null,
            kind: 'coding_task_skill_mismatch',
            message:
              'The coding task "Dedupe events" exercises none of the required skills of the role, so its result says little about them.',
          },
          { questionIndex: 3, kind: 'very_short_answer', message: 'The answer is very short.' },
          { questionIndex: null, kind: 'some_newer_kind', message: 'Something new.' },
        ],
      },
    });
    renderWithProviders(<ReportView report={r} />);
    const cautions = screen.getByRole('list', { name: 'Cautions' });
    const items = within(cautions).getAllByRole('listitem');
    expect(within(items[0]!).getByText('Coding task outside the role skills')).toBeInTheDocument();
    expect(items[0]).toHaveTextContent(/exercises none of the required skills/);
    expect(within(items[1]!).getByText('Very short answer')).toBeInTheDocument();
    expect(within(items[2]!).getByText('Some newer kind')).toBeInTheDocument();
  });
});

describe('founder human review', () => {
  it('records verdicts next to the AI scores, a question flag and a decision', async () => {
    const a = founderApi(
      () => reviewData(),
      () => ok(saved(1, { decision: 'hold' })),
    );
    installFakeApi({ user: founderUser, routes: a.routes });
    renderRoute(`/founder/interviews/${ID}`);

    const panel = await screen.findByRole('region', { name: /Your review/ });
    expect(within(panel).getByText(/Private to you/)).toBeInTheDocument();
    expect(within(panel).getByText(/never changes the AI scores/)).toBeInTheDocument();
    const technical = await within(panel).findByRole('group', { name: /Technical answers/ });
    expect(technical).toHaveTextContent('AI score 70.00');

    await userEvent.click(within(technical).getByRole('radio', { name: 'Disagree' }));
    await userEvent.type(within(technical).getByLabelText(/Your score/), '55');
    await userEvent.type(within(technical).getByLabelText(/Note/), 'Retries were shallow.');

    // Flag the second question from its card.
    const card = screen.getByRole('article', { name: 'Question 2' });
    await userEvent.click(within(card).getByRole('button', { name: 'Question this assessment' }));
    await userEvent.selectOptions(
      within(card).getByLabelText(/What concerns you/),
      'evidence_misread',
    );
    await userEvent.click(within(card).getByRole('button', { name: 'Add to my review' }));
    expect(within(card).getByText('Evidence misread')).toBeInTheDocument();
    expect(within(panel).getByRole('list', { name: 'Questioned answers' })).toHaveTextContent(
      'Question 2 · Evidence misread · AI score 65.00',
    );

    await userEvent.click(within(panel).getByRole('radio', { name: 'Hold' }));
    expect(within(panel).getByText('Unsaved changes')).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole('button', { name: 'Save review' }));

    expect(await within(panel).findByText('Saved as revision 1.')).toBeInTheDocument();
    expect(a.puts[0]).toEqual({
      expectedRevision: 0,
      areaReviews: [
        { area: 'technical', verdict: 'disagree', humanScore: 55, note: 'Retries were shallow.' },
      ],
      answerFlags: [{ questionIndex: 3, concern: 'evidence_misread', note: '' }],
      overallNote: '',
      decision: 'hold',
    });
  });

  it('validates the human score range before saving', async () => {
    const a = founderApi(
      () => reviewData(),
      () => ok(saved(1)),
    );
    installFakeApi({ user: founderUser, routes: a.routes });
    renderRoute(`/founder/interviews/${ID}`);
    const panel = await screen.findByRole('region', { name: /Your review/ });
    const overall = await within(panel).findByRole('group', {
      name: /Overall technical assessment/,
    });
    await userEvent.click(within(overall).getByRole('radio', { name: 'Agree' }));
    await userEvent.type(within(overall).getByLabelText(/Your score/), '140');
    await userEvent.click(within(panel).getByRole('button', { name: 'Save review' }));
    expect(within(overall).getByText(/whole number from 0 to 100/)).toBeInTheDocument();
    expect(a.puts).toHaveLength(0);
  });

  it('handles VERSION_CONFLICT: refetches, explains, and saves on top of the latest revision', async () => {
    let current = reviewData();
    const a = founderApi(
      () => current,
      (body) =>
        (body as { expectedRevision: number }).expectedRevision === current.revision
          ? ok(saved(current.revision + 1))
          : {
              status: 409,
              body: {
                error: { code: 'VERSION_CONFLICT', message: 'This review changed.' },
                requestId: 'r',
              },
            },
    );
    installFakeApi({ user: founderUser, routes: a.routes });
    renderRoute(`/founder/interviews/${ID}`);
    const panel = await screen.findByRole('region', { name: /Your review/ });
    await within(panel).findByLabelText(/Overall note/);
    // Another tab saves revision 1 meanwhile.
    current = reviewData({
      revision: 1,
      review: saved(1, { overallNote: 'From the other tab', decision: 'advance' }),
    });
    await userEvent.type(within(panel).getByLabelText(/Overall note/), 'My note');
    await userEvent.click(within(panel).getByRole('button', { name: 'Save review' }));

    expect(
      await within(panel).findByText('Your review changed somewhere else'),
    ).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole('button', { name: 'Keep my edits' }));
    expect(within(panel).getByLabelText(/Overall note/)).toHaveValue('My note');
    await userEvent.click(within(panel).getByRole('button', { name: 'Save review' }));
    expect(await within(panel).findByText('Saved as revision 2.')).toBeInTheDocument();
    expect((a.puts[0] as { expectedRevision: number }).expectedRevision).toBe(0);
    expect((a.puts[1] as { expectedRevision: number }).expectedRevision).toBe(1);
  });

  it('warns when the report changed since the review and shows earlier revisions read-only', async () => {
    const a = founderApi(
      () =>
        reviewData({
          revision: 2,
          review: saved(2, { reportVersion: 1, reportChangedSinceReview: true, decision: 'hold' }),
          history: [
            saved(1, {
              reportVersion: 1,
              areaReviews: [
                { area: 'technical', verdict: 'agree', humanScore: null, note: '', aiScore: 68 },
              ],
            }),
          ],
        }),
      () => ok(saved(3)),
    );
    installFakeApi({ user: founderUser, routes: a.routes });
    renderRoute(`/founder/interviews/${ID}`);
    const panel = await screen.findByRole('region', { name: /Your review/ });
    expect(
      await within(panel).findByText('The report changed since your last review'),
    ).toBeInTheDocument();
    expect(within(panel).getByText('Earlier revisions (read-only)')).toBeInTheDocument();
    expect(within(panel).getByText('Revision 1')).toBeInTheDocument();
    expect(within(panel).getByText(/Technical answers: Agree \(AI 68\.00\)/)).toBeInTheDocument();
    expect(within(panel).getByRole('radio', { name: 'Hold' })).toBeChecked();
  });
});
