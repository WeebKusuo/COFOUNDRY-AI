import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { ArrowLeft, Gavel } from 'lucide-react';
import {
  ADMIN_LIMITS as L,
  OFFER_ROUND_ACTION_LABELS,
  formatBerry,
  type AdminDisputeStage,
  type AdminOfferStatusFilter,
  type AdminOfferView,
} from '@cofoundry/shared';
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ExternalLink,
  Tabs,
  TextAreaField,
  TextField,
} from '../../components/ui';
import { formatDate } from '../briefs/status';
import { Row, fieldError } from '../collaboration/parts';
import { PrivilegedQueryState } from '../account/SecurityPage';
import { OfferStatusBadge } from '../offers/OffersPages';
import { ApiError } from '../../lib/api/client';
import { ACCOUNT_PATH, AdminError, PageHeader } from './common';
import { SprintSettlementDetails } from './SprintDetails';
import {
  useAdminOffer,
  useAdminOffers,
  useAdminSprint,
  useHeldSprints,
  useResolveDispute,
  useResolveSprint,
} from './api';

const FILTERS: Array<{ id: AdminOfferStatusFilter; label: string }> = [
  { id: 'disputed', label: 'Disputed' },
  { id: 'submitted', label: 'Awaiting founder review' },
  { id: 'funded', label: 'Funded, in progress' },
  { id: 'cancellation_pending', label: 'Cancelled — claim window open' },
];

const EMPTY_TEXT: Record<AdminOfferStatusFilter, string> = {
  disputed: 'No open disputes.',
  submitted: 'No agreements in this state.',
  funded: 'No agreements in this state.',
  cancellation_pending: 'No cancelled work is holding Berry for a claim.',
};

/** Who stopped funded work that is now in its claim window. */
function cancelledByText(o: AdminOfferView): string {
  if (o.cancelledBy === 'founder') return `Cancelled by ${o.founder.displayName} (founder)`;
  if (o.cancelledBy === 'contributor') {
    return `Cancelled by ${o.contributor.displayName} (contributor)`;
  }
  return 'Ended by CoFoundry (a block or a suspension)';
}

/**
 * The claim window of a `cancellation_pending` agreement: the contributor accepts the
 * cancellation or claims payment for the work done (a dispute) until `claimDeadline`; after it the
 * sweep returns the held Berry to the founder.
 */
function claimWindowText(o: AdminOfferView): string {
  if (!o.claimDeadline) return 'No claim deadline recorded';
  return new Date(o.claimDeadline).getTime() > Date.now()
    ? `Contributor can claim until ${formatDate(o.claimDeadline)}`
    : `Claim window ended ${formatDate(o.claimDeadline)}: the Berry goes back to the founder at the next sweep`;
}

/**
 * The state the agreement was disputed from. The server keeps it (agreement.disputeStage) but
 * does not send it; it follows from the agreement: work is submitted only from `funded`, and a
 * founder's cancellation (`cancelRequestedAt`) only happens before submission.
 */
export function disputeStageOf(o: AdminOfferView): AdminDisputeStage {
  if (o.submittedAt) return 'submitted';
  if (o.cancelRequestedAt) return 'cancellation_pending';
  return 'funded';
}

const STAGE_LABELS: Record<AdminDisputeStage, string> = {
  submitted: 'After the work was submitted',
  cancellation_pending: 'Claim for work done after the founder cancelled',
  funded: 'During the work, before submission',
};

function disputedByText(o: AdminOfferView): string {
  switch (o.disputedBy) {
    case 'system':
      return 'CoFoundry (payment held for review)';
    case 'founder':
      return `${o.founder.displayName} (founder)`;
    case 'contributor':
      return `${o.contributor.displayName} (contributor)`;
    default:
      return '—';
  }
}

/** Open disputes (oldest first) and, for context, agreements still in progress. */
export function DisputesPage() {
  const [status, setStatus] = useState<AdminOfferStatusFilter>('disputed');
  const query = useAdminOffers(status);
  const list = (
    <PrivilegedQueryState
      query={query}
      accountPath={ACCOUNT_PATH}
      loadingLabel="Loading agreements"
      isEmpty={(d) => d.length === 0}
      empty={
        <EmptyState icon={<Gavel className="size-5" aria-hidden="true" />} title="Nothing here">
          {EMPTY_TEXT[status]}
        </EmptyState>
      }
    >
      {(offers) => (
        <ul className="grid gap-4 lg:grid-cols-2">
          {offers.map((o) => (
            <Card as="li" key={o.id} className="relative flex flex-col gap-2 shadow-none">
              <div className="flex flex-wrap items-center gap-2">
                <OfferStatusBadge status={o.status} />
                {o.status === 'disputed' && o.disputedBy === 'system' ? (
                  <Badge tone="caution">Held by CoFoundry</Badge>
                ) : null}
              </div>
              <h2 className="font-semibold text-ink">
                <Link
                  to={`/admin/disputes/${o.id}`}
                  className="rounded after:absolute after:inset-0 hover:underline"
                >
                  {o.title}
                </Link>
              </h2>
              <p className="text-sm text-ink-muted">
                {o.founder.displayName} → {o.contributor.displayName} · held{' '}
                {formatBerry(o.heldBerry)}
              </p>
              {o.status === 'disputed' ? (
                <p className="text-xs text-ink-muted">
                  {o.disputedBy === 'system'
                    ? 'Nobody disputed: CoFoundry holds the payment for review'
                    : `Disputed by ${disputedByText(o)}`}{' '}
                  · {STAGE_LABELS[disputeStageOf(o)]}
                </p>
              ) : null}
              {o.status === 'cancellation_pending' ? (
                <>
                  <p className="text-xs text-ink-muted">
                    {cancelledByText(o)}
                    {o.cancelRequestedAt ? ` on ${formatDate(o.cancelRequestedAt)}` : ''} ·{' '}
                    {claimWindowText(o)}
                  </p>
                  {o.cancelReason ? (
                    <p className="line-clamp-2 text-sm text-ink">“{o.cancelReason}”</p>
                  ) : null}
                </>
              ) : null}
              {o.disputeReason ? (
                <p className="line-clamp-2 text-sm text-ink">“{o.disputeReason}”</p>
              ) : null}
              <p className="mt-auto text-xs text-ink-muted">Updated {formatDate(o.updatedAt)}</p>
            </Card>
          ))}
        </ul>
      )}
    </PrivilegedQueryState>
  );
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Disputes">
        Read both sides — terms, negotiation, the submitted work and the dispute reason — then
        decide how the held Berry is split. Both people see your resolution.
      </PageHeader>
      <Tabs
        label="Agreements by status"
        value={status}
        onChange={(id) => setStatus(id as AdminOfferStatusFilter)}
        items={FILTERS.map((f) => ({ id: f.id, label: f.label, content: list }))}
      />
      <SprintPaymentResolve />
    </div>
  );
}

/**
 * Trial sprints whose Berry is still held (oldest hold first). Only an ENDED sprint can be
 * settled here — one kept for review after a dispute, a suspension, or the contributor ending it
 * after submitting. A running sprint settles itself when it ends (the server answers 409).
 */
function SprintPaymentResolve() {
  const query = useHeldSprints();
  const [selected, setSelected] = useState<string | null>(null);
  return (
    <Card as="section" aria-labelledby="sprint-resolve-heading">
      <CardHeader
        title={<span id="sprint-resolve-heading">Trial sprint payments</span>}
        description="Sprints with Berry still held, oldest hold first. Ended sprints wait for you to split the held Berry; running ones settle themselves when they end."
      />
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading held sprint payments"
        isEmpty={(d) => d.length === 0}
        empty={<p className="text-sm text-ink-muted">No trial sprint has Berry held.</p>}
      >
        {(sprints) => (
          <div className="flex flex-col gap-5">
            <ul aria-label="Sprints with Berry held" className="flex flex-col gap-2">
              {sprints.map((sp) => (
                <li
                  key={sp.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-line p-3"
                >
                  <div className="min-w-0 text-sm">
                    <p className="flex flex-wrap items-center gap-2 font-medium text-ink">
                      {sp.founder.displayName} → {sp.contributor.displayName} ·{' '}
                      {formatBerry(sp.payment.amountBerry)} held
                      <Badge tone={sp.ended ? 'caution' : 'info'}>
                        {sp.ended ? 'Ended — needs a decision' : 'Running'}
                      </Badge>
                    </p>
                    <p className="line-clamp-1 text-ink-muted">
                      {sp.title ? `${sp.title} — ` : ''}
                      {sp.scope ?? ''}
                    </p>
                    <p className="text-xs text-ink-muted">
                      Held {formatDate(sp.payment.heldAt)}
                      {sp.submittedAt
                        ? ` · work submitted ${formatDate(sp.submittedAt)}`
                        : ' · no work submitted'}
                      {sp.cancelledAt ? ` · cancelled ${formatDate(sp.cancelledAt)}` : ''}
                    </p>
                  </div>
                  {sp.ended ? (
                    <Button
                      variant={selected === sp.id ? 'primary' : 'secondary'}
                      size="sm"
                      aria-pressed={selected === sp.id}
                      onClick={() => setSelected(sp.id)}
                    >
                      Settle
                      <span className="sr-only"> the sprint of {sp.contributor.displayName}</span>
                    </Button>
                  ) : (
                    <span className="text-xs text-ink-muted">Settles itself when it ends</span>
                  )}
                </li>
              ))}
            </ul>
            {selected ? (
              <SprintResolveForm
                key={selected}
                sprintId={selected}
                onDone={() => setSelected(null)}
              />
            ) : null}
          </div>
        )}
      </PrivilegedQueryState>
    </Card>
  );
}

function SprintResolveForm({ sprintId, onDone }: { sprintId: string; onDone: () => void }) {
  const query = useAdminSprint(sprintId);
  const resolve = useResolveSprint();
  const [release, setRelease] = useState('');
  const [resolution, setResolution] = useState('');
  const [errors, setErrors] = useState<{ release?: string; resolution?: string }>({});

  return (
    <PrivilegedQueryState
      query={query}
      accountPath={ACCOUNT_PATH}
      loadingLabel="Loading the sprint"
    >
      {(sp) => {
        const held = sp.payment.amountBerry;
        const value = /^\d+$/.test(release) ? Number(release) : null;
        const valid = value !== null && value <= held;
        const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
          event.preventDefault();
          const errs = {
            release: valid ? undefined : `Enter a whole number from 0 to ${held}.`,
            resolution:
              resolution.trim().length < L.resolutionMin
                ? `Explain the decision in at least ${L.resolutionMin} characters.`
                : undefined,
          };
          setErrors(errs);
          if (errs.release || errs.resolution || value === null) return;
          try {
            await resolve.mutateAsync({
              sprintId: sp.id,
              body: { releaseBerry: value, resolution: resolution.trim() },
            });
          } catch (err) {
            setErrors({
              release: fieldError(err, 'releaseBerry'),
              resolution: fieldError(err, 'resolution'),
            });
          }
        };
        const conflict =
          resolve.error instanceof ApiError && resolve.error.code === 'INVALID_STATE'
            ? resolve.error
            : null;
        return (
          <div className="flex flex-col gap-5 border-t border-line pt-4">
            <h3 className="font-semibold text-ink">
              {sp.title ?? 'Trial sprint'}: {sp.founder.displayName} → {sp.contributor.displayName}
            </h3>
            <SprintSettlementDetails sp={sp} />
            <form
              noValidate
              onSubmit={onSubmit}
              aria-label={`Settle the sprint of ${sp.contributor.displayName}`}
              className="flex max-w-xl flex-col gap-4 border-t border-line pt-4"
            >
              <dl className="grid gap-3 text-sm sm:grid-cols-2">
                <Row label="Founder">{sp.founder.displayName}</Row>
                <Row label="Contributor">{sp.contributor.displayName}</Row>
                <Row label="Held">{formatBerry(held)}</Row>
                <Row label="Work submitted">{formatDate(sp.submittedAt)}</Row>
              </dl>
              <p className="text-xs text-ink-muted">{sp.payment.notice}</p>
              <div className="flex flex-wrap gap-2" role="group" aria-label="Quick splits">
                <Button size="sm" variant="secondary" onClick={() => setRelease(String(held))}>
                  All to contributor
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => setRelease(String(Math.floor(held / 2)))}
                >
                  Half each
                </Button>
                <Button size="sm" variant="secondary" onClick={() => setRelease('0')}>
                  All back to founder
                </Button>
              </div>
              <TextField
                label="Berry released to the contributor"
                inputMode="numeric"
                required
                value={release}
                error={errors.release}
                hint={`0 to ${held.toLocaleString('en-IN')}`}
                onChange={(e) => setRelease(e.target.value.trim())}
              />
              <div
                aria-live="polite"
                className="rounded-sm border border-line bg-surface-sunk p-3 text-sm text-ink"
              >
                {valid && value !== null ? (
                  <>
                    <p>
                      {sp.contributor.displayName} (contributor) gets{' '}
                      <strong>{formatBerry(value)}</strong>
                    </p>
                    <p>
                      {sp.founder.displayName} (founder) gets back{' '}
                      <strong>{formatBerry(held - value)}</strong>
                    </p>
                  </>
                ) : (
                  <p className="text-ink-muted">
                    Enter an amount from 0 to {held.toLocaleString('en-IN')} to preview the split.
                  </p>
                )}
              </div>
              <TextAreaField
                label="Resolution (shared with both people)"
                required
                value={resolution}
                maxLength={L.resolutionMax}
                counter={`${resolution.length}/${L.resolutionMax}`}
                error={errors.resolution}
                onChange={(e) => setResolution(e.target.value)}
              />
              <div className="flex flex-wrap gap-3">
                <Button type="submit" loading={resolve.isPending} disabled={resolve.isSuccess}>
                  Settle sprint payment
                </Button>
                <Button variant="ghost" onClick={onDone}>
                  Close
                </Button>
              </div>
              {resolve.isSuccess ? (
                <Alert tone="success" title="Sprint payment settled" live>
                  {resolve.data.payment
                    ? `${formatBerry(resolve.data.payment.releasedBerry)} to the contributor, ${formatBerry(resolve.data.payment.returnedBerry)} back to the founder.`
                    : 'The held Berry was split.'}
                </Alert>
              ) : null}
              {conflict ? (
                <Alert tone="caution" title="This sprint can’t be settled now" live>
                  {conflict.message} Only an ended sprint with Berry still held can be settled; a
                  running sprint settles itself when it ends.
                </Alert>
              ) : !errors.release && !errors.resolution ? (
                <AdminError error={resolve.error} title="Could not settle" />
              ) : null}
            </form>
          </div>
        );
      }}
    </PrivilegedQueryState>
  );
}

export function DisputeDetailPage() {
  const { offerId = '' } = useParams();
  const query = useAdminOffer(offerId);
  return (
    <div className="flex flex-col gap-6">
      <Link
        to="/admin/disputes"
        className="flex items-center gap-1 text-sm text-ink-muted hover:underline"
      >
        <ArrowLeft className="size-4" aria-hidden="true" /> Disputes
      </Link>
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading the agreement"
      >
        {(o) => <DisputeBody o={o} />}
      </PrivilegedQueryState>
    </div>
  );
}

function DisputeBody({ o }: { o: AdminOfferView }) {
  const amount = o.agreedAmountBerry ?? o.currentAmountBerry;
  return (
    <>
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-bold text-ink sm:text-3xl">{o.title}</h1>
        <div className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
          <OfferStatusBadge status={o.status} />
          <span>
            Founder {o.founder.displayName} · contributor {o.contributor.displayName}
          </span>
        </div>
      </div>

      <Card as="section" aria-labelledby="dispute-terms">
        <CardHeader title={<span id="dispute-terms">Agreed terms</span>} />
        <dl className="grid gap-4 text-sm sm:grid-cols-2">
          <Row label="Agreed amount">{formatBerry(amount)}</Row>
          <Row label="Held in escrow now">
            <strong>{formatBerry(o.heldBerry)}</strong>
          </Row>
          <Row label="Agreed">{formatDate(o.agreedAt)}</Row>
          <Row label="Due date">{o.dueDate ? formatDate(o.dueDate) : 'No due date'}</Row>
          <Row label="Description" wide>
            <span className="whitespace-pre-wrap">{o.description}</span>
          </Row>
          <Row label="Deliverables" wide>
            <ul className="list-disc pl-5">
              {o.deliverables.map((d, i) => (
                <li key={`${i}-${d}`}>{d}</li>
              ))}
            </ul>
          </Row>
          {o.termsHash ? (
            <Row label="Terms fingerprint" wide>
              <span className="font-mono text-xs break-all">{o.termsHash}</span>
            </Row>
          ) : null}
        </dl>
      </Card>

      <Card as="section" aria-labelledby="dispute-work">
        <CardHeader
          title={<span id="dispute-work">Submitted work and dispute</span>}
          description={o.submittedAt ? `Submitted ${formatDate(o.submittedAt)}` : 'Not submitted'}
        />
        <dl className="grid gap-4 text-sm">
          <Row label="Contributor’s note">
            <span className="whitespace-pre-wrap">{o.submissionNote ?? '—'}</span>
          </Row>
          {o.submissionLink ? (
            <Row label="Link">
              <ExternalLink url={o.submissionLink} label="Contributor’s link" />
            </Row>
          ) : null}
          {o.disputedBy ? (
            <>
              <Row label="Raised by">{disputedByText(o)}</Row>
              <Row label="Stage">{STAGE_LABELS[disputeStageOf(o)]}</Row>
              <Row label="Disputed">{formatDate(o.disputedAt)}</Row>
            </>
          ) : null}
          {o.cancelRequestedAt ? (
            <Row label="Cancellation">
              {o.cancelledBy === 'founder'
                ? `${o.founder.displayName} (founder) cancelled`
                : o.cancelledBy === 'contributor'
                  ? `${o.contributor.displayName} (contributor) cancelled`
                  : 'Ended by CoFoundry'}{' '}
              on {formatDate(o.cancelRequestedAt)}
              {o.claimDeadline ? ` · claim window until ${formatDate(o.claimDeadline)}` : ''}
              {o.cancelReason ? (
                <span className="block whitespace-pre-wrap text-ink-muted">“{o.cancelReason}”</span>
              ) : null}
            </Row>
          ) : null}
          {o.closedReason ? <Row label="Closed reason (internal)">{o.closedReason}</Row> : null}
          <Row label="Dispute reason">
            <span className="whitespace-pre-wrap">{o.disputeReason ?? '—'}</span>
          </Row>
          {o.resolution ? (
            <Row label="Resolution">
              <span className="whitespace-pre-wrap">{o.resolution}</span>
            </Row>
          ) : null}
        </dl>
      </Card>

      <Card as="section" aria-labelledby="dispute-rounds">
        <CardHeader title={<span id="dispute-rounds">Negotiation</span>} />
        <ol className="flex flex-col gap-2 border-l border-line pl-4 text-sm">
          {o.rounds.map((r) => (
            <li key={r.number}>
              <p className="text-ink">
                {r.by === 'founder' ? o.founder.displayName : o.contributor.displayName}{' '}
                {OFFER_ROUND_ACTION_LABELS[r.action].toLowerCase()}
                {r.amountBerry !== null ? ` ${formatBerry(r.amountBerry)}` : ''}
              </p>
              {r.message ? <p className="text-ink-muted">“{r.message}”</p> : null}
              <p className="text-xs text-ink-muted">
                Round {r.number} · {formatDate(r.at)}
              </p>
            </li>
          ))}
        </ol>
      </Card>

      {o.status === 'disputed' && o.disputedBy === 'system' ? (
        <Alert tone="caution" title="CoFoundry is holding this payment">
          Neither person opened a dispute: the collaboration ended after the work was submitted (a
          block or a suspension), so the held Berry waits for your decision. Your resolution is
          shared with both people.
        </Alert>
      ) : null}
      {o.status === 'cancellation_pending' ? (
        <Alert tone="info" title="Waiting for the contributor">
          {cancelledByText(o)} after the work was funded, so {formatBerry(o.heldBerry)} stays held.{' '}
          {claimWindowText(o)}. If {o.contributor.displayName} accepts the cancellation, or does not
          claim in time, the Berry goes back to the founder. A claim for the work done opens a
          dispute that you resolve here.
        </Alert>
      ) : null}
      {o.status === 'disputed' ? <ResolveForm o={o} /> : null}
    </>
  );
}

function ResolveForm({ o }: { o: AdminOfferView }) {
  const resolve = useResolveDispute();
  const [release, setRelease] = useState('');
  const [resolution, setResolution] = useState('');
  const [errors, setErrors] = useState<{ release?: string; resolution?: string }>({});
  const held = o.heldBerry;
  const value = /^\d+$/.test(release) ? Number(release) : null;
  const valid = value !== null && value <= held;

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const errs = {
      release: valid ? undefined : `Enter a whole number from 0 to ${held}.`,
      resolution:
        resolution.trim().length < L.resolutionMin
          ? `Explain the decision in at least ${L.resolutionMin} characters.`
          : undefined,
    };
    setErrors(errs);
    if (errs.release || errs.resolution || value === null) return;
    try {
      await resolve.mutateAsync({
        offerId: o.id,
        body: { releaseBerry: value, resolution: resolution.trim() },
      });
    } catch (err) {
      setErrors({
        release: fieldError(err, 'releaseBerry'),
        resolution: fieldError(err, 'resolution'),
      });
    }
  };

  return (
    <Card as="section" aria-labelledby="resolve-heading">
      <CardHeader
        title={<span id="resolve-heading">Resolve the dispute</span>}
        description={`${formatBerry(held)} is held. Whatever you don’t release to the contributor goes back to the founder.`}
      />
      {held === 0 ? (
        <Alert tone="caution" title="Nothing is held for this agreement" className="mb-4">
          Releasing anything above 0 will fail. Check the ledger before resolving.
        </Alert>
      ) : null}
      <form noValidate onSubmit={onSubmit} className="flex max-w-xl flex-col gap-4">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Quick splits">
          <Button size="sm" variant="secondary" onClick={() => setRelease(String(held))}>
            All to contributor
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setRelease(String(Math.floor(held / 2)))}
          >
            Half each
          </Button>
          <Button size="sm" variant="secondary" onClick={() => setRelease('0')}>
            All back to founder
          </Button>
        </div>
        <TextField
          label="Berry released to the contributor"
          inputMode="numeric"
          required
          value={release}
          error={errors.release}
          hint={`0 to ${held.toLocaleString('en-IN')}`}
          onChange={(e) => setRelease(e.target.value.trim())}
        />
        <div
          aria-live="polite"
          className="rounded-sm border border-line bg-surface-sunk p-3 text-sm text-ink"
        >
          {valid && value !== null ? (
            <>
              <p>
                {o.contributor.displayName} (contributor) gets <strong>{formatBerry(value)}</strong>
              </p>
              <p>
                {o.founder.displayName} (founder) gets back{' '}
                <strong>{formatBerry(held - value)}</strong>
              </p>
            </>
          ) : (
            <p className="text-ink-muted">
              Enter an amount from 0 to {held.toLocaleString('en-IN')} to preview the split.
            </p>
          )}
        </div>
        <TextAreaField
          label="Resolution (shared with both people)"
          required
          value={resolution}
          maxLength={L.resolutionMax}
          counter={`${resolution.length}/${L.resolutionMax}`}
          error={errors.resolution}
          onChange={(e) => setResolution(e.target.value)}
        />
        <div>
          <Button type="submit" loading={resolve.isPending}>
            Resolve dispute
          </Button>
        </div>
        {resolve.isSuccess ? (
          <Alert tone="success" title="Dispute resolved" live>
            The Berry was split and both people can read your resolution.
          </Alert>
        ) : null}
        {!errors.release && !errors.resolution ? (
          <AdminError error={resolve.error} title="Could not resolve" />
        ) : null}
      </form>
    </Card>
  );
}
