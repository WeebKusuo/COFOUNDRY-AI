import { Link } from 'react-router';
import { Construction } from 'lucide-react';
import type { UserRole } from '@cofoundry/shared';
import { Badge, ButtonLink, Card, EmptyState } from '../../components/ui';
import { useAuth } from '../../lib/auth';
import { WORKSPACES, workspaceHref, type NavItem } from './nav';
import { NavItemBadge } from './NavBadge';
import { useMyBriefs } from '../briefs/api';
import { useOffersSummary } from '../offers/api';

function PageHeader({ title, description }: { title: string; description: string }) {
  return (
    <div className="mb-8 max-w-3xl">
      <h1 className="text-2xl font-bold text-ink sm:text-3xl">{title}</h1>
      <p className="mt-2 text-ink-muted">{description}</p>
    </div>
  );
}

/** Workspace overview: what each area will do, with links to the planned screens. */
export function WorkspaceHome({ role }: { role: UserRole }) {
  const def = WORKSPACES[role];
  const areas = def.nav.filter((n) => n.path !== '');
  return (
    <>
      <PageHeader title={def.title} description={def.summary} />
      {role === 'founder' || role === 'candidate' ? <ProfileStatus role={role} /> : null}
      {role === 'founder' ? <BriefStatus /> : null}
      {role === 'founder' || role === 'candidate' ? <OffersStatus role={role} /> : null}
      <h2 className="label-mono mb-4 border-b border-line pb-2 text-ink">
        Areas in this workspace
      </h2>
      <ul className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {areas.map((item) => {
          const Icon = item.icon;
          return (
            <Card as="li" key={item.path} className="relative flex flex-col gap-2 shadow-none">
              <Icon className="size-4 text-ink-muted" aria-hidden="true" />
              <h3 className="flex items-center gap-2 font-semibold text-ink">
                <Link
                  to={workspaceHref(def, item)}
                  className="rounded after:absolute after:inset-0 hover:underline"
                >
                  {item.label}
                </Link>
                <NavItemBadge item={item} />
              </h3>
              <p className="text-sm text-ink-muted">{item.purpose}</p>
            </Card>
          );
        })}
      </ul>
    </>
  );
}

function ProfileStatus({ role }: { role: 'founder' | 'candidate' }) {
  const { profileSummaries } = useAuth();
  const summary = profileSummaries.find((p) => p.role === role);
  const href = `${WORKSPACES[role].basePath}/profile`;
  return (
    <Card
      as="section"
      aria-label="Profile status"
      className="mb-8 flex flex-wrap items-center justify-between gap-4 shadow-none"
    >
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="font-semibold text-ink">Your profile</h2>
          <Badge tone={summary?.complete ? 'brand' : 'caution'}>
            {!summary ? 'Not started' : summary.complete ? 'Complete' : 'Incomplete'}
          </Badge>
        </div>
        <p className="mt-1 text-sm text-ink-muted">
          {role === 'candidate'
            ? 'A complete profile is required before you can turn on discovery.'
            : 'Candidates see your bio and company link next to your briefs.'}
        </p>
      </div>
      <ButtonLink to={href} variant="secondary" size="sm">
        {summary ? 'Edit profile' : 'Create profile'}
      </ButtonLink>
    </Card>
  );
}

function BriefStatus() {
  const briefs = useMyBriefs();
  const all = briefs.data?.pages.flatMap((p) => p.data) ?? [];
  const n = (s: string) => all.filter((b) => b.status === s).length;
  return (
    <Card
      as="section"
      aria-label="Brief status"
      className="mb-8 flex flex-wrap items-center justify-between gap-4 shadow-none"
    >
      <div>
        <h2 className="font-semibold text-ink">Your briefs</h2>
        <p className="mt-1 text-sm text-ink-muted" aria-live="polite">
          {briefs.isPending
            ? 'Loading…'
            : briefs.isError
              ? 'Could not load your briefs.'
              : all.length === 0
                ? 'No briefs yet. A published brief is required before matching.'
                : `${n('open')} open · ${n('draft')} draft · ${n('closed')} closed${briefs.hasNextPage ? ' (newest 20)' : ''}`}
        </p>
      </div>
      <ButtonLink to="/founder/briefs" variant="secondary" size="sm">
        {all.length === 0 ? 'Create a brief' : 'Manage briefs'}
      </ButtonLink>
    </Card>
  );
}

/**
 * What waits for the viewer across their paid-work offers (GET /offers/summary, polled in the
 * background like the navigation badge).
 */
function OffersStatus({ role }: { role: 'founder' | 'candidate' }) {
  const summary = useOffersSummary();
  const s = summary.data;
  const founder = role === 'founder';
  const rows: Array<[string, number]> = s
    ? founder
      ? [
          ['Your turn to respond', s.yourTurn],
          ['Agreed, waiting for your Berry', s.awaitingFunding],
          ['Work to review', s.awaitingReview],
        ]
      : [
          ['Your turn to respond', s.yourTurn],
          ['Cancelled by the founder: your decision', s.cancellationPending],
          ['Work in progress', s.inProgress],
        ]
    : [];
  return (
    <Card
      as="section"
      aria-labelledby="offers-status-heading"
      className="mb-8 flex flex-wrap items-start justify-between gap-4 shadow-none"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="offers-status-heading" className="font-semibold text-ink">
            Offers
          </h2>
          {s && s.actionRequired > 0 ? (
            <Badge tone="caution">
              {`${s.actionRequired} ${s.actionRequired === 1 ? 'needs' : 'need'} you`}
            </Badge>
          ) : null}
        </div>
        {summary.isPending ? (
          <p className="mt-1 text-sm text-ink-muted">Loading…</p>
        ) : !s ? (
          <p className="mt-1 text-sm text-ink-muted">Could not load your offers.</p>
        ) : (
          <>
            <dl className="mt-2 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
              {rows.map(([label, n]) => (
                <div key={label} className="flex items-baseline gap-2">
                  <dt className="text-ink-muted">{label}</dt>
                  <dd className="tabular font-semibold text-ink">{n}</dd>
                </div>
              ))}
            </dl>
            {s.expiringSoon > 0 ? (
              <p className="mt-2 text-sm text-caution">
                {s.expiringSoon === 1
                  ? '1 offer expires within 24 hours.'
                  : `${s.expiringSoon} offers expire within 24 hours.`}
              </p>
            ) : null}
          </>
        )}
      </div>
      <ButtonLink to={`${WORKSPACES[role].basePath}/offers`} variant="secondary" size="sm">
        Open offers
      </ButtonLink>
    </Card>
  );
}

/** A required screen whose functionality lands in a later phase — stated plainly, no dead buttons. */
export function PlannedScreen({ role, item }: { role: UserRole; item: NavItem }) {
  const def = WORKSPACES[role];
  return (
    <>
      <PageHeader title={item.label} description={item.purpose} />
      <EmptyState
        icon={<Construction className="size-5" aria-hidden="true" />}
        title="Not available yet"
      >
        This screen is part of the {def.title.toLowerCase()} and is built in a later phase. Its
        navigation, layout and states are in place now.
      </EmptyState>
    </>
  );
}
