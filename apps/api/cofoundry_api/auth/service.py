"""Sessions, sign-in, sign-up, recovery and MFA.

Session rules (unchanged from apps/server/src/auth/service.ts):
 - random opaque 32-byte token in the cookie, only its SHA-256 stored;
 - absolute lifetime SESSION_TTL_SECONDS (max 8 h), idle expiry 30 min checked on every request;
 - anonymous CSRF bootstrap sessions last 15 min;
 - sign-in rotates the session and the CSRF token (no session fixation);
 - a session is valid only while the account is active and its authVersion still matches, so
   bumping authVersion (password change/reset, MFA enable/disable, role change, suspension,
   "sign out everywhere") revokes every session at once;
 - re-authentication inside a session (password change, TOTP enrolment) rotates the token but
   never extends the absolute lifetime, and with TOTP on a password change needs a session that
   proved the second factor.

Added with the migration:
 - self-service sign-up (founder or contributor) with email verification;
 - password reset by single-use email link;
 - TOTP (RFC 6238, Google Authenticator compatible) with one-time recovery codes: sign-in
   with TOTP enabled first yields a 5-minute *pending* session (not signed in) that allows only
   POST /auth/login/mfa; 5 wrong codes end it; a time step can be used once (no replay);
 - session listing and per-device revocation.

Added by the security audit:
 - shared demo accounts refuse password changes/resets and two-step verification changes, and
   cannot hold a second factor at all: one enrolled before that rule is cleared at the next
   sign-in with the shared password (``auth.demo_mfa_cleared``);
 - consecutive wrong second-factor codes are counted on the user (they survive new pending
   sign-ins and restarts): at MFA_FAILURE_ALERT_THRESHOLD the owner is emailed that someone
   appears to know the password, at MFA_FAILURE_LOCK_THRESHOLD authenticator codes stop working
   at sign-in until a recovery code is used or the password is reset;
 - recovery codes are stored as HMAC-SHA256 under a sub-key of the data key (legacy unsalted
   SHA-256 digests keep working until the codes are regenerated);
 - TOTP seeds sealed with a previous data key still open and are re-sealed with the primary
   key on use; a seed no configured key opens answers a clear error, never a 500;
 - device cookies (see ``device.py``) and "new sign-in" notices (every new-device sign-in is
   audited; the route throttles the emails).

Uniform failure paths everywhere: responses never reveal whether an email has an account.
"""

from __future__ import annotations

import ipaddress
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import pyotp
import segno

from ..config import Settings
from ..core.audit import AuditLog
from ..core.crypto import (
    KeyedHasher,
    PasswordPolicyError,
    SecretBox,
    SecretBoxError,
    assert_password_policy,
    burn_password_check,
    constant_time_equals,
    hash_password,
    needs_rehash,
    random_token,
    sha256,
    verify_password,
)
from ..core.email import EmailSender, OutgoingEmail
from ..core.errors import AppError
from ..core.logs import get_logger
from ..core.models import iso, new_id, utcnow
from .device import DeviceCookies, describe_user_agent
from .models import ResolvedSession, SessionRecord, UserRecord
from .store import EmailTaken, IdentityStore
from .tokens import EmailTokenStore

log = get_logger("auth")

IDLE_SECONDS = 1_800
ANONYMOUS_SECONDS = 900
MFA_PENDING_SECONDS = 300
MFA_MAX_ATTEMPTS = 5
TOUCH_INTERVAL_SECONDS = 30
TOTP_ISSUER = "CoFoundry AI"
RECOVERY_CODE_COUNT = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
DEMO_LOCKED_MESSAGE = "Demo accounts are shared and cannot be changed."
#: A correct-password sign-in to an unverified account re-sends the verification link at most
#: this often (and only within the per-address email caps): no mail bombing through sign-in.
VERIFY_RESEND_ON_SIGN_IN_SECONDS = 900
MFA_CODES_LOCKED_MESSAGE = (
    "Sign-in with authenticator codes is paused after too many wrong codes. Use one of your "
    "recovery codes, or reset your password to turn codes back on."
)
MFA_CODES_UNAVAILABLE_MESSAGE = (
    "Authenticator codes can't be checked for your account right now. Sign in with one of "
    "your recovery codes instead, or contact support if that does not work."
)
_ASK_SUPPORT_MESSAGE = (
    "Authenticator codes can't be checked for your account right now. Contact support to "
    "reset two-step verification."
)


def _safe_ip(ip: str | None) -> str | None:
    """A client address fit for an email: a parsed IP literal, never arbitrary header text."""
    try:
        return str(ipaddress.ip_address((ip or "").strip()))
    except ValueError:
        return None


class MfaCodesUnavailable(AppError):
    """The stored TOTP seed opens with none of the configured data keys (a key was lost, or
    rotated without listing the old one in DATA_ENCRYPTION_KEYS_PREVIOUS). Not the user's
    fault: answered with a clear message instead of a 500, and never counted as a wrong code."""

    def __init__(self, field: str = "body.code", message: str = MFA_CODES_UNAVAILABLE_MESSAGE):
        super().__init__("VALIDATION_FAILED", message, field_errors={field: [message]})


def refuse_demo_account(user: UserRecord) -> None:
    """Seeded demo identities are shared by everyone at a demo: one participant must not be
    able to change the shared password or enrol their own second factor and lock the others out
    (on the demo moderator that would also capture moderator access)."""
    if user.account_mode == "demo":
        log.info("demo account change refused", event="auth.demo_change_refused")
        raise AppError("FORBIDDEN", DEMO_LOCKED_MESSAGE)


def normalize_email(email: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKC", email).strip().lower()


def _normalize_recovery(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def _new_recovery_codes() -> list[str]:
    out = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


@dataclass
class IssuedSession:
    token: str
    session: SessionRecord
    max_age_seconds: int


@dataclass
class LoginOutcome:
    kind: Literal["signed_in", "mfa_required"]
    issued: IssuedSession
    user: UserRecord


class AuthService:
    def __init__(
        self,
        store: IdentityStore,
        tokens: EmailTokenStore,
        email: EmailSender,
        audit: AuditLog,
        settings: Settings,
        *,
        now=utcnow,
        wall_clock=time.time,
        idle_seconds: int = IDLE_SECONDS,
        anonymous_seconds: int = ANONYMOUS_SECONDS,
        touch_interval_seconds: int = TOUCH_INTERVAL_SECONDS,
    ):
        self.store = store
        self.tokens = tokens
        self.email = email
        self.audit = audit
        self.settings = settings
        self.session_ttl_seconds = min(settings.session_ttl_seconds, 28_800)
        self.idle_seconds = idle_seconds
        self.anonymous_seconds = anonymous_seconds
        self.touch_interval = timedelta(seconds=touch_interval_seconds)
        self._now = now
        self._wall = wall_clock
        keys = (settings.data_encryption_key, settings.data_encryption_keys_previous)
        # Seals with DATA_ENCRYPTION_KEY, opens with it or any DATA_ENCRYPTION_KEYS_PREVIOUS key.
        self._box = SecretBox(*keys)
        self._recovery = KeyedHasher("recovery-codes/v1", *keys)
        # Primary key only: a leaked previous key must not mint trusted device cookies.
        self.devices = DeviceCookies(settings.data_encryption_key, secure=settings.is_production)
        self.mfa_alert_threshold = settings.mfa_failure_alert_threshold
        self.mfa_lock_threshold = settings.mfa_failure_lock_threshold

    # ------------------------------------------------------------------ sessions
    async def resolve(self, token: str | None, *, touch: bool = True) -> ResolvedSession | None:
        """The live session for a cookie token, or None (expired/idle/stale sessions are deleted).

        ``touch=False`` (background polling, ``X-CoFoundry-Activity: background``) validates the
        session without extending its 30-minute idle window, so an open but unattended tab still
        signs out on time."""
        if not token or len(token) > 128:
            return None
        session = await self.store.find_session_by_token_hash(sha256(token))
        if session is None:
            return None
        now = self._now()
        if session.expires_at <= now:
            await self.store.delete_session(session.id)
            return None
        if session.user_id is None:
            return ResolvedSession(session=session, user=None)
        if self._idle(session, now):
            await self.store.delete_session(session.id)
            return None
        user = await self.store.find_user_by_id(session.user_id)
        if not self.is_live(session, user, now):
            await self.store.delete_session(session.id)
            return None
        assert user is not None
        if touch and now - session.last_seen_at >= self.touch_interval:
            await self.store.touch_session(session.id, now)
            session.last_seen_at = now
        return ResolvedSession(session=session, user=user)

    def _idle(self, session: SessionRecord, now: datetime) -> bool:
        return (now - session.last_seen_at).total_seconds() > self.idle_seconds

    def is_live(self, session: SessionRecord, user: UserRecord | None, now: datetime) -> bool:
        """The single rule for "this signed-in session still works", shared by ``resolve`` and
        the session list (which must not show devices that already ended from inactivity):
        within the absolute lifetime, not idle, account active and authVersion current."""
        return (
            session.user_id is not None
            and session.expires_at > now
            and not self._idle(session, now)
            and user is not None
            and user.id == session.user_id
            and user.status == "active"
            and user.auth_version == session.auth_version
        )

    async def _new_session(
        self,
        *,
        user_id: str | None,
        auth_version: int,
        seconds: int,
        user_agent: str | None,
        mfa_pending_user_id: str | None = None,
        mfa_verified: bool = False,
        not_after: datetime | None = None,
    ) -> IssuedSession:
        """``not_after`` caps the absolute expiry: a re-authentication inside a session rotates
        the token but never extends the session's lifetime."""
        now = self._now()
        expires_at = now + timedelta(seconds=seconds)
        if not_after is not None and not_after < expires_at:
            expires_at = not_after
            seconds = max(1, int((expires_at - now).total_seconds()))
        token = random_token()
        session = SessionRecord(
            id=new_id(),
            token_hash=sha256(token),
            user_id=user_id,
            csrf_token_hash=sha256(random_token()),
            auth_version=auth_version,
            created_at=now,
            last_seen_at=now,
            expires_at=expires_at,
            updated_at=now,
            mfa_pending_user_id=mfa_pending_user_id,
            mfa_attempts=0,
            mfa_verified=mfa_verified,
            user_agent=(user_agent or "")[:200] or None,
        )
        await self.store.create_session(session)
        return IssuedSession(token=token, session=session, max_age_seconds=seconds)

    async def create_anonymous_session(self, user_agent: str | None = None) -> IssuedSession:
        return await self._new_session(
            user_id=None, auth_version=0, seconds=self.anonymous_seconds, user_agent=user_agent
        )

    async def issue_csrf_token(self, session: SessionRecord) -> str | None:
        token = random_token()
        ok = await self.store.set_session_csrf(session.id, sha256(token))
        return token if ok else None

    async def _sign_in(self, current: SessionRecord | None, user: UserRecord,
                       user_agent: str | None, *, mfa_verified: bool,
                       not_after: datetime | None = None) -> IssuedSession:
        issued = await self._new_session(
            user_id=user.id,
            auth_version=user.auth_version,
            seconds=self.session_ttl_seconds,
            user_agent=user_agent,
            mfa_verified=mfa_verified,
            not_after=not_after,
        )
        if current is not None:
            await self.store.delete_session(current.id)
        await self.store.record_login(user.id, self._now())
        return issued

    async def login(
        self, current: SessionRecord | None, email: str, password: str, user_agent: str | None,
        *, email_budget: Callable[[], bool] | None = None,
    ) -> LoginOutcome | None:
        """None on any credential failure (uniform answer, constant-ish time).

        ``email_budget`` is the route's per-address mail cap; it is consulted only when this
        sign-in would re-send a verification link."""
        user = await self.store.find_user_by_email(normalize_email(email))
        if user is None:
            await burn_password_check(password)
            return None
        if not await verify_password(user.password_hash, password) or user.status != "active":
            return None
        if user.account_mode == "demo" and (
            user.totp_secret_enc or user.totp_pending_secret_enc or user.totp_enabled_at
            or user.recovery_code_hashes
        ):
            user = await self._clear_demo_mfa(user)
        if needs_rehash(user.password_hash):
            try:
                await self.store.rehash_password(user.id, user.password_hash,
                                                 await hash_password(password))
            except PasswordPolicyError:
                pass  # provisioned outside the current policy; keep the old hash
        if (
            self.settings.require_email_verification
            and user.account_mode == "pilot"
            and user.email_verified_at is None
        ):
            # Same answer as a wrong password: otherwise "register with my own password, then
            # sign in" would reveal whether the address already had an account (an existing
            # account answers 401, a fresh unverified one would answer differently). The owner
            # gets a fresh verification link by email instead — at most one per 15 minutes and
            # within the per-address caps, so repeated sign-ins cannot bomb the inbox of
            # someone whose address was registered by a stranger.
            await self._resend_verification_on_sign_in(user, email_budget)
            return None
        if user.mfa_enabled:
            pending = await self._new_session(
                user_id=None,
                auth_version=user.auth_version,
                seconds=MFA_PENDING_SECONDS,
                user_agent=user_agent,
                mfa_pending_user_id=user.id,
            )
            if current is not None:
                await self.store.delete_session(current.id)
            return LoginOutcome("mfa_required", pending, user)
        issued = await self._sign_in(current, user, user_agent, mfa_verified=False)
        return LoginOutcome("signed_in", issued, user)

    async def _clear_demo_mfa(self, user: UserRecord) -> UserRecord:
        """Invariant: a shared demo account never holds a second factor. One enrolled before
        demo changes were refused (by whichever participant captured the account) is removed at
        the next sign-in with the shared password, so the demo works for everyone again."""
        updated = await self.store.disable_totp(user.id)  # bumps authVersion: sessions end
        ended = await self.store.delete_sessions_for_user(user.id)
        log.warning("second factor removed from a shared demo account",
                    event="auth.demo_mfa_cleared", targetUserId=user.id)
        await self.audit.record(
            actor_id=None, action="auth.demo_mfa_cleared", target_type="user", target_id=user.id,
            metadata={"sessionsEnded": ended}, level="warning",
        )
        return updated or user

    async def _resend_verification_on_sign_in(
        self, user: UserRecord, email_budget: Callable[[], bool] | None
    ) -> None:
        since = self._now() - timedelta(seconds=VERIFY_RESEND_ON_SIGN_IN_SECONDS)
        if await self.tokens.issued_since(user.id, "verify_email", since):
            return
        if email_budget is not None and not email_budget():
            return
        await self._send_verification(user)

    def _totp_step_now(self) -> int:
        return int(self._wall() // 30)

    # --- encrypted TOTP seeds and keyed recovery codes ---------------------------------------
    def _open_totp(self, user: UserRecord, *, field: str = "body.code",
                   message: str = MFA_CODES_UNAVAILABLE_MESSAGE) -> tuple[str, bool]:
        """(seed, sealed_with_previous_key) or ``MfaCodesUnavailable`` (never a 500)."""
        try:
            return self._box.open_with_status(user.totp_secret_enc or "", f"totp:{user.id}")
        except SecretBoxError:
            log.error("totp secret cannot be decrypted with any configured data key",
                      event="auth.totp_secret_undecryptable", targetUserId=user.id)
            raise MfaCodesUnavailable(field, message) from None

    async def _reseal_if_stale(self, user: UserRecord, secret: str, stale: bool) -> None:
        """Key rotation: a seed still sealed with a previous key moves to the primary key the
        first time it is used successfully."""
        if stale and user.totp_secret_enc:
            sealed = self._box.seal(secret, f"totp:{user.id}")
            if await self.store.reseal_totp_secret(user.id, user.totp_secret_enc, sealed):
                log.info("totp secret re-sealed with the primary data key",
                         event="auth.totp_resealed", targetUserId=user.id)

    def _recovery_digest(self, user_id: str, code: str) -> str:
        return self._recovery.digest(f"{user_id}:{_normalize_recovery(code)}")

    def _recovery_candidates(self, user_id: str, code: str) -> list[str]:
        normalized = _normalize_recovery(code)
        # Digests under every configured data key, plus the legacy unsalted SHA-256 format of
        # codes issued before keyed hashing (accepted until the codes are regenerated).
        return [*self._recovery.candidates(f"{user_id}:{normalized}"), sha256(normalized)]

    async def _on_mfa_failure_streak(self, user: UserRecord, failures: int) -> None:
        """Consecutive wrong second-factor codes across sign-ins: tell the owner early (someone
        who knows the password is guessing), and stop accepting authenticator codes at sign-in
        long before guessing could succeed (NIST SP 800-63B: at most 100 consecutive failures)."""
        now = self._now()
        if failures >= self.mfa_alert_threshold and await self.store.mark_mfa_alerted(user.id, now):
            await self.audit.record(
                actor_id=user.id, action="auth.mfa_failure_alert", target_type="user",
                target_id=user.id, metadata={"consecutive": failures}, level="warning",
            )
            await self._notify_security(
                user, "Someone may know your CoFoundry AI password",
                f"Someone signed in with your password and then entered {failures} wrong "
                "two-step verification codes in a row. Two-step verification is still "
                "protecting your account, but treat your password as known to someone else.",
            )
        if failures >= self.mfa_lock_threshold and await self.store.lock_mfa_codes(user.id, now):
            await self.audit.record(
                actor_id=user.id, action="auth.mfa_codes_locked", target_type="user",
                target_id=user.id, metadata={"consecutive": failures}, level="error",
            )
            await self._notify_security(
                user, "Sign-in with authenticator codes is paused",
                f"After {failures} wrong two-step verification codes in a row, sign-in with "
                "authenticator codes is paused for your account. To sign in, use one of your "
                "recovery codes, or reset your password (which turns codes back on).",
            )

    def _match_totp(self, secret: str, code: str) -> int | None:
        """Returns the matching time step within ±1 step (clock drift), else None."""
        code = code.strip().replace(" ", "")
        if not code.isdigit() or len(code) != 6:
            return None
        hotp = pyotp.HOTP(secret)
        now_step = self._totp_step_now()
        found = None
        for step in (now_step - 1, now_step, now_step + 1):
            if constant_time_equals(hotp.at(step), code):
                found = step
        return found

    async def complete_mfa(
        self, pending: SessionRecord | None, code: str | None, recovery_code: str | None,
        user_agent: str | None,
    ) -> tuple[IssuedSession, UserRecord, bool]:
        """Second factor. Returns (session, user, used_recovery_code)."""
        expired = AppError("UNAUTHENTICATED", "Your sign-in expired. Sign in again.")
        if pending is None or pending.mfa_pending_user_id is None:
            raise expired
        user = await self.store.find_user_by_id(pending.mfa_pending_user_id)
        if (
            user is None or user.status != "active" or not user.mfa_enabled
            or user.auth_version != pending.auth_version
        ):
            await self.store.delete_session(pending.id)
            raise expired

        ok = False
        used_recovery = False
        codes_locked = bool(code) and user.mfa_locked_at is not None
        if code and not codes_locked:
            secret, stale = self._open_totp(user)
            step = self._match_totp(secret, code)
            ok = step is not None and await self.store.consume_totp_step(user.id, step)
            if ok:
                await self._reseal_if_stale(user, secret, stale)
        elif recovery_code:
            ok = await self.store.consume_recovery_code(
                user.id, self._recovery_candidates(user.id, recovery_code)
            )
            used_recovery = ok
        if not ok:
            attempts = await self.store.increment_mfa_attempts(pending.id)
            # A paused authenticator is not checked at all, so it does not extend the streak.
            failures = user.mfa_failures if codes_locked else \
                await self.store.record_mfa_failure(user.id)
            await self.audit.record(
                actor_id=user.id, action="auth.mfa_failed", target_type="user",
                target_id=user.id,
                metadata={"attempt": attempts, "consecutive": failures, "codesLocked": codes_locked},
                level="warning",
            )
            if not codes_locked:
                await self._on_mfa_failure_streak(user, failures)
            if attempts >= MFA_MAX_ATTEMPTS:
                await self.store.delete_session(pending.id)
                await self.audit.record(
                    actor_id=user.id, action="auth.mfa_locked", target_type="user",
                    target_id=user.id, metadata={"reason": "pending_attempts"}, level="warning",
                )
                raise expired
            if codes_locked:
                raise AppError("VALIDATION_FAILED", MFA_CODES_LOCKED_MESSAGE,
                               field_errors={"body.code": [MFA_CODES_LOCKED_MESSAGE]})
            raise AppError(
                "VALIDATION_FAILED",
                "The code is incorrect.",
                field_errors={"body.code" if code else "body.recoveryCode": [
                    "The code is incorrect or was already used."
                ]},
            )
        # A correct second factor ends the streak; a recovery code also lifts a code lock.
        if user.mfa_failures or user.mfa_alerted_at or user.mfa_locked_at:
            await self.store.clear_mfa_failures(user.id)
        if user.mfa_locked_at is not None:
            await self.audit.record(
                actor_id=user.id, action="auth.mfa_codes_unlocked", target_type="user",
                target_id=user.id, metadata={"by": "recovery_code"}, level="warning",
            )
        issued = await self._sign_in(pending, user, user_agent, mfa_verified=True)
        return issued, user, used_recovery

    async def logout(self, session: SessionRecord) -> None:
        await self.store.delete_session(session.id)

    async def purge_expired_sessions(self) -> int:
        now = self._now()
        return await self.store.delete_expired_sessions(
            now, now - timedelta(seconds=self.idle_seconds)
        )

    async def revoke_all_sessions(self, user_id: str) -> int:
        return await self.store.delete_sessions_for_user(user_id)

    async def sign_out_everywhere(self, user: UserRecord) -> None:
        await self.store.bump_auth_version(user.id)
        await self.store.forget_devices(user.id)
        await self.store.delete_sessions_for_user(user.id)
        await self.retire_reset_links(user.id)

    async def retire_reset_links(self, user_id: str) -> int:
        """Ends every outstanding password-reset link of the account. Called whenever the owner
        (or an administrator) re-secures it: password change, "sign out other devices", "sign
        out everywhere", two-step verification turned off or reset. A link that leaked before
        (forwarded email, brief inbox access) can then no longer be redeemed to take over."""
        return await self.tokens.retire(user_id, "reset_password")

    async def revoke_session(self, user: UserRecord, session_id: str) -> bool:
        return await self.store.delete_user_session(user.id, session_id)

    async def revoke_other_sessions(self, user: UserRecord, current: SessionRecord) -> int:
        """Signs other devices out AND forgets them (device epoch): the route re-issues this
        browser's device cookie, every other browser counts as new at its next sign-in.
        Outstanding password-reset links are retired too (one may have leaked with a device)."""
        await self.store.forget_devices(user.id)
        await self.retire_reset_links(user.id)
        return await self.store.delete_sessions_for_user(user.id, except_id=current.id)

    # ------------------------------------------------------------------ sign-up
    def _link(self, path: str, token: str) -> str:
        return f"{self.settings.app_origin}{path}#token={token}"

    async def register(
        self, *, email: str, password: str, display_name: str, role: str
    ) -> None:
        """Creates an unverified account and sends the verification link.

        An existing address gets a notice instead; the HTTP answer is identical.
        """
        if not self.settings.signup_enabled:
            raise AppError("FORBIDDEN", "Sign-up is currently closed.")
        try:
            assert_password_policy(password)
        except PasswordPolicyError as exc:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.password": [str(exc)]}) from None
        email_lower = normalize_email(email)
        existing = await self.store.find_user_by_email(email_lower)
        if existing is not None:
            await burn_password_check(password)  # same cost as creating an account
            self.email.dispatch(OutgoingEmail(
                to=email_lower,
                subject="Someone tried to create a CoFoundry AI account with your email",
                text=(
                    "Someone (perhaps you) tried to sign up with this email address, which "
                    "already has an account.\n\nIf it was you, sign in or reset your password at "
                    f"{self.settings.app_origin}/forgot-password\n\nIf not, you can ignore this "
                    "message; your account is unchanged."
                ),
                kind="signup_existing",
            ))
            return
        now = self._now()
        verified_now = None if self.settings.require_email_verification else now
        user = UserRecord(
            id=new_id(),
            email_lower=email_lower,
            password_hash=await hash_password(password),
            display_name=display_name.strip(),
            roles=[role],  # type: ignore[list-item]
            cohort_id=self.settings.default_cohort_id,
            status="active",
            account_mode="pilot",
            auth_version=1,
            email_verified_at=verified_now,
            created_at=now,
            updated_at=now,
            password_changed_at=now,
        )
        try:
            await self.store.create_user(user)
        except EmailTaken:
            return  # a concurrent sign-up won; same answer
        await self.audit.record(
            actor_id=user.id, action="auth.signup", target_type="user", target_id=user.id,
            metadata={"role": role},
        )
        if self.settings.require_email_verification:
            await self._send_verification(user)

    async def _send_verification(self, user: UserRecord) -> None:
        token = await self.tokens.issue(user.id, "verify_email")
        self.email.dispatch(OutgoingEmail(
            to=user.email_lower,
            subject="Verify your CoFoundry AI email address",
            # No display name: before verification it is attacker-controlled text.
            text=(
                "Hi,\n\nConfirm your email address to finish setting up "
                f"your account:\n\n{self._link('/verify-email', token)}\n\nThe link works once "
                "and expires in 24 hours. If you did not sign up, ignore this message."
            ),
            kind="verify_email",
        ))

    async def resend_verification(self, email: str) -> None:
        user = await self.store.find_user_by_email(normalize_email(email))
        if user is None or user.email_verified_at is not None or user.status != "active":
            return
        await self._send_verification(user)

    async def verify_email(self, token: str) -> UserRecord:
        user_id = await self.tokens.redeem(token, "verify_email")
        user = await self.store.find_user_by_id(user_id) if user_id else None
        if user is None:
            raise AppError("EXPIRED", "This link is invalid or has expired. Request a new one.")
        user = await self.store.mark_email_verified(user.id, self._now())
        assert user is not None
        await self.audit.record(
            actor_id=user.id, action="auth.email_verified", target_type="user", target_id=user.id
        )
        return user

    # ------------------------------------------------------------------ passwords
    async def request_password_reset(self, email: str) -> None:
        user = await self.store.find_user_by_email(normalize_email(email))
        # Demo identities are shared: nobody may reset them (same uniform 202, no email).
        if user is None or user.status != "active" or user.account_mode == "demo":
            return
        token = await self.tokens.issue(user.id, "reset_password")
        await self.audit.record(
            actor_id=None, action="auth.password_reset_requested", target_type="user",
            target_id=user.id,
        )
        self.email.dispatch(OutgoingEmail(
            to=user.email_lower,
            subject="Reset your CoFoundry AI password",
            # No display name: anyone can trigger this email, and the name may have been chosen
            # by whoever registered the address (it is not verified to be the inbox owner's).
            text=(
                "Hi,\n\nUse this link to choose a new password:\n\n"
                f"{self._link('/reset-password', token)}\n\nIt works once and expires in 30 "
                "minutes. If you did not ask for this, ignore this message — your password is "
                "unchanged."
            ),
            kind="reset_password",
        ))

    async def reset_password(self, token: str, new_password: str) -> UserRecord:
        try:
            assert_password_policy(new_password)
        except PasswordPolicyError as exc:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.newPassword": [str(exc)]}) from None
        user_id = await self.tokens.redeem(token, "reset_password")
        user = await self.store.find_user_by_id(user_id) if user_id else None
        # A link issued for a demo account before demo resets were refused must not work either.
        if user is None or user.status != "active" or user.account_mode == "demo":
            raise AppError("EXPIRED", "This link is invalid or has expired. Request a new one.")
        await self.store.set_password(user.id, await hash_password(new_password),
                                      bump_auth_version=True)
        await self.store.delete_sessions_for_user(user.id)
        # The old password is what a second-factor guesser had: a reset ends their streak and
        # turns authenticator codes back on if they were paused.
        await self.store.clear_mfa_failures(user.id)
        # Following the emailed link proves control of the inbox.
        await self.store.mark_email_verified(user.id, self._now())
        await self.audit.record(
            actor_id=user.id, action="auth.password_reset", target_type="user", target_id=user.id,
            level="warning",
        )
        await self._notify_security(user, "Your CoFoundry AI password was reset",
                                    "Your password was just reset and every device was signed out.")
        return await self.store.find_user_by_id(user.id) or user

    async def change_password(
        self, user: UserRecord, current: SessionRecord, current_password: str, new_password: str,
        user_agent: str | None,
    ) -> IssuedSession:
        """Re-authenticated with the current password. With two-step verification on, only a
        session that proved the second factor may do it. The new session never outlives the
        current one (a password change cannot renew a session past its absolute lifetime), and
        outstanding reset links are retired."""
        refuse_demo_account(user)
        if user.mfa_enabled and not current.mfa_verified:
            raise AppError("MFA_REQUIRED", "Sign out and sign in again with your two-step "
                                           "verification code to change your password.")
        if not await verify_password(user.password_hash, current_password):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.currentPassword": ["The password is incorrect."]})
        try:
            assert_password_policy(new_password)
        except PasswordPolicyError as exc:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.newPassword": [str(exc)]}) from None
        updated = await self.store.set_password(
            user.id, await hash_password(new_password), bump_auth_version=True
        )
        assert updated is not None
        await self.store.delete_sessions_for_user(user.id)
        await self.retire_reset_links(user.id)
        issued = await self._sign_in(None, updated, user_agent, mfa_verified=current.mfa_verified,
                                     not_after=current.expires_at)
        await self.audit.record(
            actor_id=user.id, action="auth.password_changed", target_type="user",
            target_id=user.id, level="warning",
        )
        await self._notify_security(user, "Your CoFoundry AI password was changed",
                                    "Your password was just changed; other devices were signed out.")
        return issued

    async def _notify_security(self, user: UserRecord, subject: str, line: str, *,
                               kind: str = "security_notice") -> None:
        if user.account_mode == "demo":
            return  # shared identities at reserved demo addresses: there is no owner inbox
        self.email.dispatch(OutgoingEmail(
            to=user.email_lower, subject=subject,
            # No display name: it is free text that the inbox owner may not have chosen.
            text=(f"Hi,\n\n{line}\n\nIf this was not you, reset your password now at "
                  f"{self.settings.app_origin}/forgot-password and contact support."),
            kind=kind,
        ))

    # ------------------------------------------------------------------ devices
    async def note_sign_in(self, user: UserRecord, *, known_device: bool, client_ip: str | None,
                           user_agent: str | None, ip_key: str | None = None,
                           may_email: Callable[[str], bool] | None = None) -> bool:
        """New-device detection after a COMPLETE sign-in (password, and second factor when on).

        ``known_device``: the browser's device cookie already listed this account. Returns True
        when the sign-in came from a new device and the owner was emailed (``auth.new_device``
        audited). The first sign-in that issues a device cookie — right after sign-up, or the
        first one since device cookies exist — is the baseline and stays silent. Demo accounts
        are shared and never notified.

        ``may_email(family)`` is the route's notice throttle (per account, network and browser
        family): every new-device sign-in is audited, but repeated ones from a client that does
        not keep the cookie (private windows, scripts, an attacker who has the password) must not
        flood the owner's inbox."""
        if user.account_mode == "demo":
            return False
        if user.device_tracking_since is None:
            await self.store.start_device_tracking(user.id, self._now())
            return False
        if known_device:
            return False
        family = describe_user_agent(user_agent)
        address = _safe_ip(client_ip)
        emailed = may_email is None or may_email(family)
        await self.audit.record(
            actor_id=user.id, action="auth.new_device", target_type="user", target_id=user.id,
            metadata={"ipKey": (ip_key or "")[:48] or None, "userAgent": family,
                      "emailed": emailed},
            level="warning",
        )
        if not emailed:
            return True
        when = (iso(self._now()) or "")[:16].replace("T", " ") + " UTC"
        details = f"When: {when}\nDevice: {family}" + (f"\nNetwork address: {address}"
                                                        if address else "")
        await self._notify_security(
            user, "New sign-in to your CoFoundry AI account",
            "Your account was just signed in to from a browser or device it has not been used "
            f"on before.\n\n{details}\n\nIf this was you, there is nothing to do.",
            kind="new_sign_in",
        )
        return True

    # ------------------------------------------------------------------ TOTP
    async def begin_totp_setup(self, user: UserRecord) -> dict[str, str]:
        refuse_demo_account(user)
        if user.mfa_enabled:
            raise AppError("INVALID_STATE", "Two-step verification is already on.")
        secret = pyotp.random_base32(length=32)
        await self.store.set_pending_totp(user.id, self._box.seal(secret, f"totp-pending:{user.id}"))
        uri = pyotp.TOTP(secret).provisioning_uri(name=user.email_lower, issuer_name=TOTP_ISSUER)
        qr = segno.make(uri, error="m").svg_data_uri(scale=5, border=2)
        return {"secret": secret, "otpauthUri": uri, "qrSvgDataUri": qr}

    async def enable_totp(self, user: UserRecord, session: SessionRecord, code: str,
                          password: str, user_agent: str | None = None
                          ) -> tuple[list[str], IssuedSession]:
        """Turns two-step verification on. Every session that existed before (none of them
        proved a second factor) ends at once (the store bumps authVersion), and this browser
        continues on a NEW, second-factor-verified session token: rotation at the privilege
        change, capped at the current session's expiry. Returns (recovery codes, session)."""
        refuse_demo_account(user)
        if user.mfa_enabled:
            raise AppError("INVALID_STATE", "Two-step verification is already on.")
        # Re-authentication: a stolen session must not be able to enrol its own second factor
        # (which would survive a password reset and lock the owner out).
        if not await verify_password(user.password_hash, password):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.password": ["The password is incorrect."]})
        if not user.totp_pending_secret_enc:
            raise AppError("INVALID_STATE", "Start the setup again.")
        try:
            secret = self._box.open(user.totp_pending_secret_enc, f"totp-pending:{user.id}")
        except SecretBoxError:
            raise AppError("INVALID_STATE", "Start the setup again.") from None
        step = self._match_totp(secret, code)
        if step is None:
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.code": ["The code is incorrect."]})
        codes = _new_recovery_codes()
        updated = await self.store.enable_totp(
            user.id,
            user.totp_pending_secret_enc,
            self._box.seal(secret, f"totp:{user.id}"),
            step,
            [self._recovery_digest(user.id, c) for c in codes],
        )
        if updated is None:
            raise AppError("INVALID_STATE", "Start the setup again.")
        # Sessions from before enrolment (e.g. one opened by someone who knows the password)
        # stop working: the store bumped authVersion, and their rows are deleted. The person
        # just proved the password and the second factor here, so this browser continues on a
        # fresh verified session (a token known before the change does not carry over).
        ended = await self.store.delete_sessions_for_user(user.id)
        issued = await self._sign_in(None, updated, user_agent, mfa_verified=True,
                                     not_after=session.expires_at)
        await self.audit.record(
            actor_id=user.id, action="auth.mfa_enabled", target_type="user", target_id=user.id,
            metadata={"otherSessionsEnded": max(0, ended - 1)}, level="warning",
        )
        await self._notify_security(user, "Two-step verification is on",
                                    "Two-step verification was turned on for your account and "
                                    "every other device was signed out.")
        return codes, issued

    async def disable_totp(self, user: UserRecord, password: str, code: str) -> None:
        refuse_demo_account(user)
        if not user.mfa_enabled:
            raise AppError("INVALID_STATE", "Two-step verification is already off.")
        if not await verify_password(user.password_hash, password):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.password": ["The password is incorrect."]})
        secret, _ = self._open_totp(user, message=_ASK_SUPPORT_MESSAGE)
        step = self._match_totp(secret, code)
        if step is None or not await self.store.consume_totp_step(user.id, step):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.code": ["The code is incorrect."]})
        await self.store.disable_totp(user.id)  # bumps authVersion: every session ends
        await self.store.delete_sessions_for_user(user.id)
        await self.retire_reset_links(user.id)
        await self.audit.record(
            actor_id=user.id, action="auth.mfa_disabled", target_type="user", target_id=user.id,
            level="warning",
        )
        await self._notify_security(user, "Two-step verification is off",
                                    "Two-step verification was turned off for your account.")

    async def regenerate_recovery_codes(self, user: UserRecord, session: SessionRecord,
                                        code: str) -> list[str]:
        """Replaces every recovery code. Only from a session that proved the second factor, and
        the owner is always emailed: new codes are a lasting way around the authenticator and
        the old (printed) codes stop working."""
        refuse_demo_account(user)
        if not user.mfa_enabled:
            raise AppError("INVALID_STATE", "Turn on two-step verification first.")
        if not session.mfa_verified:
            raise AppError("MFA_REQUIRED", "Sign out and sign in again with your two-step "
                                           "verification code to replace your recovery codes.")
        secret, stale = self._open_totp(user, message=_ASK_SUPPORT_MESSAGE)
        step = self._match_totp(secret, code)
        if step is None or not await self.store.consume_totp_step(user.id, step):
            raise AppError("VALIDATION_FAILED", "Some fields are invalid.",
                           field_errors={"body.code": ["The code is incorrect."]})
        await self._reseal_if_stale(user, secret, stale)
        codes = _new_recovery_codes()
        await self.store.replace_recovery_codes(
            user.id, [self._recovery_digest(user.id, c) for c in codes]
        )
        await self.audit.record(
            actor_id=user.id, action="auth.recovery_codes_regenerated", target_type="user",
            target_id=user.id, level="warning",
        )
        await self._notify_security(user, "Your CoFoundry AI recovery codes were replaced",
                                    "New two-step verification recovery codes were just created "
                                    "for your account; the previous codes no longer work.")
        return codes


def utc_after(seconds: int, now: datetime | None = None) -> datetime:
    return (now or utcnow()) + timedelta(seconds=seconds)
