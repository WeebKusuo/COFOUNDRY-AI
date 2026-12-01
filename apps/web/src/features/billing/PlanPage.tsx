import { useCallback } from 'react';
import { formatDate } from '../briefs/status';
import { Badge, Button, PageHeader, QueryState } from '../../components/ui';
import type { PlanView } from '@cofoundry/shared';
import { cn } from '../../lib/cn';
import { CheckoutPanel, PaymentsUnavailableAlert, useCheckout } from '../wallet/checkout';
import { Panel, SectionHeading } from '../wallet/layout';
import { createSubscriptionCheckout, usePaymentsEnabled, usePlan } from './api';
import { InterviewAllowance, planBlockedReason } from './InterviewAllowance';

/** Founder plan: free interview allowance, subscription status and (re)subscribing. */
export function PlanPage() {
  const plan = usePlan();
  return (
    <>
      <PageHeader
        title="Plan"
        description="Every founder gets free interview requests. Subscribe when you need more — there are no tiers and nothing renews without you paying again."
      />
      <div className="flex flex-col gap-10">
        <QueryState query={plan} loadingLabel="Loading your plan">
          {(p) => (
            <>
              <Allowance p={p} />
              <Subscription p={p} />
            </>
          )}
        </QueryState>
      </div>
    </>
  );
}

/** One figure in the allowance row; the row's hairlines separate the figures. */
const FIGURE = 'flex min-w-0 flex-col gap-1 py-4 sm:px-5 sm:first:pl-0';

function Allowance({ p }: { p: PlanView }) {
  const reason = planBlockedReason(p);
  return (
    <section aria-labelledby="allowance-heading">
      <SectionHeading
        id="allowance-heading"
        title="Interview requests"
        aside={<InterviewAllowance />}
        description="One request is used when you invite a candidate to an interview. The free ones are used first."
        className="mb-4"
      />
      {/* Two or three figures share the row equally; they stack on narrow screens. */}
      <dl className="grid divide-y divide-line border-y border-line sm:auto-cols-fr sm:grid-flow-col sm:divide-x sm:divide-y-0">
        <div className={FIGURE}>
          <dt className="text-sm text-ink-muted">Free requests</dt>
          <dd className="tabular text-xl font-medium text-ink">
            {p.freeRemaining} of {p.freeQuota} left
          </dd>
          <dd className="text-sm text-ink-faint">{p.freeUsed} used</dd>
        </div>
        {p.plan === 'subscribed' ? (
          <div className={FIGURE}>
            <dt className="text-sm text-ink-muted">This period</dt>
            <dd className="tabular text-xl font-medium text-ink">
              {p.periodQuota === null
                ? 'Unlimited'
                : `${Math.max(0, p.periodQuota - p.periodUsed)} of ${p.periodQuota} left`}
            </dd>
            <dd className="text-sm text-ink-faint">
              {p.periodUsed} used
              {p.periodResetsAt ? ` · next period starts ${formatDate(p.periodResetsAt)}` : ''}
            </dd>
          </div>
        ) : null}
        <div className={FIGURE}>
          <dt className="text-sm text-ink-muted">You can invite</dt>
          {/* Coral only when inviting is blocked: the figure that needs attention. */}
          <dd
            className={cn('text-xl font-medium', p.canRequestInterview ? 'text-ink' : 'text-brand')}
          >
            {p.canRequestInterview
              ? 'Yes'
              : reason === 'period_quota_used'
                ? 'Not this period'
                : 'Not until you subscribe'}
          </dd>
          {reason === 'period_quota_used' ? (
            <dd className="text-sm text-ink-faint">
              {p.periodResetsAt
                ? `More requests from ${formatDate(p.periodResetsAt)}.`
                : `Your plan runs until ${formatDate(p.subscription.currentPeriodEnd)}; renew it for more requests in the next period.`}
            </dd>
          ) : null}
        </div>
      </dl>
    </section>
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
    <Panel
      labelledBy="sub-heading"
      heading={
        <SectionHeading
          title={
            <span id="sub-heading" className="inline-flex flex-wrap items-center gap-2">
              Founder plan
              <Badge tone={active ? 'success' : sub.status === 'expired' ? 'caution' : 'neutral'}>
                {active ? 'Active' : sub.status === 'expired' ? 'Expired' : 'Not subscribed'}
              </Badge>
            </span>
          }
          description={`₹${p.priceInr} for ${p.periodDays} days, paid once through Razorpay. Paying again while active adds ${p.periodDays} days to the end of your current period.`}
        />
      }
    >
      {active && sub.currentPeriodEnd ? (
        <p className="text-[0.9375rem] text-ink">
          Active until <strong className="font-semibold">{formatDate(sub.currentPeriodEnd)}</strong>{' '}
          ({sub.daysLeft} day
          {sub.daysLeft === 1 ? '' : 's'} left). It does not renew automatically.
        </p>
      ) : sub.status === 'expired' && sub.currentPeriodEnd ? (
        <p className="text-[0.9375rem] text-ink">
          Your plan ended {formatDate(sub.currentPeriodEnd)}.
        </p>
      ) : null}
      {active && planBlockedReason(p) === 'period_quota_used' ? (
        <p className="text-sm text-ink-muted">
          Renewing adds {p.periodDays} days after your current period; it doesn’t add interview
          requests to this period.
        </p>
      ) : null}
      <ul className="divide-y divide-line border-y border-line text-[0.9375rem] text-ink">
        {p.benefits.map((b) => (
          <li key={b} className="py-3">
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
    </Panel>
  );
}
