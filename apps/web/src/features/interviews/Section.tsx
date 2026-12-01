import type { ReactNode } from 'react';
import { cn } from '../../lib/cn';

/**
 * A section of an interview screen or report: a sans h2, an optional one-line description and the
 * content, separated from the previous section by a hairline and spacing instead of a box. With
 * `id`, the section is labelled by its heading (a named region); without it, it stays a plain
 * section, exactly as before the redesign.
 */
export function Section({
  id,
  title,
  description,
  action,
  rule = true,
  className,
  children,
}: {
  id?: string;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  /** Hairline above the section (off for the first section under a page header). */
  rule?: boolean;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <section
      {...(id ? { 'aria-labelledby': id } : {})}
      className={cn('flex min-w-0 flex-col gap-5', rule && 'border-t border-line pt-8', className)}
    >
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h2 id={id} className="text-lg font-semibold text-ink">
            {title}
          </h2>
          {description ? (
            <p className="mt-1 max-w-[70ch] text-sm text-ink-muted">{description}</p>
          ) : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

/** Table frame shared by the report and the coding round (rule 8 of the redesign). */
export const TABLE_WRAP = 'overflow-x-auto rounded-lg border border-line';
export const TH = 'px-3 py-2.5 text-left align-bottom';
export const TD = 'px-3 py-2.5 align-top';
