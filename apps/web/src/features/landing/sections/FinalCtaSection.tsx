import { Container, Em, PrimaryCta } from '../primitives';

/** "Your next co-founder is one brief away." — glass banner over a coral/violet halo. */
export function FinalCtaSection() {
  return (
    <Container
      as="section"
      className="relative overflow-hidden py-20"
      aria-labelledby="final-cta-title"
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-1/2 left-1/2 h-[300px] w-[600px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-lp-brand/10 blur-[130px]"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-1/2 left-1/2 h-[200px] w-[400px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-lp-violet/10 blur-[100px]"
      />
      <div className="relative mx-auto max-w-4xl rounded-lp-2xl border border-lp-line bg-lp-surface/40 p-10 text-center backdrop-blur-sm sm:p-16">
        <h2
          id="final-cta-title"
          className="mb-4 font-lp-serif text-lp-4xl font-normal tracking-tight text-lp-ink sm:text-5xl lg:text-6xl"
        >
          Your next co-founder <br />
          <Em>is one brief away.</Em>
        </h2>
        <p className="mx-auto mb-8 max-w-md text-sm leading-relaxed text-lp-ink-muted sm:text-base">
          A transparent match. A paid trial sprint. A human decision.
        </p>
        <div className="flex flex-col items-center justify-center gap-4 sm:flex-row">
          <PrimaryCta to="/sign-up" className="px-8">
            Create an account
          </PrimaryCta>
        </div>
        <div className="mt-6 font-lp-mono text-xs text-lp-ink-faint">
          Free intake brief review • No credit card required to draft terms
        </div>
      </div>
    </Container>
  );
}
