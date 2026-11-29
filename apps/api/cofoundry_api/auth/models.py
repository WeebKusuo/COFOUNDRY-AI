"""Identity records and wire types (port of apps/server/src/auth/models.ts + store.ts types).

Documents in ``users`` / ``sessions`` keep the Express server's shape. Fields added by the
migration are optional, so documents written before it read as "never set":

users:    totpSecretEnc, totpPendingSecretEnc, totpEnabledAt, totpLastStep,
          recoveryCodeHashes, passwordChangedAt, lastLoginAt,
          mfaFailures, mfaAlertedAt, mfaLockedAt (consecutive wrong second-factor codes at
          sign-in; owner alerted / authenticator sign-in locked), deviceTrackingSince (first
          sign-in that issued a device cookie: later sign-ins from other browsers are "new"),
          deviceEpoch (bumped by password reset/change, "sign out other devices" and MFA resets;
          device-cookie entries from an earlier epoch no longer count as the owner's browser)
sessions: mfaPendingUserId, mfaAttempts, mfaVerified, userAgent

``recoveryCodeHashes`` entries are ``hmac1:<keyId>:<hex>`` (HMAC-SHA256 under a sub-key of the
data key, message ``"<userId>:<code>"``) or, for codes issued before that, a bare SHA-256 hex
digest of the code (still accepted until the codes are regenerated).
"""

from __future__ import annotations

from typing import Literal

from ..core.models import ApiModel, ObjectIdStr, UtcDateTime, iso

UserRole = Literal["founder", "candidate", "moderator", "admin"]
USER_ROLES: tuple[UserRole, ...] = ("founder", "candidate", "moderator", "admin")
#: Roles a person may choose at sign-up. Moderator/admin are granted, never self-assigned.
SELF_SERVICE_ROLES: tuple[UserRole, ...] = ("founder", "candidate")
PRIVILEGED_ROLES: tuple[UserRole, ...] = ("moderator", "admin")

AccountStatus = Literal["active", "suspended", "deletion_pending", "deleted"]
AccountMode = Literal["demo", "pilot"]

CSRF_HEADER = "X-CSRF-Token"


class UserRecord(ApiModel):
    id: ObjectIdStr
    email_lower: str
    password_hash: str
    display_name: str
    roles: list[UserRole]
    cohort_id: str
    status: AccountStatus
    account_mode: AccountMode
    auth_version: int
    email_verified_at: UtcDateTime | None = None
    seed_key: str | None = None
    created_at: UtcDateTime | None = None
    updated_at: UtcDateTime | None = None
    # --- added with the migration ---
    totp_secret_enc: str | None = None
    totp_pending_secret_enc: str | None = None
    totp_enabled_at: UtcDateTime | None = None
    totp_last_step: int = 0
    recovery_code_hashes: list[str] = []
    password_changed_at: UtcDateTime | None = None
    last_login_at: UtcDateTime | None = None
    mfa_failures: int = 0
    mfa_alerted_at: UtcDateTime | None = None
    mfa_locked_at: UtcDateTime | None = None
    device_tracking_since: UtcDateTime | None = None
    device_epoch: int = 0

    @property
    def mfa_enabled(self) -> bool:
        return self.totp_enabled_at is not None and self.totp_secret_enc is not None

    def has_role(self, *roles: str) -> bool:
        return any(r in self.roles for r in roles)


class SessionRecord(ApiModel):
    id: ObjectIdStr
    token_hash: str
    user_id: ObjectIdStr | None
    csrf_token_hash: str
    auth_version: int
    created_at: UtcDateTime
    last_seen_at: UtcDateTime
    expires_at: UtcDateTime
    updated_at: UtcDateTime | None = None
    mfa_pending_user_id: ObjectIdStr | None = None
    mfa_attempts: int = 0
    mfa_verified: bool = False
    user_agent: str | None = None


class SessionUser(ApiModel):
    """The signed-in user's own identity. Never includes hashes, sessions or other users."""

    id: str
    email: str
    display_name: str
    roles: list[UserRole]
    account_mode: AccountMode
    email_verified_at: str | None
    mfa_enabled: bool


def to_session_user(user: UserRecord) -> SessionUser:
    return SessionUser(
        id=user.id,
        email=user.email_lower,
        display_name=user.display_name,
        roles=list(user.roles),
        account_mode=user.account_mode,
        email_verified_at=iso(user.email_verified_at),
        mfa_enabled=user.mfa_enabled,
    )


class ResolvedSession(ApiModel):
    session: SessionRecord
    user: UserRecord | None
