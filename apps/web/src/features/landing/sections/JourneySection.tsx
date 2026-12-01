import { cn } from '../../../lib/cn';
import { JOURNEY } from '../content';
import { Container, SectionHeading } from '../primitives';

/** "From brief to trial sprint." — five numbered steps, the first one highlighted. */
export function JourneySection() {
  return (
    <Container
      as="section"
      id="how-it-works"
      className="scroll-mt-16 py-12"
      aria-labelledby="journey-title"
    >
      <SectionHeading
        id="journey-title"
        className="mb-14 max-w-3xl"
        title="From brief to trial sprint."
        lead={
          <>
            <p className="mb-2 font-lp-mono text-xs tracking-widest text-lp-brand uppercase">
              One path. 14 days max. Each step needs the other person&apos;s consent before the next
              one opens.
            </p>
            <p className="text-sm text-lp-ink-muted sm:text-base">
              CoFoundry AI replaces subjective pitch decks with objective algorithmic matching,
              human decision-making, and a structured trial sprint.
            </p>
          </>
        }
      />

      <ol className="relative grid grid-cols-1 gap-6 md:grid-cols-5">
        {JOURNEY.map((step, i) => {
          const first = i === 0;
          return (
            <li
              key={step.title}
              className={cn(
                'flex flex-col justify-between border-t pt-4',
                first ? 'border-lp-brand' : 'border-lp-line-strong',
              )}
            >
              <div>
                <div
                  aria-hidden="true"
                  className={cn(
                    'mb-1 font-lp-mono text-lp-2xl font-bold',
                    first ? 'text-lp-brand' : 'text-lp-ink-muted',
                  )}
                >
                  {String(i + 1).padStart(2, '0')}
                </div>
                <div className="mb-2 font-lp-mono text-[10px] tracking-wider text-lp-ink-faint uppercase">
                  {step.who}
                </div>
                <h3 className="mb-2 text-sm font-semibold text-lp-ink">{step.title}</h3>
                <p className="text-xs leading-relaxed text-lp-ink-muted">{step.body}</p>
              </div>
            </li>
          );
        })}
      </ol>
    </Container>
  );
}
