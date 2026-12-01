import { PERSPECTIVES } from '../content';
import { Container, Initials, SectionHeading, Tag } from '../primitives';

/** "Designed for both sides." — three illustrative perspective cards. */
export function PerspectivesSection() {
  return (
    <Container as="section" className="py-12" aria-labelledby="perspectives-title">
      <SectionHeading
        id="perspectives-title"
        className="mb-12 max-w-2xl"
        title="Designed for both sides."
        lead={
          <p className="text-sm text-lp-ink-muted sm:text-base">
            Transparent evaluation frameworks built equally for founders and technical contributors.
          </p>
        }
      />
      <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
        {PERSPECTIVES.map((p) => (
          <figure
            key={p.name}
            className="flex flex-col justify-between rounded-lp-lg border border-lp-line bg-lp-surface p-6"
          >
            <div>
              <div className="mb-4 flex items-center justify-between">
                <Tag accent={p.accent}>{p.tag}</Tag>
              </div>
              <blockquote className="mb-6 font-lp-serif text-lg leading-snug text-lp-ink italic sm:text-lp-xl">
                {p.quote}
              </blockquote>
            </div>
            <figcaption className="flex items-center gap-3 border-t border-lp-line pt-4">
              <Initials size="sm">{p.initials}</Initials>
              <div>
                <div className="text-xs font-semibold text-lp-ink">{p.name}</div>
                <div className="font-lp-mono text-[10px] text-lp-ink-faint">{p.meta}</div>
              </div>
            </figcaption>
          </figure>
        ))}
      </div>
    </Container>
  );
}
