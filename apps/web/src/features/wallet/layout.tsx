import type { ReactNode } from 'react';
import { Card } from '../../components/ui';
import { cn } from '../../lib/cn';

/**
 * A section's heading as on the founder overview: a sans h2, an optional badge next to it and one
 * line of explanation. Shared by the wallet, receipt and plan screens.
 */
export function SectionHeading({
  id,
  title,
  aside,
  description,
  className,
}: {
  id?: string;
  title: ReactNode;
  aside?: ReactNode;
  description?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('min-w-0', className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 id={id} className="text-lg font-semibold text-ink">
          {title}
        </h2>
        {aside}
      </div>
      {description ? (
        <p className="mt-1.5 max-w-[68ch] text-sm text-ink-muted">{description}</p>
      ) : null}
    </div>
  );
}

/**
 * One grouped unit (a form, the plan offer) as a single panel: the heading and its explanation
 * on the left and the controls on the right from xl up, stacked on smaller screens. DOM order
 * stays heading first, then the controls.
 */
export function Panel({
  labelledBy,
  heading,
  children,
}: {
  labelledBy: string;
  heading: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card
      as="section"
      aria-labelledby={labelledBy}
      className="grid gap-x-12 gap-y-6 xl:grid-cols-[minmax(0,17rem)_minmax(0,1fr)]"
    >
      {heading}
      <div className="flex min-w-0 flex-col gap-5">{children}</div>
    </Card>
  );
}
