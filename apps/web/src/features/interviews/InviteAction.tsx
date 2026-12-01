import { useState } from 'react';
import { Link } from 'react-router';
import { CheckCircle2, Send } from 'lucide-react';
import type { InterviewSummary, PlanView } from '@cofoundry/shared';
import { Alert, Button } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { useInterviewAvailability, useInvite } from './api';
import { InterviewStatusBadge } from './status';
import { usePlan } from '../billing/api';
import {
  InterviewAllowance,
  PLAN_PATH,
  SubscriptionRequiredAlert,
  isSubscriptionRequired,
  planBlockedReason,
} from '../billing/InterviewAllowance';
import { formatDate } from '../briefs/status';

const LINK_CLASS =
  'font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink';

/** Up-front note when the plan has no request left: subscribe, or wait for / renew into the next period. */
function PlanBlockedNote({ id, plan }: { id: string; plan: PlanView }) {
  // RAZORPAY_MODE=disabled: the plan can't be bought or renewed here, so don't offer it.
  const paymentsOff = plan.paymentsEnabled === false;
  if (planBlockedReason(plan) === 'period_quota_used') {
    const used = plan.periodUsed;
    const ends = formatDate(plan.subscription.currentPeriodEnd);
    return (
      <span id={id} className="text-sm text-ink">
        You’ve used the {used} interview request{used === 1 ? '' : 's'} included in this period of
        your plan, so this invitation can’t be sent.{' '}
        {plan.periodResetsAt
          ? `More become available on ${formatDate(plan.periodResetsAt)}.`
          : paymentsOff
            ? `Your plan runs until ${ends}. Renewing it isn’t possible right now because payments are switched off on CoFoundry.`
            : `Your plan runs until ${ends}; renew it for more requests in the next period.`}{' '}
        <Link to={PLAN_PATH} className={LINK_CLASS}>
          See your plan
        </Link>
      </span>
    );
  }
  if (paymentsOff) {
    return (
      <span id={id} className="text-sm text-ink">
        You have no interview requests left on your plan, so this invitation can’t be sent.
        Subscribing isn’t possible right now because payments are switched off on CoFoundry.{' '}
        <Link to={PLAN_PATH} className={LINK_CLASS}>
          See your plan
        </Link>
      </span>
    );
  }
  return (
    <span id={id} className="text-sm text-ink">
      You have no interview requests left on your plan, so this invitation can’t be sent.{' '}
      <Link to={PLAN_PATH} className={LINK_CLASS}>
        Subscribe for ₹{plan.priceInr}
      </Link>
    </span>
  );
}

/**
 * "Invite to interview" on a recommendation card. The server revalidates the batch (fresh,
 * listed candidate, unchanged profile, gates) — the client only asks and reports the answer.
 */
export function InviteAction({
  briefId,
  batchId,
  candidateUserId,
  displayName,
  usable,
  existing,
  describedById,
}: {
  briefId: string;
  batchId: string;
  candidateUserId: string;
  displayName: string;
  usable: boolean;
  existing: InterviewSummary | undefined;
  describedById: string;
}) {
  const invite = useInvite(briefId);
  const plan = usePlan();
  // Unknown (loading, or an older server without the check) keeps the button enabled: the server
  // still answers 503 SERVICE_UNAVAILABLE.
  const availability = useInterviewAvailability();
  const unavailable = availability.data?.interviewsAvailable === false;
  const refundsUnstarted = availability.data?.refundsUnstartedInvitations === true;
  const [confirming, setConfirming] = useState(false);
  // The server is the authority (it answers 402); this only stops a doomed submit up front.
  const outOfRequests = plan.data?.canRequestInterview === false;
  // After a 402 the subscription alert below already explains it.
  const showPlanNote = outOfRequests && !isSubscriptionRequired(invite.error);
  const planNoteId = `${describedById}-plan`;

  if (invite.isSuccess && invite.data) {
    return (
      <span role="status" className="flex items-center gap-2 text-sm text-ink">
        <CheckCircle2 className="size-4 text-success" aria-hidden="true" />
        Invitation sent to {displayName}.
        <Link
          to={`/founder/interviews/${invite.data.id}`}
          className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
          View
        </Link>
      </span>
    );
  }
  if (existing) {
    return (
      <span className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
        <InterviewStatusBadge status={existing.status} />
        <Link
          to={`/founder/interviews/${existing.id}`}
          className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
          Open interview
        </Link>
      </span>
    );
  }
  const error = invite.error instanceof ApiError ? invite.error : null;
  return (
    <span className="flex flex-col items-start gap-2">
      {confirming ? (
        <span className="flex flex-wrap items-center gap-2 border-l-2 border-l-line-strong pl-3">
          <span className="w-full max-w-[60ch] text-sm text-ink">
            Invite {displayName}? They get 7 days to accept. One interview per candidate and brief.
            {refundsUnstarted
              ? ' If they decline, or the invitation expires or is cancelled before the interview starts, the request is given back.'
              : ''}
          </span>
          <InterviewAllowance />
          <Button
            size="sm"
            loading={invite.isPending}
            disabled={outOfRequests || unavailable}
            aria-describedby={
              [showPlanNote ? planNoteId : '', unavailable ? describedById : '']
                .filter(Boolean)
                .join(' ') || undefined
            }
            onClick={() => invite.mutate({ candidateUserId, batchId })}
          >
            Send invitation
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
            Cancel
          </Button>
        </span>
      ) : (
        <Button
          size="sm"
          // Every result row has this button; coral is kept for "Send invitation" in the
          // confirmation, the one action that actually sends.
          variant="secondary"
          disabled={!usable || unavailable}
          icon={<Send className="size-4" aria-hidden="true" />}
          aria-describedby={describedById}
          onClick={() => setConfirming(true)}
        >
          Invite to interview
        </Button>
      )}
      <span id={describedById} className="text-xs text-ink-muted">
        {unavailable
          ? (availability.data?.message ?? 'Interviews can’t be requested on CoFoundry right now.')
          : usable
            ? 'An AI-assisted voice interview with a short coding task, based on their resume.'
            : 'These results expired. Run a new search before inviting anyone.'}
      </span>
      {confirming && showPlanNote && plan.data ? (
        <PlanBlockedNote id={planNoteId} plan={plan.data} />
      ) : null}
      {error?.code === 'SUBSCRIPTION_REQUIRED' ? (
        <SubscriptionRequiredAlert error={error} />
      ) : error?.code === 'SERVICE_UNAVAILABLE' ? (
        <Alert tone="caution" title="Interviews can’t be requested right now" live>
          {error.message}
        </Alert>
      ) : error ? (
        <span role="alert" className="text-sm text-danger">
          {error.code === 'STALE_RECOMMENDATION'
            ? `${error.message} Run a new search.`
            : error.message}
        </span>
      ) : null}
    </span>
  );
}
