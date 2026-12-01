import { useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  interviewAllowanceText,
  type AdminPlanUsageRow,
  type AdminPlanView,
  type SubscriptionView,
} from '@cofoundry/shared';
import { Alert, Button, SelectField, TextAreaField, TextField } from '../../components/ui';
import { ApiError, newIdempotencyKey } from '../../lib/api/client';
import { useAuth } from '../../lib/auth';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';
import { fieldError } from '../collaboration/parts';
import { PrivilegedQueryState } from '../account/SecurityPage';
import {
  ACCOUNT_PATH,
  AdminError,
  BILLING_REASON,
  DataTable,
  Detail,
  DetailList,
  EXTEND_DAYS,
  PANEL,
  cell,
} from './common';
import { useExtendPlan, useFounderPlan, useReturnInterviewRequest } from './api';

const SUBSCRIPTION_LABELS: Record<SubscriptionView['status'], string> = {
  none: 'No paid period',
  active: 'Active',
  expired: 'Expired',
};

const SOURCE_LABELS: Record<string, string> = {
  free: 'Free allowance',
  subscription: 'Paid period',
  backfill: 'From before the founder plan',
};

const sourceLabel = (source: string) => SOURCE_LABELS[source] ?? source;

/** A founder's plan on the user detail: allowance, period, grants, usage and the two actions. */
export function FounderPlan({ userId }: { userId: string }) {
  const query = useFounderPlan(userId);
  const { user: me } = useAuth();
  return (
    <div className="flex flex-col gap-5">
      <h3 className="text-base font-semibold text-ink">Founder plan</h3>
      <PrivilegedQueryState
        query={query}
        accountPath={ACCOUNT_PATH}
        loadingLabel="Loading the founder plan"
      >
        {(p) => (
          <>
            <PlanSummary p={p} />
            {me?.id === userId ? (
              <p className="text-sm text-ink-muted">
                You can’t extend your own plan or return your own requests. Ask another
                administrator.
              </p>
            ) : (
              <div className="grid items-start gap-6 lg:grid-cols-2">
                <ExtendPlanForm userId={userId} />
                {p.usage.length > 0 ? <ReturnRequestForm userId={userId} usage={p.usage} /> : null}
              </div>
            )}
          </>
        )}
      </PrivilegedQueryState>
    </div>
  );
}

function PlanSummary({ p }: { p: AdminPlanView }) {
  const { plan } = p;
  const sub = plan.subscription;
  return (
    <>
      <DetailList columns={3}>
        <Detail label="Plan">{plan.plan === 'subscribed' ? 'Founder plan' : 'Free'}</Detail>
        <Detail label="Allowance">{interviewAllowanceText(plan)}</Detail>
        <Detail label="Free requests used">
          {plan.freeUsed} of {plan.freeQuota}
        </Detail>
        <Detail label="Paid period">{SUBSCRIPTION_LABELS[sub.status] ?? sub.status}</Detail>
        <Detail label="Period">
          {sub.currentPeriodStart || sub.currentPeriodEnd
            ? `${formatDate(sub.currentPeriodStart)} – ${formatDate(sub.currentPeriodEnd)}`
            : '—'}
        </Detail>
        <Detail label="Requests this period">
          {plan.plan !== 'subscribed'
            ? '—'
            : plan.periodQuota === null
              ? `${plan.periodUsed} (no limit)`
              : `${plan.periodUsed} of ${plan.periodQuota}`}
        </Detail>
        <Detail label="Plan payments" wide>
          {p.appliedOrderIds.length ? (
            <span className="font-mono text-xs break-all">{p.appliedOrderIds.join(', ')}</span>
          ) : (
            'None'
          )}
        </Detail>
      </DetailList>
      {p.grants.length > 0 ? (
        <DataTable caption="Extensions granted">
          <thead className={cell.head}>
            <tr>
              <th scope="col" className={cell.th}>
                Granted
              </th>
              <th scope="col" className={cn(cell.th, 'text-right')}>
                Days
              </th>
              <th scope="col" className={cell.th}>
                Plan end after it
              </th>
              <th scope="col" className={cell.th}>
                By
              </th>
              <th scope="col" className={cell.th}>
                Reason
              </th>
            </tr>
          </thead>
          <tbody>
            {p.grants.map((g) => (
              <tr key={g.id} className={cn(cell.row, 'align-top')}>
                <td className={cn(cell.td, cell.time)}>{formatDate(g.at)}</td>
                <td className={cn(cell.td, cell.num)}>{g.days}</td>
                <td className={cn(cell.td, cell.stamp)}>{formatDate(g.periodEnd)}</td>
                <td className={cn(cell.td, cell.id)}>{g.byUserId ?? '—'}</td>
                <td className={cn(cell.td, 'min-w-48')}>{g.reason || '—'}</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      ) : null}
      {p.usage.length === 0 ? (
        <p className="text-sm text-ink-muted">No interview requests charged.</p>
      ) : (
        <DataTable caption="Recent interview requests charged">
          <thead className={cell.head}>
            <tr>
              <th scope="col" className={cell.th}>
                Charged
              </th>
              <th scope="col" className={cell.th}>
                Counted against
              </th>
              <th scope="col" className={cell.th}>
                Interview id
              </th>
              <th scope="col" className={cell.th}>
                Period start
              </th>
            </tr>
          </thead>
          <tbody>
            {p.usage.map((r) => (
              <tr key={r.interviewId} className={cell.row}>
                <td className={cn(cell.td, cell.time)}>{formatDate(r.at)}</td>
                <td className={cell.td}>{sourceLabel(r.source)}</td>
                <td className={cn(cell.td, cell.id)}>{r.interviewId}</td>
                <td className={cn(cell.td, cell.stamp)}>{formatDate(r.periodStart)}</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
    </>
  );
}

function ExtendPlanForm({ userId }: { userId: string }) {
  const extend = useExtendPlan(userId);
  const [days, setDays] = useState('');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<{ days?: string | undefined; reason?: string | undefined }>(
    {},
  );
  // One key per extension; a retry of the same values reuses it, an edit makes a new one.
  const keyRef = useRef<{ key: string; sig: string } | null>(null);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = Number(days);
    const text = reason.trim();
    const errs = {
      days:
        /^\d+$/.test(days) && value >= EXTEND_DAYS.min && value <= EXTEND_DAYS.max
          ? undefined
          : `Enter a whole number of days from ${EXTEND_DAYS.min} to ${EXTEND_DAYS.max}.`,
      reason:
        text.length < BILLING_REASON.min
          ? `Write at least ${BILLING_REASON.min} characters (spaces do not count).`
          : undefined,
    };
    setErrors(errs);
    if (errs.days || errs.reason) return;
    const body = { days: value, reason: text };
    const sig = JSON.stringify(body);
    if (keyRef.current?.sig !== sig) keyRef.current = { key: newIdempotencyKey(), sig };
    try {
      await extend.mutateAsync({ body, idempotencyKey: keyRef.current.key });
      keyRef.current = null;
      setDays('');
      setReason('');
    } catch (err) {
      setErrors({ days: fieldError(err, 'days'), reason: fieldError(err, 'reason') });
      if (err instanceof ApiError && !err.isRetryable) keyRef.current = null;
    }
  };

  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-label="Extend the founder plan"
      className={cn(PANEL, 'flex min-w-0 flex-col gap-4')}
    >
      <div>
        <h4 className="font-semibold text-ink">Extend plan</h4>
        <p className="mt-1 text-sm text-ink-muted">
          Adds days to the active plan, or starts one today. No payment is taken; the founder is
          emailed.
        </p>
      </div>
      <TextField
        label="Days to add"
        inputMode="numeric"
        required
        value={days}
        error={errors.days}
        hint={`${EXTEND_DAYS.min} to ${EXTEND_DAYS.max} days.`}
        onChange={(e) => setDays(e.target.value.trim())}
      />
      <TextAreaField
        label="Reason (kept in the extension history)"
        required
        value={reason}
        maxLength={BILLING_REASON.max}
        counter={`${reason.length}/${BILLING_REASON.max}`}
        error={errors.reason}
        hint={`At least ${BILLING_REASON.min} characters, for example the payment problem it makes up for.`}
        onChange={(e) => setReason(e.target.value)}
      />
      <div>
        <Button type="submit" variant="secondary" loading={extend.isPending}>
          Extend plan
        </Button>
      </div>
      {extend.isSuccess ? (
        <Alert tone="success" title="Plan extended" live>
          The plan now runs until {formatDate(extend.data.plan.subscription.currentPeriodEnd)}. No
          payment was taken; the founder was emailed.
        </Alert>
      ) : null}
      {!errors.days && !errors.reason ? (
        <AdminError error={extend.error} title="Could not extend the plan" />
      ) : null}
    </form>
  );
}

function ReturnRequestForm({ userId, usage }: { userId: string; usage: AdminPlanUsageRow[] }) {
  const giveBack = useReturnInterviewRequest(userId);
  const [interviewId, setInterviewId] = useState(usage[0]?.interviewId ?? '');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | undefined>();
  const selected = usage.some((r) => r.interviewId === interviewId)
    ? interviewId
    : (usage[0]?.interviewId ?? '');

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = reason.trim();
    if (text.length < BILLING_REASON.min) {
      return setError(`Write at least ${BILLING_REASON.min} characters (spaces do not count).`);
    }
    setError(undefined);
    try {
      await giveBack.mutateAsync({ interviewId: selected, reason: text });
      setReason('');
    } catch (err) {
      setError(fieldError(err, 'reason'));
    }
  };

  return (
    <form
      noValidate
      onSubmit={onSubmit}
      aria-label="Return an interview request"
      className={cn(PANEL, 'flex min-w-0 flex-col gap-4')}
    >
      <div>
        <h4 className="font-semibold text-ink">Return request</h4>
        <p className="mt-1 text-sm text-ink-muted">
          Gives one charged interview request back, for example an invitation the platform could not
          run. The founder is emailed.
        </p>
      </div>
      <SelectField
        label="Interview request"
        value={selected}
        onChange={(e) => setInterviewId(e.target.value)}
      >
        {usage.map((r) => (
          <option key={r.interviewId} value={r.interviewId}>
            {formatDate(r.at)} · {sourceLabel(r.source)} · {r.interviewId}
          </option>
        ))}
      </SelectField>
      <TextAreaField
        label="Reason"
        required
        value={reason}
        maxLength={BILLING_REASON.max}
        counter={`${reason.length}/${BILLING_REASON.max}`}
        error={error}
        hint={`At least ${BILLING_REASON.min} characters.`}
        onChange={(e) => setReason(e.target.value)}
      />
      <div>
        <Button type="submit" variant="secondary" loading={giveBack.isPending}>
          Return request
        </Button>
      </div>
      {giveBack.isSuccess ? (
        <Alert tone="success" title="Interview request returned" live>
          {interviewAllowanceText(giveBack.data.plan)}. The founder was emailed.
        </Alert>
      ) : null}
      {!error ? <AdminError error={giveBack.error} title="Could not return the request" /> : null}
    </form>
  );
}
