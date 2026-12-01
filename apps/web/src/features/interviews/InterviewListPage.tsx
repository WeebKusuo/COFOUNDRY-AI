import { Link } from 'react-router';
import { ClipboardList } from 'lucide-react';
import { EmptyState, PageHeader, QueryState } from '../../components/ui';
import { formatDate } from '../briefs/status';
import { useInterviews } from './api';
import { EvaluationBadge, InterviewStatusBadge } from './status';

/** Founder: invitations sent and reports. Candidate: interview invitations inbox. */
export function InterviewListPage({
  viewer: role,
  embedded = false,
}: {
  viewer: 'founder' | 'candidate';
  /** Rendered inside another page (the candidate inbox tab) without its own heading. */
  embedded?: boolean;
}) {
  const query = useInterviews(role);
  const founder = role === 'founder';
  const base = founder ? '/founder/interviews' : '/candidate/inbox';
  return (
    <div className="flex flex-col">
      {embedded ? null : (
        <PageHeader
          title={founder ? 'Interviews' : 'Inbox'}
          description={
            founder
              ? 'Invitations you sent from your candidate results, their progress and the reports.'
              : 'Interview invitations from founders. Each invitation expires 7 days after it was sent.'
          }
        />
      )}
      <QueryState
        query={query}
        isEmpty={(d) => d.length === 0}
        empty={
          <EmptyState
            icon={<ClipboardList className="size-5" aria-hidden="true" />}
            title="No invitations yet"
          >
            {founder
              ? 'Invite a candidate from your Candidates page.'
              : 'When a founder invites you to an interview, it appears here.'}
          </EmptyState>
        }
      >
        {(items) => (
          <ul className="divide-y divide-line border-y border-line">
            {items.map((i) => (
              <li
                key={i.id}
                className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 py-4"
              >
                <div className="min-w-0">
                  <h2 className="text-base font-semibold text-ink">
                    <Link
                      to={`${base}/${i.id}`}
                      className="rounded-sm decoration-line-strong underline-offset-4 hover:underline"
                    >
                      {founder ? i.candidate.displayName : i.briefTitle}
                    </Link>
                  </h2>
                  <p className="mt-0.5 text-sm text-ink-muted">
                    {founder ? i.briefTitle : `From ${i.founder.displayName}`} · invited{' '}
                    {formatDate(i.invitedAt)}
                    {i.status === 'invited' ? ` · expires ${formatDate(i.expiresAt)}` : ''}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <InterviewStatusBadge status={i.status} />
                  <EvaluationBadge status={i.evaluationStatus} />
                </div>
              </li>
            ))}
          </ul>
        )}
      </QueryState>
    </div>
  );
}
