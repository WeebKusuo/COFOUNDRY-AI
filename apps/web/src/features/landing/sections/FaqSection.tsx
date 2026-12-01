import { FAQ } from '../content';
import { Container, Em, SectionHeading } from '../primitives';

/** "Questions, answered." — native <details> accordion, the first item open. */
export function FaqSection() {
  return (
    <Container as="section" id="faq" className="scroll-mt-16 py-12" aria-labelledby="faq-title">
      <div className="grid grid-cols-1 items-start gap-12 lg:grid-cols-12">
        <SectionHeading
          id="faq-title"
          className="lg:col-span-5"
          titleClassName="mb-4"
          title={
            <>
              Questions, <br className="hidden sm:inline" />
              <Em>answered.</Em>
            </>
          }
          lead={
            <p className="text-sm text-lp-ink-muted sm:text-base">
              The essentials, without the small print.
            </p>
          }
        />
        <div className="space-y-3 font-sans lg:col-span-7">
          {FAQ.map((item) => (
            <details
              key={item.q}
              open={item.open}
              className="group rounded-lp-lg border border-lp-line bg-lp-surface transition-colors open:border-lp-line-strong"
            >
              <summary className="flex cursor-pointer list-none items-center justify-between p-4 text-sm font-semibold text-lp-ink transition-colors hover:text-lp-brand sm:p-5 sm:text-base">
                <span>{item.q}</span>
                <span
                  aria-hidden="true"
                  className="font-lp-mono text-xs text-lp-brand transition-transform duration-200 group-open:rotate-45"
                >
                  +
                </span>
              </summary>
              <div className="border-t border-lp-line/60 px-5 pt-3 pb-5 text-xs leading-relaxed text-lp-ink-muted sm:text-sm">
                {item.a}
              </div>
            </details>
          ))}
        </div>
      </div>
    </Container>
  );
}
