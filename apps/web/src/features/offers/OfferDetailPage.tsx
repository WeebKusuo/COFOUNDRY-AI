import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { ArrowLeft } from 'lucide-react';
import {
  OFFER_CLOSED_REASON_LABELS,
  OFFER_LIMITS as L,
  OFFER_NEGOTIATING,
  OFFER_ROUND_ACTION_LABELS,
  checkHttpsUrl,
  formatBerry,
  type OfferAction,
  type OfferView,
} from '@cofoundry/shared';
import { BerryAmount } from '../../components/brand/Berry';
import {
  Alert,
  Button,
  Card,
  ExternalLink,
  PageHeader,
  QueryState,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { useFocusOnChange } from '../../lib/focus';
import { formatDate } from '../briefs/status';
import {
  CreamBerryAmount,
  Fact,
  FactList,
  MoneyRow,
  MoneySummary,
  MutationError,
  SectionTitle,
} from '../collaboration/parts';
import { InsufficientBalanceAlert } from '../wallet/WalletPage';
import { useOffer, useOfferAction } from './api';
import { OfferStatusBadge, offersBase, type OfferViewer } from './OffersPages';
import { timeLeft } from './time';

export const NO_UNPAID_WORK_NOTICE =
  'Work starts only once the agreed Berry is held. There is no unpaid trial work: the contributor is paid when the founder accepts the work, or automatically if the founder doesn’t respond in time.';

function isConflict(err: unknown) {
  return err instanceof ApiError && err.code === 'VERSION_CONFLICT';
}

export function OfferDetailPage({ viewer }: { viewer: OfferViewer }) {
  const { offerId = '' } = useParams();
  const query = useOffer(offerId);
  return (
    <div>
      {/* Outside the query state, so the way back is there while the offer loads or fails. */}
      <Link
        to={offersBase(viewer)}
        className="mb-3 inline-flex items-center gap-1.5 rounded-sm text-sm text-ink-muted transition-colors hover:text-ink"
      >
        <ArrowLeft className="size-3.5" aria-hidden="true" /> Offers
      </Link>
      <QueryState query={query} loadingLabel="Loading the offer">
        {(o) => <Body o={o} />}
      </QueryState>
    </div>
  );
}

function Body({ o }: { o: OfferView }) {
  const action = useOfferAction(o.id);
  // Set when the server said the terms moved on; cleared by the next action.
  const [conflict, setConflict] = useState(false);
  const founder = o.myRole === 'founder';
  const other = founder ? o.contributor : o.founder;
  const amount = o.agreedAmountBerry ?? o.currentAmountBerry;

  const run = (a: Parameters<typeof action.mutate>[0], onSuccess?: () => void) => {
    setConflict(false);
    action.mutate(a, {
      onSuccess: () => onSuccess?.(),
      onError: (err) => {
        if (isConflict(err)) setConflict(true);
      },
    });
  };

  return (
    <>
      <PageHeader
        title={o.title}
        status={<OfferStatusBadge status={o.status} />}
        description={
          <>
            {founder ? 'Offered to' : 'Offered by'} {other.displayName} · started{' '}
            {formatDate(o.createdAt)}
          </>
        }
      />

      <div className="flex flex-col gap-8">
        <div className="flex flex-col gap-4">
          <Alert tone="info" title="No unpaid work">
            {NO_UNPAID_WORK_NOTICE}
          </Alert>

          {conflict ? (
            <Alert tone="caution" title="The terms changed" live>
              {other.displayName} responded while you were looking, so nothing was sent. Review the
              latest amount and history below, then respond again.
            </Alert>
          ) : null}
        </div>

        <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_18rem] lg:gap-12">
          <div className="flex min-w-0 flex-col gap-10">
            <section aria-labelledby="terms-heading" className="flex flex-col gap-4">
              <SectionTitle
                id="terms-heading"
                title="Terms"
                description={
                  o.agreedAt
                    ? `Agreed ${formatDate(o.agreedAt)}. These terms are fixed.`
                    : 'What the founder is asking for. The amount is what you negotiate.'
                }
              />
              {/* The money summary: the amount being negotiated or agreed. */}
              <MoneySummary>
                <MoneyRow label={o.agreedAt ? 'Agreed amount' : 'Current amount'}>
                  <CreamBerryAmount amount={amount} rupees />
                </MoneyRow>
              </MoneySummary>
              <FactList>
                <Fact label="Due date">{o.dueDate ? formatDate(o.dueDate) : 'No due date'}</Fact>
                <Fact label="Description">
                  <span className="whitespace-pre-wrap">{o.description}</span>
                </Fact>
                <Fact label="Deliverables">
                  <ul className="list-disc pl-5">
                    {o.deliverables.map((d, i) => (
                      <li key={`${i}-${d}`}>{d}</li>
                    ))}
                  </ul>
                </Fact>
                {o.termsHash ? (
                  <Fact label="Terms fingerprint">
                    <span className="font-mono text-xs break-all">{o.termsHash}</span>
                  </Fact>
                ) : null}
              </FactList>
            </section>

            <NextStep o={o} run={run} pending={action.isPending} />

            {action.error && !isConflict(action.error) ? (
              (action.error as ApiError).code === 'INSUFFICIENT_BALANCE' && founder ? (
                <InsufficientBalanceAlert error={action.error} />
              ) : (
                <MutationError error={action.error} />
              )
            ) : null}

            {o.submittedAt ? (
              <section aria-labelledby="work-heading" className="flex flex-col gap-4">
                <SectionTitle
                  id="work-heading"
                  title="Submitted work"
                  description={`Submitted ${formatDate(o.submittedAt)}`}
                />
                <div className="flex flex-col gap-3 border-y border-line py-4">
                  <p className="max-w-[68ch] whitespace-pre-wrap text-ink">{o.submissionNote}</p>
                  {o.submissionLink ? (
                    <div>
                      <ExternalLink url={o.submissionLink} label="Contributor’s link" />
                    </div>
                  ) : null}
                </div>
              </section>
            ) : null}
          </div>

          <div className="min-w-0 lg:border-l lg:border-line lg:pl-8">
            <section aria-labelledby="history-heading" className="flex flex-col gap-4">
              <SectionTitle id="history-heading" title="Negotiation" />
              <ol className="text-sm">
                {o.rounds.map((r, i) => (
                  <li key={r.number} className="relative border-l border-line pb-5 pl-5 last:pb-0">
                    <span
                      aria-hidden="true"
                      className={cn(
                        'absolute top-[0.45rem] -left-[3.5px] size-1.5 rounded-full',
                        i === o.rounds.length - 1 ? 'bg-ink' : 'bg-line-strong',
                      )}
                    />
                    <p className="text-ink">
                      <span className="font-semibold">
                        {r.by === o.myRole
                          ? 'You'
                          : r.by === 'founder'
                            ? o.founder.displayName
                            : o.contributor.displayName}
                      </span>{' '}
                      {OFFER_ROUND_ACTION_LABELS[r.action].toLowerCase()}
                      {r.amountBerry !== null ? (
                        <>
                          {' '}
                          <BerryAmount amount={r.amountBerry} size="inline" />
                        </>
                      ) : null}
                    </p>
                    {r.message ? (
                      <p className="mt-1 whitespace-pre-wrap text-ink-muted">“{r.message}”</p>
                    ) : null}
                    <p className="mt-1 text-xs text-ink-faint">
                      Round {r.number} · {formatDate(r.at)}
                    </p>
                  </li>
                ))}
              </ol>
            </section>
          </div>
        </div>
      </div>
    </>
  );
}

type Run = (
  a: Parameters<ReturnType<typeof useOfferAction>['mutate']>[0],
  done?: () => void,
) => void;

/** What the viewer can do now: the one card on the page, since it holds the next action. */
function StepCard({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <Card as="section" aria-labelledby="next-heading" className="flex flex-col gap-4">
      <h2 id="next-heading" className="text-lg font-semibold text-ink">
        {title}
      </h2>
      {children}
    </Card>
  );
}

/** Why a closed offer ended and where any held Berry went. */
function closedText(o: OfferView): string {
  if (o.status === 'expired') return 'Nobody responded in time.';
  if (o.status === 'withdrawn') return 'The founder withdrew the offer.';
  if (o.status === 'rejected') {
    return o.closedReason === 'rejected_by_founder'
      ? 'The founder declined the counter-offer.'
      : 'The offer was declined.';
  }
  // Cancelled: a cancelled agreement never pays anyone; held Berry always went back.
  if (o.closedReason === 'unavailable') {
    return `${OFFER_CLOSED_REASON_LABELS.unavailable}. ${
      o.fundedAt ? 'The held Berry went back to the founder.' : 'Nothing had been paid.'
    }`;
  }
  if (!o.fundedAt) {
    return `The agreement was cancelled${
      o.cancelledBy ? ` by the ${o.cancelledBy}` : ''
    } before any Berry was held, so nothing was paid.`;
  }
  if (o.cancelledBy === 'contributor') {
    return 'The contributor cancelled before submitting the work, so the held Berry went back to the founder.';
  }
  if (o.cancelledBy === 'founder') {
    return 'The founder cancelled the work and the contributor didn’t claim payment for work done, so the held Berry went back to the founder.';
  }
  return 'The agreement was cancelled. The held Berry went back to the founder.';
}

/** The absolute deadline plus a reading aid: "12 Dec 2026, 10:00 IST (6 days left)". */
function deadlineText(iso: string | null | undefined): string {
  if (!iso) return 'the deadline';
  const left = timeLeft(iso);
  return `${formatDate(iso)}${left ? ` (${left})` : ''}`;
}

/** What the viewer can do now: every button comes from the server's `allowedActions`. */
function NextStep({ o, run, pending }: { o: OfferView; run: Run; pending: boolean }) {
  const founder = o.myRole === 'founder';
  const other = founder ? o.contributor : o.founder;
  const amount = o.agreedAmountBerry ?? o.currentAmountBerry;
  const can = (a: OfferAction) => o.allowedActions?.includes(a) ?? false;

  if (OFFER_NEGOTIATING.includes(o.status)) {
    return (
      <StepCard title={o.yourTurn ? 'Your response' : `Waiting for ${other.displayName}`}>
        {o.respondBy ? (
          <p className="text-sm text-ink-muted">
            {o.yourTurn ? 'Respond by' : `${other.displayName} has until`} {formatDate(o.respondBy)}
            ; after that the offer expires.
          </p>
        ) : null}
        {can('accept') ? (
          <Respond o={o} run={run} pending={pending} canDecline={!founder && can('reject')} />
        ) : o.yourTurn ? (
          <p className="text-sm text-ink-muted">You can’t respond to this offer any more.</p>
        ) : null}
        {can('withdraw') ? (
          <ReasonAction
            label="Withdraw offer"
            confirmLabel="Withdraw offer"
            description={`Withdrawing ends this negotiation for good, and ${o.contributor.displayName} sees the offer as withdrawn.`}
            withReason={false}
            pending={pending}
            onConfirm={() => run({ kind: 'withdraw' })}
          />
        ) : null}
      </StepCard>
    );
  }

  switch (o.status) {
    case 'agreed':
      return (
        <StepCard
          title={founder ? 'Hold the Berry to start the work' : 'Agreed — waiting for the Berry'}
        >
          {founder ? (
            <>
              <p className="text-sm text-ink">
                Holding {formatBerry(amount)} from your wallet starts the work. It is paid to{' '}
                {o.contributor.displayName} when you accept the work. If you cancel once the work
                has started, it stays held for a few days so {o.contributor.displayName} can claim
                payment for work already done; without a claim it comes back to you.
              </p>
              {can('fund') ? (
                <div>
                  <Button loading={pending} onClick={() => run({ kind: 'fund' })}>
                    Fund with Berry
                  </Button>
                </div>
              ) : null}
            </>
          ) : (
            <p className="text-sm text-ink">
              Don’t start yet. {o.founder.displayName} needs to hold {formatBerry(amount)} first —
              you’ll see “Berry held” here when you can begin.
            </p>
          )}
          {can('cancel') ? (
            <CancelForm
              run={run}
              pending={pending}
              description={`Nothing has been paid yet. Your reason is shared with ${other.displayName}.`}
            />
          ) : null}
        </StepCard>
      );
    case 'funded':
      return (
        <StepCard title={founder ? 'Work in progress' : 'Berry held — you can start'}>
          <p className="text-sm text-ink">
            {formatBerry(amount)} is held
            {o.fundedAt ? ` since ${formatDate(o.fundedAt)}` : ''}.{' '}
            {founder
              ? `${o.contributor.displayName} submits the work here when it’s done.`
              : 'Submit your work here when it’s done; the founder then accepts it and you’re paid.'}
          </p>
          {can('submit') ? <SubmitWork run={run} pending={pending} /> : null}
          {can('dispute') ? (
            <DisputeForm
              run={run}
              pending={pending}
              description="If you and the founder disagree about this work, a CoFoundry administrator reads both sides and decides how the held Berry is split. The Berry stays held meanwhile, and the work can’t be submitted or cancelled while the dispute is open."
            />
          ) : null}
          {can('cancel') ? (
            <CancelForm
              run={run}
              pending={pending}
              description={
                founder
                  ? `The work has started, so the ${formatBerry(amount)} stays held for a few days after you cancel: ${o.contributor.displayName} can accept the cancellation (the Berry then comes back to you) or claim payment for work already done, which a CoFoundry administrator reviews. Without a claim it comes back to you when that window closes. Your reason is shared with ${o.contributor.displayName}.`
                  : `Cancelling before you submit the work returns the held Berry to ${o.founder.displayName} at once. Your reason is shared with ${o.founder.displayName}.`
              }
            />
          ) : null}
        </StepCard>
      );
    case 'cancellation_pending': {
      const byFounder = o.cancelledBy === 'founder';
      const claimOpen = can('accept_cancellation') || can('dispute');
      if (founder) {
        return (
          <StepCard title={`Cancelled — waiting for ${o.contributor.displayName}`}>
            <p className="text-sm text-ink">
              {byFounder
                ? `You cancelled this work${o.cancelRequestedAt ? ` on ${formatDate(o.cancelRequestedAt)}` : ''}.`
                : `${OFFER_CLOSED_REASON_LABELS.unavailable}, so the work stopped.`}{' '}
              The work had started, so the {formatBerry(amount)} stays held until{' '}
              {deadlineText(o.claimDeadline)}: {o.contributor.displayName} can accept the
              cancellation, which returns the Berry to you, or claim payment for work already done,
              which a CoFoundry administrator reviews. Without a claim it comes back to you then.
            </p>
            {o.cancelReason ? (
              <p className="whitespace-pre-wrap text-sm text-ink-muted">
                Your reason: “{o.cancelReason}”
              </p>
            ) : null}
          </StepCard>
        );
      }
      return (
        <StepCard
          title={
            byFounder ? `${o.founder.displayName} cancelled this work` : 'This work was stopped'
          }
        >
          <p className="text-sm text-ink">
            {byFounder
              ? `${o.founder.displayName} cancelled the work${o.cancelRequestedAt ? ` on ${formatDate(o.cancelRequestedAt)}` : ''}.`
              : `${OFFER_CLOSED_REASON_LABELS.unavailable}, so the work stopped.`}{' '}
            The {formatBerry(amount)} stays held until {deadlineText(o.claimDeadline)} while you
            decide.
          </p>
          {o.cancelReason ? (
            <p className="whitespace-pre-wrap text-sm text-ink-muted">
              Reason given: “{o.cancelReason}”
            </p>
          ) : null}
          {claimOpen ? (
            <>
              <ul className="flex list-disc flex-col gap-1.5 pl-5 text-sm text-ink">
                <li>
                  <strong className="font-semibold">Accept the cancellation</strong> if there is no
                  work to be paid for: the Berry goes back to {o.founder.displayName} now.
                </li>
                <li>
                  <strong className="font-semibold">Claim payment for work done</strong> if you
                  already did some of the work: a CoFoundry administrator reads both sides and
                  decides how the held Berry is split.
                </li>
              </ul>
              <p className="text-sm text-ink-muted">
                If you do neither by the deadline, the Berry goes back to {o.founder.displayName}.
              </p>
              {can('dispute') ? (
                <ReasonAction
                  label="Claim payment for work done"
                  confirmLabel="Send claim"
                  openerVariant="secondary"
                  description="Describe the work you did and how it relates to the agreed deliverables. The Berry stays held and an administrator reviews your claim and the founder’s side."
                  required
                  pending={pending}
                  onConfirm={(reason) => run({ kind: 'dispute', reason })}
                />
              ) : null}
              {can('accept_cancellation') ? (
                <ReasonAction
                  label="Accept cancellation"
                  confirmLabel="Accept cancellation"
                  description={`The held Berry goes back to ${o.founder.displayName} now, and you can’t claim payment for this work afterwards.`}
                  withReason={false}
                  pending={pending}
                  onConfirm={() => run({ kind: 'accept_cancellation' })}
                />
              ) : null}
            </>
          ) : (
            <p className="text-sm text-ink-muted">
              The time to claim payment has passed, so the held Berry is going back to{' '}
              {o.founder.displayName}.
            </p>
          )}
        </StepCard>
      );
    }
    case 'submitted':
      return (
        <StepCard title={founder ? 'Review the work' : 'Waiting for the founder’s review'}>
          {o.autoReleaseAt ? (
            <p className="text-sm text-ink">
              {founder
                ? `If you don’t respond by ${formatDate(o.autoReleaseAt)}, the contributor is paid automatically.`
                : `If ${o.founder.displayName} doesn’t respond by ${formatDate(o.autoReleaseAt)}, you’re paid automatically.`}
            </p>
          ) : null}
          {can('complete') ? (
            <div>
              <Button loading={pending} onClick={() => run({ kind: 'complete' })}>
                Accept work &amp; pay {formatBerry(amount)}
              </Button>
            </div>
          ) : null}
          {can('dispute') ? (
            <DisputeForm
              run={run}
              pending={pending}
              description="The Berry stays held and automatic payment stops. An administrator reads both sides and decides how the Berry is split."
            />
          ) : null}
        </StepCard>
      );
    case 'disputed':
      return (
        <StepCard title={o.disputedBy === 'system' ? 'Held for CoFoundry review' : 'In dispute'}>
          <p className="text-sm text-ink">
            {o.disputedBy === 'system'
              ? 'CoFoundry is holding this payment for review because the collaboration ended.'
              : o.disputedBy
                ? `${o.disputedBy === o.myRole ? 'You' : o.disputedBy === 'founder' ? o.founder.displayName : o.contributor.displayName} opened a dispute${o.disputedAt ? ` on ${formatDate(o.disputedAt)}` : ''}.`
                : 'This agreement is in dispute.'}{' '}
            The Berry stays held while an administrator reviews the work and both sides.
          </p>
          {o.disputedBy !== 'system' ? (
            <p className="whitespace-pre-wrap text-sm text-ink-muted">
              Reason given: {o.disputeReason ?? '—'}
            </p>
          ) : null}
        </StepCard>
      );
    case 'resolved':
      return (
        <StepCard title="Dispute resolved">
          {o.releasedBerry !== null && o.releasedBerry !== undefined ? (
            <p className="text-sm text-ink">
              {formatBerry(o.releasedBerry)} was paid to {o.contributor.displayName} and{' '}
              {formatBerry(Math.max(0, amount - o.releasedBerry))} went back to{' '}
              {o.founder.displayName}.
            </p>
          ) : null}
          <p className="whitespace-pre-wrap text-sm text-ink">{o.resolution ?? '—'}</p>
        </StepCard>
      );
    case 'completed':
      return (
        <StepCard title="Paid">
          <p className="text-sm text-ink">
            {formatBerry(amount)} was paid to {o.contributor.displayName}
            {o.completedAt ? ` on ${formatDate(o.completedAt)}` : ''}.
          </p>
        </StepCard>
      );
    default: {
      return (
        <StepCard title="This offer is closed">
          <p className="text-sm text-ink-muted">{closedText(o)}</p>
          {o.cancelReason ? (
            <p className="whitespace-pre-wrap text-sm text-ink-muted">
              Reason given: “{o.cancelReason}”
            </p>
          ) : null}
        </StepCard>
      );
    }
  }
}

function Respond({
  o,
  run,
  pending,
  canDecline,
}: {
  o: OfferView;
  run: Run;
  pending: boolean;
  canDecline: boolean;
}) {
  const founder = o.myRole === 'founder';
  const canCounter = o.canCounter ?? o.allowedActions?.includes('counter') ?? false;
  const [mode, setMode] = useState<'choose' | 'counter' | 'decline'>('choose');
  const [amount, setAmount] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState<string | undefined>();

  const counter = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = Number(amount);
    if (!/^\d+$/.test(amount) || value < L.amountMin || value > L.amountMax) {
      return setError('Enter a whole number of Berry.');
    }
    if (value === o.currentAmountBerry)
      return setError('That is the current amount — accept it instead.');
    setError(undefined);
    run(
      {
        kind: 'respond',
        body: {
          action: 'counter',
          expectedRound: o.round,
          amountBerry: value,
          message: message.trim(),
        },
      },
      () => {
        setMode('choose');
        setAmount('');
        setMessage('');
      },
    );
  };

  if (mode === 'counter') {
    return (
      <form
        noValidate
        onSubmit={counter}
        className="flex max-w-md flex-col gap-5 border-t border-line pt-5"
      >
        <TextField
          label="Your amount (Berry)"
          inputMode="numeric"
          pattern="[0-9]*"
          required
          value={amount}
          error={error}
          hint={`Currently ${formatBerry(o.currentAmountBerry)}. 1 Berry = ₹1.`}
          onChange={(e) => setAmount(e.target.value.trim())}
        />
        <TextAreaField
          label="Message (optional)"
          value={message}
          maxLength={L.messageMax}
          counter={`${message.length}/${L.messageMax}`}
          onChange={(e) => setMessage(e.target.value)}
        />
        <div className="flex flex-wrap gap-3">
          <Button type="submit" loading={pending}>
            Send counter-offer
          </Button>
          <Button variant="ghost" onClick={() => setMode('choose')}>
            Back
          </Button>
        </div>
      </form>
    );
  }
  if (mode === 'decline') {
    return (
      <div className="flex max-w-md flex-col gap-5 border-t border-line pt-5">
        <TextAreaField
          label="Message (optional)"
          value={message}
          maxLength={L.messageMax}
          onChange={(e) => setMessage(e.target.value)}
        />
        <div className="flex flex-wrap gap-3">
          <Button
            variant="danger"
            loading={pending}
            onClick={() =>
              run({
                kind: 'respond',
                body: { action: 'reject', expectedRound: o.round, message: message.trim() },
              })
            }
          >
            Decline offer
          </Button>
          <Button variant="ghost" onClick={() => setMode('choose')}>
            Back
          </Button>
        </div>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-ink">
        Accepting agrees to {formatBerry(o.currentAmountBerry)} for the terms above.
        {founder
          ? ' If your wallet has enough Berry, it is held straight away and the work can start.'
          : ' Start only once the founder has held the Berry.'}
      </p>
      <div className="flex flex-wrap gap-3">
        <Button
          loading={pending}
          onClick={() =>
            run({
              kind: 'respond',
              body: { action: 'accept', expectedRound: o.round, message: '' },
            })
          }
        >
          Accept {formatBerry(o.currentAmountBerry)}
        </Button>
        {canCounter ? (
          <Button variant="secondary" onClick={() => setMode('counter')}>
            Counter
          </Button>
        ) : null}
        {canDecline ? (
          <Button variant="ghost" onClick={() => setMode('decline')}>
            Decline
          </Button>
        ) : null}
      </div>
      {canCounter ? null : (
        <p className="text-sm text-ink-muted">
          This negotiation reached its limit of {o.maxRounds ?? o.round} rounds, so you can’t
          counter any more: accept {formatBerry(o.currentAmountBerry)}
          {canDecline ? ' or decline' : founder ? ' or withdraw the offer' : ''}.
        </p>
      )}
    </div>
  );
}

function SubmitWork({ run, pending }: { run: Run; pending: boolean }) {
  const [note, setNote] = useState('');
  const [link, setLink] = useState('');
  const [errors, setErrors] = useState<{ note?: string; link?: string }>({});
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = link.trim();
    const errs = {
      note: note.trim() ? undefined : 'Describe what you delivered.',
      link: trimmed && !checkHttpsUrl(trimmed).ok ? 'Use a full https:// link.' : undefined,
    };
    setErrors(errs);
    if (errs.note || errs.link) return;
    run({ kind: 'submit', body: { note: note.trim(), link: trimmed || null } });
  };
  return (
    <form
      noValidate
      onSubmit={submit}
      className="flex max-w-xl flex-col gap-5 border-t border-line pt-5"
    >
      <TextAreaField
        label="What you delivered"
        required
        value={note}
        maxLength={L.noteMax}
        counter={`${note.length}/${L.noteMax}`}
        error={errors.note}
        onChange={(e) => setNote(e.target.value)}
      />
      <TextField
        label="Link to the work (optional)"
        type="url"
        inputMode="url"
        spellCheck={false}
        value={link}
        error={errors.link}
        hint="For example a pull request or repository (https only)."
        onChange={(e) => setLink(e.target.value)}
      />
      <div>
        <Button type="submit" loading={pending}>
          Submit work
        </Button>
      </div>
    </form>
  );
}

/**
 * A consequential step behind a confirmation: the first click explains what happens, the second
 * does it. With `withReason` the person can (or, `required`, must) give a reason.
 */
function ReasonAction({
  label,
  confirmLabel,
  description,
  required = false,
  withReason = true,
  openerVariant = 'ghost',
  onConfirm,
  pending,
}: {
  label: string;
  confirmLabel: string;
  description: string;
  required?: boolean;
  withReason?: boolean;
  openerVariant?: 'ghost' | 'secondary';
  onConfirm: (reason: string) => void;
  pending: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  // Each step replaces the button just pressed: opening moves focus to the explanation, Back
  // returns it to the opener (only the element on screen has its ref set).
  const descriptionRef = useFocusOnChange<HTMLParagraphElement>(open);
  const openerRef = useFocusOnChange<HTMLButtonElement>(open);
  if (!open) {
    return (
      <div>
        <Button ref={openerRef} variant={openerVariant} onClick={() => setOpen(true)}>
          {label}
        </Button>
      </div>
    );
  }
  return (
    <div className="flex max-w-xl flex-col gap-4 border-t border-line pt-5">
      <p ref={descriptionRef} tabIndex={-1} className="text-sm text-ink focus:outline-none">
        {description}
      </p>
      {withReason ? (
        <TextAreaField
          label={required ? 'Reason' : 'Reason (optional)'}
          required={required}
          value={reason}
          maxLength={L.reasonMax}
          onChange={(e) => setReason(e.target.value)}
        />
      ) : null}
      <div className="flex flex-wrap gap-3">
        <Button
          variant="danger"
          disabled={required && !reason.trim()}
          loading={pending}
          onClick={() => onConfirm(reason.trim())}
        >
          {confirmLabel}
        </Button>
        <Button variant="ghost" onClick={() => setOpen(false)}>
          Back
        </Button>
      </div>
    </div>
  );
}

/** What cancelling does depends on who cancels and whether the Berry is held: see NextStep. */
function CancelForm({
  run,
  pending,
  description,
}: {
  run: Run;
  pending: boolean;
  description: string;
}) {
  return (
    <ReasonAction
      label="Cancel agreement"
      confirmLabel="Cancel agreement"
      description={description}
      pending={pending}
      onConfirm={(reason) => run({ kind: 'cancel', reason })}
    />
  );
}

function DisputeForm({
  run,
  pending,
  description,
}: {
  run: Run;
  pending: boolean;
  description: string;
}) {
  return (
    <ReasonAction
      label="Open a dispute"
      confirmLabel="Open dispute"
      description={description}
      required
      pending={pending}
      onConfirm={(reason) => run({ kind: 'dispute', reason })}
    />
  );
}
