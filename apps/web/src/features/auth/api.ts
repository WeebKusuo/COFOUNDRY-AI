import { useMutation } from '@tanstack/react-query';
import type {
  AcceptedData,
  EmailRequest,
  RegisterRequest,
  ResetPasswordRequest,
  TokenRequest,
  VerifiedData,
} from '@cofoundry/shared';
import { api } from '../../lib/api/client';

/**
 * Signed-out account actions. The "accepted" answers are identical whether or not an address
 * has an account, so screens never reveal which emails are registered.
 */

export function useRegister() {
  return useMutation({
    mutationFn: async (body: RegisterRequest) =>
      (await api.send<AcceptedData>('POST', '/auth/register', body)) as AcceptedData,
  });
}

export function useVerifyEmail() {
  return useMutation({
    mutationFn: async (body: TokenRequest) =>
      (await api.send<VerifiedData>('POST', '/auth/email/verify', body)) as VerifiedData,
  });
}

export function useResendVerification() {
  return useMutation({
    mutationFn: async (body: EmailRequest) =>
      (await api.send<AcceptedData>('POST', '/auth/email/resend', body)) as AcceptedData,
  });
}

export function useForgotPassword() {
  return useMutation({
    mutationFn: async (body: EmailRequest) =>
      (await api.send<AcceptedData>('POST', '/auth/password/forgot', body)) as AcceptedData,
  });
}

export function useResetPassword() {
  return useMutation({
    mutationFn: async (body: ResetPasswordRequest) => {
      await api.send('POST', '/auth/password/reset', body);
    },
  });
}
