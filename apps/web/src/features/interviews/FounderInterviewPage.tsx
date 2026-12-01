import { useState } from 'react';
import { useParams } from 'react-router';
import type { InterviewSessionView } from '@cofoundry/shared';
import { Alert, Button, ButtonLink, PageHeader, QueryState, TextField } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { formatDate } from '../briefs/status';
import { useInterview, useInterviewActions, useInterviewAvailability } from './api';
import { ReportSection } from './ReportView';
import { SendRequestPanel } from '../collaboration/RequestPages';
import { BlockControl, ReportControl } from '../safety/SafetyActions';
import { Section } from './Section';
import { EvaluationBadge, InterviewStatusBadge } from './status';
import { newOfferHref } from '../offers/NewOfferPage';

function Body({ view }: { view: InterviewSessionView }) {
  const actions = useInterviewActions(view.id);
  const [reason, setReason] = useState('');
  const canCancel = view.allowedActions.includes('cancel');
  const unstarted = view.status === 'invited' || view.status === 'accepted';
  const availability = useInterviewAvailability({ enabled: canCancel && unstarted });
  const refundsRequest = unstarted && availability.data?.refundsUnstartedInvitations === true;
  return (
    <div className="flex flex-col">
      <PageHeader
        back={{ to: '/founder/interviews', label: 'Interviews' }}
        title={
          <>
            {view.candidate.displayName} · {view.briefTitle}
          </>
        }
        status={
          <span className="flex flex-wrap items-center gap-2">
            <InterviewStatusBadge status={view.status} />
            <EvaluationBadge status={view.evaluationStatus} />
          </span>
        }
        meta={
          <span>
            Invited {formatDate(view.invitedAt)}
            {view.status === 'invited' ? ` · expires ${formatDate(view.expiresAt)}` : ''}
          </span>
        }
      />

      <div className="flex flex-col gap-10">
        {view.status !== 'submitted' ? (
          <Section
            rule={false}
            title="Progress"
            description="Answers and code become visible to you only after the candidate submits."
          >
            <dl className="grid divide-y divide-line border-y border-line sm:grid-cols-3 sm:divide-x sm:divide-y-0">
              <div className="flex flex-col gap-1 py-4 sm:px-5 sm:first:pl-0">
                <dt className="text-sm text-ink-muted">Stage</dt>
                <dd className="text-ink">{view.progress.stage.replace('_', ' ')}</dd>
              </div>
              <div className="flex flex-col gap-1 py-4 sm:px-5">
                <dt className="text-sm text-ink-muted">Questions asked</dt>
                <dd className="tabular font-mono text-lg font-medium text-ink">
                  {view.progress.questionsAsked}
                </dd>
              </div>
              <div className="flex flex-col gap-1 py-4 sm:px-5">
                <dt className="text-sm text-ink-muted">Accepted</dt>
                <dd className="tabular font-mono text-sm text-ink">
                  {formatDate(view.acceptedAt)}
                </dd>
              </div>
            </dl>
            {canCancel ? (
              <div className="flex flex-wrap items-end gap-3">
                <div className="min-w-0 flex-1 sm:max-w-md">
                  <TextField
                    label="Reason for cancelling"
                    value={reason}
                    maxLength={500}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </div>
                <Button
                  variant="danger"
                  disabled={reason.trim().length === 0}
                  loading={actions.cancel.isPending}
                  aria-describedby={refundsRequest ? 'cancel-refund-note' : undefined}
                  onClick={() => actions.cancel.mutate(reason.trim())}
                >
                  Cancel interview
                </Button>
                {refundsRequest ? (
                  <p id="cancel-refund-note" className="w-full max-w-[70ch] text-sm text-ink-muted">
                    The interview hasn’t started, so cancelling gives your interview request back.
                    It also comes back if the candidate declines or the invitation expires.
                  </p>
                ) : null}
              </div>
            ) : null}
            {actions.cancel.error instanceof ApiError ? (
              <Alert tone="danger" title="Could not cancel" live>
                {actions.cancel.error.message}
              </Alert>
            ) : null}
          </Section>
        ) : view.allowedActions.includes('view_report') ? (
          <ReportSection
            interviewId={view.id}
            reviewable
            actions={(report) => (
              <SendRequestPanel
                briefId={view.briefId}
                interviewId={view.id}
                candidateUserId={view.candidateUserId}
                candidateName={view.candidate.displayName}
                quarantined={!!report.quarantine}
              />
            )}
          />
        ) : (
          <Alert tone="caution" title="Report unavailable">
            The answers and report are no longer available to you (the candidate withdrew assessment
            consent, or this collaboration is no longer available).
          </Alert>
        )}
        {view.status !== 'cancelled' || view.cancellationReason !== 'unavailable' ? (
          <div className="flex flex-wrap gap-3 border-t border-line pt-6">
            <ReportControl
              targetType={
                view.status === 'submitted' && view.allowedActions.includes('view_report')
                  ? 'report'
                  : 'user'
              }
              targetId={
                view.status === 'submitted' && view.allowedActions.includes('view_report')
                  ? view.id
                  : view.candidateUserId
              }
              label="Report a problem"
            />
            <BlockControl userId={view.candidateUserId} name={view.candidate.displayName} />
            <ButtonLink
              to={newOfferHref(view.candidateUserId, view.briefId)}
              state={{ contributorName: view.candidate.displayName }}
              variant="secondary"
            >
              Make an offer
            </ButtonLink>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function FounderInterviewPage() {
  const { interviewId = '' } = useParams();
  const query = useInterview(interviewId, { poll: true });
  return <QueryState query={query}>{(view) => <Body view={view} />}</QueryState>;
}
