import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { ArrowLeft } from 'lucide-react';
import { cn } from '../../lib/cn';

/**
 * Standard page header: an optional back link, the page's single serif title with an optional
 * status badge, one line of description, a monospace meta row (ids, dates, amounts) and the
 * page actions on the right. At most one of the actions should be a primary (coral) button.
 */
export function PageHeader({
  title,
  description,
  status,
  meta,
  actions,
  back,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  status?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  back?: { to: string; label: string };
  className?: string;
}) {
  return (
    <header
      className={cn(
        'page-enter mb-8 flex flex-wrap items-end justify-between gap-x-8 gap-y-4 border-b border-line pb-6',
        className,
      )}
    >
      <div className="min-w-0 max-w-3xl">
        {back ? (
          <Link
            to={back.to}
            className="mb-3 inline-flex items-center gap-1.5 rounded-sm text-sm text-ink-muted transition-colors hover:text-ink"
          >
            <ArrowLeft className="size-3.5" aria-hidden="true" />
            {back.label}
          </Link>
        ) : null}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h1 className="text-title-sm text-ink sm:text-title">{title}</h1>
          {status}
        </div>
        {description ? <p className="mt-2 max-w-[68ch] text-ink-muted">{description}</p> : null}
        {meta ? (
          <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 font-mono text-xs text-ink-faint">
            {meta}
          </div>
        ) : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}
