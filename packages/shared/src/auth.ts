import type { SelfServiceRole, UserRole } from './constants.js';

/**
 * Identity contracts (Sections 14, 18, 22). Seeded demo accounts still exist; with the FastAPI
 * backend people can also sign up (founder or contributor), verify their email address, reset a
 * forgotten password, change it, turn on two-step verification (TOTP + recovery codes) and review
 * or end their active sessions. Moderator and admin roles are granted, never chosen.
 */

export const ACCOUNT_STATUSES = ['active', 'suspended', 'deletion_pending', 'deleted'] as const;
export type AccountStatus = (typeof ACCOUNT_STATUSES)[number];

export const ACCOUNT_MODES = ['demo', 'pilot'] as const;
export type AccountMode = (typeof ACCOUNT_MODES)[number];

/** Section 22: passwords are 12-128 characters. */
export const PASSWORD_LIMITS = { min: 12, max: 128 } as const;

export const CSRF_HEADER = 'X-CSRF-Token' as const;

/** The signed-in user's own identity. Never includes hashes, sessions or other users. */
export interface SessionUser {
  id: string;
  email: string;
  displayName: string;
  roles: UserRole[];
  accountMode: AccountMode;
  /** Always null for seeded demo accounts — they are labelled "demo account", never verified. */
  emailVerifiedAt: string | null;
  /** Two-step verification (authenticator app) is on for this account. */
  mfaEnabled: boolean;
}

/** GET /auth/csrf */
export interface CsrfData {
  csrfToken: string;
}

/** POST /auth/login request body. */
export interface LoginRequest {
  email: string;
  password: string;
}

/**
 * POST /auth/login and POST /auth/login/mfa response data. With `mfaRequired: true` the user is
 * null and the client sends the second factor to POST /auth/login/mfa. The session rotates on
 * every step, so the client must call GET /auth/csrf again afterwards.
 */
export interface LoginData {
  user: SessionUser | null;
  mfaRequired: boolean;
}

/** POST /auth/login/mfa: exactly one of `code` (6 digits) or `recoveryCode`. */
export type MfaLoginRequest = { code: string } | { recoveryCode: string };

/** POST /auth/register. Always answers 202 "accepted", whether or not the address exists. */
export interface RegisterRequest {
  email: string;
  password: string;
  displayName: string;
  role: SelfServiceRole;
  acceptTerms: true;
}

/** 202 answer of register, resend-verification and forgot-password (identical for every address). */
export interface AcceptedData {
  status: 'accepted';
  message: string;
}

/** POST /auth/email/verify, POST /auth/password/reset: single-use token from the emailed link. */
export interface TokenRequest {
  token: string;
}

export interface VerifiedData {
  verified: boolean;
}

/** POST /auth/email/resend, POST /auth/password/forgot. */
export interface EmailRequest {
  email: string;
}

/** POST /auth/password/reset (204; every session of the account ends). */
export interface ResetPasswordRequest {
  token: string;
  newPassword: string;
}

/** POST /auth/password/change: answers LoginData; the session rotates, other devices sign out. */
export interface ChangePasswordRequest {
  currentPassword: string;
  newPassword: string;
}

/** POST /auth/mfa/totp/setup. */
export interface TotpSetupData {
  /** Base32 secret for manual entry. */
  secret: string;
  otpauthUri: string;
  /** QR code of otpauthUri as a data:image/svg+xml URI. */
  qrSvgDataUri: string;
}

/** POST /auth/mfa/recovery-codes: a 6-digit authenticator code. */
export interface MfaCodeRequest {
  code: string;
}

/** POST /auth/mfa/totp/enable: the first authenticator code plus the current password. */
export interface TotpEnableRequest {
  code: string;
  password: string;
}

/** Ten single-use recovery codes, shown once. */
export interface RecoveryCodesData {
  recoveryCodes: string[];
}

/** POST /auth/mfa/totp/disable (204; every session of the account ends). */
export interface DisableMfaRequest {
  password: string;
  code: string;
}

/** GET /auth/sessions item. */
export interface AuthSessionView {
  id: string;
  createdAt: string;
  lastSeenAt: string;
  expiresAt: string;
  /** The session making this request. */
  current: boolean;
  userAgent: string | null;
  mfaVerified: boolean;
}

/** Recovery codes are 10 letters/digits shown as xxxxx-xxxxx; authenticator codes are 6 digits. */
export const MFA_LIMITS = { codeLength: 6, recoveryMin: 8, recoveryMax: 20 } as const;

/**
 * GET /me. Profile summaries are filled once profiles exist (Phase 3); until then the list is
 * empty rather than invented.
 */
export interface MeData {
  user: SessionUser;
  profileSummaries: Array<{ role: UserRole; revision: number; complete: boolean }>;
}

/** Normalised account key used for lookup and per-account rate limiting. */
export function normalizeEmail(email: string): string {
  return email.normalize('NFKC').trim().toLowerCase();
}
