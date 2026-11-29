import { useCallback } from 'react';
import { CheckCircle2 } from 'lucide-react';
import { formatDate } from '../briefs/status';
import { Badge, Button, Card, CardHeader, QueryState } from '../../components/ui';
import type { PlanView } from '@cofoundry/shared';
import { CheckoutPanel, PaymentsUnavailableAlert, useCheckout } from '../wallet/checkout';
import { createSubscriptionCheckout, usePaymentsEnabled, usePlan } from './api';
import { InterviewAllowance, planBlockedReason } from './InterviewAllowance';

/** Founder plan: free interview allowance, subscription status and (re)subscribing. */
export function PlanPage() {
  const plan = usePlan();
  return (
    <div className="flex flex-col gap-6">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-bold text-ink sm:text-3xl">Plan</h1>
        <p className="mt-2 text-ink-muted">
          Every founder gets free interview requests. Subscribe when you need more — there are no
          tiers and nothing renews without you paying again.
        </p>
      </div>
      <QueryState query={plan} loadingLabel="Loading your plan">
        {(p) => (
          <>
            <Allowance p={p} />
            <Subscription p={p} />
          </>
        )}
      </QueryState>
    </div>
  );
}

function Allowance({ p }: { p: PlanView }) {
  const reason = planBlockedReason(p);
  return (
    <Card as="section" aria-labelledby="allowance-heading">
      <CardHeader
        title={<span id="allowance-heading">Interview requests</span>}
        description="One request is used when you invite a candidate to an interview. The free ones are used first."
        action={<InterviewAllowance />}
      />
      <dl className="grid gap-4 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-ink-muted">Free requests</dt>
          <dd className="tabular text-lg font-semibold text-ink">
            {p.freeRemaining} of {p.freeQuota} left
          </dd>
          <dd className="text-xs text-ink-muted">{p.freeUsed} used</dd>
        </div>
        {p.plan === 'subscribed' ? (
          <div>
            <dt className="text-ink-muted">This period</dt>
            <dd className="tabular text-lg font-semibold text-ink">
              {p.periodQuota === null
                ? 'Unlimited'
                : `${Math.max(0, p.periodQuota - p.periodUsed)} of ${p.periodQuota} left`}
            </dd>
            <dd className="text-xs text-ink-muted">
              {p.periodUsed} used
              {p.periodResetsAt ? ` · next period starts ${formatDate(p.periodResetsAt)}` : ''}
            </dd>
          </div>
        ) : null}
        <div>
          <dt className="text-ink-muted">You can invite</dt>
          <dd className="text-lg font-semibold text-ink">
            {p.canRequestInterview
              ? 'Yes'
              : reason === 'period_quota_used'
                ? 'Not this period'
                : 'Not until you subscribe'}
          </dd>
          {reason === 'period_quota_used' ? (
            <dd className="text-xs text-ink-muted">
              {p.periodResetsAt
                ? `More requests from ${formatDate(p.periodResetsAt)}.`
                : `Your plan runs until ${formatDate(p.subscription.currentPeriodEnd)}; renew it for more requests in the next period.`}
            </dd>
          ) : null}
        </div>
      </dl>
    </Card>
  );
}

/**
 * What still works while payments are off. An active plan keeps its requests either way: a
 * subscriber who used this period's requests gets more when the next period starts.
 */
function paymentsOffNote(p: PlanView): string {
  if (p.canRequestInterview) return 'Your remaining interview requests still work.';
  if (planBlockedReason(p) === 'period_quota_used') {
    return p.periodResetsAt
      ? `More interview requests become available on ${formatDate(p.periodResetsAt)}.`
      : 'This period’s interview requests are used; renewing for more opens again once payments are back.';
  }
  return 'Interview requests open again once payments are back.';
}

function Subscription({ p }: { p: PlanView }) {
  const createOrder = useCallback((key: string) => createSubscriptionCheckout(key), []);
  const checkout = useCheckout({ createOrder });
  const paymentsEnabled = usePaymentsEnabled();
  const sub = p.subscription;
  const active = sub.status === 'active';
  const label = active ? `Renew for ₹${p.priceInr}` : `Subscribe for ₹${p.priceInr}`;

  return (
    <Card as="section" aria-labelledby="sub-heading">
      <CardHeader
        title={
          <span id="sub-heading" className="inline-flex flex-wrap items-center gap-2">
            Founder plan
            <Badge tone={active ? 'brand' : sub.status === 'expired' ? 'caution' : 'neutral'}>
              {active ? 'Active' : sub.status === 'expired' ? 'Expired' : 'Not subscribed'}
            </Badge>
          </span>
        }
        description={`₹${p.priceInr} for ${p.periodDays} days, paid once through Razorpay. Paying again while active adds ${p.periodDays} days to the end of your current period.`}
      />
      <div className="flex flex-col gap-5">
        {active && sub.currentPeriodEnd ? (
          <p className="text-sm text-ink">
            Active until <strong>{formatDate(sub.currentPeriodEnd)}</strong> ({sub.daysLeft} day
            {sub.daysLeft === 1 ? '' : 's'} left). It does not renew automatically.
          </p>
        ) : sub.status === 'expired' && sub.currentPeriodEnd ? (
          <p className="text-sm text-ink">Your plan ended {formatDate(sub.currentPeriodEnd)}.</p>
        ) : null}
        {active && planBlockedReason(p) === 'period_quota_used' ? (
          <p className="text-sm text-ink-muted">
            Renewing adds {p.periodDays} days after your current period; it doesn’t add interview
            requests to this period.
          </p>
        ) : null}
        <ul className="flex flex-col gap-2 text-sm text-ink">
          {p.benefits.map((b) => (
            <li key={b} className="flex items-start gap-2">
              <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
              {b}
            </li>
          ))}
        </ul>
        {paymentsEnabled === false ? (
          <PaymentsUnavailableAlert>
            {active ? 'Renewing' : 'Subscribing'} isn’t possible at the moment, so nothing can be
            charged. {paymentsOffNote(p)}
          </PaymentsUnavailableAlert>
        ) : checkout.phase === 'idle' || checkout.phase === 'paid' ? (
          <div>
            <Button onClick={() => void checkout.start()}>{label}</Button>
          </div>
        ) : null}
        <CheckoutPanel
          controller={checkout}
          what="the founder plan"
          paidMessage="Your founder plan is active"
          receiptPath={(id) => `/founder/wallet/receipts/${id}`}
        />
      </div>
    </Card>
  );
}
