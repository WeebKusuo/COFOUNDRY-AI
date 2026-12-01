import type { ReactNode } from 'react';
import { cn } from '../../../lib/cn';
import { FACTORS, SPRINT_CHECKS } from '../content';
import { Container, Em, SectionHeading } from '../primitives';

const BAR: Record<string, string> = {
  brand: 'bg-lp-brand',
  violet: 'bg-lp-violet',
  ink: 'bg-lp-line-strong',
};

function FeatureCard({
  dot,
  title,
  body,
  cream = false,
  children,
}: {
  dot: string;
  title: string;
  body: ReactNode;
  cream?: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className={cn(
        'flex flex-col justify-between rounded-lp-lg border border-lp-line p-6',
        cream ? 'bg-lp-cream text-lp-cream-dark' : 'bg-lp-surface',
      )}
    >
      <div>
        <div className="mb-3 flex items-center gap-2">
          <span aria-hidden="true" className={cn('rounded-full', dot)} />
          <h3
            className={cn(
              'font-sans text-lg',
              cream ? 'font-bold text-lp-cream-dark' : 'font-semibold text-lp-ink',
            )}
          >
            {title}
          </h3>
        </div>
        <p
          className={cn(
            'mb-6 text-xs leading-relaxed sm:text-sm',
            cream ? 'font-medium text-neutral-800' : 'text-lp-ink-muted',
          )}
        >
          {body}
        </p>
      </div>
      {children}
    </div>
  );
}

export function EvidenceSection() {
  return (
    <Container
      as="section"
      id="evidence"
      className="scroll-mt-16 py-12"
      aria-labelledby="evidence-title"
    >
      <SectionHeading
        id="evidence-title"
        className="mb-12 max-w-2xl"
        title={
          <>
            Built on evidence. <Em>Decided by you.</Em>
          </>
        }
        lead={
          <p className="text-sm font-normal text-lp-ink-muted sm:text-base">
            Transparent matches. Shared evidence. Paid work.
          </p>
        }
      />

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <FeatureCard
          dot="size-2 bg-lp-brand"
          title="Every factor shown"
          body="A weighted sum of four factors you can inspect directly, with full formula visibility."
        >
          <div className="space-y-3 rounded-lp border border-lp-line/60 bg-lp-surface-sunk p-4 font-lp-mono text-[11px]">
            {FACTORS.map((f) => (
              <div key={f.name}>
                <div className="mb-1 flex justify-between text-lp-ink-muted">
                  <span>{f.name}</span>
                  <span>{f.percent}%</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-lp bg-lp-surface">
                  <div className={cn('h-full', BAR[f.accent])} style={{ width: `${f.percent}%` }} />
                </div>
              </div>
            ))}
          </div>
        </FeatureCard>

        <FeatureCard
          dot="size-2 bg-lp-violet"
          title="The same report, both sides"
          body="Both sides read the same interview transcript and the same original answers."
        >
          <div className="rounded-lp border border-lp-line/60 bg-lp-surface-sunk p-4 font-lp-mono text-xs">
            <div className="mb-3 flex items-center justify-between border-b border-lp-line pb-2 text-[10px] text-lp-ink-faint uppercase">
              <span>Transcript Synchronized</span>
              <span className="text-lp-violet">Shared Unedited Report</span>
            </div>
            <div className="space-y-2 text-[11px]">
              <div className="flex items-start gap-2">
                <span className="font-lp-mono font-semibold text-lp-brand">Q3:</span>
                <span className="text-lp-ink">
                  &quot;Describe how you handle backpressure under spike load in production.&quot;
                </span>
              </div>
              <div className="pl-6 text-[10px] text-lp-ink-muted italic">
                Original answer recorded with verbatim transcript shared. 4 backend questions and 1
                coding exercise.
              </div>
            </div>
          </div>
        </FeatureCard>

        <FeatureCard
          cream
          dot="size-2.5 bg-lp-brand"
          title="Agreed commercial terms"
          body="Work is paid. Scope, hourly or milestone rate, and deliverables are mutually agreed in writing before trial work starts."
        >
          <div className="rounded-lp border border-neutral-300 bg-white/80 p-4 font-lp-mono text-xs text-lp-cream-dark">
            <div className="mb-2 flex items-center justify-between text-[10px] tracking-wider text-neutral-500 uppercase">
              <span>Mutual Written Agreement</span>
              <span className="font-semibold text-emerald-700">Scope Approved</span>
            </div>
            <div className="font-lp-mono text-base font-semibold tracking-tight">
              Paid trial sprint • Up to 10 working hours
            </div>
            <p className="mt-1 font-sans text-[11px] text-neutral-600">
              All commercial terms, milestone outcomes, and compensation agreed between both parties
              prior to day one.
            </p>
          </div>
        </FeatureCard>

        <FeatureCard
          dot="size-2 bg-emerald-400"
          title="A sprint, not a leap"
          body="Up to 10 working hours of agreed scope within 14 calendar days. No open-ended commitments."
        >
          <ul className="space-y-2 rounded-lp border border-lp-line/60 bg-lp-surface-sunk p-4 font-sans text-xs">
            {SPRINT_CHECKS.map((item) => (
              <li key={item} className="flex items-center gap-2 text-lp-ink">
                <span aria-hidden="true" className="font-lp-mono text-emerald-400">
                  ✓
                </span>
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </FeatureCard>
      </div>
    </Container>
  );
}
