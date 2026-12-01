import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { ArrowLeft, ShieldCheck } from 'lucide-react';
import {
  CASE_STATUSES,
  CASE_STATUS_LABELS,
  CASE_TARGET_TYPE_LABELS,
  REPORT_CATEGORY_LABELS,
  SAFETY_LIMITS,
  type CaseContextView,
  type CaseStatus,
  type CaseSummaryView,
} from '@cofoundry/shared';
import type { ReactNode } from 'react';
import {
  Alert,
  Badge,
  Button,
  Card,
  CheckboxField,
  EmptyState,
  PageHeader,
  SelectField,
  TextAreaField,
} from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { formatDate } from '../briefs/status';
import { MutationError, fieldError } from '../collaboration/parts';
import { MfaRequiredNotice, PrivilegedQueryState, isMfaRequired } from '../account/SecurityPage';
import { useAdminCases, useCaseContext, useCaseSummary, useModeration } from './api';
import { caseStatusTone } from './status';

const MOD_ACCOUNT = '/moderator/account';

/** Moderator actions need a two-step-verified session; explain MFA_REQUIRED instead of a bare 403. */
function ModError({ error, title }: { error: unknown; title?: string }) {
  if (isMfaRequired(error)) return <MfaRequiredNotice accountPath={MOD_ACCOUNT} />;
  return <MutationError error={error} {...(title ? { title } : {})} />;
}

/** Section heading with an optional one-line explanation and a trailing element (a badge). */
function SectionHeading({
  id,
  title,
  description,
  aside,
}: {
  id: string;
  title: string;
  description?: string;
  aside?: ReactNode;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 id={id} className="text-lg font-semibold text-ink">
          {title}
        </h2>
        {description ? (
          <p className="mt-1 max-w-[70ch] text-sm text-ink-muted">{description}</p>
        ) : null}
      </div>
      {aside}
    </div>
  );
}

/** A label/value row inside a divided description list. */
function InfoRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 py-3 sm:grid sm:grid-cols-[11rem_minmax(0,1fr)] sm:gap-6">
      <dt className="text-ink-muted">{label}</dt>
      <dd className="min-w-0 text-ink">{children}</dd>
    </div>
  );
}

function caseTitle(c: CaseSummaryView) {
  return `${c.kind === 'correction' ? 'Correction' : 'Report'} · ${CASE_TARGET_TYPE_LABELS[c.targetType]}${
    c.category ? ` · ${REPORT_CATEGORY_LABELS[c.category]}` : ''
  }`;
}

/** Moderator queue: summaries only (no case text or evidence in the list). */
export function CaseQueuePage() {
  const [status, setStatus] = useState<CaseStatus | 'all'>('open');
  const query = useAdminCases(status);
  return (
    <>
      <PageHeader
        title="Case queue"
        description="Claim a case to read its minimum evidence. Every evidence read and decision is audited. Report counts never imply guilt."
      />
      <div className="flex flex-col gap-6">
        <div className="w-full sm:w-72">
          <SelectField
            label="Status"
            value={status}
            onChange={(e) => setStatus(e.target.value as CaseStatus | 'all')}
          >
            <option value="all">All</option>
            {CASE_STATUSES.map((s) => (
              <option key={s} value={s}>
                {CASE_STATUS_LABELS[s]}
              </option>
            ))}
          </SelectField>
        </div>
        <PrivilegedQueryState
          accountPath={MOD_ACCOUNT}
          query={query}
          isEmpty={(d) => d.length === 0}
          empty={
            <EmptyState
              icon={<ShieldCheck className="size-5" aria-hidden="true" />}
              title="No cases"
            >
              Nothing in this view.
            </EmptyState>
          }
        >
          {(items) => (
            <ul className="divide-y divide-line border-y border-line">
              {items.map((c) => (
                <li
                  key={c.id}
                  className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 py-4"
                >
                  <div className="min-w-0">
                    <h2 className="text-base font-semibold text-ink">
                      <Link
                        to={`/moderator/cases/${c.id}`}
                        className="rounded-sm underline-offset-4 hover:underline"
                      >
                        {caseTitle(c)}
                      </Link>
                    </h2>
                    <p className="mt-0.5 text-sm text-ink-muted">
                      Opened{' '}
                      <span className="tabular font-mono text-xs text-ink-faint">
                        {formatDate(c.openedAt)}
                      </span>
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Badge tone={caseStatusTone(c.status)}>{CASE_STATUS_LABELS[c.status]}</Badge>
                    {c.assignedToMe ? (
                      <Badge tone="info">Assigned to you</Badge>
                    ) : c.assigned ? (
                      <Badge>Assigned</Badge>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </PrivilegedQueryState>
      </div>
    </>
  );
}

function ResolveForm({ ctx }: { ctx: CaseContextView }) {
  const mod = useModeration(ctx.case.id);
  const [decision, setDecision] = useState<'resolved' | 'dismissed'>('resolved');
  const [text, setText] = useState('');
  const [correction, setCorrection] = useState('');
  const [quarantine, setQuarantine] = useState(false);
  const [suspend, setSuspend] = useState(false);
  const report = ctx.case.targetType === 'report';
  const sanction = decision === 'resolved';
  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        mod.resolve.mutate({
          decision,
          resolutionText: text.trim(),
          ...(report && sanction && correction.trim()
            ? { displayCorrection: correction.trim() }
            : {}),
          quarantineReport: sanction && quarantine,
          suspendTarget: sanction && suspend,
        });
      }}
    >
      <SelectField
        label="Decision"
        value={decision}
        onChange={(e) => setDecision(e.target.value as 'resolved' | 'dismissed')}
      >
        <option value="resolved">Resolve (upheld or acted on)</option>
        <option value="dismissed">Dismiss (not upheld)</option>
      </SelectField>
      <TextAreaField
        label="Resolution (the reporter sees this)"
        value={text}
        maxLength={SAFETY_LIMITS.resolutionMax}
        error={fieldError(mod.resolve.error, 'resolutionText')}
        onChange={(e) => setText(e.target.value)}
      />
      {report && sanction ? (
        <TextAreaField
          label="Display correction on the report (optional)"
          hint="Shown to both report participants, attributed to a CoFoundry moderator. Answers and scores are never changed."
          value={correction}
          maxLength={SAFETY_LIMITS.correctionMax}
          onChange={(e) => setCorrection(e.target.value)}
        />
      ) : null}
      {report && sanction ? (
        <CheckboxField
          label="Quarantine the report"
          hint="No new collaboration requests can use it; the AI narrative is hidden. Source answers stay visible."
          checked={quarantine}
          onChange={(e) => setQuarantine(e.target.checked)}
        />
      ) : null}
      {ctx.case.targetUserId && sanction ? (
        <CheckboxField
          label="Suspend the target account"
          hint="Revokes their sessions and ends their pending requests, matches and sprints. Records are kept. Requires an explicit resolution reason."
          checked={suspend}
          onChange={(e) => setSuspend(e.target.checked)}
        />
      ) : null}
      <Button
        type="submit"
        className="self-start"
        disabled={!text.trim()}
        loading={mod.resolve.isPending}
      >
        Record decision
      </Button>
      <ModError error={mod.resolve.error} title="Decision not recorded" />
    </form>
  );
}

function Context({ ctx }: { ctx: CaseContextView }) {
  const mod = useModeration(ctx.case.id);
  const [note, setNote] = useState('');
  const c = ctx.case;
  return (
    <div className="flex max-w-3xl flex-col gap-10">
      <section aria-labelledby="case-claim">
        <SectionHeading
          id="case-claim"
          title="Reporter’s claim"
          description="A user-submitted claim, not a verified finding."
          aside={<Badge tone={caseStatusTone(c.status)}>{CASE_STATUS_LABELS[c.status]}</Badge>}
        />
        <p className="whitespace-pre-wrap border-l-2 border-line-strong pl-4 text-ink">{c.text}</p>
        <dl className="mt-5 divide-y divide-line border-y border-line text-sm">
          <InfoRow label="Target">
            {CASE_TARGET_TYPE_LABELS[c.targetType]} ·{' '}
            <span className="font-mono text-xs break-all text-ink-muted">{c.targetId}</span>
          </InfoRow>
          <InfoRow label="Related open cases">
            <span className="tabular font-mono">{ctx.relatedOpenCases}</span>
          </InfoRow>
          {c.hold ? (
            <InfoRow label="Evidence hold">
              {c.hold.reason} Set {formatDate(c.hold.setAt)}; review by{' '}
              {formatDate(c.hold.reviewAt)}
              {c.hold.releasedAt ? `; released ${formatDate(c.hold.releasedAt)}` : ''}.
            </InfoRow>
          ) : null}
        </dl>
      </section>
      <section aria-labelledby="case-people">
        <SectionHeading id="case-people" title="Participants" />
        <ul className="divide-y divide-line border-y border-line text-sm">
          {ctx.participants.map((p) => (
            <li key={p.userId} className="py-3 text-ink">
              {p.displayName}{' '}
              <span className="text-ink-muted">
                · {p.role} · {p.status} ·{' '}
                <span className="font-mono text-xs break-all text-ink-faint">{p.userId}</span>
              </span>
            </li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="case-evidence">
        <SectionHeading
          id="case-evidence"
          title="Minimum evidence"
          description="Read-only. Moderators cannot edit answers, scores or consent history."
        />
        <dl className="divide-y divide-line border-y border-line text-sm">
          {ctx.evidence.map((e, i) => (
            <div key={`${e.label}-${i}`} className="py-3">
              <dt className="font-medium text-ink">{e.label}</dt>
              <dd className="mt-1 whitespace-pre-wrap text-ink-muted">{e.value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <section aria-labelledby="case-notes" className="flex flex-col">
        <SectionHeading
          id="case-notes"
          title="Internal notes"
          description="Visible to moderators only."
        />
        <ul className="divide-y divide-line border-y border-line text-sm empty:hidden">
          {c.notes.map((n, i) => (
            <li key={i} className="py-3 text-ink">
              {n.text}{' '}
              <span className="tabular mt-0.5 block font-mono text-xs text-ink-faint">
                {formatDate(n.at)}
              </span>
            </li>
          ))}
        </ul>
        {c.status === 'in_review' ? (
          <div className="mt-5 flex flex-col gap-3">
            <TextAreaField
              label="Add a note"
              value={note}
              maxLength={SAFETY_LIMITS.noteMax}
              onChange={(e) => setNote(e.target.value)}
            />
            <Button
              variant="secondary"
              className="self-start"
              disabled={!note.trim()}
              loading={mod.note.isPending}
              onClick={() => mod.note.mutate(note.trim(), { onSuccess: () => setNote('') })}
            >
              Save note
            </Button>
            <ModError error={mod.note.error} />
          </div>
        ) : null}
      </section>
      {c.status === 'in_review' ? (
        <Card as="section" aria-labelledby="case-resolve">
          <SectionHeading id="case-resolve" title="Decision" />
          <ResolveForm ctx={ctx} />
        </Card>
      ) : (
        <Alert
          tone={c.status === 'resolved' ? 'success' : 'info'}
          title={`Case ${CASE_STATUS_LABELS[c.status].toLowerCase()}`}
        >
          {c.resolutionText}
          {c.displayCorrection ? ` Display correction: ${c.displayCorrection}` : ''}
          {c.quarantinedReport ? ' The report was quarantined.' : ''}
          {c.suspendedTarget ? ' The target account was suspended.' : ''}
        </Alert>
      )}
    </div>
  );
}

export function CaseDetailPage() {
  const { caseId = '' } = useParams();
  const list = useCaseSummary(caseId);
  const summary = list.data;
  const mod = useModeration(caseId);
  const ctx = useCaseContext(caseId, !!summary?.assignedToMe);
  return (
    <div className="flex flex-col">
      <Link
        to="/moderator/cases"
        className="mb-3 inline-flex items-center gap-1.5 self-start rounded-sm text-sm text-ink-muted transition-colors hover:text-ink"
      >
        <ArrowLeft className="size-3.5" aria-hidden="true" /> Case queue
      </Link>
      <PrivilegedQueryState
        accountPath={MOD_ACCOUNT}
        query={list}
        isEmpty={() => !summary}
        empty={<EmptyState title="Case not found" />}
      >
        {() =>
          summary ? (
            <>
              <PageHeader title={caseTitle(summary)} />
              {!summary.assignedToMe ? (
                summary.assigned ? (
                  <Alert tone="caution" title="Assigned to another moderator" className="max-w-3xl">
                    Only the assigned moderator can read this case’s evidence.
                  </Alert>
                ) : (
                  <Card className="flex max-w-3xl flex-col gap-4">
                    <p className="text-ink">
                      Claim this case to read its evidence and record a decision.
                    </p>
                    <Button
                      className="self-start"
                      loading={mod.claim.isPending}
                      onClick={() => mod.claim.mutate()}
                    >
                      Claim case
                    </Button>
                    <ModError error={mod.claim.error} />
                  </Card>
                )
              ) : ctx.isPending ? (
                <p className="py-4 text-sm text-ink-muted">Loading evidence…</p>
              ) : isMfaRequired(ctx.error) ? (
                <MfaRequiredNotice accountPath={MOD_ACCOUNT} />
              ) : ctx.error instanceof ApiError ? (
                <Alert tone="danger" title="Evidence unavailable" className="max-w-3xl">
                  {ctx.error.message}
                </Alert>
              ) : ctx.data ? (
                <Context ctx={ctx.data} />
              ) : null}
            </>
          ) : null
        }
      </PrivilegedQueryState>
    </div>
  );
}
