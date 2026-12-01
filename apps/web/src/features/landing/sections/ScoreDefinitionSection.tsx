import { cn } from '../../../lib/cn';
import { SCORE_IS, SCORE_IS_NOT } from '../content';
import { Container, SectionHeading } from '../primitives';

function Column({
  mark,
  title,
  items,
  headClass,
  itemClass,
}: {
  mark: string;
  title: string;
  items: string[];
  headClass: string;
  itemClass: string;
}) {
  return (
    <div className="space-y-4">
      <h3
        className={cn(
          'flex items-center gap-2 border-b border-lp-line pb-2 font-lp-mono text-xs font-semibold tracking-wider uppercase',
          headClass,
        )}
      >
        <span aria-hidden="true">{mark}</span>
        <span>{title}</span>
      </h3>
      <ul className="space-y-4">
        {items.map((item) => (
          <li
            key={item}
            className={cn(
              'rounded-lp border border-lp-line bg-lp-surface p-3.5 text-xs leading-relaxed',
              itemClass,
            )}
          >
            {item}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** "What a number means here." — what the score is and is not. */
export function ScoreDefinitionSection() {
  return (
    <Container
      as="section"
      id="definition"
      className="scroll-mt-16 py-12"
      aria-labelledby="definition-title"
    >
      <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
        <SectionHeading
          id="definition-title"
          className="lg:col-span-5"
          titleClassName="mb-4"
          title={
            <>
              What a number <br className="hidden sm:inline" />
              means here.
            </>
          }
          lead={
            <p className="text-sm leading-relaxed text-lp-ink-muted sm:text-base">
              The match score is a transparent ranking aid based on the four factors. Original
              answers stay under human control, and you never look at a score as an automated
              verdict.
            </p>
          }
        />
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:col-span-7">
          <Column
            mark="✓"
            title="A score is"
            items={SCORE_IS}
            headClass="text-emerald-400"
            itemClass="text-lp-ink"
          />
          <Column
            mark="✕"
            title="A score is not"
            items={SCORE_IS_NOT}
            headClass="text-rose-400"
            itemClass="text-lp-ink-muted"
          />
        </div>
      </div>
    </Container>
  );
}
