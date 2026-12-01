import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { cn } from '../../lib/cn';
import type { Accent } from './content';

/** Text colour for each accent. */
export const ACCENT_TEXT: Record<Accent, string> = {
  brand: 'text-lp-brand',
  violet: 'text-lp-violet',
  ink: 'text-lp-ink',
  muted: 'text-lp-ink-muted',
};

/** 1280px content column with the template's 24px gutters. */
export function Container({
  as: Tag = 'div',
  className,
  children,
  ...rest
}: {
  as?: 'div' | 'section' | 'footer';
  className?: string;
  children: ReactNode;
  id?: string;
  'aria-labelledby'?: string;
}) {
  return (
    <Tag className={cn('mx-auto max-w-[1280px] px-6', className)} {...rest}>
      {children}
    </Tag>
  );
}

/** Full-width hairline with a glowing orange node in the middle. */
export function HairlineDivider() {
  return (
    <div
      aria-hidden="true"
      className="relative mx-auto my-[4.5rem] h-px w-full max-w-[1280px] bg-lp-line"
    >
      <span className="absolute top-1/2 left-1/2 size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-lp-brand shadow-[0_0_8px_#f2834c]" />
    </div>
  );
}

/** Italic orange serif emphasis used inside headings. */
export function Em({ children }: { children: ReactNode }) {
  return <span className="font-lp-serif text-lp-brand italic">{children}</span>;
}

/** Section heading: serif h2 with an optional lead paragraph. */
export function SectionHeading({
  id,
  title,
  lead,
  className,
  titleClassName = 'mb-3',
}: {
  id: string;
  title: ReactNode;
  lead?: ReactNode;
  className?: string;
  titleClassName?: string;
}) {
  return (
    <div className={className}>
      <h2
        id={id}
        className={cn(
          'font-lp-serif text-lp-3xl font-normal tracking-tight text-lp-ink sm:text-lp-4xl lg:text-5xl',
          titleClassName,
        )}
      >
        {title}
      </h2>
      {lead}
    </div>
  );
}

/** Small mono pill, e.g. "[ ILLUSTRATIVE FOUNDER PERSPECTIVE ]". */
export function Tag({
  accent = 'brand',
  className,
  children,
}: {
  accent?: 'brand' | 'violet';
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={cn(
        'rounded-lp border px-2 py-0.5 font-lp-mono text-[10px] uppercase',
        accent === 'brand'
          ? 'border-lp-brand/30 bg-lp-brand-soft text-lp-brand'
          : 'border-lp-violet/30 bg-lp-violet-soft text-lp-violet',
        className,
      )}
    >
      {children}
    </span>
  );
}

/** Round initials avatar. */
export function Initials({
  children,
  size = 'md',
  className,
}: {
  children: ReactNode;
  size?: 'sm' | 'md';
  className?: string;
}) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        'flex shrink-0 items-center justify-center rounded-full border border-lp-line bg-lp-surface-sunk font-lp-mono text-xs',
        size === 'md' ? 'size-10 font-semibold' : 'size-8 text-lp-ink',
        className,
      )}
    >
      {children}
    </div>
  );
}

/** "CF" logo mark + wordmark. */
export function Wordmark({ size = 'md' }: { size?: 'sm' | 'md' }) {
  return (
    <>
      <span
        aria-hidden="true"
        className={cn(
          'flex items-center justify-center rounded-lp bg-lp-brand font-lp-mono font-bold text-lp-canvas',
          size === 'md'
            ? 'size-7 text-xs tracking-tighter shadow-sm transition-colors group-hover:bg-lp-brand-strong'
            : 'size-6 text-[10px]',
        )}
      >
        CF
      </span>
      <span
        className={cn(
          'font-sans font-semibold text-lp-ink',
          size === 'md' ? 'text-base tracking-tight' : 'text-sm',
        )}
      >
        CoFoundry<span className="text-lp-ink-muted">.AI</span>
      </span>
    </>
  );
}

const PRIMARY_CTA =
  'flex items-center justify-center gap-2 rounded-lp bg-lp-brand py-3.5 text-sm font-medium text-lp-canvas shadow-lp-glow-coral transition-colors hover:bg-lp-brand-strong';

/** Orange call to action with the mono ↗ arrow; links to a route. */
export function PrimaryCta({
  to,
  children,
  className,
}: {
  to: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <Link to={to} className={cn(PRIMARY_CTA, 'w-full sm:w-auto', className ?? 'px-6')}>
      <span>{children}</span>
      <span aria-hidden="true" className="font-lp-mono text-xs">
        ↗
      </span>
    </Link>
  );
}
