import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

export type BadgeTone = 'neutral' | 'brand' | 'success' | 'caution' | 'danger' | 'info' | 'violet';

// Tinted ground, matching hairline and text: the label reads first, the colour reinforces it.
const tones: Record<BadgeTone, string> = {
  neutral: 'border-line-strong/60 bg-surface-sunk text-ink-muted',
  brand: 'border-brand/35 bg-brand-soft text-brand',
  success: 'border-success/35 bg-success-soft text-success',
  caution: 'border-caution/35 bg-caution-soft text-caution',
  danger: 'border-danger/35 bg-danger-soft text-danger',
  info: 'border-info/35 bg-info-soft text-info',
  violet: 'border-violet/35 bg-violet-soft text-violet',
};

/**
 * Status label. The text always carries the meaning — tone is reinforcement only, never the sole
 * signal (e.g. "Provisional", "Self-reported link", "Seeded demo data").
 */
export function Badge({
  tone = 'neutral',
  icon,
  children,
  className,
}: {
  tone?: BadgeTone;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cn(
        'label-tag inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 whitespace-nowrap',
        tones[tone],
        className,
      )}
    >
      {icon}
      {children}
    </span>
  );
}
