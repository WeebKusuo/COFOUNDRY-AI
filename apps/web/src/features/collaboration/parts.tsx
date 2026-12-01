import type { CSSProperties, ReactNode } from 'react';
import {
  IP_POLICY_NOTICE,
  MATCH_REQUEST_STATUS_LABELS,
  MATCH_STATUS_LABELS,
  MINOR_PER_BERRY,
  SPRINT_PAID_NOTICE,
  SPRINT_STATUS_LABELS,
  compensationSummary,
  formatBerry,
  formatInr,
  formatRupees,
  type CompensationTerms,
  type MatchRequestStatus,
  type MatchStatus,
  type SprintStatus,
  type TermsSnapshot,
  type TimelineEntry,
} from '@cofoundry/shared';
import { Alert, Badge, type BadgeTone } from '../../components/ui';
import { BerryAmount } from '../../components/brand/Berry';
import { ApiError } from '../../lib/api/client';
import { cn } from '../../lib/cn';
import { formatDate } from '../briefs/status';

/** Shared presentation pieces for requests, matches and sprints (text always carries meaning). */

// Badge tones: waiting or needs action -> caution, in progress or in review -> info, done ->
// success, declined or rejected -> danger, closed -> neutral.
const REQUEST_TONE: Record<MatchRequestStatus, BadgeTone> = {
  pending: 'caution',
  accepted: 'success',
  declined: 'danger',
  withdrawn: 'neutral',
  expired: 'neutral',
};
export function RequestStatusBadge({ status }: { status: MatchRequestStatus }) {
  return <Badge tone={REQUEST_TONE[status]}>{MATCH_REQUEST_STATUS_LABELS[status]}</Badge>;
}

const MATCH_TONE: Record<MatchStatus, BadgeTone> = {
  active: 'info',
  completed: 'success',
  ended: 'neutral',
};
export function MatchStatusBadge({ status }: { status: MatchStatus }) {
  return <Badge tone={MATCH_TONE[status]}>{MATCH_STATUS_LABELS[status]}</Badge>;
}

const SPRINT_TONE: Record<SprintStatus, BadgeTone> = {
  proposed: 'neutral',
  awaiting_approval: 'caution',
  active: 'info',
  submitted: 'info',
  reviewed: 'caution',
  completed: 'success',
  rejected: 'danger',
  cancelled: 'neutral',
};
export function SprintStatusBadge({ status }: { status: SprintStatus }) {
  return <Badge tone={SPRINT_TONE[status]}>{SPRINT_STATUS_LABELS[status]}</Badge>;
}

/**
 * A section's heading row: the sans h2 (or h3), an optional status badge beside it, one line of
 * description and an action on the right. Sections are separated by spacing and hairlines; only
 * the parts the viewer acts on sit in a Card.
 */
export function SectionTitle({
  id,
  title,
  description,
  status,
  action,
  level = 2,
}: {
  id?: string;
  title: ReactNode;
  description?: ReactNode;
  status?: ReactNode;
  action?: ReactNode;
  level?: 2 | 3;
}) {
  const Heading = level === 2 ? 'h2' : 'h3';
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <Heading
            id={id}
            className={cn('font-semibold text-ink', level === 2 ? 'text-lg' : 'text-base')}
          >
            {title}
          </Heading>
          {status}
        </div>
        {description ? (
          <p className="mt-1 max-w-[68ch] text-sm text-ink-muted">{description}</p>
        ) : null}
      </div>
      {action}
    </div>
  );
}

/** Label/value rows between hairlines: the label column sits left from `sm`, stacked on phones. */
export function FactList({ children }: { children: ReactNode }) {
  return <dl className="divide-y divide-line border-y border-line text-sm">{children}</dl>;
}

export function Fact({
  label,
  children,
  mono = false,
}: {
  label: ReactNode;
  children: ReactNode;
  /** Numbers, ids and versions: monospace with tabular figures. */
  mono?: boolean;
}) {
  return (
    <div className="grid gap-1 py-3 sm:grid-cols-[12rem_minmax(0,1fr)] sm:gap-6">
      <dt className="text-ink-muted">{label}</dt>
      <dd className={cn('min-w-0 text-ink', mono && 'tabular font-mono')}>{children}</dd>
    </div>
  );
}

/**
 * The single cream money summary on a screen (the amount, then dates and splits): label/value rows on
 * the light card reserved for Berry commitments.
 */
export function MoneySummary({ children }: { children: ReactNode }) {
  return (
    <dl className="divide-y divide-on-cream/15 rounded-lg bg-cream px-5 text-sm text-on-cream">
      {children}
    </dl>
  );
}

export function MoneyRow({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-3">
      <dt className="text-on-cream/70">{label}</dt>
      <dd className="min-w-0 font-medium text-on-cream">{children}</dd>
    </div>
  );
}

/**
 * The cream card's ink: the ink tokens (and the canvas the Berry mark's seeds are cut from) mapped
 * to the cream surface, so BerryAmount reads in on-cream colours without reaching into its markup.
 * Interim until BerryAmount takes a cream tone itself.
 */
const ON_CREAM_TOKENS = {
  '--c-ink': 'var(--c-on-cream)',
  '--c-ink-muted': 'color-mix(in oklab, var(--c-on-cream) 65%, transparent)',
  '--c-ink-faint': 'color-mix(in oklab, var(--c-on-cream) 65%, transparent)',
  '--c-canvas': 'var(--c-cream)',
} as CSSProperties;

/**
 * A Berry amount on the cream card: the figure in dark ink, the unit and rupees a step lighter.
 * The rupee equivalent sits outside the non-wrapping amount, so on a narrow screen it moves to the
 * next line instead of pushing the page sideways. The text content stays "25,000 Berry (₹25,000)".
 */
export function CreamBerryAmount({
  amount,
  rupees = false,
  size = 'display',
}: {
  amount: number;
  rupees?: boolean;
  /** `display` for the summary's headline amount, `default` for the rows under it. */
  size?: 'display' | 'default';
}) {
  return (
    <span
      style={ON_CREAM_TOKENS}
      className={cn(
        'inline-flex max-w-full flex-wrap items-center gap-x-1.5 gap-y-0.5',
        size === 'display' && 'text-lg',
      )}
    >
      <BerryAmount amount={amount} size={size} />
      {rupees ? (
        <>
          {' '}
          <span className="tabular font-mono text-on-cream/65">({formatRupees(amount)})</span>
        </>
      ) : null}
    </span>
  );
}

/**
 * How role payments work now that agreed work is paid through Berry escrow. Replaces the shared
 * EXTERNAL_PAYMENT_NOTICE ("payments happen outside CoFoundry") in the UI, which is no longer true
 * for offers and trial sprints.
 */
export const ROLE_PAYMENT_NOTICE =
  'Agreed work (offers) and trial sprints are paid in Berry through CoFoundry escrow: the Berry is held before work starts and released when the work is accepted. 1 Berry = ₹1. CoFoundry doesn’t process or verify any other payment arranged outside the platform.';

/**
 * Brief and sprint amounts are stored in paise; 1 Berry = ₹1 = 100 paise. "2,000 Berry
 * (₹2,000)". An older brief with paise keeps its exact rupee amount.
 */
export function formatTermsAmount(amountMinor: number): string {
  if (amountMinor % MINOR_PER_BERRY !== 0) return `${formatInr(amountMinor)} (INR)`;
  const berry = amountMinor / MINOR_PER_BERRY;
  return `${formatBerry(berry)} (${formatRupees(berry)})`;
}

/** One-line terms summary with paid amounts in Berry (compensationSummary shows rupees only). */
export function compensationText(terms: CompensationTerms): string {
  if (terms.type === 'paid') {
    return `Paid · ${formatTermsAmount(terms.amountMinor)} within ${terms.paymentDueDays} days of submission`;
  }
  return compensationSummary(terms);
}

export function CompensationText({ terms }: { terms: CompensationTerms }) {
  return (
    <span>
      {compensationText(terms)}
      {terms.type === 'paid' ? ` · ${terms.methodNote}` : ''}
      {terms.type === 'credit_reference' ? ` · ${terms.benefitDescription}` : ''}
    </span>
  );
}

/** Agreed brief terms as frozen on the request/match. */
export function TermsList({ terms }: { terms: TermsSnapshot }) {
  return (
    <FactList>
      <Fact label="Weekly hours">{terms.hoursRequiredPerWeek} hours per week</Fact>
      <Fact label="Intended commitment">{terms.commitmentMonths} months</Fact>
      <Fact label="Compensation">
        <CompensationText terms={terms.compensation} />
      </Fact>
      <Fact label="Trial sprint">
        At most {terms.trialCapHours} hours in total. {SPRINT_PAID_NOTICE}
      </Fact>
      <Fact label="Intellectual property">{IP_POLICY_NOTICE}</Fact>
      <Fact label="Role payments">{ROLE_PAYMENT_NOTICE}</Fact>
    </FactList>
  );
}

export function Row({
  label,
  children,
  wide,
}: {
  label: string;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <div className={wide ? 'sm:col-span-2' : undefined}>
      <dt className="text-ink-muted">{label}</dt>
      <dd className="text-ink">{children}</dd>
    </div>
  );
}

/** Events on a hairline rail, oldest first: what happened, then when and by whom. */
export function Timeline({ entries }: { entries: TimelineEntry[] }) {
  return (
    <ol className="text-sm">
      {entries.map((e, i) => (
        <li key={`${e.at}-${i}`} className="relative border-l border-line pb-4 pl-5 last:pb-0">
          <span
            aria-hidden="true"
            className="absolute top-[0.45rem] -left-[3.5px] size-1.5 rounded-full bg-line-strong"
          />
          <p className="text-ink">{e.event}</p>
          <p className="mt-0.5 text-xs text-ink-faint">
            {formatDate(e.at)} · {e.actor === 'system' ? 'automatic' : e.actor}
          </p>
        </li>
      ))}
    </ol>
  );
}

/** One error line for a failed mutation (409/422 messages come from the server). */
/** Failed-mutation message with the server's reference id (shared with every screen). */
export { MutationError } from '../../components/ui';

/** Field-level message from a 422 response, matching by suffix (body.x / x / changes.x). */
export function fieldError(error: unknown, field: string): string | undefined {
  if (!(error instanceof ApiError) || !error.fieldErrors) return undefined;
  for (const [k, v] of Object.entries(error.fieldErrors)) {
    if (k === field || k.endsWith(`.${field}`)) return v.join(' ');
  }
  return undefined;
}

export function UnavailableNotice() {
  return (
    <Alert tone="caution" title="This collaboration is no longer available">
      Earlier records stay readable for your reference. No further actions are possible.
    </Alert>
  );
}
