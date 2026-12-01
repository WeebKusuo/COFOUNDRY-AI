import { createContext, useContext, useMemo, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Flag, Lock, X } from 'lucide-react';
import {
  ANSWER_CONCERNS,
  ANSWER_CONCERN_LABELS,
  REVIEW_DECISIONS,
  REVIEW_DECISION_LABELS,
  REVIEW_LIMITS as L,
  REVIEW_VERDICTS,
  REVIEW_VERDICT_LABELS,
  formatScore,
  type AnswerConcern,
  type AnswerFlagInput,
  type HumanReviewView,
  type InterviewReportView,
  type ReviewData,
  type ReviewDecision,
  type ReviewVerdict,
  type SaveReviewRequest,
} from '@cofoundry/shared';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  ErrorState,
  LoadingState,
  SelectField,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';
import { MutationError } from '../collaboration/parts';
import { useReview, useSaveReview } from './api';
import { questionAnchor, questionNumbers, skillAreaLabel } from './TrustSections';

/**
 * The founder's private human review of an evaluated report: a verdict next to each AI number,
 * flags on individual answers, an overall note and a decision. It is never shown to the
 * candidate and never changes the AI scores or the report. One draft is shared by the review
 * panel and the "Question this assessment" control on each question card.
 */

export const REVIEW_ANCHOR = 'your-review';
const PRIVATE_NOTICE =
  'Private to you: the candidate never sees it, and it never changes the AI scores or the report.';

interface AreaDraft {
  verdict: ReviewVerdict | null;
  humanScore: string;
  note: string;
}

interface Draft {
  areas: Record<string, AreaDraft>;
  flags: AnswerFlagInput[];
  overallNote: string;
  decision: ReviewDecision | null;
}

function draftFrom(review: HumanReviewView | null): Draft {
  const areas: Record<string, AreaDraft> = {};
  for (const a of review?.areaReviews ?? []) {
    areas[a.area] = {
      verdict: a.verdict,
      humanScore: a.humanScore === null ? '' : String(a.humanScore),
      note: a.note,
    };
  }
  return {
    areas,
    flags: (review?.answerFlags ?? []).map(({ questionIndex, concern, note }) => ({
      questionIndex,
      concern,
      note,
    })),
    overallNote: review?.overallNote ?? '',
    decision: review?.decision ?? null,
  };
}

/** Normalised for "unsaved changes" comparison (empty areas are not part of a review). */
function canonical(d: Draft): string {
  const areas = Object.entries(d.areas)
    .filter(([, a]) => a.verdict !== null || a.humanScore.trim() || a.note.trim())
    .sort(([x], [y]) => x.localeCompare(y));
  return JSON.stringify([areas, d.flags, d.overallNote, d.decision]);
}

interface ReviewContextValue {
  interviewId: string;
  report: InterviewReportView;
  data: ReviewData | null;
  loadError: unknown;
  loading: boolean;
  retry: () => void;
  draft: Draft;
  dirty: boolean;
  setArea: (area: string, patch: Partial<AreaDraft>) => void;
  addFlag: (flag: AnswerFlagInput) => boolean;
  removeFlag: (questionIndex: number, concern: AnswerConcern) => void;
  setOverallNote: (v: string) => void;
  setDecision: (v: ReviewDecision | null) => void;
  save: () => Promise<void>;
  saving: boolean;
  saveError: unknown;
  fieldErrors: Record<string, string>;
  savedRevision: number | null;
  conflict: ReviewData | null;
  loadLatest: () => void;
  keepMine: () => void;
}

const ReviewContext = createContext<ReviewContextValue | null>(null);

export function ReviewProvider({
  interviewId,
  report,
  children,
}: {
  interviewId: string;
  report: InterviewReportView;
  children: ReactNode;
}) {
  const query = useReview(interviewId);
  const saveMutation = useSaveReview(interviewId);
  // The server version the draft is based on (its revision is sent as expectedRevision).
  const [base, setBase] = useState<ReviewData | null>(null);
  const [draft, setDraft] = useState<Draft>(() => draftFrom(null));
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [savedRevision, setSavedRevision] = useState<number | null>(null);
  const [conflict, setConflict] = useState<ReviewData | null>(null);

  // Adopt the first server version once it arrives (derived state, set during render).
  if (base === null && query.data) {
    setBase(query.data);
    setDraft(draftFrom(query.data.review));
  }

  const edit = (fn: (d: Draft) => Draft) => {
    setSavedRevision(null);
    setDraft(fn);
  };

  const save = async () => {
    if (!base) return;
    const errors: Record<string, string> = {};
    const areaReviews: SaveReviewRequest['areaReviews'] = [];
    for (const [area, a] of Object.entries(draft.areas)) {
      const score = a.humanScore.trim();
      if (score && (!/^\d{1,3}$/.test(score) || Number(score) > L.scoreMax)) {
        errors[area] = 'Use a whole number from 0 to 100, or leave it empty.';
      }
      if (!a.verdict) {
        if (score || a.note.trim()) errors[area] = 'Choose agree, disagree or unsure.';
        continue;
      }
      areaReviews.push({
        area,
        verdict: a.verdict,
        humanScore: score ? Number(score) : null,
        note: a.note.trim(),
      });
    }
    setFieldErrors(errors);
    if (Object.keys(errors).length) return;
    try {
      const saved = await saveMutation.mutateAsync({
        expectedRevision: base.revision,
        areaReviews,
        answerFlags: draft.flags.map((f) => ({ ...f, note: f.note.trim() })),
        overallNote: draft.overallNote.trim(),
        decision: draft.decision,
      });
      setBase({
        ...base,
        revision: saved.revision,
        reportVersion: saved.reportVersion,
        review: saved,
        history: base.review ? [base.review, ...base.history] : base.history,
      });
      setDraft(draftFrom(saved));
      setSavedRevision(saved.revision);
      setConflict(null);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'VERSION_CONFLICT') {
        const latest = await query.refetch();
        if (latest.data) setConflict(latest.data);
      }
    }
  };

  const value: ReviewContextValue = {
    interviewId,
    report,
    data: base,
    loadError: query.error,
    loading: query.isPending,
    retry: () => void query.refetch(),
    draft,
    dirty: base !== null && canonical(draft) !== canonical(draftFrom(base.review)),
    setArea: (area, patch) =>
      edit((d) => ({
        ...d,
        areas: {
          ...d.areas,
          [area]: { verdict: null, humanScore: '', note: '', ...d.areas[area], ...patch },
        },
      })),
    addFlag: (flag) => {
      if (
        draft.flags.some(
          (f) => f.questionIndex === flag.questionIndex && f.concern === flag.concern,
        )
      ) {
        return false;
      }
      edit((d) => ({ ...d, flags: [...d.flags, flag] }));
      return true;
    },
    removeFlag: (questionIndex, concern) =>
      edit((d) => ({
        ...d,
        flags: d.flags.filter((f) => !(f.questionIndex === questionIndex && f.concern === concern)),
      })),
    setOverallNote: (v) => edit((d) => ({ ...d, overallNote: v })),
    setDecision: (v) => edit((d) => ({ ...d, decision: v })),
    save,
    saving: saveMutation.isPending,
    saveError: saveMutation.error,
    fieldErrors,
    savedRevision,
    conflict,
    loadLatest: () => {
      if (!conflict) return;
      setBase(conflict);
      setDraft(draftFrom(conflict.review));
      setConflict(null);
      saveMutation.reset();
    },
    keepMine: () => {
      if (!conflict) return;
      // Keep the edits on screen; the next save replaces the latest revision on purpose.
      setBase(conflict);
      setConflict(null);
      saveMutation.reset();
    },
  };

  return <ReviewContext.Provider value={value}>{children}</ReviewContext.Provider>;
}

function useReviewContext() {
  return useContext(ReviewContext);
}

// --- per-question control ----------------------------------------------------------------------

/** "Question this assessment" on a question card (renders nothing outside a founder review). */
export function QuestionFlagControl({ questionIndex }: { questionIndex: number }) {
  const ctx = useReviewContext();
  const [open, setOpen] = useState(false);
  const [concern, setConcern] = useState<AnswerConcern>('score_too_high');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string | null>(null);
  if (!ctx?.data || !ctx.data.questionIndexes.includes(questionIndex)) return null;
  const mine = ctx.draft.flags.filter((f) => f.questionIndex === questionIndex);

  const add = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ctx.addFlag({ questionIndex, concern, note: note.trim() })) {
      setError('You already flagged this concern for this answer.');
      return;
    }
    setError(null);
    setNote('');
    setOpen(false);
  };

  return (
    <div className="mt-4 border-t border-line pt-3">
      {mine.length ? (
        <p className="mb-2 flex flex-wrap items-center gap-2 text-sm text-ink">
          <Flag className="size-4 text-caution" aria-hidden="true" />
          In your review:
          {mine.map((f) => (
            <Badge key={f.concern} tone="caution">
              {ANSWER_CONCERN_LABELS[f.concern]}
            </Badge>
          ))}
          {ctx.dirty ? (
            <a
              href={`#${REVIEW_ANCHOR}`}
              className="text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
            >
              Save your review
            </a>
          ) : null}
        </p>
      ) : null}
      {open ? (
        <form noValidate onSubmit={add} className="flex max-w-xl flex-col gap-4 pt-1">
          <SelectField
            label="What concerns you about this assessment?"
            value={concern}
            onChange={(e) => setConcern(e.target.value as AnswerConcern)}
          >
            {ANSWER_CONCERNS.map((c) => (
              <option key={c} value={c}>
                {ANSWER_CONCERN_LABELS[c]}
              </option>
            ))}
          </SelectField>
          <TextAreaField
            label="Note (optional, private)"
            value={note}
            maxLength={L.noteMax}
            onChange={(e) => setNote(e.target.value)}
          />
          {error ? <p className="text-sm font-medium text-danger">{error}</p> : null}
          <div className="flex flex-wrap gap-3">
            <Button type="submit" size="sm">
              Add to my review
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <Button
          variant="ghost"
          size="sm"
          className="-ml-3"
          icon={<Flag className="size-4" aria-hidden="true" />}
          onClick={() => setOpen(true)}
        >
          Question this assessment
        </Button>
      )}
    </div>
  );
}

// --- the panel ---------------------------------------------------------------------------------

function aiScoreFor(area: string, r: InterviewReportView): number | null {
  if (area === 'technical') return r.technical.score;
  if (area === 'coding') return r.coding?.score ?? null;
  if (area === 'communication') return r.communication.score;
  if (area === 'overall') return r.overall.score;
  if (area.startsWith('skill:')) {
    const id = area.slice('skill:'.length);
    return r.skillBreakdown?.skills.find((s) => s.id === id)?.meanScore ?? null;
  }
  return null;
}

export function reviewAreaLabel(area: string, r: InterviewReportView): string {
  const fixed: Record<string, string> = {
    overall: 'Overall technical assessment',
    technical: 'Technical answers',
    coding: 'Coding',
    communication: 'Communication',
  };
  if (fixed[area]) return fixed[area];
  if (area.startsWith('skill:')) {
    const id = area.slice('skill:'.length);
    return `Skill: ${skillAreaLabel(id, r.skillBreakdown)}`;
  }
  return area;
}

function AreaRow({ area }: { area: string }) {
  const ctx = useReviewContext()!;
  const a = ctx.draft.areas[area] ?? { verdict: null, humanScore: '', note: '' };
  const label = reviewAreaLabel(area, ctx.report);
  const error = ctx.fieldErrors[area];
  const slug = area.replace(/[^a-z0-9]/gi, '-');
  return (
    // The hairline sits on a wrapper: a border on the fieldset itself would cut through its legend.
    <div className={cn('py-5', error && 'border-l-2 border-l-danger pl-4')}>
      <fieldset
        className="flex flex-col gap-4"
        aria-describedby={error ? `area-${slug}-error` : undefined}
      >
        <legend className="mb-3 text-base font-semibold text-ink">
          {label}
          <span className="ml-2 text-sm font-normal text-ink-muted">
            AI score {formatScore(aiScoreFor(area, ctx.report))}
          </span>
        </legend>
        <div
          className="flex flex-wrap items-center gap-2"
          role="radiogroup"
          aria-label={`Your verdict on ${label}`}
        >
          {REVIEW_VERDICTS.map((v) => (
            <label
              key={v}
              className={cn(
                'inline-flex h-8 cursor-pointer items-center rounded-sm border px-3 text-sm font-medium transition-colors',
                'has-[:focus-visible]:outline has-[:focus-visible]:outline-3 has-[:focus-visible]:outline-offset-1 has-[:focus-visible]:outline-focus',
                a.verdict === v
                  ? 'border-brand bg-brand-soft text-brand'
                  : 'border-line-strong text-ink-muted hover:border-ink-faint hover:text-ink',
              )}
            >
              <input
                type="radio"
                className="sr-only"
                name={`verdict-${slug}`}
                value={v}
                checked={a.verdict === v}
                onChange={() => ctx.setArea(area, { verdict: v })}
              />
              {REVIEW_VERDICT_LABELS[v]}
            </label>
          ))}
          {a.verdict ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => ctx.setArea(area, { verdict: null, humanScore: '', note: '' })}
            >
              Clear<span className="sr-only"> verdict on {label}</span>
            </Button>
          ) : null}
        </div>
        <div className="grid gap-3 sm:grid-cols-[10rem_1fr]">
          <TextField
            label="Your score (optional)"
            inputMode="numeric"
            maxLength={3}
            value={a.humanScore}
            hint="0–100"
            onChange={(e) => ctx.setArea(area, { humanScore: e.target.value.trim() })}
          />
          <TextAreaField
            label="Note (optional)"
            className="min-h-11"
            value={a.note}
            maxLength={L.noteMax}
            onChange={(e) => ctx.setArea(area, { note: e.target.value })}
          />
        </div>
        {error ? (
          <p id={`area-${slug}-error`} className="text-sm font-medium text-danger">
            {error}
          </p>
        ) : null}
      </fieldset>
    </div>
  );
}

function RevisionSummary({ review, r }: { review: HumanReviewView; r: InterviewReportView }) {
  const numbers = questionNumbers(r);
  return (
    <div className="flex flex-col gap-2 text-sm">
      <p className="text-ink-muted">
        Saved {formatDate(review.savedAt)} · report version {review.reportVersion}
        {review.decision ? ` · decision: ${REVIEW_DECISION_LABELS[review.decision]}` : ''}
      </p>
      {review.areaReviews.length ? (
        <ul className="flex list-disc flex-col gap-1 pl-5 text-ink marker:text-ink-faint">
          {review.areaReviews.map((a) => (
            <li key={a.area}>
              {reviewAreaLabel(a.area, r)}: {REVIEW_VERDICT_LABELS[a.verdict]} (AI{' '}
              {formatScore(a.aiScore)}
              {a.humanScore !== null ? `, yours ${a.humanScore}` : ''})
              {a.note ? ` — ${a.note}` : ''}
            </li>
          ))}
        </ul>
      ) : null}
      {review.answerFlags.length ? (
        <ul className="flex list-disc flex-col gap-1 pl-5 text-ink marker:text-ink-faint">
          {review.answerFlags.map((f) => (
            <li key={`${f.questionIndex}-${f.concern}`}>
              Question {numbers.get(f.questionIndex) ?? f.questionIndex + 1}:{' '}
              {ANSWER_CONCERN_LABELS[f.concern]} (AI {formatScore(f.aiScore)})
              {f.note ? ` — ${f.note}` : ''}
            </li>
          ))}
        </ul>
      ) : null}
      {review.overallNote ? (
        <p className="whitespace-pre-wrap text-ink">{review.overallNote}</p>
      ) : null}
    </div>
  );
}

export function HumanReviewPanel() {
  const ctx = useReviewContext();
  const flagsAi = useMemo(() => {
    const m = new Map<number, number | null>();
    for (const q of ctx?.report.questions ?? []) m.set(q.index, q.score);
    return m;
  }, [ctx?.report.questions]);
  if (!ctx) return null;
  const r = ctx.report;
  const numbers = questionNumbers(r);

  let body: ReactNode;
  if (ctx.loading) body = <LoadingState label="Loading your review" />;
  else if (!ctx.data) {
    const err = ctx.loadError;
    body =
      err instanceof ApiError && err.code === 'INVALID_STATE' ? (
        <p className="text-sm text-ink-muted">{err.message}</p>
      ) : (
        <ErrorState error={err} onRetry={ctx.retry} />
      );
  } else {
    const data = ctx.data;
    const review = data.review;
    body = (
      <div className="flex flex-col gap-8">
        {ctx.conflict ? (
          <Alert
            tone="caution"
            title="Your review changed somewhere else"
            live
            action={
              <div className="flex flex-wrap gap-3">
                <Button variant="secondary" size="sm" onClick={ctx.loadLatest}>
                  Load the latest version
                </Button>
                <Button variant="ghost" size="sm" onClick={ctx.keepMine}>
                  Keep my edits
                </Button>
              </div>
            }
          >
            Revision {ctx.conflict.revision} was saved in another tab or on another device after you
            opened this page, so nothing was saved. Load it, or keep your edits and save them as the
            next revision.
          </Alert>
        ) : null}
        {review?.reportChangedSinceReview ? (
          <Alert tone="caution" title="The report changed since your last review">
            Your review was of report version {review.reportVersion}; the report is now version{' '}
            {data.reportVersion}. Check your verdicts against the new numbers before relying on
            them.
          </Alert>
        ) : null}

        <div className="flex flex-col">
          <h3 className="text-base font-semibold text-ink">Your verdict next to each AI score</h3>
          <div className="mt-2 flex flex-col divide-y divide-line border-b border-line">
            {data.allowedAreas.map((area) => (
              <AreaRow key={area} area={area} />
            ))}
          </div>
        </div>

        <div className="flex flex-col gap-3">
          <h3 className="text-base font-semibold text-ink">Questioned answers</h3>
          {ctx.draft.flags.length === 0 ? (
            <p className="text-sm text-ink-muted">
              None. Use “Question this assessment” on any question above.
            </p>
          ) : (
            <ul
              aria-label="Questioned answers"
              className="flex flex-col divide-y divide-line border-y border-line"
            >
              {ctx.draft.flags.map((f) => (
                <li
                  key={`${f.questionIndex}-${f.concern}`}
                  className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm"
                >
                  <span className="text-ink">
                    <a
                      href={`#${questionAnchor(f.questionIndex)}`}
                      className="font-medium underline decoration-line-strong underline-offset-4 hover:decoration-ink"
                    >
                      Question {numbers.get(f.questionIndex) ?? f.questionIndex + 1}
                    </a>{' '}
                    · {ANSWER_CONCERN_LABELS[f.concern]} · AI score{' '}
                    {formatScore(flagsAi.get(f.questionIndex) ?? null)}
                    {f.note ? <span className="block text-ink-muted">{f.note}</span> : null}
                  </span>
                  <Button
                    variant="ghost"
                    size="sm"
                    icon={<X className="size-4" aria-hidden="true" />}
                    onClick={() => ctx.removeFlag(f.questionIndex, f.concern)}
                  >
                    Remove
                    <span className="sr-only">
                      {' '}
                      {ANSWER_CONCERN_LABELS[f.concern]} on question {numbers.get(f.questionIndex)}
                    </span>
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <TextAreaField
          label="Overall note (private)"
          value={ctx.draft.overallNote}
          maxLength={L.overallNoteMax}
          counter={`${ctx.draft.overallNote.length}/${L.overallNoteMax}`}
          onChange={(e) => ctx.setOverallNote(e.target.value)}
        />

        <fieldset className="flex flex-col">
          <legend className="mb-3 text-base font-semibold text-ink">Your decision</legend>
          <div className="flex flex-wrap gap-x-6 gap-y-3">
            {[...REVIEW_DECISIONS, null].map((d) => (
              <label key={d ?? 'none'} className="flex items-center gap-2 text-sm text-ink">
                <input
                  type="radio"
                  name="review-decision"
                  className="size-4 accent-brand"
                  checked={ctx.draft.decision === d}
                  onChange={() => ctx.setDecision(d)}
                />
                {d ? REVIEW_DECISION_LABELS[d] : 'Not decided yet'}
              </label>
            ))}
          </div>
        </fieldset>

        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-6">
          <Button loading={ctx.saving} disabled={!ctx.dirty} onClick={() => void ctx.save()}>
            Save review
          </Button>
          {ctx.dirty ? <Badge tone="caution">Unsaved changes</Badge> : null}
          {ctx.savedRevision !== null ? (
            <span role="status" className="text-sm text-ink">
              Saved as revision {ctx.savedRevision}.
            </span>
          ) : review ? (
            <span className="text-sm text-ink-muted">
              Revision {review.revision} · saved {formatDate(review.savedAt)}
            </span>
          ) : null}
        </div>
        {ctx.saveError instanceof ApiError && ctx.saveError.code !== 'VERSION_CONFLICT' ? (
          <MutationError error={ctx.saveError} title="Your review was not saved" />
        ) : null}

        {data.history.length ? (
          <div className="flex flex-col gap-3 border-t border-line pt-6">
            <h3 className="text-base font-semibold text-ink">Earlier revisions (read-only)</h3>
            <div className="flex flex-col divide-y divide-line border-y border-line">
              {data.history.map((h) => (
                <details key={h.revision} className="py-3">
                  <summary className="cursor-pointer rounded-sm text-sm font-medium text-ink">
                    Revision {h.revision}
                  </summary>
                  <div className="mt-2">
                    <RevisionSummary review={h} r={r} />
                  </div>
                </details>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    // A form the founder fills in, private to them: the one boxed panel inside the shared report.
    <Card
      as="section"
      aria-labelledby="review-heading"
      id={REVIEW_ANCHOR}
      className="max-w-3xl scroll-mt-24"
    >
      <CardHeader
        title={
          <span id="review-heading" className="inline-flex flex-wrap items-center gap-2">
            Your review
            <Badge icon={<Lock className="size-3" aria-hidden="true" />}>Private</Badge>
          </span>
        }
        description={`${PRIVATE_NOTICE} The AI scores support your judgement; the decision is yours.`}
      />
      {body}
    </Card>
  );
}

/** Short pointer at the top of the founder's report to the review panel. */
export function ReviewShortcut() {
  const ctx = useReviewContext();
  if (!ctx) return null;
  const review = ctx.data?.review ?? ctx.report.humanReview ?? null;
  return (
    <p className="text-sm text-ink-muted">
      {review
        ? `Your private review: revision ${review.revision}${review.decision ? `, decision ${REVIEW_DECISION_LABELS[review.decision].toLowerCase()}` : ''}. `
        : 'You haven’t reviewed this report yet. '}
      <a
        href={`#${REVIEW_ANCHOR}`}
        className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
      >
        {review ? 'Open your review' : 'Start your review'}
      </a>
    </p>
  );
}
