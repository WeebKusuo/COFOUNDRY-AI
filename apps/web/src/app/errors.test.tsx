import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { RouterProvider, createMemoryRouter, type RouteObject } from 'react-router';
import type { ClientErrorReport } from '@cofoundry/shared';
import { api, resetClientState } from '../lib/api/client';
import { resetErrorReporting, trackRouter } from '../lib/error-reporting';
import { AppErrorBoundary, RouteErrorPage, reportRouterError } from './ErrorBoundary';
import { routes } from './routes';

const REQUEST_ID = '5d1c9e3a-2b4f-4a6e-8c7d-1f2e3a4b5c6d';

function Boom(): never {
  throw new Error('Cannot read properties of undefined (reading "title")');
}

/** Stubs fetch: API calls answer with REQUEST_ID, error reports answer 204. */
function stubFetch() {
  const fetchSpy = vi.fn(async (url: RequestInfo | URL, _init?: RequestInit) =>
    String(url) === '/api/v1/client-errors'
      ? new Response(null, { status: 204 })
      : new Response(JSON.stringify({ data: {}, requestId: REQUEST_ID }), {
          status: 200,
          headers: { 'X-Request-Id': REQUEST_ID },
        }),
  );
  vi.stubGlobal('fetch', fetchSpy);
  const reports = () =>
    fetchSpy.mock.calls
      .filter(([url]) => String(url) === '/api/v1/client-errors')
      .map(([, init]) => JSON.parse(String(init?.body)) as ClientErrorReport);
  return { reports };
}

beforeEach(() => {
  resetClientState();
  resetErrorReporting();
  // React logs every caught render error; keep the test output readable.
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  vi.spyOn(console, 'warn').mockImplementation(() => undefined);
});

describe('root route errorElement', () => {
  it('is set on the app route table', () => {
    expect(routes).toHaveLength(1);
    expect(routes[0]?.path).toBeUndefined();
    expect(routes[0]?.errorElement).toEqual(<RouteErrorPage />);
  });

  it('shows the branded page with the last requestId and reports the route template', async () => {
    const { reports } = stubFetch();
    await api.get('/me');
    const table: RouteObject[] = [
      {
        errorElement: <RouteErrorPage />,
        children: [
          { path: '/founder', children: [{ path: 'briefs/:briefId', element: <Boom /> }] },
        ],
      },
    ];
    const router = createMemoryRouter(table, {
      initialEntries: ['/founder/briefs/65f0c0ffee0000000000000a?tab=draft'],
    });
    trackRouter(router);
    render(<RouterProvider router={router} onError={reportRouterError} />);

    const heading = await screen.findByRole('heading', { level: 1, name: 'Something went wrong' });
    expect(heading).toHaveFocus();
    expect(screen.queryByText(/Unexpected Application Error/)).not.toBeInTheDocument();
    expect(screen.getByText(REQUEST_ID)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload page' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to the home page' })).toHaveAttribute('href', '/');

    await waitFor(() => expect(reports()).toHaveLength(1));
    expect(reports()[0]).toMatchObject({
      kind: 'react',
      route: '/founder/briefs/:briefId',
      message: 'Cannot read properties of undefined (reading "title")',
      lastRequestId: REQUEST_ID,
    });
    expect(JSON.stringify(reports()[0])).not.toContain('65f0c0ffee');
    expect(JSON.stringify(reports()[0])).not.toContain('tab=draft');
    // Sent through RouterProvider onError, which has the React component stack; the
    // errorElement's own (stackless) report is dropped as a duplicate.
    expect(reports()[0]?.stack).toContain('Component stack:');
    expect(reports()[0]?.stack).toContain('Boom');
  });

  it('still reports a route crash once when the RouterProvider has no onError', async () => {
    const { reports } = stubFetch();
    const router = createMemoryRouter(
      [{ errorElement: <RouteErrorPage />, children: [{ path: '/', element: <Boom /> }] }],
      { initialEntries: ['/'] },
    );
    trackRouter(router);
    render(<RouterProvider router={router} />);
    await screen.findByRole('heading', { level: 1, name: 'Something went wrong' });
    await waitFor(() => expect(reports()).toHaveLength(1));
    expect(reports()[0]).toMatchObject({ kind: 'react', route: '/' });
    expect(reports()[0]?.stack ?? '').not.toContain('Component stack:');
  });

  it('reports a thrown route error response by status only', async () => {
    const { reports } = stubFetch();
    const router = createMemoryRouter(
      [{ errorElement: <RouteErrorPage />, children: [{ path: '/', element: <p>home</p> }] }],
      { initialEntries: ['/nowhere'] },
    );
    trackRouter(router);
    render(<RouterProvider router={router} onError={reportRouterError} />);
    await screen.findByRole('heading', { level: 1, name: 'Something went wrong' });
    await waitFor(() => expect(reports()).toHaveLength(1));
    expect(reports()[0]).toMatchObject({ kind: 'react', message: 'Route error response 404' });
    expect(reports()[0]).not.toHaveProperty('stack');
  });

  it('tells the user to reload when a lazily loaded chunk failed to download', async () => {
    const { reports } = stubFetch();
    function ChunkFail(): never {
      throw new TypeError('Failed to fetch dynamically imported module: /assets/Room-1.js');
    }
    const router = createMemoryRouter(
      [{ errorElement: <RouteErrorPage />, children: [{ path: '/', element: <ChunkFail /> }] }],
      { initialEntries: ['/'] },
    );
    trackRouter(router);
    render(<RouterProvider router={router} />);
    expect(
      await screen.findByRole('heading', { level: 1, name: 'This page couldn’t load' }),
    ).toBeInTheDocument();
    await waitFor(() => expect(reports()[0]?.kind).toBe('resource'));
  });
});

describe('AppErrorBoundary', () => {
  it('catches crashes outside the router and reports them with the component stack', async () => {
    const { reports } = stubFetch();
    await api.get('/me');
    render(
      <AppErrorBoundary>
        <Boom />
      </AppErrorBoundary>,
    );
    expect(
      screen.getByRole('heading', { level: 1, name: 'Something went wrong' }),
    ).toBeInTheDocument();
    expect(screen.getByText(REQUEST_ID)).toBeInTheDocument();
    await waitFor(() => expect(reports()).toHaveLength(1));
    expect(reports()[0]?.kind).toBe('react');
    expect(reports()[0]?.stack).toContain('Component stack:');
    expect(reports()[0]?.stack).toContain('Boom');
  });

  it('omits the reference line when no API response was seen yet', () => {
    stubFetch();
    render(
      <AppErrorBoundary>
        <Boom />
      </AppErrorBoundary>,
    );
    expect(screen.queryByText(/^Reference/)).not.toBeInTheDocument();
    expect(screen.queryByText(/share the reference/)).not.toBeInTheDocument();
  });
});
