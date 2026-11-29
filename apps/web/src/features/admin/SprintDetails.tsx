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
import { Row, Timeline } from '../collaboration/parts';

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
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <h4 id={id} className="text-sm font-semibold text-ink">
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
    <div className="flex flex-col gap-5">
      <Section id={id('ending')} title="How it ended">
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <Row label="Status">{SPRINT_STATUS_LABELS[sp.status] ?? sp.status}</Row>
          <Row label="Ended by">{sp.endedBy ? actorName(sp, sp.endedBy) : '—'}</Row>
          <Row label="Reason">
            {sp.terminalReason ? terminalReasonLabel(sp.terminalReason) : '—'}
          </Row>
          <Row label="Ended">{formatDate(sp.completedAt ?? sp.cancelledAt)}</Row>
          {sp.terminalNote ? (
            <Row label="Their note" wide>
              <span className="whitespace-pre-wrap">{sp.terminalNote}</span>
            </Row>
          ) : null}
          {p.claimState ? (
            <Row label="Payment claim">
              {CLAIM_STATE_LABELS[p.claimState] ?? p.claimState}
              {p.claimDeadline ? ` · until ${formatDate(p.claimDeadline)}` : ''}
            </Row>
          ) : null}
        </dl>
      </Section>

      <Section id={id('terms')} title="Agreed terms">
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <Row label="Title" wide>
            {terms.title}
          </Row>
          <Row label="Scope" wide>
            <span className="whitespace-pre-wrap">{terms.scope}</span>
          </Row>
          <Row label="Deliverables" wide>
            {terms.deliverables.length ? (
              <ul className="list-disc pl-5">
                {terms.deliverables.map((d, i) => (
                  <li key={`${i}-${d}`}>{d}</li>
                ))}
              </ul>
            ) : (
              '—'
            )}
          </Row>
          <Row label="Acceptance criteria" wide>
            {terms.criteria.length ? (
              <ol className="list-decimal pl-5">
                {terms.criteria.map((c) => (
                  <li key={c.id}>{c.text}</li>
                ))}
              </ol>
            ) : (
              '—'
            )}
          </Row>
          <Row label="Expected hours">{terms.expectedHours}</Row>
          <Row label="Deadline">{formatDate(terms.deadline)}</Row>
          <Row label="Started">{formatDate(sp.startedAt)}</Row>
          <Row label="Terms version">
            {sp.version} · <span className="font-mono text-xs break-all">{sp.termsHash}</span>
          </Row>
        </dl>
      </Section>

      <Section id={id('submission')} title="Submission">
        {sp.submission ? (
          <dl className="grid gap-3 text-sm sm:grid-cols-2">
            <Row label="Submitted">{formatDate(sp.submission.submittedAt)}</Row>
            <Row label="Link">
              <ExternalLink url={sp.submission.url} label="Contributor’s link" />
            </Row>
            <Row label="Contributor’s note" wide>
              <span className="whitespace-pre-wrap">{sp.submission.note || '—'}</span>
            </Row>
          </dl>
        ) : (
          <p className="text-sm text-ink-muted">No work was submitted.</p>
        )}
      </Section>

      <Section id={id('review')} title="Founder’s review">
        {sp.review ? (
          <>
            <ul aria-label="Review per criterion" className="flex flex-col gap-2 text-sm">
              {sp.review.criteriaResults.map((r) => (
                <li key={r.criterionId} className="rounded-sm border border-line p-2">
                  <p className="text-ink">
                    {r.criterionText ?? 'A criterion no longer in the terms'}:{' '}
                    <strong>{CRITERION_OUTCOME_LABELS[r.outcome] ?? r.outcome}</strong>
                  </p>
                  {r.reason ? (
                    <p className="whitespace-pre-wrap text-ink-muted">{r.reason}</p>
                  ) : null}
                </li>
              ))}
            </ul>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <Row label="Overall">
                {CRITERION_OUTCOME_LABELS[sp.review.overallOutcome] ?? sp.review.overallOutcome}
              </Row>
              <Row label="Reviewed">{formatDate(sp.review.reviewedAt)}</Row>
              <Row label="Summary" wide>
                <span className="whitespace-pre-wrap">{sp.review.summary || '—'}</span>
              </Row>
            </dl>
          </>
        ) : (
          <p className="text-sm text-ink-muted">Not reviewed.</p>
        )}
      </Section>

      <Section id={id('acks')} title="Acknowledgements">
        {sp.acknowledgements.length ? (
          <ul className="flex flex-col gap-2 text-sm">
            {sp.acknowledgements.map((a) => (
              <li key={`${a.role}-${a.reviewVersion}`}>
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
                  <Link to={`/moderator/cases/${c}`} className="font-mono hover:underline">
                    Case {c}
                  </Link>
                ) : (
                  <span className="font-mono">Case {c}</span>
                )}
              </li>
            ))}
          </ul>
          {moderator ? null : (
            <p className="text-xs text-ink-muted">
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
