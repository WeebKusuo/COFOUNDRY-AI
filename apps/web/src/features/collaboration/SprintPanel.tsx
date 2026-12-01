import { useEffect, useId, useState } from 'react';
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { CheckCircle2 } from 'lucide-react';
import {
  ACKNOWLEDGEMENT_NOTICE,
  CRITERION_OUTCOMES,
  CRITERION_OUTCOME_LABELS,
  IP_POLICY_NOTICE,
  SPRINT_HOUR_CAP_NOTICE,
  SPRINT_LIMITS as L,
  SPRINT_PAID_NOTICE,
  SAFETY_LIMITS,
  SPRINT_PAYMENT_STATUS_LABELS,
  SPRINT_TERMINAL_REASON_LABELS,
  SUBMISSION_ATTESTATION,
  checkSubmissionUrl,
  formatBerry,
  isNonMonetary,
  type CriterionOutcome,
  type SprintAction,
  type SprintPaymentStatus,
  type SprintPaymentView,
  type SprintTerms,
  type SprintView,
} from '@cofoundry/shared';
import {
  Alert,
  Badge,
  Button,
  Card,
  CheckboxField,
  ExternalLink,
  QueryState,
  SelectField,
  TextAreaField,
  TextField,
  type BadgeTone,
} from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { useFocusOnChange } from '../../lib/focus';
import { formatDate } from '../briefs/status';
import { ReportControl } from '../safety/SafetyActions';
import { timeLeft } from '../offers/time';
import { useClaimSprintPayment, useSprint, useSprintActions } from './api';
import {
  CompensationText,
  CreamBerryAmount,
  Fact,
  FactList,
  MoneyRow,
  MoneySummary,
  MutationError,
  SectionTitle,
  compensationText,
  SprintStatusBadge,
  Timeline,
  fieldError,
} from './parts';
import { SprintForm } from './SprintForm';

const short = (hash: string) => `${hash.slice(0, 8)}…`;

/** Field-by-field comparison of two term versions (only changed fields are listed). */
export function VersionDiff({ from, to }: { from: SprintTerms; to: SprintTerms }) {
  const fields: Array<[string, (t: SprintTerms) => string]> = [
    ['Title', (t) => t.title],
    ['Scope', (t) => t.scope],
    ['Deliverables', (t) => t.deliverables.join('\n')],
    ['Acceptance criteria', (t) => t.criteria.map((c) => c.text).join('\n')],
    ['Expected hours', (t) => `${t.expectedHours} hours`],
    ['Deadline', (t) => formatDate(t.deadline)],
    ['Compensation', (t) => compensationText(t.compensation)],
  ];
  const changed = fields.filter(([, get]) => get(from) !== get(to));
  if (changed.length === 0) return <p className="text-sm text-ink-muted">No term changes.</p>;
  return (
    <div className="overflow-x-auto rounded-lg border border-line">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">Changed terms</caption>
        <thead className="bg-surface-sunk">
          <tr>
            <th scope="col" className="px-4 py-2.5">
              Term
            </th>
            <th scope="col" className="px-4 py-2.5">
              Before
            </th>
            <th scope="col" className="px-4 py-2.5">
              Now
            </th>
          </tr>
        </thead>
        <tbody>
          {changed.map(([label, get]) => (
            <tr key={label} className="border-t border-line align-top">
              <th scope="row" className="px-4 py-3 font-medium text-ink">
                {label}
              </th>
              <td className="px-4 py-3 whitespace-pre-wrap text-ink-muted line-through decoration-1">
                {get(from)}
              </td>
              <td className="px-4 py-3 whitespace-pre-wrap text-ink">{get(to)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TermsView({ s }: { s: SprintView }) {
  const t = s.terms;
  return (
    <div className="flex flex-col gap-4">
      <FactList>
        <Fact label="Title">
          <span className="font-medium">{t.title}</span>
        </Fact>
        <Fact label="Scope">
          <span className="whitespace-pre-wrap">{t.scope}</span>
        </Fact>
        <Fact label="Deliverables">
          <ul className="list-disc pl-5">
            {t.deliverables.map((d) => (
              <li key={d}>{d}</li>
            ))}
          </ul>
        </Fact>
        <Fact label="Acceptance criteria">
          <ol className="list-decimal pl-5">
            {t.criteria.map((c) => (
              <li key={c.id}>{c.text}</li>
            ))}
          </ol>
        </Fact>
        <Fact label="Expected effort">{t.expectedHours} hours in total</Fact>
        <Fact label="Deadline">{formatDate(t.deadline)}</Fact>
        <Fact label="Compensation">
          <CompensationText terms={t.compensation} />
        </Fact>
        <Fact label="Intellectual property">{IP_POLICY_NOTICE}</Fact>
      </FactList>
      <p className="text-sm text-ink-muted">{SPRINT_HOUR_CAP_NOTICE}</p>
      {isNonMonetary(t.compensation) ? (
        <Alert tone="caution" title="These terms need an amount in Berry">
          {SPRINT_PAID_NOTICE} These older terms promise no payment, so they can’t be sent or
          approved until someone edits them to offer Berry.
        </Alert>
      ) : null}
    </div>
  );
}

function Approvals({ s }: { s: SprintView }) {
  return (
    <ul className="divide-y divide-line border-y border-line text-sm">
      {(['founder', 'candidate'] as const).map((role) => {
        const a = s.approvals.find((x) => x.role === role);
        const current = a && a.version === s.version && a.termsHash === s.termsHash;
        return (
          <li key={role} className="flex flex-wrap items-center gap-x-2 gap-y-1 py-3">
            {current ? (
              <CheckCircle2 className="size-4 shrink-0 text-ink" aria-hidden="true" />
            ) : (
              <span
                className="inline-block size-4 shrink-0 rounded-full border border-line-strong"
                aria-hidden="true"
              />
            )}
            <span className="font-medium text-ink">
              {role === 'founder' ? s.founder.displayName : s.candidate.displayName}
            </span>
            <span className="text-ink-muted">
              {current
                ? `approved version ${a.version} (${short(a.termsHash)}) on ${formatDate(a.approvedAt)}`
                : 'has not approved the current version'}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function ReasonAction({
  label,
  button,
  danger,
  pending,
  onRun,
}: {
  label: string;
  button: string;
  danger?: boolean;
  pending: boolean;
  onRun: (reason: string) => void;
}) {
  const [reason, setReason] = useState('');
  return (
    <div className="flex flex-wrap items-end gap-3">
      <div className="min-w-0 flex-1 basis-64">
        <TextField
          label={label}
          value={reason}
          maxLength={500}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
      <Button
        variant={danger ? 'danger' : 'secondary'}
        disabled={reason.trim().length === 0}
        loading={pending}
        onClick={() => onRun(reason.trim())}
      >
        {button}
      </Button>
    </div>
  );
}

const ADD_BERRY_LINK = (
  <Link
    to="/founder/wallet"
    className="inline-flex items-center gap-1 rounded-sm font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
  >
    Add Berry
  </Link>
);

/** 409 INSUFFICIENT_BALANCE on send/approve, worded for whoever approved. */
function FundingError({ error, viewer }: { error: unknown; viewer: SprintView['viewerRole'] }) {
  if (!(error instanceof ApiError) || error.code !== 'INSUFFICIENT_BALANCE') {
    return <MutationError error={error} />;
  }
  return viewer === 'founder' ? (
    <Alert tone="caution" title="Add Berry to approve" live action={ADD_BERRY_LINK}>
      {error.message}
    </Alert>
  ) : (
    <Alert tone="caution" title="The sprint can’t start yet" live>
      The founder needs to add Berry before the sprint can start — your approval was not recorded,
      try again later.
    </Alert>
  );
}

function ApprovalControls({
  s,
  can,
  secondary,
}: {
  s: SprintView;
  can: (a: SprintAction) => boolean;
  /** Another primary action is on screen (the terms editor): this button steps back. */
  secondary: boolean;
}) {
  const actions = useSprintActions(s.id);
  const [agree, setAgree] = useState(false);
  const legacyUnpaid = isNonMonetary(s.terms.compensation);
  const sending = can('send');
  const mutation = sending ? actions.send : actions.approve;
  const founderShort = s.viewerRole === 'founder' && s.payment?.fundsAvailable === false;
  return (
    <div className="flex flex-col gap-4">
      {founderShort ? (
        <Alert tone="caution" title="Add Berry before approving" action={ADD_BERRY_LINK}>
          The sprint holds {formatBerry(s.payment?.amountBerry ?? 0)} from your wallet when it
          starts, and your wallet doesn’t cover that yet.
        </Alert>
      ) : null}
      <CheckboxField
        label={`I approve version ${s.version} of these terms exactly as shown (${short(s.termsHash)})`}
        hint={
          sending
            ? 'Sending records your approval; the other participant then approves the same version.'
            : 'The sprint starts only when both of you approved this same version. Then the Berry is held.'
        }
        checked={agree}
        onChange={(e) => setAgree(e.target.checked)}
      />
      <Button
        className="self-start"
        variant={secondary ? 'secondary' : 'primary'}
        disabled={!agree || legacyUnpaid}
        loading={mutation.isPending}
        onClick={() =>
          sending
            ? actions.send.mutate({ expectedVersion: s.version })
            : actions.approve.mutate({ expectedVersion: s.version, termsHash: s.termsHash })
        }
      >
        {sending ? 'Send for approval' : 'Approve and start the sprint'}
      </Button>
      <FundingError error={mutation.error} viewer={s.viewerRole} />
    </div>
  );
}

const PAYMENT_TONE: Record<SprintPaymentStatus, BadgeTone> = {
  not_funded: 'caution',
  legacy_unpaid: 'caution',
  legacy_unfunded: 'caution',
  held: 'info',
  released: 'success',
  returned: 'neutral',
  split: 'neutral',
};

/** Where the sprint's Berry is: not funded, held in escrow, released, returned or split. */
function PaymentCard({
  p,
  viewer,
  ended,
  submitted,
}: {
  p: SprintPaymentView;
  viewer: SprintView['viewerRole'];
  ended: boolean;
  submitted: boolean;
}) {
  return (
    <section aria-labelledby="sprint-payment-heading" className="flex flex-col gap-4">
      <SectionTitle
        id="sprint-payment-heading"
        title="Payment"
        status={
          <Badge tone={PAYMENT_TONE[p.status]}>{SPRINT_PAYMENT_STATUS_LABELS[p.status]}</Badge>
        }
        description={SPRINT_PAID_NOTICE}
      />
      <MoneySummary>
        <MoneyRow label="Amount">
          <CreamBerryAmount amount={p.amountBerry} />
        </MoneyRow>
        {p.heldAt ? <MoneyRow label="Held since">{formatDate(p.heldAt)}</MoneyRow> : null}
        {p.settledAt ? <MoneyRow label="Settled">{formatDate(p.settledAt)}</MoneyRow> : null}
        {p.status === 'released' || p.status === 'split' ? (
          <MoneyRow label="Paid to the contributor">
            <CreamBerryAmount amount={p.releasedBerry} size="default" />
          </MoneyRow>
        ) : null}
        {p.status === 'returned' || p.status === 'split' ? (
          <MoneyRow label="Returned to the founder">
            <CreamBerryAmount amount={p.returnedBerry} size="default" />
          </MoneyRow>
        ) : null}
      </MoneySummary>
      {p.status === 'not_funded' ? (
        <p className="text-sm text-ink-muted">
          {viewer === 'founder'
            ? p.fundsAvailable === false
              ? 'Your wallet doesn’t cover this amount yet. Add Berry before the final approval.'
              : 'The Berry is held from your wallet when both of you have approved.'
            : 'Don’t start yet: the founder’s Berry is held when both of you have approved, and only then does the sprint start.'}
        </p>
      ) : null}
      {p.status === 'legacy_unpaid' || p.status === 'legacy_unfunded' ? (
        <Alert tone="caution" title="No Berry is held for this sprint">
          {p.notice}
        </Alert>
      ) : null}
      {p.claimState ? (
        <ClaimWindow p={p} viewer={viewer} />
      ) : p.status === 'held' && ended ? (
        <Alert tone="caution" title="Held while CoFoundry reviews this sprint">
          {/* Held after the end without a claim window: submitted work, or a report that was open
              when the sprint ended before submission (the server keeps the Berry for both). */}
          {submitted
            ? 'The sprint ended after work was submitted, so an administrator decides how the held Berry is split.'
            : 'The sprint ended while a report about it was open, so an administrator decides how the held Berry is split.'}{' '}
          Both of you will see the resolution here.
        </Alert>
      ) : p.status === 'held' ? (
        <p className="text-sm text-ink">
          {viewer === 'founder'
            ? 'The Berry is held for this sprint and is released to the contributor when it completes.'
            : 'The Berry is held for you; it is released to your earnings when the sprint completes.'}
        </p>
      ) : null}
      {p.resolution ? (
        <Alert tone="info" title="Resolved by CoFoundry">
          {p.resolution}
        </Alert>
      ) : null}
      {p.status === 'legacy_unpaid' || p.status === 'legacy_unfunded' ? null : (
        <p className="text-xs text-ink-muted">{p.notice}</p>
      )}
    </section>
  );
}

/** The claim window of a sprint the founder ended before submission (payment.claimState). */
function ClaimWindow({ p, viewer }: { p: SprintPaymentView; viewer: SprintView['viewerRole'] }) {
  const founder = viewer === 'founder';
  const left = timeLeft(p.claimDeadline);
  const until = p.claimDeadline
    ? `${formatDate(p.claimDeadline)}${left ? ` (${left})` : ''}`
    : 'the deadline';
  switch (p.claimState) {
    case 'open':
      return (
        <Alert tone="caution" title="Claim window open">
          {founder
            ? `The sprint ended before the work was submitted, so the ${formatBerry(p.amountBerry)} stays held until ${until}: the contributor can claim payment for work already done, which a CoFoundry administrator reviews. Without a claim it comes back to you then.`
            : `The sprint ended before you submitted the work, so the ${formatBerry(p.amountBerry)} stays held until ${until}. If you already did some of the work, claim payment for it below; a CoFoundry administrator reviews both sides and decides how the Berry is split. Without a claim it goes back to the founder then.`}
        </Alert>
      );
    case 'claimed':
      return (
        <Alert tone="caution" title="Payment claimed">
          {founder
            ? 'The contributor claimed payment for work already done. The Berry stays held while a CoFoundry administrator reviews the claim and decides how it is split. Both of you will see the resolution here.'
            : 'Your claim was received. The Berry stays held while a CoFoundry administrator reviews it and decides how it is split. Both of you will see the resolution here.'}
        </Alert>
      );
    case 'admin_review':
      return (
        <Alert tone="caution" title="Held while CoFoundry reviews this sprint">
          The claim window closed while a report about this sprint was open, so an administrator
          decides how the held Berry is split. Both of you will see the resolution here.
        </Alert>
      );
    case 'returned':
      return (
        <p className="text-sm text-ink">
          No payment was claimed before the deadline, so the held Berry went back to the founder.
        </p>
      );
    default:
      return null;
  }
}

/**
 * The contributor's claim for work done while the claim window is open: a sprint report
 * (POST /reports, category sprint_dispute) that keeps the Berry held for an administrator.
 */
function ClaimPaymentForm({ s }: { s: SprintView }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const claim = useClaimSprintPayment(s.id);
  // Opening replaces the button just pressed: move focus into the form's field, and back to the
  // opener after Back.
  const fieldId = useId();
  const openerRef = useFocusOnChange<HTMLButtonElement>(open);
  useEffect(() => {
    if (open) document.getElementById(fieldId)?.focus();
  }, [open, fieldId]);
  if (claim.isSuccess) {
    return (
      <Alert tone="success" title="Claim sent" live>
        The Berry stays held while a CoFoundry administrator reviews your claim and the founder’s
        side. Track it in Safety &amp; account.
      </Alert>
    );
  }
  if (!open) {
    return (
      <div>
        <Button ref={openerRef} variant="secondary" onClick={() => setOpen(true)}>
          Claim payment for work done
        </Button>
      </div>
    );
  }
  return (
    <form
      noValidate
      className="flex max-w-xl flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        claim.mutate(text.trim());
      }}
    >
      <TextAreaField
        id={fieldId}
        label="The work you did"
        required
        hint="Describe what you did against the agreed deliverables and criteria. Only you and the assigned moderator can read this."
        value={text}
        maxLength={SAFETY_LIMITS.textMax}
        counter={`${text.length}/${SAFETY_LIMITS.textMax}`}
        error={fieldError(claim.error, 'text')}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="flex flex-wrap gap-3">
        <Button
          type="submit"
          loading={claim.isPending}
          disabled={text.trim().length < SAFETY_LIMITS.textMin}
        >
          Send claim
        </Button>
        <Button variant="ghost" onClick={() => setOpen(false)}>
          Back
        </Button>
      </div>
      <MutationError error={claim.error} title="Could not send the claim" />
    </form>
  );
}

function SubmissionForm({ s }: { s: SprintView }) {
  const actions = useSprintActions(s.id);
  const [url, setUrl] = useState('');
  const [note, setNote] = useState('');
  const [attest, setAttest] = useState(false);
  const check = url ? checkSubmissionUrl(url) : null;
  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        actions.submit.mutate({
          url: url.trim(),
          ...(note.trim() ? { note: note.trim() } : {}),
          sharePermissionAcknowledged: true,
        });
      }}
    >
      <TextField
        label="Link to your work (https)"
        hint="One link. CoFoundry never opens, fetches or runs it. Submission is final."
        value={url}
        inputMode="url"
        error={
          (check && !check.ok ? check.message : undefined) ??
          fieldError(actions.submit.error, 'url')
        }
        onChange={(e) => setUrl(e.target.value)}
      />
      <TextAreaField
        label="Note for the founder (optional)"
        value={note}
        maxLength={L.noteMax}
        counter={`${note.length}/${L.noteMax}`}
        onChange={(e) => setNote(e.target.value)}
      />
      <CheckboxField
        label={SUBMISSION_ATTESTATION}
        checked={attest}
        onChange={(e) => setAttest(e.target.checked)}
      />
      <Button
        type="submit"
        className="self-start"
        disabled={!attest || !check?.ok}
        loading={actions.submit.isPending}
      >
        Submit work
      </Button>
      <MutationError error={actions.submit.error} title="Not submitted" />
    </form>
  );
}

function ReviewForm({ s }: { s: SprintView }) {
  const actions = useSprintActions(s.id);
  const [rows, setRows] = useState(
    s.terms.criteria.map((c) => ({
      criterionId: c.id,
      outcome: '' as CriterionOutcome | '',
      reason: '',
    })),
  );
  const [summary, setSummary] = useState('');
  const ready = rows.every((r) => r.outcome && r.reason.trim());
  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        actions.review.mutate({
          criteriaResults: rows.map((r) => ({
            criterionId: r.criterionId,
            outcome: r.outcome as CriterionOutcome,
            reason: r.reason.trim(),
          })),
          ...(summary.trim() ? { summary: summary.trim() } : {}),
        });
      }}
    >
      <p className="text-sm text-ink-muted">
        Review every agreed criterion against the submission. The review is final; there is no
        automatic score.
      </p>
      {/* One group per criterion, separated by hairlines rather than boxes. */}
      <div className="divide-y divide-line border-y border-line">
        {s.terms.criteria.map((c, i) => (
          <div key={c.id} className="py-5">
            <fieldset className="flex min-w-0 flex-col gap-4">
              <legend className="mb-3 text-base font-semibold text-ink">
                Criterion {i + 1}: {c.text}
              </legend>
              <SelectField
                label="Outcome"
                value={rows[i]!.outcome}
                onChange={(e) =>
                  setRows((p) =>
                    p.map((r, j) =>
                      j === i ? { ...r, outcome: e.target.value as CriterionOutcome } : r,
                    ),
                  )
                }
              >
                <option value="">Choose…</option>
                {CRITERION_OUTCOMES.map((o) => (
                  <option key={o} value={o}>
                    {CRITERION_OUTCOME_LABELS[o]}
                  </option>
                ))}
              </SelectField>
              <TextField
                label="Evidence and feedback"
                value={rows[i]!.reason}
                maxLength={L.reviewReasonMax}
                onChange={(e) =>
                  setRows((p) => p.map((r, j) => (j === i ? { ...r, reason: e.target.value } : r)))
                }
              />
            </fieldset>
          </div>
        ))}
      </div>
      <TextAreaField
        label="Overall feedback (optional)"
        value={summary}
        maxLength={L.reviewSummaryMax}
        onChange={(e) => setSummary(e.target.value)}
      />
      <Button
        type="submit"
        className="self-start"
        disabled={!ready}
        loading={actions.review.isPending}
      >
        Record review
      </Button>
      <MutationError error={actions.review.error} title="Review not saved" />
    </form>
  );
}

function AcknowledgeForm({ s }: { s: SprintView }) {
  const actions = useSprintActions(s.id);
  const [note, setNote] = useState('');
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-ink-muted">{ACKNOWLEDGEMENT_NOTICE}</p>
      <TextAreaField
        label="Disagreement note (optional)"
        value={note}
        maxLength={L.disagreementMax}
        onChange={(e) => setNote(e.target.value)}
      />
      <Button
        className="self-start"
        loading={actions.acknowledge.isPending}
        onClick={() =>
          actions.acknowledge.mutate({
            reviewVersion: s.review?.version ?? 1,
            ...(note.trim() ? { disagreementNote: note.trim() } : {}),
          })
        }
      >
        Acknowledge the outcome
      </Button>
      <MutationError error={actions.acknowledge.error} />
    </div>
  );
}

const OUTCOME_TONE: Record<CriterionOutcome, BadgeTone> = {
  met: 'success',
  partially_met: 'caution',
  not_met: 'danger',
};

/**
 * One part of the sprint record: open text while there is nothing for the viewer to do in it,
 * a card while it holds the viewer's next action (a form or a decision).
 */
function SprintSection({
  id,
  title,
  description,
  status,
  action,
  acting,
  children,
}: {
  id: string;
  title: ReactNode;
  description?: ReactNode;
  status?: ReactNode;
  action?: ReactNode;
  acting: boolean;
  children: ReactNode;
}) {
  const heading = (
    <SectionTitle id={id} title={title} description={description} status={status} action={action} />
  );
  return acting ? (
    <Card as="section" aria-labelledby={id} className="flex flex-col gap-5">
      {heading}
      {children}
    </Card>
  ) : (
    <section aria-labelledby={id} className="flex flex-col gap-4">
      {heading}
      {children}
    </section>
  );
}

function Body({ s }: { s: SprintView }) {
  const actions = useSprintActions(s.id);
  const [editing, setEditing] = useState(false);
  const [compare, setCompare] = useState<number | null>(null);
  const can = (a: SprintAction) => s.allowedActions.includes(a);
  const earlier = s.history.filter((h) => h.version < s.version);
  const compareTo = earlier.find(
    (h) => h.version === (compare ?? earlier[earlier.length - 1]?.version),
  );
  const terminal = ['completed', 'rejected', 'cancelled'].includes(s.status);

  return (
    <div className="flex flex-col gap-10">
      <section aria-labelledby="sprint-heading" className="flex flex-col gap-4">
        <SectionTitle
          id="sprint-heading"
          title="Trial sprint"
          status={<SprintStatusBadge status={s.status} />}
          description={`Version ${s.version} · proposed by the ${s.proposerRole}`}
        />
        {s.terminalReason && s.status !== 'completed' ? (
          <Alert tone="caution" title={SPRINT_TERMINAL_REASON_LABELS[s.terminalReason]}>
            {s.terminalNote
              ? `Note: ${s.terminalNote}`
              : 'The record below is kept for both of you.'}
          </Alert>
        ) : null}
        <FactList>
          <Fact label="Work deadline">{formatDate(s.terms.deadline)}</Fact>
          {s.reviewDueAt && s.status === 'submitted' ? (
            <Fact label="Review due">{formatDate(s.reviewDueAt)}</Fact>
          ) : null}
          {s.acknowledgementDueAt && s.status === 'reviewed' ? (
            <Fact label="Acknowledgements due">{formatDate(s.acknowledgementDueAt)}</Fact>
          ) : null}
        </FactList>
      </section>

      {s.payment ? (
        <PaymentCard
          p={s.payment}
          viewer={s.viewerRole}
          ended={terminal}
          submitted={Boolean(s.submittedAt)}
        />
      ) : null}

      {s.status === 'completed' ? (
        <Alert tone="success" title="Completed trial">
          Outcome: {s.review ? CRITERION_OUTCOME_LABELS[s.review.overallOutcome] : '—'} · completed{' '}
          {formatDate(s.completedAt)}. Both of you acknowledged the review. This counts as a
          completed trial, not a hiring decision. Further agreed work can be paid in Berry through a
          CoFoundry offer.
        </Alert>
      ) : null}

      <section aria-labelledby="terms-heading" className="flex flex-col gap-4">
        <SectionTitle
          id="terms-heading"
          title="Terms"
          description={
            <>
              Terms fingerprint <span className="font-mono">{short(s.termsHash)}</span>
            </>
          }
          action={
            can('edit') && !editing ? (
              <Button variant="secondary" size="sm" onClick={() => setEditing(true)}>
                Edit terms
              </Button>
            ) : null
          }
        />
        {editing ? (
          <SprintForm
            initial={{
              title: s.terms.title,
              scope: s.terms.scope,
              deliverables: s.terms.deliverables,
              criteria: s.terms.criteria.map((c) => c.text),
              expectedHours: s.terms.expectedHours,
              deadline: s.terms.deadline,
              compensation: s.terms.compensation,
            }}
            minimum={s.minimumCompensation}
            submitLabel="Save as a new version"
            pending={actions.patch.isPending}
            error={actions.patch.error}
            onCancel={() => setEditing(false)}
            onSubmit={(changes) =>
              actions.patch.mutate(
                { expectedVersion: s.version, changes },
                { onSuccess: () => setEditing(false) },
              )
            }
          />
        ) : (
          <TermsView s={s} />
        )}
        {earlier.length > 0 && !editing ? (
          <section
            aria-labelledby="diff-heading"
            className="mt-2 flex flex-col gap-3 border-t border-line pt-5"
          >
            <div className="flex flex-wrap items-end justify-between gap-3">
              <h3 id="diff-heading" className="text-base font-semibold text-ink">
                Changes since an earlier version
              </h3>
              <div className="w-full sm:w-64">
                <SelectField
                  label="Compare with"
                  value={String(compareTo?.version ?? '')}
                  onChange={(e) => setCompare(Number(e.target.value))}
                >
                  {earlier.map((h) => (
                    <option key={h.version} value={h.version}>
                      Version {h.version} ({formatDate(h.changedAt)})
                    </option>
                  ))}
                </SelectField>
              </div>
            </div>
            <p className="text-sm text-ink-muted">
              Any change creates a new version and clears earlier approvals.
            </p>
            {compareTo ? <VersionDiff from={compareTo.terms} to={s.terms} /> : null}
          </section>
        ) : null}
      </section>

      <SprintSection
        id="approvals-heading"
        title="Approvals"
        acting={can('send') || can('approve') || can('reject')}
      >
        <Approvals s={s} />
        {can('send') || can('approve') ? (
          <ApprovalControls
            key={`${s.version}:${s.termsHash}`}
            s={s}
            can={can}
            secondary={editing}
          />
        ) : null}
        {s.status === 'awaiting_approval' && !can('approve') && !terminal ? (
          <p className="text-sm text-ink-muted">
            Waiting for the other participant to approve version {s.version}.
          </p>
        ) : null}
        {can('reject') ? (
          <ReasonAction
            label="Reason for rejecting"
            button="Reject proposal"
            pending={actions.reject.isPending}
            onRun={(reason) => actions.reject.mutate({ expectedVersion: s.version, reason })}
          />
        ) : null}
        <MutationError error={actions.reject.error} />
      </SprintSection>

      {s.status === 'active' || s.submission ? (
        <SprintSection
          id="submission-heading"
          title="Submission"
          acting={!s.submission && can('submit')}
        >
          {s.submission ? (
            <div className="flex flex-col gap-2 border-y border-line py-4 text-sm">
              <ExternalLink url={s.submission.url} label="Submitted link" />
              {s.submission.note ? (
                <p className="whitespace-pre-wrap text-ink">{s.submission.note}</p>
              ) : null}
              <p className="text-ink-muted">Submitted {formatDate(s.submission.submittedAt)}</p>
            </div>
          ) : can('submit') ? (
            <SubmissionForm s={s} />
          ) : (
            <p className="text-sm text-ink-muted">The candidate has not submitted yet.</p>
          )}
        </SprintSection>
      ) : null}

      {s.status === 'submitted' || s.review ? (
        <SprintSection id="review-heading" title="Review" acting={!s.review && can('review')}>
          {s.review ? (
            <div className="flex flex-col gap-4 text-sm">
              <p className="text-ink">
                Overall:{' '}
                <Badge tone={OUTCOME_TONE[s.review.overallOutcome]}>
                  {CRITERION_OUTCOME_LABELS[s.review.overallOutcome]}
                </Badge>{' '}
                <span className="text-ink-muted">· reviewed {formatDate(s.review.reviewedAt)}</span>
              </p>
              <ul className="divide-y divide-line border-y border-line">
                {s.review.criteriaResults.map((r) => (
                  <li key={r.criterionId} className="py-3">
                    <p className="font-medium text-ink">
                      {s.terms.criteria.find((c) => c.id === r.criterionId)?.text}:{' '}
                      {CRITERION_OUTCOME_LABELS[r.outcome]}
                    </p>
                    <p className="mt-0.5 text-ink-muted">{r.reason}</p>
                  </li>
                ))}
              </ul>
              {s.review.summary ? (
                <p className="whitespace-pre-wrap text-ink">{s.review.summary}</p>
              ) : null}
            </div>
          ) : can('review') ? (
            <ReviewForm s={s} />
          ) : (
            <p className="text-sm text-ink-muted">Waiting for the founder’s review.</p>
          )}
        </SprintSection>
      ) : null}

      {s.review ? (
        <SprintSection id="ack-heading" title="Acknowledgements" acting={can('acknowledge')}>
          <ul className="divide-y divide-line border-y border-line text-sm">
            {(['founder', 'candidate'] as const).map((role) => {
              const a = s.acknowledgements.find((x) => x.role === role);
              return (
                <li key={role} className="py-3 text-ink">
                  <span className="font-medium">
                    {role === 'founder' ? s.founder.displayName : s.candidate.displayName}
                  </span>
                  :{' '}
                  {a
                    ? `acknowledged ${formatDate(a.at)}${a.disagreementNote ? ` — “${a.disagreementNote}”` : ''}`
                    : 'not yet'}
                </li>
              );
            })}
          </ul>
          {can('acknowledge') ? <AcknowledgeForm s={s} /> : null}
        </SprintSection>
      ) : null}

      {can('claim_payment') ? (
        <SprintSection
          id="claim-heading"
          title="Claim payment for work done"
          description={`The founder ended the sprint before you submitted. If you already did some of the work, claim payment for it before ${s.payment?.claimDeadline ? formatDate(s.payment.claimDeadline) : 'the claim window closes'}; the Berry stays held until a CoFoundry administrator decides.`}
          acting
        >
          <ClaimPaymentForm s={s} />
        </SprintSection>
      ) : null}

      {can('cancel') ? (
        <SprintSection
          id="cancel-heading"
          title="Cancel the sprint"
          description={`Either of you can cancel until it is completed, including for a scope dispute. Cancelling ends the match; the record is kept. ${
            s.payment && s.payment.status !== 'held'
              ? 'No Berry is held for this sprint.'
              : !s.submittedAt
                ? s.viewerRole === 'founder'
                  ? 'The work has started but isn’t submitted, so the held Berry stays held for a few days after you cancel (or end the match): the contributor can claim payment for work already done, and without a claim it comes back to you.'
                  : 'If you cancel before submitting, the held Berry goes back to the founder unless a report about this sprint is open.'
                : s.viewerRole === 'founder'
                  ? 'The work was delivered, so the held Berry is paid to the contributor unless a dispute is open.'
                  : 'The work was delivered: if you cancel now, the held Berry stays held until a CoFoundry administrator reviews the sprint.'
          }`}
          acting
        >
          <ReasonAction
            label="Reason for cancelling"
            button="Cancel sprint"
            danger
            pending={actions.cancel.isPending}
            onRun={(reason) => actions.cancel.mutate({ reason })}
          />
          <MutationError error={actions.cancel.error} />
        </SprintSection>
      ) : null}

      <section aria-labelledby="sprint-timeline" className="flex flex-col gap-4">
        <SectionTitle id="sprint-timeline" title="Sprint history" />
        <Timeline entries={s.timeline} />
        <div className="border-t border-line pt-4">
          <ReportControl
            targetType="sprint"
            targetId={s.id}
            label="Report a problem with this sprint"
            defaultCategory="sprint_dispute"
          />
        </div>
      </section>
    </div>
  );
}

export function SprintPanel({ sprintId }: { sprintId: string }) {
  const query = useSprint(sprintId);
  return <QueryState query={query}>{(s) => <Body s={s} />}</QueryState>;
}
