import { cn } from '../../../lib/cn';
import { METRICS, type Accent } from '../content';
import { ACCENT_TEXT, Container } from '../primitives';

const BORDER: Record<Accent, string> = {
  brand: 'border-lp-brand',
  violet: 'border-lp-violet',
  ink: 'border-lp-ink',
  muted: 'border-lp-line-strong',
};

export function MetricsSection() {
  return (
    <Container as="section" className="py-6" aria-labelledby="metrics-title">
      <h2 id="metrics-title" className="sr-only">
        At a glance
      </h2>
      <div className="grid grid-cols-1 gap-8 md:grid-cols-3 md:gap-12">
        {METRICS.map((m) => (
          <div key={m.unit} className={cn('flex flex-col border-l-2 pl-6', BORDER[m.accent])}>
            <div className="flex items-baseline gap-2">
              <span className="font-lp-mono text-4xl font-medium text-lp-ink sm:text-5xl">
                {m.value}
              </span>
              <span
                className={cn(
                  'font-lp-mono text-xs tracking-widest uppercase',
                  ACCENT_TEXT[m.accent],
                )}
              >
                {m.unit}
              </span>
            </div>
            <span className="mt-2 font-sans text-sm font-medium text-lp-ink">{m.title}</span>
            <p className="mt-1 text-xs leading-relaxed text-lp-ink-muted">{m.body}</p>
          </div>
        ))}
      </div>
    </Container>
  );
}
