import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { Handshake } from 'lucide-react';
import {
  COLLABORATION_LIMITS,
  MATCH_END_REASON_LABELS,
  MATCH_NOT_EMPLOYMENT_NOTICE,
  type MatchView,
} from '@cofoundry/shared';
import {
  Alert,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  PageHeader,
  QueryState,
  TextField,
} from '../../components/ui';
import { formatDate } from '../briefs/status';
import { BlockControl, ReportControl } from '../safety/SafetyActions';
import { newOfferHref } from '../offers/NewOfferPage';
import { useEndMatch, useMatch, useMatches, useProposeSprint, useSprint } from './api';
import {
  MatchStatusBadge,
  MutationError,
  SectionTitle,
  SprintStatusBadge,
  TermsList,
  UnavailableNotice,
} from './parts';
import { SprintForm } from './SprintForm';
import { SprintPanel } from './SprintPanel';

export function MatchListPage({ viewer }: { viewer: 'founder' | 'candidate' }) {
  const query = useMatches(viewer);
  const base = viewer === 'founder' ? '/founder/matches' : '/candidate/matches';
  return (
    <>
      <PageHeader
        title="Matches"
        description="Accepted collaboration requests: the agreed terms, the trial sprint and its outcome."
      />
      <QueryState
        query={query}
        isEmpty={(d) => d.length === 0}
        empty={
          <EmptyState
            icon={<Handshake className="size-5" aria-hidden="true" />}
            title="No matches yet"
          >
            {viewer === 'founder'
              ? 'A match is created when a candidate accepts your collaboration request.'
              : 'A match is created when you accept a founder’s collaboration request.'}
          </EmptyState>
        }
      >
        {(items) => (
          <ul className="divide-y divide-line border-b border-line">
            {items.map((m) => (
              <li
                key={m.id}
                className="group relative flex flex-col items-start gap-2 py-4 first:pt-0 sm:flex-row sm:items-center sm:justify-between sm:gap-6"
              >
                <div className="min-w-0">
                  <h2 className="text-base font-semibold text-ink">
                    <Link
                      to={`${base}/${m.id}`}
                      className="rounded-sm after:absolute after:inset-0 group-hover:underline"
                    >
                      {viewer === 'founder' ? m.candidate.displayName : m.founder.displayName} ·{' '}
                      {m.briefTitle}
                    </Link>
                  </h2>
                  <p className="mt-0.5 text-sm text-ink-muted">Matched {formatDate(m.startedAt)}</p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <MatchStatusBadge status={m.status} />
                  {m.sprint ? <SprintStatusBadge status={m.sprint.status} /> : null}
                </div>
              </li>
            ))}
          </ul>
        )}
      </QueryState>
    </>
  );
}

function ProposeSprint({ m }: { m: MatchView }) {
  const propose = useProposeSprint(m.id);
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <Card as="section" aria-labelledby="propose-heading" className="flex flex-col gap-5">
        <SectionTitle
          id="propose-heading"
          title="Trial sprint"
          description="One small, bounded, paid trial (1-10 hours, deadline within 14 days) agreed by both of you before work starts. The founder’s Berry is held when it starts and released when it completes."
        />
        <Button className="self-start" onClick={() => setOpen(true)}>
          Propose a trial sprint
        </Button>
      </Card>
    );
  }
  return (
    <Card as="section" aria-labelledby="propose-heading" className="flex flex-col gap-6">
      <SectionTitle
        id="propose-heading"
        title="Propose a trial sprint"
        description="This saves a draft. Nothing is shared as agreed until you send it and both of you approve the same version."
      />
      <SprintForm
        initial={null}
        minimum={m.terms.compensation}
        submitLabel="Save draft proposal"
        pending={propose.isPending}
        error={propose.error}
        onCancel={() => setOpen(false)}
        onSubmit={(input) => propose.mutate(input)}
      />
    </Card>
  );
}

function Body({ m }: { m: MatchView }) {
  const end = useEndMatch(m.id);
  const [reason, setReason] = useState('');
  const founder = m.viewerRole === 'founder';
  // The same query SprintPanel reads (no extra request). Only Berry actually held for started,
  // unsubmitted work stays held for the claim window; older sprints may have no escrow at all.
  const sprint = useSprint(m.sprint?.id ?? null).data;
  const claimWindowOnEnd =
    founder &&
    sprint?.status === 'active' &&
    sprint.payment?.status === 'held' &&
    !sprint.submittedAt;
  const other = founder ? m.candidate : m.founder;
  const base = founder ? '/founder' : '/candidate';
  const endedNotice = m.status === 'ended' && m.endReason && !m.unavailable;
  return (
    <>
      <PageHeader
        back={{ to: `${base}/matches`, label: 'Matches' }}
        title={
          <>
            {other.displayName} · {m.briefTitle}
          </>
        }
        status={<MatchStatusBadge status={m.status} />}
        description={
          <>
            Matched {formatDate(m.startedAt)}
            {m.endedAt
              ? ` · ${m.status === 'completed' ? 'completed' : 'ended'} ${formatDate(m.endedAt)}`
              : null}
          </>
        }
      />
      {/* Terms, the sprint record and the notices read best at one column's width. */}
      <div className="flex max-w-3xl flex-col gap-10">
        {m.unavailable || endedNotice ? (
          <div className="flex flex-col gap-4">
            {m.unavailable ? <UnavailableNotice /> : null}
            {m.status === 'ended' && m.endReason && !m.unavailable ? (
              <Alert tone="caution" title={MATCH_END_REASON_LABELS[m.endReason]}>
                {m.endNote
                  ? `Note: ${m.endNote}`
                  : 'The agreement and sprint records remain readable.'}
              </Alert>
            ) : null}
          </div>
        ) : null}
        <section aria-labelledby="match-terms" className="flex flex-col gap-4">
          <SectionTitle
            id="match-terms"
            title="Agreed terms"
            description={MATCH_NOT_EMPLOYMENT_NOTICE}
            action={
              <ButtonLink to={`${base}/requests/${m.requestId}`} variant="secondary" size="sm">
                Original request
              </ButtonLink>
            }
          />
          <TermsList terms={m.terms} />
        </section>
        {m.sprint ? (
          <SprintPanel sprintId={m.sprint.id} />
        ) : m.allowedActions.includes('propose_sprint') ? (
          <ProposeSprint m={m} />
        ) : null}
        {m.allowedActions.includes('end') ? (
          <Card as="section" aria-labelledby="end-heading" className="flex flex-col gap-5">
            <SectionTitle
              id="end-heading"
              title="End the match"
              description={`Either of you can end it at any time. An unfinished sprint is cancelled. ${
                claimWindowOnEnd
                  ? 'Its work has started, so the held Berry stays held for a few days so the contributor can claim payment for work already done; without a claim it comes back to you. '
                  : ''
              }This cannot be undone.`}
            />
            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-0 flex-1 basis-64">
                <TextField
                  label="Reason (shared with the other participant)"
                  value={reason}
                  maxLength={COLLABORATION_LIMITS.reasonMax}
                  onChange={(e) => setReason(e.target.value)}
                />
              </div>
              <Button
                variant="danger"
                disabled={reason.trim().length === 0}
                loading={end.isPending}
                onClick={() => end.mutate(reason.trim())}
              >
                End match
              </Button>
            </div>
            <MutationError error={end.error} />
          </Card>
        ) : null}
        {!m.unavailable ? (
          <div className="flex flex-wrap gap-3 border-t border-line pt-6">
            <ReportControl
              targetType="user"
              targetId={other.userId}
              label={`Report ${other.displayName}`}
            />
            <BlockControl userId={other.userId} name={other.displayName} />
            {founder ? (
              <ButtonLink
                to={newOfferHref(other.userId, m.briefId)}
                state={{ contributorName: other.displayName }}
                variant="secondary"
              >
                Make an offer
              </ButtonLink>
            ) : null}
          </div>
        ) : null}
      </div>
    </>
  );
}

export function MatchDetailPage() {
  const { matchId = '' } = useParams();
  const query = useMatch(matchId);
  return <QueryState query={query}>{(m) => <Body m={m} />}</QueryState>;
}
