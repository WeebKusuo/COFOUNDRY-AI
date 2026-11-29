import { useQuery } from '@tanstack/react-query';
import type { HealthData } from '@cofoundry/shared';
import { BACKGROUND_ACTIVITY_HEADERS, api } from './client';

export const queryKeys = {
  health: ['health'] as const,
};

/**
 * Liveness of the API; polls gently so the status indicator recovers after a restart. Always a
 * background request: it must never keep an idle session alive.
 */
export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) =>
      api.get<HealthData>('/health', { signal, headers: { ...BACKGROUND_ACTIVITY_HEADERS } }),
    refetchInterval: 30_000,
    retry: false,
  });
}
