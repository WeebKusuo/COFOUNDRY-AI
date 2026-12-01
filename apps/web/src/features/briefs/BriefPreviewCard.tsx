import type { ReactNode } from 'react';
import { Lock } from 'lucide-react';
import {
  IP_POLICY_NOTICE,
  MINOR_PER_BERRY,
  NO_MONETARY_PAYMENT_NOTICE,
  SKILL_LABELS,
  SKILL_LEVEL_LABELS,
  type BriefPreview,
} from '@cofoundry/shared';
import { Badge, ExternalLink } from '../../components/ui';
import { BerryAmount } from '../../components/brand/Berry';
import { ROLE_PAYMENT_NOTICE, formatTermsAmount } from '../collaboration/parts';

/** A label/value row of the terms list. */
function Term({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 py-3 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-6">
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="text-ink">{children}</dd>
    </div>
  );
}

/**
 * Section 06 teaser projection, exactly as a candidate sees it before acknowledging
 * confidentiality. Problem and solution are never part of this data.
 */
export function BriefPreviewCard({ preview }: { preview: BriefPreview }) {
  const c = preview.compensation;
  return (
    <article aria-label={`Brief preview: ${preview.title}`} className="flex flex-col gap-6">
      <header className="flex flex-col gap-3">
        <div className="flex flex-wrap gap-2">
          <Badge>Backend contributor</Badge>
          <Badge>Remote</Badge>
          {preview.founder.demoAccount ? <Badge tone="caution">Demo account</Badge> : null}
        </div>
        <h3 className="text-base font-semibold text-ink">{preview.title}</h3>
        <p className="max-w-prose text-ink">{preview.teaser || '—'}</p>
        <p className="flex items-start gap-2 text-sm text-ink-muted">
          <Lock className="mt-0.5 size-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
          The full problem and solution stay confidential until a candidate acknowledges the
          confidentiality notice.
        </p>
      </header>

      <dl className="divide-y divide-line border-y border-line">
        <Term label="Time">
          {preview.hoursRequiredPerWeek ?? '—'} h/week for {preview.commitmentMonths ?? '—'} months
        </Term>
        <Term label="Trial cap">
          At most {preview.trialCapHours} hours in total for the trial sprint, which is always paid
          in Berry through CoFoundry escrow
        </Term>
        <Term label="Compensation">
          {!c ? (
            'Terms not complete yet'
          ) : c.type === 'paid' ? (
            <>
              Paid{' '}
              {c.amountMinor % MINOR_PER_BERRY === 0 ? (
                <BerryAmount amount={c.amountMinor / MINOR_PER_BERRY} rupees size="inline" />
              ) : (
                formatTermsAmount(c.amountMinor)
              )}
              , due within {c.paymentDueDays} days of submission. {c.methodNote}
            </>
          ) : c.type === 'credit_reference' ? (
            <>
              <strong className="font-semibold text-ink">{NO_MONETARY_PAYMENT_NOTICE}.</strong>{' '}
              Credit or reference: {c.benefitDescription}
            </>
          ) : (
            <strong className="font-semibold text-ink">
              Unpaid. {NO_MONETARY_PAYMENT_NOTICE}.
            </strong>
          )}
          <span className="mt-1.5 block text-sm text-ink-muted">{ROLE_PAYMENT_NOTICE}</span>
        </Term>
      </dl>

      <section aria-label="Skills needed">
        <h4 className="text-sm font-semibold text-ink">Skills needed</h4>
        {preview.requiredSkills.length === 0 ? (
          <p className="mt-2 text-sm text-ink-muted">No skills listed yet.</p>
        ) : (
          <ul className="mt-2 divide-y divide-line border-y border-line">
            {preview.requiredSkills.map((s) => (
              <li
                key={s.skillId}
                className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5 text-sm"
              >
                <span className="font-medium text-ink">{SKILL_LABELS[s.skillId]}</span>
                <span className="text-ink-muted">
                  level {s.level} ({SKILL_LEVEL_LABELS[s.level]}) · importance {s.importance}/5
                </span>
                <Badge tone={s.mandatory ? 'caution' : 'neutral'} className="ml-auto">
                  {s.mandatory ? 'Required' : 'Preferred'}
                </Badge>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Intellectual property">
        <h4 className="text-sm font-semibold text-ink">Intellectual property</h4>
        <p className="mt-1 max-w-prose text-sm text-ink-muted">{IP_POLICY_NOTICE}</p>
      </section>

      <footer className="flex flex-col gap-2 border-t border-line pt-4 text-sm">
        <p className="text-ink">
          <span className="font-semibold">{preview.founder.displayName}</span>
          <span className="text-ink-muted">
            {' '}
            · {preview.founder.completedSprintCount} completed trials
          </span>
        </p>
        {preview.founder.companyUrl ? <ExternalLink url={preview.founder.companyUrl} /> : null}
      </footer>
    </article>
  );
}
