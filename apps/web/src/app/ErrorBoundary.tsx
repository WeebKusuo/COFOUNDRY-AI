import { Component, useEffect, useState, type ErrorInfo, type ReactNode } from 'react';
import { isRouteErrorResponse, useRouteError, type ClientOnErrorFunction } from 'react-router';
import { AppErrorPage } from '../components/layout/AppErrorPage';
import { lastRequestId } from '../lib/api/client';
import { isChunkLoadError, reportClientError, reportReactError } from '../lib/error-reporting';

function reportRouteError(error: unknown, componentStack?: string | null): void {
  if (isRouteErrorResponse(error)) {
    reportClientError({ kind: 'react', message: `Route error response ${error.status}` });
  } else {
    reportReactError(error, componentStack);
  }
}

/**
 * RouterProvider `onError`: React Router calls it from its error boundary's componentDidCatch
 * for render crashes, so the report carries the React component stack (loader and action errors
 * arrive without one). It runs before RouteErrorPage's effect, whose identical report is then
 * dropped by deduplication.
 */
export const reportRouterError: ClientOnErrorFunction = (error, info) => {
  reportRouteError(error, info.errorInfo?.componentStack);
};

/**
 * Root route errorElement: replaces React Router's default "Unexpected Application Error!" page
 * (a raw stack trace) with the branded error page, and reports the crash (kind 'react', or
 * 'resource' for a chunk that failed to download). The report made here is a fallback for a
 * RouterProvider without `onError={reportRouterError}`.
 */
export function RouteErrorPage() {
  const error = useRouteError();
  // The reference is fixed when the page appears; later background requests must not change it.
  const [reference] = useState(lastRequestId);
  useEffect(() => {
    reportRouteError(error);
  }, [error]);
  return <AppErrorPage reference={reference} chunkFailure={isChunkLoadError(error)} />;
}

interface BoundaryState {
  failed: boolean;
  reference: string | undefined;
  chunkFailure: boolean;
}

/**
 * Outermost error boundary, for crashes outside the router (providers). Shows the same branded
 * page and reports the error with its component stack.
 */
export class AppErrorBoundary extends Component<{ children: ReactNode }, BoundaryState> {
  override state: BoundaryState = { failed: false, reference: undefined, chunkFailure: false };

  static getDerivedStateFromError(error: unknown): BoundaryState {
    return { failed: true, reference: lastRequestId(), chunkFailure: isChunkLoadError(error) };
  }

  override componentDidCatch(error: unknown, info: ErrorInfo): void {
    reportReactError(error, info.componentStack);
  }

  override render(): ReactNode {
    if (this.state.failed) {
      return (
        <AppErrorPage reference={this.state.reference} chunkFailure={this.state.chunkFailure} />
      );
    }
    return this.props.children;
  }
}
