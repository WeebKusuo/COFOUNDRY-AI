import { Link } from 'react-router';
import { NAV_LINKS } from './content';
import { Wordmark } from './primitives';

export function LandingHeader() {
  return (
    <header className="sticky top-0 z-50 border-b border-lp-line bg-lp-canvas/90 backdrop-blur-md">
      <div className="mx-auto flex h-16 max-w-[1280px] items-center justify-between px-6">
        <Link to="/" className="group flex items-center gap-2.5" aria-label="CoFoundry AI home">
          <Wordmark />
        </Link>

        <nav
          aria-label="Primary"
          className="hidden items-center gap-8 text-sm font-medium text-lp-ink-muted md:flex"
        >
          {NAV_LINKS.map((link) => (
            <a key={link.href} href={link.href} className="transition-colors hover:text-lp-ink">
              {link.label}
            </a>
          ))}
        </nav>

        <div className="flex items-center gap-4">
          <Link
            to="/sign-in"
            className="hidden font-lp-mono text-xs tracking-wider text-lp-ink-muted uppercase hover:text-lp-ink sm:block"
          >
            Sign In
          </Link>
          <Link
            to="/sign-up"
            className="inline-flex items-center justify-center rounded-lp bg-lp-brand px-4 py-2 font-sans text-xs font-semibold tracking-wide text-lp-canvas shadow-lp-glow-coral transition-all hover:bg-lp-brand-strong"
          >
            Create a brief ↗
          </Link>
        </div>
      </div>
    </header>
  );
}
