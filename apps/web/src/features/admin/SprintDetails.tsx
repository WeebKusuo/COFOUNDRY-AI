import type { ReactNode } from 'react';
import { Link } from 'react-router';
import {
  CRITERION_OUTCOME_LABELS,
  SPRINT_STATUS_LABELS,
  SPRINT_TERMINAL_REASON_LABELS,
  type AdminSprintActor,
  type AdminSprintView,
  type SprintTerminalReason,
} from '@cofoundry/shared';
import { ExternalLink } from '../../components/ui';
import { useAuth } from '../../lib/auth';
import { formatDate } from '../briefs/status';
import { Timeline } from '../collaboration/parts';
import { Detail, DetailList } from './common';

/**
 * What an administrator reads before splitting a sprint's held Berry: the agreed terms, the
 * submission, the founder's review, both acknowledgements, how and by whom the sprint ended, open
 * safety cases and the timeline. Read-only.
 */

/** Administrators see the real reason (participants see blocks and suspensions as "unavailable"). */
const ADMIN_TERMINAL_REASON_LABELS: Partial<Record<string, string>> = {
  blocked: 'A participant blocked the other',
  account_suspended: 'An account was suspended',
};

export function terminalReasonLabel(reason: string): string {
  return (
    ADMIN_TERMINAL_REASON_LABELS[reason] ??
    SPRINT_TERMINAL_REASON_LABELS[reason as SprintTerminalReason] ??
    reason
  );
}

const CLAIM_STATE_LABELS: Record<NonNullable<AdminSprintView['payment']['claimState']>, string> = {
  open: 'Claim window open',
  claimed: 'Contributor claimed payment',
  admin_review: 'Waiting for an administrator',
  returned: 'Returned to the founder',
  settled: 'Settled',
};

function actorName(sp: AdminSprintView, actor: AdminSprintActor): string {
  switch (actor) {
    case 'founder':
      return `${sp.founder.displayName} (founder)`;
    case 'candidate':
      return `${sp.contributor.displayName} (contributor)`;
    case 'moderator':
      return 'A moderator';
    default:
      return 'Automatic (CoFoundry)';
  }
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex min-w-0 flex-col gap-3">
      <h4 id={id} className="text-[0.9375rem] font-semibold text-ink">
        {title}
      </h4>
      {children}
    </section>
  );
}

export function SprintSettlementDetails({ sp }: { sp: AdminSprintView }) {
  const { user } = useAuth();
  const moderator = user?.roles.includes('moderator') ?? false;
  const p = sp.payment;
  const id = (s: string) => `sprint-${sp.id}-${s}`;
  const terms = sp.terms;

  return (
    <div className="flex max-w-3xl flex-col gap-8">
      <Section id={id('ending')} title="How it ended">
        <DetailList columns={2}>
          <Detail label="Status">{SPRINT_STATUS_LABELS[sp.status] ?? sp.status}</Detail>
          <Detail label="Ended by">{sp.endedBy ? actorName(sp, sp.endedBy) : '—'}</Detail>
          <Detail label="Reason">
            {sp.terminalReason ? terminalReasonLabel(sp.terminalReason) : '—'}
          </Detail>
          <Detail label="Ended">{formatDate(sp.completedAt ?? sp.cancelledAt)}</Detail>
          {sp.terminalNote ? (
            <Detail label="Their note" wide>
              <span className="whitespace-pre-wrap">{sp.terminalNote}</span>
            </Detail>
          ) : null}
          {p.claimState ? (
            <Detail label="Payment claim">
              {CLAIM_STATE_LABELS[p.claimState] ?? p.claimState}
              {p.claimDeadline ? ` · until ${formatDate(p.claimDeadline)}` : ''}
            </Detail>
          ) : null}
        </DetailList>
      </Section>

      <Section id={id('terms')} title="Agreed terms">
        <DetailList columns={2}>
          <Detail label="Title" wide>
            {terms.title}
          </Detail>
          <Detail label="Scope" wide>
            <span className="whitespace-pre-wrap">{terms.scope}</span>
          </Detail>
          <Detail label="Deliverables" wide>
            {terms.deliverables.length ? (
              <ul className="list-disc space-y-1 pl-5 marker:text-ink-faint">
                {terms.deliverables.map((d, i) => (
                  <li key={`${i}-${d}`}>{d}</li>
                ))}
              </ul>
            ) : (
              '—'
            )}
          </Detail>
          <Detail label="Acceptance criteria" wide>
            {terms.criteria.length ? (
              <ol className="list-decimal space-y-1 pl-5 marker:text-ink-faint">
                {terms.criteria.map((c) => (
                  <li key={c.id}>{c.text}</li>
                ))}
              </ol>
            ) : (
              '—'
            )}
          </Detail>
          <Detail label="Expected hours">
            <span className="tabular font-mono">{terms.expectedHours}</span>
          </Detail>
          <Detail label="Deadline">{formatDate(terms.deadline)}</Detail>
          <Detail label="Started">{formatDate(sp.startedAt)}</Detail>
          <Detail label="Terms version">
            {sp.version} · <span className="font-mono text-xs break-all">{sp.termsHash}</span>
          </Detail>
        </DetailList>
      </Section>

      <Section id={id('submission')} title="Submission">
        {sp.submission ? (
          <DetailList columns={2}>
            <Detail label="Submitted">{formatDate(sp.submission.submittedAt)}</Detail>
            <Detail label="Link">
              <ExternalLink url={sp.submission.url} label="Contributor’s link" />
            </Detail>
            <Detail label="Contributor’s note" wide>
              <span className="whitespace-pre-wrap">{sp.submission.note || '—'}</span>
            </Detail>
          </DetailList>
        ) : (
          <p className="text-sm text-ink-muted">No work was submitted.</p>
        )}
      </Section>

      <Section id={id('review')} title="Founder’s review">
        {sp.review ? (
          <div>
            <ul
              aria-label="Review per criterion"
              className="divide-y divide-line border-t border-line text-sm"
            >
              {sp.review.criteriaResults.map((r) => (
                <li key={r.criterionId} className="py-2.5">
                  <p className="text-ink">
                    {r.criterionText ?? 'A criterion no longer in the terms'}:{' '}
                    <strong className="font-semibold">
                      {CRITERION_OUTCOME_LABELS[r.outcome] ?? r.outcome}
                    </strong>
                  </p>
                  {r.reason ? (
                    <p className="mt-0.5 whitespace-pre-wrap text-ink-muted">{r.reason}</p>
                  ) : null}
                </li>
              ))}
            </ul>
            <DetailList columns={2}>
              <Detail label="Overall">
                {CRITERION_OUTCOME_LABELS[sp.review.overallOutcome] ?? sp.review.overallOutcome}
              </Detail>
              <Detail label="Reviewed">{formatDate(sp.review.reviewedAt)}</Detail>
              <Detail label="Summary" wide>
                <span className="whitespace-pre-wrap">{sp.review.summary || '—'}</span>
              </Detail>
            </DetailList>
          </div>
        ) : (
          <p className="text-sm text-ink-muted">Not reviewed.</p>
        )}
      </Section>

      <Section id={id('acks')} title="Acknowledgements">
        {sp.acknowledgements.length ? (
          <ul className="divide-y divide-line border-y border-line text-sm">
            {sp.acknowledgements.map((a) => (
              <li key={`${a.role}-${a.reviewVersion}`} className="py-2.5">
                <p className="text-ink">
                  {actorName(sp, a.role)} acknowledged on {formatDate(a.at)}
                </p>
                <p className="whitespace-pre-wrap text-ink-muted">
                  {a.disagreementNote
                    ? `Disagreement: ${a.disagreementNote}`
                    : 'No disagreement noted.'}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-ink-muted">No acknowledgements.</p>
        )}
      </Section>

      {sp.openCaseIds.length ? (
        <Section id={id('cases')} title="Open safety cases">
          <ul className="flex flex-col gap-1 text-sm">
            {sp.openCaseIds.map((c) => (
              <li key={c}>
                {moderator ? (
                  <Link
                    to={`/moderator/cases/${c}`}
                    className="rounded-sm font-mono text-ink underline-offset-4 hover:underline"
                  >
                    Case {c}
                  </Link>
                ) : (
                  <span className="font-mono">Case {c}</span>
                )}
              </li>
            ))}
          </ul>
          {moderator ? null : (
            <p className="text-sm text-ink-muted">
              A moderator handles these cases; you need the moderator role to open them.
            </p>
          )}
        </Section>
      ) : null}

      <Section id={id('timeline')} title="Timeline">
        {sp.timeline.length ? (
          <Timeline entries={sp.timeline} />
        ) : (
          <p className="text-sm text-ink-muted">No events.</p>
        )}
      </Section>
    </div>
  );
}
