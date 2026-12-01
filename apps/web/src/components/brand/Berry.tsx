import { BERRY, formatRupees } from '@cofoundry/shared';
import { cn } from '../../lib/cn';

const MARK_SIZE = { inline: 'size-3', default: 'size-4', display: 'size-5' } as const;

/**
 * The Berry mark: a single coral vector glyph that replaces the 🍓 emoji in the interface.
 * Decorative — the word "Berry" next to it always carries the meaning. Inside running text it sits
 * slightly below the baseline, like a letter; in a flex row the row's alignment wins.
 */
export function BerryMark({
  size = 'default',
  className,
}: {
  size?: keyof typeof MARK_SIZE;
  className?: string;
}) {
  return (
    <svg
      viewBox="0 0 16 16"
      aria-hidden="true"
      focusable="false"
      className={cn(
        'inline-block shrink-0 align-[-0.125em] text-brand',
        MARK_SIZE[size],
        className,
      )}
    >
      <path
        d="M8 5.1c3 0 5.2 1.5 5.2 4 0 2.8-2.7 5.2-5.2 5.8C5.5 14.3 2.8 11.9 2.8 9.1c0-2.5 2.2-4 5.2-4Z"
        fill="currentColor"
      />
      <path
        d="M8 5.4V2.2M8 5.2 5.4 3.4M8 5.2l2.6-1.8"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
        fill="none"
      />
      <circle cx="6" cy="8.6" r=".7" fill="var(--c-canvas)" />
      <circle cx="10" cy="8.6" r=".7" fill="var(--c-canvas)" />
      <circle cx="8" cy="11" r=".7" fill="var(--c-canvas)" />
    </svg>
  );
}

/**
 * A Berry amount as one non-wrapping unit: mark, "25,000 Berry" and, optionally, the rupee
 * equivalent ("(₹25,000)", 1 Berry = ₹1). Numbers use tabular figures. It is laid out inline (not
 * flex) so it sits on the text baseline inside sentences; the real spaces between the parts give
 * both the visual spacing and the text content "25,000 Berry (₹25,000)" that screen readers read.
 */
export function BerryAmount({
  amount,
  rupees = false,
  size = 'default',
  className,
}: {
  amount: number;
  rupees?: boolean;
  size?: keyof typeof MARK_SIZE;
  className?: string;
}) {
  return (
    <span className={cn('whitespace-nowrap', className)}>
      <BerryMark size={size} className="mr-1.5" />
      <span className="tabular font-mono font-medium text-ink">
        {amount.toLocaleString('en-IN')}
      </span>{' '}
      <span className="text-ink-muted">{BERRY.name}</span>
      {rupees ? (
        <>
          {' '}
          <span className="tabular font-mono text-ink-faint">({formatRupees(amount)})</span>
        </>
      ) : null}
    </span>
  );
}
