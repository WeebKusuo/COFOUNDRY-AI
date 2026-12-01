import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { ArrowRight } from 'lucide-react';
import { Badge, ButtonLink, PageHeader } from '../../components/ui';
import { useAuth } from '../../lib/auth';
import { cn } from '../../lib/cn';
import { useMyBriefs } from '../briefs/api';
import { useOffersSummary } from '../offers/api';
import { WORKSPACES } from './nav';

const def = WORKSPACES.founder;

/**
 * Founder overview: what is waiting for the founder, where their briefs stand and whether their
 * profile is ready — read from the same three sources as before (session profile summary,
 * GET /briefs/mine, GET /offers/summary). It does not repeat the sidebar.
 */
export function FounderOverview() {
  const briefs = useMyBriefs();
  const all = briefs.data?.pages.flatMap((p) => p.data) ?? [];
  const openBriefs = all.filter((b) => b.status === 'open').length;

  // One primary action: publish a brief first; once one is open, matching is the next step.
  const primary =
    briefs.isSuccess && openBriefs > 0 ? (
      <ButtonLink to="/founder/candidates">Find candidates</ButtonLink>
    ) : (
      <ButtonLink to="/founder/briefs">Create a brief</ButtonLink>
    );

  return (
    <>
      <PageHeader title={def.title} description={def.summary} actions={primary} />
      <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_18rem] lg:gap-12">
        <div className="flex min-w-0 flex-col gap-10">
          <OffersAttention />
          <BriefsSection briefs={briefs} />
        </div>
        <aside aria-label="Your profile" className="lg:border-l lg:border-line lg:pl-8">
          <ProfileReadiness />
        </aside>
      </div>
    </>
  );
}

function SectionHeading({
  id,
  title,
  aside,
  link,
}: {
  id: string;
  title: string;
  aside?: ReactNode;
  link?: { to: string; label: string };
}) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2">
      <h2 id={id} className="text-lg font-semibold text-ink">
        {title}
      </h2>
      {aside}
      {link ? (
        <Link
          to={link.to}
          className="group ml-auto inline-flex items-center gap-1 rounded-sm text-sm font-medium text-ink-muted transition-colors hover:text-ink"
        >
          {link.label}
          <ArrowRight
            className="size-3.5 transition-transform group-hover:translate-x-0.5"
            aria-hidden="true"
          />
        </Link>
      ) : null}
    </div>
  );
}

/** What waits for the founder across paid-work offers (GET /offers/summary, polled). */
function OffersAttention() {
  const summary = useOffersSummary();
  const s = summary.data;
  const rows: Array<{ label: string; n: number }> = s
    ? [
        { label: 'Your turn to respond', n: s.yourTurn },
        { label: 'Agreed, waiting for your Berry', n: s.awaitingFunding },
        { label: 'Work to review', n: s.awaitingReview },
      ]
    : [];
  return (
    <section aria-labelledby="offers-status-heading">
      <SectionHeading
        id="offers-status-heading"
        title="Offers"
        aside={
          s && s.actionRequired > 0 ? (
            <Badge tone="caution">{`${s.actionRequired} ${s.actionRequired === 1 ? 'needs' : 'need'} you`}</Badge>
          ) : null
        }
        link={{ to: `${def.basePath}/offers`, label: 'Open offers' }}
      />
      {summary.isPending ? (
        <p className="py-4 text-sm text-ink-muted">Loading…</p>
      ) : !s ? (
        <p className="py-4 text-sm text-ink-muted">Could not load your offers.</p>
      ) : (
        <>
          <dl className="divide-y divide-line border-y border-line">
            {rows.map(({ label, n }) => (
              <div key={label} className="flex items-baseline justify-between gap-4 py-3.5">
                <dt className={cn('text-[0.9375rem]', n > 0 ? 'text-ink' : 'text-ink-muted')}>
                  {label}
                </dt>
                <dd
                  className={cn(
                    'tabular font-mono text-lg font-medium',
                    n > 0 ? 'text-brand' : 'text-ink-faint',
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
          ) : s.actionRequired === 0 ? (
            <p className="mt-3 text-sm text-ink-muted">Nothing is waiting for you right now.</p>
          ) : null}
        </>
      )}
    </section>
  );
}

function BriefsSection({ briefs }: { briefs: ReturnType<typeof useMyBriefs> }) {
  const all = briefs.data?.pages.flatMap((p) => p.data) ?? [];
  const n = (status: string) => all.filter((b) => b.status === status).length;
  const counts: Array<{ label: string; value: number }> = [
    { label: 'Open', value: n('open') },
    { label: 'Draft', value: n('draft') },
    { label: 'Closed', value: n('closed') },
  ];
  return (
    <section aria-labelledby="brief-status-heading">
      <SectionHeading
        id="brief-status-heading"
        title="Your briefs"
        link={{
          to: `${def.basePath}/briefs`,
          label: all.length === 0 ? 'Create a brief' : 'Manage briefs',
        }}
      />
      <div aria-live="polite">
        {briefs.isPending ? (
          <p className="py-4 text-sm text-ink-muted">Loading…</p>
        ) : briefs.isError ? (
          <p className="py-4 text-sm text-ink-muted">Could not load your briefs.</p>
        ) : all.length === 0 ? (
          <p className="border-y border-line py-4 text-[0.9375rem] text-ink-muted">
            No briefs yet. A published brief is required before matching.
          </p>
        ) : (
          <>
            <dl className="grid grid-cols-3 divide-x divide-line border-y border-line">
              {counts.map((c) => (
                <div key={c.label} className="flex flex-col gap-1 px-5 py-4 first:pl-0">
                  <dt className="text-sm text-ink-muted">{c.label}</dt>
                  <dd className="tabular font-mono text-3xl font-medium text-ink">{c.value}</dd>
                </div>
              ))}
            </dl>
            {briefs.hasNextPage ? (
              <p className="mt-3 text-sm text-ink-faint">Counts cover your newest 20 briefs.</p>
            ) : null}
          </>
        )}
      </div>
    </section>
  );
}

function ProfileReadiness() {
  const { profileSummaries } = useAuth();
  const summary = profileSummaries.find((p) => p.role === 'founder');
  const status = !summary ? 'Not started' : summary.complete ? 'Complete' : 'Incomplete';
  return (
    <section aria-labelledby="profile-status-heading" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="profile-status-heading" className="text-lg font-semibold text-ink">
          Your profile
        </h2>
        <Badge tone={summary?.complete ? 'success' : 'caution'}>{status}</Badge>
      </div>
      <p className="text-sm text-ink-muted">
        Candidates see your bio and company link next to your briefs.
      </p>
      <ButtonLink
        to={`${def.basePath}/profile`}
        variant="secondary"
        size="sm"
        className="self-start"
      >
        {summary ? 'Edit profile' : 'Create profile'}
      </ButtonLink>
    </section>
  );
}
