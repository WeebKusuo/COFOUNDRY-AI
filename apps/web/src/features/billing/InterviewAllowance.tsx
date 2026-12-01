import { Link } from 'react-router';
import { interviewAllowanceText, type PlanBlockedReason, type PlanView } from '@cofoundry/shared';
import { Alert, Badge } from '../../components/ui';
import { ApiError } from '../../lib/api/client';
import { usePaymentsEnabled, usePlan } from './api';

export const PLAN_PATH = '/founder/plan';

/**
 * Why no interview request can be made (null when one can). Servers without `blockedReason`:
 * an active subscriber who is blocked has used this period's requests.
 */
export function planBlockedReason(p: PlanView): PlanBlockedReason | null {
  if (p.blockedReason !== undefined) return p.blockedReason;
  if (p.canRequestInterview) return null;
  return p.plan === 'subscribed' ? 'period_quota_used' : 'subscription_required';
}

/**
 * Small badge with the founder's interview allowance, e.g. "2 of 3 free interview requests
 * left". Renders nothing while loading or when the plan can't be read (the server still enforces
 * the allowance). Safe to drop next to any "Invite to interview" control.
 */
export function InterviewAllowance({ withLink = false }: { withLink?: boolean }) {
  const plan = usePlan();
  if (!plan.data) return null;
  const p = plan.data;
  const periodUsedUp = planBlockedReason(p) === 'period_quota_used';
  // Out of requests is a needs-action state (subscribe or wait), not a failure.
  const tone = !p.canRequestInterview
    ? 'caution'
    : p.plan === 'subscribed'
      ? 'success'
      : p.freeRemaining <= 1
        ? 'caution'
        : 'neutral';
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Badge tone={tone}>
        {p.canRequestInterview
          ? interviewAllowanceText(p)
          : periodUsedUp
            ? 'No interview requests left this period'
            : 'No interview requests left'}
      </Badge>
      {withLink ? (
        <Link
          to={PLAN_PATH}
          className="text-sm font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
          {p.canRequestInterview || periodUsedUp ? 'Your plan' : `Subscribe for ₹${p.priceInr}`}
        </Link>
      ) : null}
    </span>
  );
}

export function isSubscriptionRequired(error: unknown): error is ApiError {
  return error instanceof ApiError && error.code === 'SUBSCRIPTION_REQUIRED';
}

/** Friendly message for SUBSCRIPTION_REQUIRED (402) with a link to the plan page. */
export const SUBSCRIPTION_REQUIRED_MESSAGE =
  'You’ve used your free interview requests. Subscribe to the founder plan to invite more candidates.';

export function SubscriptionRequiredAlert({ error }: { error: unknown }) {
  if (!isSubscriptionRequired(error)) return null;
  return <SubscriptionRequiredBody message={error.message} />;
}

function SubscriptionRequiredBody({ message }: { message: string }) {
  const paymentsEnabled = usePaymentsEnabled();
  const plan = usePlan();
  // Wait for the plan (normally cached already): the advice depends on it.
  if (plan.isPending) return null;
  const p = plan.data;
  // An active subscriber got the 402 for this period's cap: subscribing again is the wrong
  // advice. The server's message says when more requests become available.
  if (p && (p.plan === 'subscribed' || planBlockedReason(p) === 'period_quota_used')) {
    return (
      <Alert
        tone="caution"
        title="This period’s interview requests are used"
        live
        action={
          <Link
            to={PLAN_PATH}
            className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
          >
            See your plan
          </Link>
        }
      >
        {message}
      </Alert>
    );
  }
  if (paymentsEnabled === false) {
    return (
      <Alert tone="caution" title="No interview requests left" live>
        You’ve used your free interview requests, and subscribing isn’t possible right now because
        payments are switched off on CoFoundry. Ask the organiser, or try again later.
      </Alert>
    );
  }
  return (
    <Alert
      tone="caution"
      title="Subscribe to request more interviews"
      live
      action={
        <Link
          to={PLAN_PATH}
          className="font-medium text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink"
        >
          See the founder plan
        </Link>
      }
    >
      {SUBSCRIPTION_REQUIRED_MESSAGE}
    </Alert>
  );
}
