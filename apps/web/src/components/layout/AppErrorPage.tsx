import { useEffect, useRef } from 'react';
import { RefreshCw } from 'lucide-react';
import { LogoMark } from '../brand/Logo';
import { Button, buttonClasses } from '../ui';

/**
 * Full-page error screen shown when the app crashes while rendering (root error boundary and
 * route errorElement). It works without the router or the API: links are plain anchors that load
 * the app afresh, which is also what recovers from a failed chunk download after a release.
 */
export function AppErrorPage({
  reference,
  chunkFailure = false,
}: {
  /** requestId of the last API response, for support to find the matching server logs. */
  reference?: string | undefined;
  /** Part of the app (a lazily loaded script) failed to download. */
  chunkFailure?: boolean;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);

  return (
    <div className="flex min-h-dvh flex-col bg-canvas text-ink">
      <header className="border-b border-line">
        <div className="mx-auto flex h-14 max-w-6xl items-center px-4 sm:px-6">
          <a
            href="/"
            className="inline-flex shrink-0 items-center gap-2.5 rounded-sm whitespace-nowrap text-ink"
            aria-label="CoFoundry AI home"
          >
            <LogoMark className="size-7" />
            <span className="text-base font-semibold tracking-[-0.02em]">
              CoFoundry <span className="font-normal text-ink-muted">AI</span>
            </span>
          </a>
        </div>
      </header>
      <main id="main" className="flex-1">
        <div className="mx-auto max-w-3xl px-4 py-20 sm:px-6">
          <p className="label-mono text-ink-muted">Error</p>
          <h1
            ref={heading}
            tabIndex={-1}
            className="mt-2 text-3xl font-semibold tracking-[-0.02em] text-ink"
          >
            {chunkFailure ? 'This page couldn’t load' : 'Something went wrong'}
          </h1>
          <p className="mt-3 max-w-prose text-ink-muted">
            {chunkFailure
              ? 'Part of the app could not be downloaded, usually because a newer version was just released or the connection dropped. Reload to get the latest version.'
              : 'This page stopped because of an unexpected error. Anything you had already saved is not affected; changes not yet saved on this page may need to be entered again.'}
          </p>
          <p className="mt-3 max-w-prose text-ink-muted">
            Reload to try again.
            {reference
              ? ' If it keeps happening, share the reference below with the CoFoundry team.'
              : null}
          </p>
          {reference ? (
            <p className="mt-4 text-sm text-ink-muted">
              Reference <code className="font-mono break-all text-ink">{reference}</code>
            </p>
          ) : null}
          <div className="mt-6 flex flex-wrap gap-3">
            <Button
              onClick={() => window.location.reload()}
              icon={<RefreshCw className="size-4" aria-hidden="true" />}
            >
              Reload page
            </Button>
            <a href="/" className={buttonClasses('secondary')}>
              Go to the home page
            </a>
          </div>
        </div>
      </main>
    </div>
  );
}
