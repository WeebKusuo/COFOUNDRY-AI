import type { ReactElement } from 'react';
import { render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  RouterProvider,
  createBrowserRouter,
  createMemoryRouter,
  type RouteObject,
} from 'react-router';
import { ThemeProvider } from '../lib/theme';
import { AuthProvider } from '../lib/auth';
import { resetClientState, resetCsrfToken } from '../lib/api/client';
import { resetErrorReporting, trackRouter } from '../lib/error-reporting';
import { routes as appRoutes } from '../app/routes';
import { reportRouterError } from '../app/ErrorBoundary';

export function testQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

/** Renders the real route table at a path, with fresh providers. */
export function renderRoute(path: string, routes: RouteObject[] = appRoutes) {
  resetCsrfToken();
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return { ...renderRouter(router), router };
}

/**
 * Like renderRoute, but on the jsdom window's real history (window.location), for tests about
 * what stays in the address bar and the browser history.
 */
export function renderBrowserRoute(path: string, routes: RouteObject[] = appRoutes) {
  resetCsrfToken();
  window.history.replaceState(null, '', path);
  const router = createBrowserRouter(routes);
  return { ...renderRouter(router), router };
}

function renderRouter(router: ReturnType<typeof createMemoryRouter>) {
  // Fresh client state per render: no remembered requestId, background back-off or reports.
  resetClientState();
  resetErrorReporting();
  trackRouter(router);
  return render(
    <ThemeProvider>
      <QueryClientProvider client={testQueryClient()}>
        <AuthProvider>
          <RouterProvider router={router} onError={reportRouterError} />
        </AuthProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

/** Renders a single element inside providers and a router (for components using Link). */
export function renderWithProviders(ui: ReactElement) {
  return renderRoute('/', [{ path: '/', element: ui }]);
}

/** Stubs fetch with a JSON response factory per URL. */
export function mockFetch(
  handler: (
    url: string,
    init?: RequestInit,
  ) => { status: number; body?: unknown; headers?: Record<string, string> },
) {
  const fn = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const { status, body, headers } = handler(url, init);
    return new Response(
      body === undefined ? null : typeof body === 'string' ? body : JSON.stringify(body),
      {
        status,
        headers: { 'content-type': 'application/json', ...headers },
      },
    );
  };
  return fn;
}
