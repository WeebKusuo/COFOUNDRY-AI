import type { ReactNode } from 'react';

/**
 * One part of a long editor form (profile, brief draft): the heading and its explanation on the
 * left, the fields on the right, stacked on narrower screens. Parts sit in a `divide-y` list, so
 * they are separated by hairlines instead of being boxed. The region is named by `label`.
 */
export function FormSection({
  label,
  title,
  description,
  badge,
  children,
}: {
  label: string;
  /** Visible heading; defaults to the label. */
  title?: ReactNode;
  description?: ReactNode;
  badge?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      aria-label={label}
      className="grid gap-x-12 gap-y-5 py-8 first:pt-0 xl:grid-cols-[15rem_minmax(0,1fr)]"
    >
      <div className="flex min-w-0 flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold text-ink">{title ?? label}</h2>
          {badge}
        </div>
        {description ? <p className="max-w-[68ch] text-sm text-ink-muted">{description}</p> : null}
      </div>
      <div className="flex min-w-0 flex-col gap-5">{children}</div>
    </section>
  );
}

/**
 * An editor's save bar, fixed to the bottom of the viewport and aligned with the workspace
 * content column (240px sidebar on large screens, 1120px content width). The form above it keeps
 * enough bottom padding (pb-28) to scroll clear of it.
 */
export function SaveBar({ children }: { children: ReactNode }) {
  return (
    <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-canvas/95 backdrop-blur">
      <div className="mx-auto max-w-[1440px] lg:pl-60">
        <div className="px-4 py-3 sm:px-8 lg:px-12">
          <div className="mx-auto flex max-w-[1120px] items-center justify-end gap-2 sm:gap-3">
            {children}
          </div>
        </div>
      </div>
    </div>
  );
}
