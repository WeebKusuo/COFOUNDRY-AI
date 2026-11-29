import { AlertTriangle, CircleSlash, ShieldQuestion } from 'lucide-react';
import {
  EVIDENCE_STRENGTH_LABELS,
  SKILL_ASSESSMENT_STATUS_LABELS,
  SKILL_LABELS,
  cautionKindLabel,
  formatScore,
  type EvidenceStrength,
  type InterviewReportView,
  type ReliabilityView,
  type SkillAssessmentStatus,
  type SkillBreakdownEntry,
  type SkillBreakdownView,
  type SkillId,
} from '@cofoundry/shared';
import { Alert, Badge, Card, CardHeader, type BadgeTone } from '../../components/ui';
import { cn } from '../../lib/cn';

/**
 * Read-time trust sections of a report, shown to both participants. They describe how much
 * evidence the assessment rests on and where it is thin. Nothing here is — or is presented as —
 * a confidence or probability that the candidate is competent.
 */

/** Anchor id of a question card in the report. */
export const questionAnchor = (index: number) => `question-${index}`;

/** Question number as shown in the report (1-based position), keyed by question index. */
export function questionNumbers(r: InterviewReportView): Map<number, number> {
  return new Map(r.questions.map((q, i) => [q.index, i + 1]));
}

export function QuestionLink({ index, numbers }: { index: number; numbers: Map<number, number> }) {
  const n = numbers.get(index);
  if (n === undefined) return null;
  return (
    <a
      href={`#${questionAnchor(index)}`}
      className="font-medium whitespace-nowrap text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
    >
      Question {n}
    </a>
  );
}

/**
 * Display name of a skill-breakdown row. The server may send the catalogue id as the label for
 * role skills ("rest-api"); show the catalogue label ("REST APIs") instead.
 */
export function skillEntryLabel(entry: Pick<SkillBreakdownEntry, 'id' | 'kind' | 'label'>): string {
  if (entry.kind === 'role_skill' && Object.hasOwn(SKILL_LABELS, entry.id)) {
    return SKILL_LABELS[entry.id as SkillId];
  }
  return entry.label;
}

/** Label of a `skill:<id>` area (or a skill id) using the report's skill breakdown. */
export function skillAreaLabel(id: string, skills: SkillBreakdownView | undefined): string {
  const entry = skills?.skills.find((s) => s.id === id);
  if (entry) return skillEntryLabel(entry);
  return Object.hasOwn(SKILL_LABELS, id) ? SKILL_LABELS[id as SkillId] : id;
}

const STRENGTH_TONE: Record<EvidenceStrength, BadgeTone> = {
  strong: 'brand',
  moderate: 'info',
  limited: 'caution',
  insufficient: 'danger',
};

/** The reliability section's evidence strength, the only "evidence" label of a report. */
export function EvidenceStrengthBadge({ strength }: { strength: EvidenceStrength }) {
  return <Badge tone={STRENGTH_TONE[strength]}>{EVIDENCE_STRENGTH_LABELS[strength]}</Badge>;
}

function areaLabel(area: string, skills: SkillBreakdownView | undefined): string {
  if (area.startsWith('skill:')) {
    const id = area.slice('skill:'.length);
    return `Skill: ${skillAreaLabel(id, skills)}`;
  }
  return (
    { technical: 'Technical answers', coding: 'Coding', communication: 'Communication' }[area] ??
    area
  );
}

export function ReliabilityPanel({ report: r }: { report: InterviewReportView }) {
  const rel: ReliabilityView | undefined = r.reliability;
  if (!rel) return null;
  const numbers = questionNumbers(r);
  const m = rel.measures;
  // A quarantined report's basis ends with the server's quarantine note; it is shown apart,
  // below the counts it refers to.
  const quarantineNote = r.quarantine && rel.basis.length ? rel.basis[rel.basis.length - 1] : null;
  const basis = quarantineNote ? rel.basis.slice(0, -1) : rel.basis;
  return (
    <Card as="section" aria-labelledby="reliability-heading">
      <CardHeader
        title={
          <span id="reliability-heading" className="inline-flex flex-wrap items-center gap-2">
            How much evidence this rests on
            <EvidenceStrengthBadge strength={rel.evidenceStrength} />
          </span>
        }
        description="AI scores support human judgement; they don’t replace it. Read the quoted answers, the code and the tests, then decide."
      />
      <div className="flex flex-col gap-5">
        <p className="rounded-sm border-l-2 border-l-info bg-surface-sunk p-3 text-sm text-ink">
          {rel.notice}
        </p>

        {basis.length || quarantineNote ? (
          <div>
            <h3 className="text-sm font-semibold text-ink">Why this evidence level</h3>
            {basis.length ? (
              <ul className="mt-1 list-disc pl-5 text-sm text-ink">
                {basis.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            ) : null}
            <p className="mt-2 text-xs text-ink-muted">
              Counts: {m.evaluatedAnswers} of {m.questionsAsked} answers evaluated
              {m.skippedQuestions ? `, ${m.skippedQuestions} skipped` : ''}
              {m.notAssessedAnswers ? `, ${m.notAssessedAnswers} not assessed` : ''} ·{' '}
              {m.judgmentsWithQuotes} of {m.judgmentsTotal} judgments backed by a verbatim quote ·
              code {m.codeExecuted ? 'run against the tests' : 'not run against the tests'}.
            </p>
          </div>
        ) : null}

        {/* After the counts: the server's note refers to "the counts above". */}
        {quarantineNote ? (
          <Alert tone="caution" title="Quoted evidence hidden during moderator review">
            {quarantineNote}
          </Alert>
        ) : null}

        <div className="grid gap-5 lg:grid-cols-2">
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-ink">
              <CircleSlash className="size-4 text-ink-muted" aria-hidden="true" />
              Missing evidence
            </h3>
            {rel.missingEvidence.length === 0 ? (
              <p className="mt-1 text-sm text-ink-muted">Nothing listed as not assessed.</p>
            ) : (
              <ul aria-label="Missing evidence" className="mt-1 flex flex-col gap-1.5 text-sm">
                {rel.missingEvidence.map((e, i) => (
                  <li key={`${e.area}-${e.questionIndex ?? 'none'}-${i}`} className="text-ink">
                    <span className="text-ink-muted">{areaLabel(e.area, r.skillBreakdown)}: </span>
                    {e.reason}{' '}
                    {e.questionIndex !== null ? (
                      <QuestionLink index={e.questionIndex} numbers={numbers} />
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h3 className="flex items-center gap-2 text-sm font-semibold text-ink">
              <AlertTriangle className="size-4 text-caution" aria-hidden="true" />
              Where the AI may be unreliable
            </h3>
            {rel.cautions.length === 0 ? (
              <p className="mt-1 text-sm text-ink-muted">No cautions recorded.</p>
            ) : (
              <ul aria-label="Cautions" className="mt-1 flex flex-col gap-1.5 text-sm">
                {rel.cautions.map((c, i) => (
                  <li key={`${c.kind}-${c.questionIndex ?? 'none'}-${i}`} className="text-ink">
                    <Badge tone="caution" className="mr-1.5 align-middle">
                      {cautionKindLabel(c.kind)}
                    </Badge>
                    {c.message}{' '}
                    {c.questionIndex !== null ? (
                      <QuestionLink index={c.questionIndex} numbers={numbers} />
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>

        {rel.rules.length ? (
          <details className="text-sm">
            <summary className="cursor-pointer font-medium text-ink">
              How the evidence level is decided
            </summary>
            <ul className="mt-2 list-disc pl-5 text-ink-muted">
              {rel.rules.map((rule) => (
                <li key={rule}>{rule}</li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>
    </Card>
  );
}

const STATUS_TONE: Record<SkillAssessmentStatus, BadgeTone> = {
  assessed: 'brand',
  partially_assessed: 'caution',
  not_assessed: 'neutral',
};

function IndexLinks({ indexes, numbers }: { indexes: number[]; numbers: Map<number, number> }) {
  if (indexes.length === 0) return <span className="text-ink-faint">—</span>;
  return (
    <span className="flex flex-wrap gap-x-2">
      {indexes.map((i) => (
        <QuestionLink key={i} index={i} numbers={numbers} />
      ))}
    </span>
  );
}

export function SkillBreakdownPanel({ report: r }: { report: InterviewReportView }) {
  const breakdown = r.skillBreakdown;
  if (!breakdown) return null;
  const numbers = questionNumbers(r);
  const missingRequired = breakdown.skills.filter((s) => s.required && s.status === 'not_assessed');
  // Quarantined: the server empties the strength/gap links (the basis says why), so the two
  // columns are left out instead of showing dashes that read as "none".
  const showLinks = !r.quarantine;
  return (
    <Card as="section" aria-labelledby="skills-heading">
      <CardHeader
        title={<span id="skills-heading">Skill-by-skill evidence</span>}
        description={breakdown.basis}
      />
      {missingRequired.length ? (
        <Alert
          tone="danger"
          title={`${missingRequired.length} required skill${missingRequired.length === 1 ? ' was' : 's were'} not assessed`}
          className="mb-4"
        >
          {missingRequired.map(skillEntryLabel).join(', ')}: the interview gives no evidence either
          way. Check these yourself before deciding.
        </Alert>
      ) : null}
      {breakdown.skills.length === 0 ? (
        <p className="text-sm text-ink-muted">No skills to break down.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Evidence per skill</caption>
            <thead className="label-mono text-ink-muted">
              <tr>
                <th scope="col" className="py-2 pr-3">
                  Skill
                </th>
                <th scope="col" className="py-2 pr-3">
                  Status
                </th>
                <th scope="col" className="py-2 pr-3">
                  Questions
                </th>
                <th scope="col" className="py-2 pr-3">
                  Mean answer score
                </th>
                <th scope="col" className={cn('py-2', showLinks && 'pr-3')}>
                  Quotes
                </th>
                {showLinks ? (
                  <>
                    <th scope="col" className="py-2 pr-3">
                      Strengths
                    </th>
                    <th scope="col" className="py-2">
                      Gaps
                    </th>
                  </>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {breakdown.skills.map((s) => {
                const alarm = s.required && s.status === 'not_assessed';
                return (
                  <tr
                    key={s.id}
                    className={cn('border-t border-line align-top', alarm && 'bg-danger-soft')}
                  >
                    <th scope="row" className="py-2 pr-3 font-medium text-ink">
                      <span className="flex flex-wrap items-center gap-1.5">
                        {alarm ? (
                          <ShieldQuestion className="size-4 text-danger" aria-hidden="true" />
                        ) : null}
                        {skillEntryLabel(s)}
                        {s.required ? (
                          <Badge tone={alarm ? 'danger' : 'brand'}>Required</Badge>
                        ) : null}
                        {s.kind === 'question_type' ? <Badge>Question type</Badge> : null}
                      </span>
                      {alarm ? (
                        <span className="mt-1 block text-xs font-normal text-danger">
                          Required skill not assessed
                        </span>
                      ) : null}
                    </th>
                    <td className="py-2 pr-3">
                      <Badge tone={alarm ? 'danger' : STATUS_TONE[s.status]}>
                        {SKILL_ASSESSMENT_STATUS_LABELS[s.status]}
                      </Badge>
                    </td>
                    <td className="tabular py-2 pr-3 text-ink">
                      {s.assessedAnswers} of {s.questionsAsked} assessed
                    </td>
                    <td className="tabular py-2 pr-3 text-ink">
                      {s.meanScore === null ? (
                        <span className="text-ink-muted">Not assessed</span>
                      ) : (
                        formatScore(s.meanScore)
                      )}
                    </td>
                    <td className={cn('tabular py-2 text-ink', showLinks && 'pr-3')}>
                      {s.evidenceQuotes}
                    </td>
                    {showLinks ? (
                      <>
                        <td className="py-2 pr-3">
                          <IndexLinks indexes={s.strengthQuestionIndexes} numbers={numbers} />
                        </td>
                        <td className="py-2">
                          <IndexLinks indexes={s.gapQuestionIndexes} numbers={numbers} />
                        </td>
                      </>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
