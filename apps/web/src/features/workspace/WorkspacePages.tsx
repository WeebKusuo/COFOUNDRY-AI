import { Link } from 'react-router';
import { ArrowRight, Construction } from 'lucide-react';
import type { UserRole } from '@cofoundry/shared';
import { Badge, ButtonLink, EmptyState, PageHeader } from '../../components/ui';
import { useAuth } from '../../lib/auth';
import { cn } from '../../lib/cn';
import { WORKSPACES, workspaceHref, type NavItem } from './nav';
import { NavItemBadge } from './NavBadge';
import { useOffersSummary } from '../offers/api';
import { FounderOverview } from './FounderOverview';

/** Workspace overview: what waits for the viewer (founder, candidate) or what each area does. */
export function WorkspaceHome({ role }: { role: UserRole }) {
  if (role === 'founder') return <FounderOverview />;
  if (role === 'candidate') return <CandidateOverview />;
  return <AreasOverview role={role} />;
}

/**
 * Candidate overview: whether their profile is ready for discovery, what waits for them across
 * offers (session profile summary, GET /offers/summary), then the areas of the workspace.
 */
function CandidateOverview() {
  const def = WORKSPACES.candidate;
  return (
    <>
      <PageHeader title={def.title} description={def.summary} />
      <div className="flex max-w-3xl flex-col gap-10">
        <ProfileStatus />
        <OffersStatus />
        <AreasList workspace="candidate" />
      </div>
    </>
  );
}

/**
 * Moderator and admin overviews have no live data of their own: a quiet list of the areas in the
 * workspace, each with its purpose.
 */
function AreasOverview({ role }: { role: 'moderator' | 'admin' }) {
  const def = WORKSPACES[role];
  return (
    <>
      <PageHeader title={def.title} description={def.summary} />
      <div className="max-w-3xl">
        <AreasList workspace={role} />
      </div>
    </>
  );
}

/** The areas of a workspace as a divided list: each label links to its screen, with its purpose. */
function AreasList({ workspace }: { workspace: 'candidate' | 'moderator' | 'admin' }) {
  const def = WORKSPACES[workspace];
  const areas = def.nav.filter((n) => n.path !== '');
  return (
    <div>
      <h2 className="mb-3 text-lg font-semibold text-ink">Areas in this workspace</h2>
      <ul className="divide-y divide-line border-y border-line">
        {areas.map((item) => (
          <li
            key={item.path}
            className="group relative flex items-start gap-4 py-4 sm:grid sm:grid-cols-[13rem_minmax(0,1fr)_auto] sm:items-baseline sm:gap-6"
          >
            <div className="min-w-0 flex-1 sm:contents">
              <h3 className="flex w-fit items-center gap-2 text-base font-semibold text-ink">
                <Link
                  to={workspaceHref(def, item)}
                  className="rounded-sm after:absolute after:inset-0 group-hover:underline"
                >
                  {item.label}
                </Link>
                <NavItemBadge item={item} />
              </h3>
              <p className="mt-1 text-sm text-ink-muted sm:mt-0">{item.purpose}</p>
            </div>
            <ArrowRight
              className="mt-1 size-4 shrink-0 text-ink-faint transition-[color,transform] group-hover:translate-x-0.5 group-hover:text-ink sm:mt-0 sm:self-center"
              aria-hidden="true"
            />
          </li>
        ))}
      </ul>
    </div>
  );
}

function ProfileStatus() {
  const { profileSummaries } = useAuth();
  const summary = profileSummaries.find((p) => p.role === 'candidate');
  const href = `${WORKSPACES.candidate.basePath}/profile`;
  return (
    <section
      aria-label="Profile status"
      className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold text-ink">Your profile</h2>
          <Badge tone={summary?.complete ? 'success' : 'caution'}>
            {!summary ? 'Not started' : summary.complete ? 'Complete' : 'Incomplete'}
          </Badge>
        </div>
        <p className="mt-1 text-sm text-ink-muted">
          A complete profile is required before you can turn on discovery.
        </p>
      </div>
      {/* Until the profile is complete, finishing it is the candidate's one next step. */}
      <ButtonLink
        to={href}
        variant={summary?.complete ? 'secondary' : 'primary'}
        size="sm"
        className="shrink-0 self-start sm:self-auto"
      >
        {summary ? 'Edit profile' : 'Create profile'}
      </ButtonLink>
    </section>
  );
}

/**
 * What waits for the candidate across their paid-work offers (GET /offers/summary, polled in the
 * background like the navigation badge).
 */
function OffersStatus() {
  const summary = useOffersSummary();
  const s = summary.data;
  // [label, count, needs the candidate's attention]: only those counts are drawn in coral.
  const rows: Array<[string, number, boolean]> = s
    ? [
        ['Your turn to respond', s.yourTurn, true],
        ['Cancelled by the founder: your decision', s.cancellationPending, true],
        ['Work in progress', s.inProgress, false],
      ]
    : [];
  return (
    <section aria-labelledby="offers-status-heading">
      <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 id="offers-status-heading" className="text-lg font-semibold text-ink">
          Offers
        </h2>
        {s && s.actionRequired > 0 ? (
          <Badge tone="caution">
            {`${s.actionRequired} ${s.actionRequired === 1 ? 'needs' : 'need'} you`}
          </Badge>
        ) : null}
        <Link
          to={`${WORKSPACES.candidate.basePath}/offers`}
          className="group ml-auto inline-flex items-center gap-1 rounded-sm text-sm font-medium text-ink-muted transition-colors hover:text-ink"
        >
          Open offers
          <ArrowRight
            className="size-3.5 transition-transform group-hover:translate-x-0.5"
            aria-hidden="true"
          />
        </Link>
      </div>
      {summary.isPending ? (
        <p className="py-4 text-sm text-ink-muted">Loading…</p>
      ) : !s ? (
        <p className="py-4 text-sm text-ink-muted">Could not load your offers.</p>
      ) : (
        <>
          <dl className="divide-y divide-line border-y border-line">
            {rows.map(([label, n, attention]) => (
              <div key={label} className="flex items-baseline justify-between gap-4 py-3.5">
                <dt className={cn('text-[0.9375rem]', n > 0 ? 'text-ink' : 'text-ink-muted')}>
                  {label}
                </dt>
                <dd
                  className={cn(
                    'tabular font-mono text-lg font-medium',
                    n === 0 ? 'text-ink-faint' : attention ? 'text-brand' : 'text-ink',
                  )}
                >
                  {n}
                </dd>
              </div>
            ))}
          </dl>
          {s.expiringSoon > 0 ? (
            <p className="mt-3 text-sm text-caution">
              {s.expiringSoon === 1
                ? '1 offer expires within 24 hours.'
                : `${s.expiringSoon} offers expire within 24 hours.`}
            </p>
          ) : null}
        </>
      )}
    </section>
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
