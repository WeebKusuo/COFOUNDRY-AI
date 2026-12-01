import { Link } from 'react-router';
import { cn } from '../../lib/cn';

/**
 * Brand mark, the same as the landing page: a coral tile with the monospace "CF" initials.
 */
export function LogoMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'inline-flex size-7 shrink-0 items-center justify-center rounded-sm bg-brand font-mono text-xs font-bold tracking-tighter text-on-brand',
        className,
      )}
    >
      CF
    </span>
  );
}

export function Logo({ to = '/', className }: { to?: string; className?: string }) {
  return (
    <Link
      to={to}
      className={cn(
        'group inline-flex shrink-0 items-center gap-2.5 rounded-sm whitespace-nowrap text-ink',
        className,
      )}
      aria-label="CoFoundry AI home"
    >
      <LogoMark className="transition-colors group-hover:bg-brand-strong" />
      <span className="text-base font-semibold tracking-tight">
        CoFoundry<span className="text-ink-muted">.AI</span>
      </span>
    </Link>
  );
}
