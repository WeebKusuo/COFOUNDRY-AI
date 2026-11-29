import { describe, expect, it, vi } from 'vitest';
import { ApiError, api, pollHeaders, resetClientState } from './client';
import { createQueryClient, queryRetryDelay, shouldRetryQuery } from './query-client';
import { mockFetch } from '../../test/render';

const rateLimited = (background: boolean, retryAfterSeconds?: number) =>
  new ApiError({
    status: 429,
    code: 'RATE_LIMITED',
    message: 'Too many requests.',
    background,
    retryAfterSeconds,
  });

describe('query retry policy', () => {
  it('waits out a 429 only for background polls; user-opened screens show it instead', () => {
    expect(shouldRetryQuery(0, rateLimited(true, 5))).toBe(true);
    expect(shouldRetryQuery(0, rateLimited(false, 5))).toBe(false);
    expect(shouldRetryQuery(2, rateLimited(true, 5))).toBe(false);
  });

  it('retries server and network failures, never other client errors', () => {
    const err = (status: number, code: ApiError['code']) =>
      new ApiError({ status, code, message: 'x' });
    expect(shouldRetryQuery(0, err(503, 'SERVICE_UNAVAILABLE'))).toBe(true);
    expect(shouldRetryQuery(1, err(0, 'NETWORK_ERROR'))).toBe(true);
    expect(shouldRetryQuery(0, err(404, 'NOT_FOUND'))).toBe(false);
    expect(shouldRetryQuery(0, new TypeError('boom'))).toBe(true);
  });

  it('delays by Retry-After (capped at five minutes), otherwise exponentially', () => {
    expect(queryRetryDelay(0, rateLimited(true, 17))).toBe(17_000);
    expect(queryRetryDelay(0, rateLimited(true, 3600))).toBe(300_000);
    expect(queryRetryDelay(0, new Error('x'))).toBe(1_000);
    expect(queryRetryDelay(1, new Error('x'))).toBe(2_000);
    expect(queryRetryDelay(10, new Error('x'))).toBe(30_000);
  });

  it('a background poll answered 429 resumes after Retry-After and keeps its data', async () => {
    resetClientState();
    let calls = 0;
    const fetchSpy = vi.fn(
      mockFetch(() => {
        calls += 1;
        return calls === 1
          ? {
              status: 429,
              headers: { 'Retry-After': '1' },
              body: { error: { code: 'RATE_LIMITED', message: 'slow down' }, requestId: 'r' },
            }
          : { status: 200, body: { data: { n: calls }, requestId: 'r' } };
      }),
    );
    vi.stubGlobal('fetch', fetchSpy);
    const client = createQueryClient();
    const queryKey = ['poll-test'];
    client.setQueryData(queryKey, { n: 0 });
    const result = await client.fetchQuery({
      queryKey,
      staleTime: 0,
      queryFn: (ctx) => api.get<{ n: number }>('/poll', { headers: pollHeaders(ctx) }),
    });
    expect(result).toEqual({ n: 2 });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    const headers = (fetchSpy.mock.calls[0]?.[1] as RequestInit).headers as Record<string, string>;
    expect(headers['X-CoFoundry-Activity']).toBe('background');
  });
});
