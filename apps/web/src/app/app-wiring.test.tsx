import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import type { ClientErrorReport } from '@cofoundry/shared';
import type * as ReactRouter from 'react-router';
import { resetClientState } from '../lib/api/client';
import { resetErrorReporting } from '../lib/error-reporting';
import { installFakeApi } from '../test/fake-api';
import { App } from './App';
import { reportRouterError } from './ErrorBoundary';

// Records the props App passes to RouterProvider; the real provider still renders.
const seen = vi.hoisted(() => ({ onError: undefined as unknown }));
vi.mock('react-router', async (importOriginal) => {
  const actual = await importOriginal<typeof ReactRouter>();
  function RouterProvider(props: Parameters<typeof actual.RouterProvider>[0]) {
    seen.onError = props.onError;
    return <actual.RouterProvider {...props} />;
  }
  return { ...actual, RouterProvider };
});

beforeEach(() => {
  resetClientState();
  resetErrorReporting();
});

describe('App error-reporting wiring', () => {
  it('installs the window listeners and reports the route template on screen', async () => {
    const { state } = installFakeApi();
    window.history.replaceState(null, '', '/sign-in?next=%2Ffounder');
    render(<App />);
    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument();

    const error = new TypeError('x is undefined');
    window.dispatchEvent(new ErrorEvent('error', { message: error.message, error }));

    const reports = () =>
      state.calls
        .filter((c) => c.method === 'POST' && c.path === '/client-errors')
        .map((c) => c.body as ClientErrorReport);
    await waitFor(() => expect(reports()).toHaveLength(1));
    expect(reports()[0]).toMatchObject({
      kind: 'error',
      message: 'x is undefined',
      route: '/sign-in',
    });
    expect(JSON.stringify(reports()[0])).not.toContain('next=');
  });

  it('passes reportRouterError to RouterProvider so route crashes carry the component stack', () => {
    installFakeApi();
    window.history.replaceState(null, '', '/');
    render(<App />);
    expect(seen.onError).toBe(reportRouterError);
  });
});
