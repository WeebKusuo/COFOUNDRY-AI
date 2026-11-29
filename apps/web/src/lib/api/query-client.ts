import { QueryClient } from '@tanstack/react-query';
import { ApiError } from './client';

/** Longest wait honoured from a Retry-After header before a background poll tries again. */
const MAX_RETRY_AFTER_MS = 300_000;

/**
 * Retry policy for queries (also used by the session check in lib/auth.tsx). Client-side errors
 * (4xx) are not retried blindly. A 429 on a screen the user opened is shown with its wait time
 * instead of being retried, which would only spend more of the per-account budget; a background
 * poll (X-CoFoundry-Activity: background) waits out Retry-After and then resumes.
 */
export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (failureCount >= 2) return false;
  if (!(error instanceof ApiError)) return true;
  if (error.status === 429) return error.background;
  return error.isRetryable;
}

/** Retry-After for a rate-limited request, otherwise TanStack Query's exponential default. */
export function queryRetryDelay(failureCount: number, error: unknown): number {
  if (error instanceof ApiError && error.status === 429 && error.retryAfterSeconds) {
    return Math.min(error.retryAfterSeconds * 1000, MAX_RETRY_AFTER_MS);
  }
  return Math.min(1000 * 2 ** failureCount, 30_000);
}

/**
 * Server state lives in TanStack Query. The server stays authoritative and screens offer an
 * explicit retry instead of retrying client errors.
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        retry: shouldRetryQuery,
        retryDelay: queryRetryDelay,
      },
      mutations: { retry: false },
    },
  });
}
