import { useState } from 'react';
import { Link } from 'react-router';
import { HandCoins, Plus } from 'lucide-react';
import {
  OFFER_CLOSED_REASON_LABELS,
  OFFER_NEGOTIATING,
  OFFER_STATUS_LABELS,
  formatBerry,
  type OfferClosedReason,
  type OfferStatus,
  type OfferView,
} from '@cofoundry/shared';
import {
  Badge,
  ButtonLink,
  Card,
  EmptyState,
  QueryState,
  Tabs,
  type BadgeTone,
} from '../../components/ui';
import { formatDate } from '../briefs/status';
import { useOffers } from './api';

export type OfferViewer = 'founder' | 'candidate';

export const offersBase = (viewer: OfferViewer) =>
  viewer === 'founder' ? '/founder/offers' : '/candidate/offers';

const TONE: Record<OfferStatus, BadgeTone> = {
  awaiting_contributor: 'info',
  awaiting_founder: 'info',
  rejected: 'neutral',
  withdrawn: 'neutral',
  expired: 'neutral',
  agreed: 'caution',
  funded: 'brand',
  cancellation_pending: 'caution',
  submitted: 'info',
  completed: 'brand',
  cancelled: 'neutral',
  disputed: 'danger',
  resolved: 'neutral',
};

export function OfferStatusBadge({ status }: { status: OfferStatus }) {
  return <Badge tone={TONE[status]}>{OFFER_STATUS_LABELS[status]}</Badge>;
}

const CLOSED: readonly OfferStatus[] = [
  'rejected',
  'withdrawn',
  'expired',
  'completed',
  'cancelled',
  'resolved',
];

/** The participant label of `closedReason` (administrators may see raw values: no label). */
export function closedReasonLabel(reason: string | null): string | null {
  return reason && Object.hasOwn(OFFER_CLOSED_REASON_LABELS, reason)
    ? OFFER_CLOSED_REASON_LABELS[reason as OfferClosedReason]
    : null;
}

/** Offers a founder sent, or a contributor received. */
export function OffersListPage({ viewer }: { viewer: OfferViewer }) {
  const founder = viewer === 'founder';
  const query = useOffers(founder ? 'founder' : 'contributor');
  const [tab, setTab] = useState<'open' | 'closed'>('open');

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-2xl">
          <h1 className="text-2xl font-bold text-ink sm:text-3xl">Offers</h1>
          <p className="mt-2 text-ink-muted">
            {founder
              ? 'Paid work you offered to contributors. Agree an amount together, then hold the Berry — work starts only once it is held.'
              : 'Paid work founders offered you. Accept, counter or decline. Don’t start until the Berry is held — there is no unpaid trial work here.'}
          </p>
        </div>
        {founder ? (
          <ButtonLink to="/founder/offers/new" variant="primary">
            <Plus className="size-4" aria-hidden="true" /> Make an offer
          </ButtonLink>
        ) : null}
      </div>
      <QueryState
        query={query}
        loadingLabel="Loading offers"
        isEmpty={(d) => d.length === 0}
        empty={
          <EmptyState
            icon={<HandCoins className="size-5" aria-hidden="true" />}
            title={founder ? 'No offers yet' : 'No offers received yet'}
          >
            {founder
              ? 'Make an offer from an interview report, a match or a recommended candidate, or with “Make an offer” above.'
              : 'When a founder offers you paid work, it appears here with its terms.'}
          </EmptyState>
        }
      >
        {(offers) => {
          const open = offers.filter((o) => !CLOSED.includes(o.status));
          const closed = offers.filter((o) => CLOSED.includes(o.status));
          const list = (items: OfferView[]) =>
            items.length === 0 ? (
              <p className="rounded-sm border border-dashed border-line-strong p-6 text-center text-sm text-ink-muted">
                Nothing here.
              </p>
            ) : (
              <ul className="grid gap-4 lg:grid-cols-2">
                {items.map((o) => (
                  <OfferCard key={o.id} offer={o} viewer={viewer} />
                ))}
              </ul>
            );
          return (
            <Tabs
              label="Filter offers"
              value={tab}
              onChange={(id) => setTab(id as 'open' | 'closed')}
              items={[
                { id: 'open', label: 'Open', count: open.length, content: list(open) },
                { id: 'closed', label: 'Closed', count: closed.length, content: list(closed) },
              ]}
            />
          );
        }}
      </QueryState>
    </div>
  );
}

function OfferCard({ offer: o, viewer }: { offer: OfferView; viewer: OfferViewer }) {
  const other = o.myRole === 'founder' ? o.contributor : o.founder;
  const closed = CLOSED.includes(o.status) ? closedReasonLabel(o.closedReason) : null;
  return (
    <Card as="li" className="relative flex flex-col gap-2 shadow-none">
      <div className="flex flex-wrap items-center gap-2">
        <OfferStatusBadge status={o.status} />
        {o.yourTurn && OFFER_NEGOTIATING.includes(o.status) ? (
          <Badge tone="caution">Your turn</Badge>
        ) : null}
        {o.allowedActions?.includes('accept_cancellation') ? (
          <Badge tone="caution">Your decision</Badge>
        ) : null}
      </div>
      <h2 className="font-semibold text-ink">
        <Link
          to={`${offersBase(viewer)}/${o.id}`}
          className="rounded after:absolute after:inset-0 hover:underline"
        >
          {o.title}
        </Link>
      </h2>
      <p className="text-sm text-ink-muted">
        {o.myRole === 'founder' ? 'To' : 'From'} {other.displayName} ·{' '}
        {formatBerry(o.agreedAmountBerry ?? o.currentAmountBerry)}
      </p>
      <p className="mt-auto text-xs text-ink-muted">
        {OFFER_NEGOTIATING.includes(o.status) && o.respondBy
          ? `Respond by ${formatDate(o.respondBy)}`
          : o.status === 'cancellation_pending' && o.claimDeadline
            ? `Claim window closes ${formatDate(o.claimDeadline)}`
            : `${closed ? `${closed} · ` : ''}Updated ${formatDate(o.updatedAt)}`}
      </p>
    </Card>
  );
}
