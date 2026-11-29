import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  AuthSessionView,
  ChangePasswordRequest,
  DisableMfaRequest,
  LoginData,
  MfaCodeRequest,
  RecoveryCodesData,
  TotpEnableRequest,
  TotpSetupData,
} from '@cofoundry/shared';
import { api } from '../../lib/api/client';

/** Signed-in account security: password, two-step verification and sessions. */

export const accountKeys = {
  sessions: ['account', 'sessions'] as const,
};

export function useChangePassword() {
  return useMutation({
    mutationFn: async (body: ChangePasswordRequest) =>
      (await api.send<LoginData>('POST', '/auth/password/change', body)) as LoginData,
  });
}

export function useTotpSetup() {
  return useMutation({
    mutationFn: async () =>
      (await api.send<TotpSetupData>('POST', '/auth/mfa/totp/setup', {})) as TotpSetupData,
  });
}

export function useEnableTotp() {
  return useMutation({
    mutationFn: async (body: TotpEnableRequest) =>
      (
        (await api.send<RecoveryCodesData>(
          'POST',
          '/auth/mfa/totp/enable',
          body,
        )) as RecoveryCodesData
      ).recoveryCodes,
  });
}

export function useRegenerateRecoveryCodes() {
  return useMutation({
    mutationFn: async (body: MfaCodeRequest) =>
      (
        (await api.send<RecoveryCodesData>(
          'POST',
          '/auth/mfa/recovery-codes',
          body,
        )) as RecoveryCodesData
      ).recoveryCodes,
  });
}

/** Ends every session of the account (the server clears the cookie). */
export function useDisableTotp() {
  return useMutation({
    mutationFn: async (body: DisableMfaRequest) => {
      await api.send('POST', '/auth/mfa/totp/disable', body);
    },
  });
}

export function useSessions() {
  return useQuery({
    queryKey: accountKeys.sessions,
    queryFn: ({ signal }) => api.get<AuthSessionView[]>('/auth/sessions', { signal }),
  });
}

export function useRevokeSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (sessionId: string) => {
      await api.send('DELETE', `/auth/sessions/${encodeURIComponent(sessionId)}`);
    },
    onSettled: () => void qc.invalidateQueries({ queryKey: accountKeys.sessions }),
  });
}

export function useRevokeOtherSessions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await api.send('POST', '/auth/sessions/revoke-others', {});
    },
    onSettled: () => void qc.invalidateQueries({ queryKey: accountKeys.sessions }),
  });
}
