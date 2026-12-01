import { cn } from '../../../lib/cn';
import { FACTORS, MATCH_SCORE } from '../content';
import { ACCENT_TEXT, Em, PrimaryCta } from '../primitives';

export function HeroSection() {
  return (
    <section aria-labelledby="hero-title" className="relative overflow-hidden pt-16 pb-12 md:pt-24">
      {/* Ambient glow */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-1/4 left-1/2 h-[350px] w-[700px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-lp-brand/5 blur-[140px]"
      />
      <div className="mx-auto grid max-w-[1280px] grid-cols-1 items-center gap-12 px-6 lg:grid-cols-12">
        {/* Copy (7 columns) */}
        <div className="flex flex-col items-start lg:col-span-7">
          <div className="mb-8 inline-flex items-center gap-2 rounded-lp border border-lp-line bg-lp-surface px-3 py-1 font-lp-mono text-[11px] tracking-lp-tag text-lp-ink-muted uppercase">
            <span aria-hidden="true" className="size-1.5 rounded-full bg-lp-brand" />
            FOUNDER &amp; TECHNICAL CO-FOUNDER MATCHING
          </div>
          <h1
            id="hero-title"
            className="mb-6 font-lp-serif text-5xl leading-[1.03] font-normal tracking-normal text-lp-ink sm:text-6xl md:text-7xl lg:text-[76px]"
          >
            Find the people your startup is <Em>missing.</Em>
          </h1>
          <p className="mb-8 max-w-xl text-base leading-relaxed font-normal text-lp-ink-muted sm:text-lg">
            Intake brief — not pitch decks. Objective factor breakdown and shared interview
            transcripts before formal commitment.
          </p>
          <div id="hero-cta" className="flex w-full flex-wrap items-center gap-4 sm:w-auto">
            <PrimaryCta to="/sign-up">Create an intake brief</PrimaryCta>
            <a
              href="#how-it-works"
              className="flex w-full items-center justify-center gap-2 rounded-lp border border-lp-line bg-lp-surface px-6 py-3.5 text-sm font-medium text-lp-ink transition-colors hover:border-lp-line-strong sm:w-auto"
            >
              <span>See how it works</span>
            </a>
          </div>
          <div className="mt-8 flex items-center gap-3 font-lp-mono text-xs text-lp-ink-faint">
            <span aria-hidden="true" className="text-lp-brand">
              ●
            </span>{' '}
            Transparent ranking aid &amp; mutually agreed trial terms
          </div>
        </div>

        {/* Candidate card (5 columns) */}
        <div className="relative lg:col-span-5">
          <div className="relative w-full rounded-lp-lg border border-lp-line bg-lp-surface p-5 shadow-2xl sm:p-6">
            <div className="mb-5 flex items-center justify-between border-b border-lp-line pb-4">
              <div className="flex flex-col">
                <span className="font-lp-mono text-[10px] tracking-widest text-lp-ink-faint uppercase">
                  [ ILLUSTRATIVE DEMO DATA ]
                </span>
                <span className="font-sans text-sm font-semibold text-lp-ink">
                  candidate profile example
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="rounded-lp border border-lp-brand/30 bg-lp-brand-soft px-2 py-0.5 font-lp-mono text-[10px] text-lp-brand uppercase">
                  Ranking Aid
                </span>
                <span className="font-lp-mono text-[10px] text-lp-ink-faint">Formula Demo</span>
              </div>
            </div>

            <div className="mb-5 flex items-center justify-between rounded-lp border border-lp-line bg-lp-surface-sunk p-4">
              <div>
                <div className="font-lp-mono text-[10px] tracking-widest text-lp-ink-muted uppercase">
                  Match Score
                </div>
                <div className="mt-0.5 font-lp-mono text-lp-3xl font-medium text-lp-ink">
                  {MATCH_SCORE}
                  <span className="ml-1 font-sans text-xs text-lp-ink-faint">/ 100</span>
                </div>
              </div>
              <div className="text-right">
                <div className="inline-block rounded-lp border border-lp-violet/30 bg-lp-violet-soft px-2 py-1 font-lp-mono text-[10px] font-medium text-lp-violet">
                  Transparent Ranking Aid
                </div>
                <div className="mt-1 font-lp-mono text-[10px] text-lp-ink-faint">
                  4 of 4 factors calculated
                </div>
              </div>
            </div>

            <div className="space-y-3 font-lp-mono text-xs">
              <div className="flex items-center justify-between border-b border-lp-line/60 pb-1 text-[10px] tracking-wider text-lp-ink-faint uppercase">
                <span>Factor</span>
                <span>Value × Weight</span>
                <span>Score</span>
              </div>
              {FACTORS.map((f, i) => (
                <div
                  key={f.name}
                  className={cn(
                    'flex items-center justify-between py-1',
                    i > 0 && 'border-t border-lp-line/40',
                  )}
                >
                  <div>
                    <div className="font-sans text-xs font-medium text-lp-ink">{f.name}</div>
                    <div className="text-[10px] text-lp-ink-faint">{f.caption}</div>
                  </div>
                  <div className="text-[11px] text-lp-ink-muted">
                    {f.value} × {f.weight}
                  </div>
                  <div className={cn('font-medium', ACCENT_TEXT[f.accent])}>{f.points}</div>
                </div>
              ))}
            </div>

            <div className="mt-5 flex items-center justify-between border-t border-lp-line pt-3 font-lp-mono text-[10px] text-lp-ink-faint">
              <span>Formula: ∑(factor × weight) = {MATCH_SCORE}</span>
              <span className="text-lp-brand">Ranking Aid Only</span>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
