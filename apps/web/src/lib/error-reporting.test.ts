import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CLIENT_ERROR_LIMITS, type ClientErrorReport } from '@cofoundry/shared';
import { api, resetClientState } from './api/client';
import {
  BUILD_ID,
  buildReport,
  currentRouteTemplate,
  installErrorReporting,
  reportClientError,
  reportReactError,
  resetErrorReporting,
  routeTemplate,
  trackRouter,
} from './error-reporting';

const UUID = '0b6f2a4e-6c1d-4f0e-9a51-7d1f3c2b9e10';

/** fetch stub answering 204 to client-error reports; returns the parsed reports. */
function stubReports(status = 204, headers: Record<string, string> = {}) {
  const fetchSpy = vi.fn(
    async (_url: RequestInfo | URL, _init?: RequestInit) =>
      new Response(status === 204 ? null : '{}', { status, headers }),
  );
  vi.stubGlobal('fetch', fetchSpy);
  const reports = () =>
    fetchSpy.mock.calls
      .filter(([url]) => url === '/api/v1/client-errors')
      .map(([, init]) => JSON.parse(String(init?.body)) as ClientErrorReport);
  return { fetchSpy, reports };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  resetErrorReporting();
  resetClientState();
});

describe('route templates', () => {
  it('joins the matched route paths into a template', () => {
    expect(
      routeTemplate([
        { route: {} },
        { route: { path: '/founder' } },
        { route: { path: 'briefs/:briefId' } },
      ]),
    ).toBe('/founder/briefs/:briefId');
    expect(routeTemplate([{ route: {} }, { route: {} }])).toBe('/');
    expect(routeTemplate([{ route: {} }, { route: { path: '*' } }])).toBe('/*');
  });

  it('follows a router as it navigates', () => {
    let listener: ((s: { matches: { route: { path?: string } }[] }) => void) | undefined;
    const unsubscribe = vi.fn();
    trackRouter({
      state: { matches: [{ route: { path: '/sign-in' } }] },
      subscribe: (fn) => {
        listener = fn;
        return unsubscribe;
      },
    });
    expect(currentRouteTemplate()).toBe('/sign-in');
    listener?.({ matches: [{ route: { path: '/candidate' } }, { route: { path: 'offers/:id' } }] });
    expect(currentRouteTemplate()).toBe('/candidate/offers/:id');
  });
});

describe('report payload', () => {
  it('sends JSON with keepalive and same-origin credentials, without a CSRF token', async () => {
    const { fetchSpy, reports } = stubReports();
    reportClientError({ kind: 'error', message: 'boom', stack: 'Error: boom\n at x' });
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/v1/client-errors');
    expect(init).toMatchObject({ method: 'POST', keepalive: true, credentials: 'same-origin' });
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
    expect(reports()[0]).toMatchObject({ kind: 'error', message: 'boom', route: '(unknown)' });
    await flush();
  });

  it('only sends fields the server accepts, with the build id and a UUID lastRequestId', async () => {
    vi.stubGlobal(
      'fetch',
      async () =>
        new Response(JSON.stringify({ data: {}, requestId: UUID }), {
          status: 200,
          headers: { 'X-Request-Id': UUID },
        }),
    );
    await api.get('/me');
    const report = buildReport({ kind: 'react', message: 'x', route: '/founder' });
    expect(
      Object.keys(report).every((k) =>
        ['kind', 'message', 'route', 'stack', 'buildId', 'lastRequestId'].includes(k),
      ),
    ).toBe(true);
    expect(report.lastRequestId).toBe(UUID);
    expect(report.buildId).toBe(BUILD_ID);
    // Defined by vite.config.ts (`define`), which the test config inherits.
    expect(BUILD_ID).toMatch(/^[A-Za-z0-9._:+-]{1,64}$/);
  });

  it('leaves out a requestId that is not a UUID (the server would refuse the report)', async () => {
    vi.stubGlobal(
      'fetch',
      async () => new Response(JSON.stringify({ data: {}, requestId: 'req' }), { status: 200 }),
    );
    await api.get('/me');
    expect(buildReport({ kind: 'error', message: 'x' })).not.toHaveProperty('lastRequestId');
  });

  it('clips message, stack and route to the server limits without splitting a character', () => {
    const report = buildReport({
      kind: 'error',
      message: `${'m'.repeat(499)}😀tail`,
      stack: 's'.repeat(5000),
      route: `/${'r'.repeat(300)}`,
    });
    expect(report.message).toBe('m'.repeat(499));
    expect(report.stack).toHaveLength(CLIENT_ERROR_LIMITS.stackMax);
    expect(report.route).toHaveLength(CLIENT_ERROR_LIMITS.routeMax);
  });

  it('drops query strings and fragments from URLs in the message and stack', () => {
    const report = buildReport({
      kind: 'error',
      message: 'Failed at https://app.test/founder/briefs?token=abc#frag',
      stack: 'at f (http://localhost:5173/src/a.tsx?t=1700:12:3)',
    });
    expect(report.message).toBe('Failed at https://app.test/founder/briefs');
    expect(report.stack).toBe('at f (http://localhost:5173/src/a.tsx:12:3)');
  });

  it('handles very long messages and stacks quickly', () => {
    const started = performance.now();
    const report = buildReport({
      kind: 'error',
      message: 'http://a.'.repeat(100_000),
      stack: 'a.b'.repeat(100_000),
    });
    expect(performance.now() - started).toBeLessThan(500);
    expect(report.message.length).toBeLessThanOrEqual(500);
    expect(report.stack?.length).toBeLessThanOrEqual(4000);
  });

  it('shortens the stack until the body fits the 8 KiB cap', () => {
    const { fetchSpy } = stubReports();
    reportClientError({ kind: 'error', message: 'big', stack: '\u0001'.repeat(4000) });
    const body = String((fetchSpy.mock.calls[0] as [string, RequestInit])[1].body);
    expect(new TextEncoder().encode(body).length).toBeLessThanOrEqual(8192);
    expect((JSON.parse(body) as ClientErrorReport).stack?.length).toBeGreaterThan(0);
  });
});

describe('deduplication and throttling', () => {
  it('reports the same error once and at most five per minute', () => {
    const { reports } = stubReports();
    for (let i = 0; i < 3; i++) reportClientError({ kind: 'error', message: 'same' });
    expect(reports()).toHaveLength(1);
    for (let i = 0; i < 10; i++) reportClientError({ kind: 'error', message: `distinct ${i}` });
    expect(reports()).toHaveLength(5);
  });

  it('pauses after a 429 until Retry-After has passed', async () => {
    const { reports } = stubReports(429, { 'Retry-After': '30' });
    const start = Date.now();
    const now = vi.spyOn(Date, 'now').mockReturnValue(start);
    reportClientError({ kind: 'error', message: 'first' });
    await flush();
    now.mockReturnValue(start + 29_000);
    reportClientError({ kind: 'error', message: 'second' });
    expect(reports().map((r) => r.message)).toEqual(['first']);
    now.mockReturnValue(start + 31_000);
    reportClientError({ kind: 'error', message: 'third' });
    expect(reports().map((r) => r.message)).toEqual(['first', 'third']);
    await flush();
  });

  it('ignores other 4xx answers: no pause and no retry', async () => {
    const { reports } = stubReports(422);
    reportClientError({ kind: 'error', message: 'first' });
    await flush();
    reportClientError({ kind: 'error', message: 'second' });
    await flush();
    reportClientError({ kind: 'error', message: 'first' });
    await flush();
    expect(reports().map((r) => r.message)).toEqual(['first', 'second']);
  });

  it('falls back to sendBeacon with an application/json Blob when fetch is missing', async () => {
    vi.stubGlobal('fetch', undefined);
    const beacon = vi.fn((_url: string, _data?: BodyInit | null) => true);
    Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: beacon });
    try {
      reportClientError({ kind: 'error', message: 'unloading' });
      expect(beacon).toHaveBeenCalledTimes(1);
      const [url, data] = beacon.mock.calls[0] as [string, Blob];
      expect(url).toBe('/api/v1/client-errors');
      expect(data).toBeInstanceOf(Blob);
      expect(data.type).toBe('application/json');
      const text = await new Promise<string>((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.readAsText(data);
      });
      expect(JSON.parse(text)).toMatchObject({ kind: 'error', message: 'unloading' });
    } finally {
      Reflect.deleteProperty(navigator, 'sendBeacon');
    }
  });

  it('never throws when sending fails', async () => {
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('Failed to fetch');
    });
    expect(() => reportClientError({ kind: 'error', message: 'offline' })).not.toThrow();
    await flush();
  });

  it('ignores opaque cross-origin "Script error." and ResizeObserver noise', () => {
    const { reports } = stubReports();
    reportClientError({ kind: 'error', message: 'Script error.' });
    reportClientError({ kind: 'error', message: 'ResizeObserver loop limit exceeded' });
    expect(reports()).toHaveLength(0);
  });
});

describe('window listeners', () => {
  let uninstall: () => void = () => undefined;
  afterEach(() => uninstall());

  it('reports uncaught errors as kind "error"', () => {
    const { reports } = stubReports();
    uninstall = installErrorReporting();
    const error = new TypeError('x is undefined');
    window.dispatchEvent(new ErrorEvent('error', { message: error.message, error }));
    expect(reports()[0]).toMatchObject({ kind: 'error', message: 'x is undefined' });
    expect(reports()[0]?.stack).toContain('TypeError');
  });

  it('reports failed script and stylesheet loads as kind "resource" (capture phase)', () => {
    const { reports } = stubReports();
    uninstall = installErrorReporting();
    const script = document.createElement('script');
    script.src = '/assets/editor-abc123.js?v=2';
    document.head.append(script);
    script.dispatchEvent(new Event('error'));
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = 'https://cdn.example.test/x.css?sig=secret';
    document.head.append(link);
    link.dispatchEvent(new Event('error'));
    const img = document.createElement('img');
    img.src = '/avatar.png';
    document.body.append(img);
    img.dispatchEvent(new Event('error'));
    expect(reports()).toEqual([
      expect.objectContaining({
        kind: 'resource',
        message: 'Failed to load script /assets/editor-abc123.js',
      }),
      expect.objectContaining({
        kind: 'resource',
        message: 'Failed to load stylesheet https://cdn.example.test/x.css',
      }),
    ]);
    script.remove();
    link.remove();
    img.remove();
  });

  it('reports unhandled rejections, but not aborted requests or API errors', async () => {
    const { reports } = stubReports();
    uninstall = installErrorReporting();
    const reject = (reason: unknown) => {
      const event = new Event('unhandledrejection');
      Object.defineProperty(event, 'reason', { value: reason });
      window.dispatchEvent(event);
    };
    reject(new DOMException('aborted', 'AbortError'));
    const { ApiError } = await import('./api/client');
    reject(new ApiError({ status: 409, code: 'INVALID_STATE', message: 'no' }));
    reject(new RangeError('bad range'));
    reject({ email: 'someone@example.test' });
    expect(reports().map((r) => [r.kind, r.message])).toEqual([
      ['unhandledrejection', 'Unhandled rejection: RangeError: bad range'],
      ['unhandledrejection', 'Unhandled rejection: Non-error value thrown (object)'],
    ]);
  });

  it('classifies a failed lazy chunk as kind "resource"', () => {
    const { reports } = stubReports();
    reportReactError(
      new TypeError('Failed to fetch dynamically imported module: /assets/CodingRound-1.js'),
    );
    expect(reports()[0]?.kind).toBe('resource');
  });

  it('is idempotent', () => {
    const { reports } = stubReports();
    uninstall = installErrorReporting();
    expect(installErrorReporting()).toBe(uninstall);
    window.dispatchEvent(new ErrorEvent('error', { message: 'once', error: new Error('once') }));
    expect(reports()).toHaveLength(1);
  });
});
