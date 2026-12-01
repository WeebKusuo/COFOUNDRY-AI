import { FOOTER_COLUMNS } from './content';
import { Container, Wordmark } from './primitives';

export function LandingFooter() {
  return (
    <Container as="footer" className="py-12 font-sans text-lp-ink-muted">
      <div className="grid grid-cols-1 gap-8 border-b border-lp-line pb-12 md:grid-cols-12">
        <div className="md:col-span-5">
          <div className="mb-4 flex items-center gap-2.5">
            <Wordmark size="sm" />
          </div>
          <p className="mb-4 max-w-sm text-xs leading-relaxed text-lp-ink-muted">
            The transparent editorial standard for CoFoundry AI. Designed for executive founders and
            elite technical contributors — combining broadsheet typography with the rigorous
            precision of transparent matching formulas.
          </p>
          <div className="flex items-center gap-2 font-lp-mono text-xs text-lp-ink-faint">
            <span aria-hidden="true" className="size-2 rounded-full bg-emerald-500" />
            <span>SYSTEMS NORMAL • MATCHING ENGINE ACTIVE</span>
          </div>
        </div>

        {FOOTER_COLUMNS.map((col) => (
          <div key={col.title} className={col.span}>
            <h4 className="mb-3 font-lp-mono text-xs tracking-widest text-lp-ink uppercase">
              {col.title}
            </h4>
            <ul className="space-y-2 text-xs">
              {col.links.map((link) => (
                <li key={link.label}>
                  {link.href ? (
                    <a href={link.href} className="transition-colors hover:text-lp-ink">
                      {link.label}
                    </a>
                  ) : (
                    // Page not built yet: same look, but not a dead link.
                    <span className="cursor-default transition-colors hover:text-lp-ink">
                      {link.label}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>

      <div className="flex flex-col items-center justify-between gap-4 pt-6 font-lp-mono text-[11px] text-lp-ink-faint sm:flex-row">
        <div>© 2025 CoFoundry AI Inc. All rights reserved.</div>
        <div className="flex gap-6">
          <span>TRANSPARENT MATCHING ENGINE</span>
          <span>HUMAN DECISION AID</span>
        </div>
      </div>
    </Container>
  );
}
