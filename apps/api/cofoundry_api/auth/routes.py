"""Identity routes.

Contract routes kept from the Express server: ``GET /auth/csrf``, ``POST /auth/login``,
``POST /auth/logout``, ``GET /me``. Added: sign-up, email verification, password reset and
change, TOTP enrolment and second-factor sign-in, session listing/revocation.

``POST /auth/login`` now answers ``{user, mfaRequired}``; with ``mfaRequired: true`` ``user`` is
null and the client calls ``POST /auth/login/mfa`` (after refreshing its CSRF token, since the
session was rotated).

A complete sign-in also sets the device cookie (``auth/device.py``): it lets the owner's own
browsers past the per-address sign-in and reset-mail caps that strangers can exhaust, and a
sign-in from a browser without it triggers a "new sign-in" email (at most one per account,
network and browser family per day, and three per account per hour). Every lockout by a sign-in or
second-factor limiter is counted (``security.rate_limited.<limiter>``) and its first refusal per
window is audited (``auth.login_locked`` / ``auth.mfa_locked``; critical when the per-address
cap trips, which means guessing from many networks).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from ..core.crypto import sha256
from ..core.deps import (
    Ctr,
    CurrentSession,
    CurrentUser,
    clear_session_cookie,
    client_ip_of,
    get_resolved,
    set_session_cookie,
    user_agent_of,
)
from ..core.errors import AppError
from ..core.http import ip_key
from ..core.models import ApiModel, Envelope, StrictInput, UtcDateTime
from ..core.ratelimit import FIFTEEN_MINUTES, RateLimiter, Ticket
from ..core.respond import no_content, send_data
from .device import DeviceCookie, describe_user_agent
from .models import SessionUser, UserRecord, to_session_user
from .reauth import hit_limiter, reauth_ticket
from .service import MfaCodesUnavailable, normalize_email

router = APIRouter(tags=["auth"])

INVALID_CREDENTIALS = "Email or password is incorrect."
ACCEPTED_MESSAGE = "If the address can receive email, a message is on its way."

#: Sign-in failures made with one device cookie before that browser loses its exemption from
#: the per-address cap (until the window ends), and owner reset mails per device per hour.
DEVICE_LOGIN_FAILURES = 5
DEVICE_RESET_MAILS_PER_HOUR = 3
#: "New sign-in" emails: one per (account, network, browser family) per day, and at most this
#: many per account per hour. Every such sign-in is still audited (``auth.new_device``).
NEW_SIGN_IN_NOTICES_PER_HOUR = 3


def setup(container) -> None:
    extra = container.limits.extra
    extra.setdefault("login_device", RateLimiter(
        "login_device", FIFTEEN_MINUTES, DEVICE_LOGIN_FAILURES, count_failures_only=True))
    extra.setdefault("email_device", RateLimiter(
        "email_device", 60 * 60, DEVICE_RESET_MAILS_PER_HOUR))
    extra.setdefault("new_sign_in_notice", RateLimiter("new_sign_in_notice", 24 * 60 * 60, 1))
    extra.setdefault("new_sign_in_notice_account", RateLimiter(
        "new_sign_in_notice_account", 60 * 60, NEW_SIGN_IN_NOTICES_PER_HOUR))


# ------------------------------------------------------------------ wire models
class HealthData(ApiModel):
    status: Literal["ok"]


class CsrfData(ApiModel):
    csrf_token: str


class LoginBody(StrictInput):
    email: Annotated[str, Field(min_length=3, max_length=254)]
    # Length is not checked against the policy here, so errors stay generic.
    password: Annotated[str, Field(min_length=1, max_length=256)]


class LoginData(ApiModel):
    user: SessionUser | None
    mfa_required: bool


class MfaBody(StrictInput):
    code: Annotated[str | None, Field(min_length=6, max_length=10)] = None
    recovery_code: Annotated[str | None, Field(min_length=8, max_length=20)] = None

    @model_validator(mode="after")
    def _one(self):
        if bool(self.code) == bool(self.recovery_code):
            raise ValueError("Send either code or recoveryCode.")
        return self


class EmptyBody(StrictInput):
    pass


class ProfileSummary(ApiModel):
    role: str
    revision: int
    complete: bool


class MeData(ApiModel):
    user: SessionUser
    profile_summaries: list[ProfileSummary]


class RegisterBody(StrictInput):
    email: Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
    password: Annotated[str, Field(min_length=12, max_length=128)]
    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    role: Literal["founder", "candidate"]
    accept_terms: Literal[True]


class AcceptedData(ApiModel):
    status: Literal["accepted"] = "accepted"
    message: str = ACCEPTED_MESSAGE


class TokenBody(StrictInput):
    token: Annotated[str, Field(min_length=20, max_length=128)]


class EmailBody(StrictInput):
    email: Annotated[str, Field(min_length=3, max_length=254)]


class ResetBody(StrictInput):
    token: Annotated[str, Field(min_length=20, max_length=128)]
    new_password: Annotated[str, Field(min_length=12, max_length=128)]


class ChangePasswordBody(StrictInput):
    current_password: Annotated[str, Field(min_length=1, max_length=256)]
    new_password: Annotated[str, Field(min_length=12, max_length=128)]


class CodeBody(StrictInput):
    code: Annotated[str, Field(min_length=6, max_length=10)]


class EnableMfaBody(StrictInput):
    code: Annotated[str, Field(min_length=6, max_length=10)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class DisableMfaBody(StrictInput):
    password: Annotated[str, Field(min_length=1, max_length=256)]
    code: Annotated[str, Field(min_length=6, max_length=10)]


class TotpSetupData(ApiModel):
    secret: str
    otpauth_uri: str
    qr_svg_data_uri: str


class RecoveryCodesData(ApiModel):
    recovery_codes: list[str]


class SessionView(ApiModel):
    id: str
    created_at: UtcDateTime
    last_seen_at: UtcDateTime
    expires_at: UtcDateTime
    current: bool
    user_agent: str | None
    mfa_verified: bool


class VerifiedData(ApiModel):
    verified: bool


# ------------------------------------------------------------------ helpers
async def _profile_summaries(c, user) -> list[ProfileSummary]:
    fn = getattr(c, "profile_summaries", None)
    if fn is None:
        return []
    return [ProfileSummary.model_validate(s) for s in await fn(user)]


def _account_key(email: str) -> str:
    return f"acct:{normalize_email(email)[:254]}"


def _account_hash(email: str) -> str:
    """Hash of the address, so repeated attempts correlate without storing raw emails."""
    return sha256(normalize_email(email))[:24]


def _ip_meta(request: Request) -> str:
    return ip_key(client_ip_of(request))[:48]


def _email_budget_ok(c, request: Request, email: str, *, owner_device: bool = False) -> bool:
    """Per-address mail caps; over the cap the request is accepted but silently not sent (the
    answer must not differ for addresses that exist). ``owner_device``: the request comes from a
    browser the account owner signed in on (already charged to its own ``email_device``
    budget), which skips the per-address caps that strangers flooding from many networks, or
    from the owner's own shared network, can exhaust."""
    if owner_device:
        return True
    try:
        c.limits.email_action.hit(f"{_account_key(email)}|{ip_key(client_ip_of(request))}")
        c.limits.email_action_global.hit(_account_key(email))
        return True
    except AppError:
        return False


_hit = hit_limiter  # counted and audited lockouts (``auth/reauth.py``)


# --- device cookies -------------------------------------------------------------------------
def _read_device(request: Request, c) -> DeviceCookie | None:
    return c.auth.devices.decode(request.cookies.get(c.auth.devices.name), c.now())


def _remember_device(request: Request, c, device: DeviceCookie | None, user: UserRecord) -> None:
    """(Re)issues the device cookie with ``user`` first, bound to the account's current device
    epoch. Placed before the session cookie so the session cookie stays the last Set-Cookie
    header."""
    cookie = (device or c.auth.devices.new()).with_account(
        user.id, int(c.now().timestamp()), user.device_epoch)
    request.scope.setdefault("state", {}).setdefault("set_cookies", []).insert(
        0, c.auth.devices.set_cookie_header(cookie)
    )


async def _refresh_device(request: Request, c, user_id: str) -> None:
    """After a change that bumped the device epoch (password reset, "sign out other devices"):
    the browser that made it stays recognised, if it already listed the account."""
    device = _read_device(request, c)
    fresh = await c.identity.find_user_by_id(user_id)
    if device is not None and fresh is not None and device.lists(fresh.id):
        _remember_device(request, c, device, fresh)


async def _device_owner(c, device: DeviceCookie | None, email: str) -> bool:
    """True when this browser's device cookie has a current entry for the account of
    ``email`` (an entry from before a password reset or similar does not count)."""
    if device is None or not device.accounts:
        return False
    user = await c.identity.find_user_by_email(normalize_email(email))
    return user is not None and device.knows(user.id, user.device_epoch)


def _device_budget_left(c, name: str, device: DeviceCookie) -> bool:
    limiter = c.limits.get(name)
    return limiter.peek(device.limiter_key) < limiter.limit


async def _signed_in(request: Request, c, user: UserRecord, device: DeviceCookie | None, *,
                     mfa: bool, recovery: bool = False) -> None:
    """Bookkeeping of a COMPLETE sign-in: device cookie, audit (with network key and browser
    family, never the raw User-Agent), new-device notice."""
    known = device is not None and device.knows(user.id, user.device_epoch)
    _remember_device(request, c, device, user)
    c.metrics.count("auth.login_success")
    meta: dict[str, str | bool | None] = {"mfa": mfa}
    if mfa:
        meta["recoveryCode"] = recovery
    meta.update(ipKey=_ip_meta(request), userAgent=describe_user_agent(user_agent_of(request)),
                knownDevice=known)
    await c.audit.record(
        actor_id=user.id, action="auth.login", target_type="user", target_id=user.id,
        metadata=meta, level="warning" if recovery else "info",
    )
    ip = _ip_meta(request)

    def may_email(family: str) -> bool:
        return _new_sign_in_notice_budget(c, user, ip, family)

    if await c.auth.note_sign_in(user, known_device=known, client_ip=client_ip_of(request),
                                 user_agent=user_agent_of(request), ip_key=ip,
                                 may_email=may_email):
        c.metrics.count("auth.new_device")


def _new_sign_in_notice_budget(c, user: UserRecord, ip: str, family: str) -> bool:
    """Takes one "new sign-in" email from both budgets, or none when either is used up. The
    per-combination key includes the device epoch: after the owner reacts (password reset,
    "sign out other devices"), a repeat sign-in from the same network and browser is reported
    again."""
    combo = c.limits.get("new_sign_in_notice")
    account = c.limits.get("new_sign_in_notice_account")
    combo_key = f"{user.id}|{user.device_epoch}|{ip}|{family}"
    try:  # never raises: the sign-in itself already succeeded
        if combo.peek(combo_key) >= combo.limit or account.peek(user.id) >= account.limit:
            raise AppError("RATE_LIMITED", "throttled")
        combo.hit(combo_key)
        account.hit(user.id)
        return True
    except AppError:
        c.metrics.count("auth.new_device_notice_throttled")
        return False


# ------------------------------------------------------------------ routes
@router.get("/health", tags=["health"], response_model=Envelope[HealthData])
async def health(request: Request):
    """Public liveness only — no internals."""
    return send_data(request, HealthData(status="ok"))


@router.get("/auth/csrf", response_model=Envelope[CsrfData])
async def csrf(request: Request, c: Ctr):
    """Creates the 15-minute anonymous bootstrap session when none exists, then returns a fresh
    synchronizer token for the caller's session."""
    c.limits.csrf.hit(ip_key(client_ip_of(request)))
    resolved = get_resolved(request)
    session = resolved.session if resolved else None
    if session is None:
        issued = await c.auth.create_anonymous_session(user_agent_of(request))
        set_session_cookie(request, issued.token, issued.max_age_seconds)
        session = issued.session
    token = await c.auth.issue_csrf_token(session)
    if token is None:
        raise AppError("CSRF_INVALID", "Your session ended. Reload the page.")
    return send_data(request, CsrfData(csrf_token=token))


@router.post("/auth/login", response_model=Envelope[LoginData])
async def login(request: Request, body: LoginBody, c: Ctr):
    ip = ip_key(client_ip_of(request))
    acct = _account_key(body.email)
    locked = {"action": "auth.login_locked", "target_type": "account",
              "target_id": _account_hash(body.email), "ip": ip[:48]}
    ip_ticket = await _hit(c, "login_ip", ip, **locked)
    acct_ticket = await _hit(c, "login_account", f"{acct}|{ip}", **locked)
    # OWASP device-cookie pattern: the per-address cap (100 failures / 15 min from any network)
    # stops distributed guessing, but strangers could trip it to lock the owner out. A browser
    # the owner signed in on is exempt from it while its own failure budget lasts.
    device = _read_device(request, c)
    trusted = (device is not None and await _device_owner(c, device, body.email)
               and _device_budget_left(c, "login_device", device))
    if trusted and device is not None:
        cap_ticket = await _hit(c, "login_device", device.limiter_key, **locked)
    else:
        cap_ticket = await _hit(c, "login_account_global", acct, **locked)
    resolved = get_resolved(request)
    current = resolved.session if resolved else None
    outcome = await c.auth.login(current, body.email, body.password, user_agent_of(request),
                                 email_budget=lambda: _email_budget_ok(c, request, body.email))
    if outcome is None:
        c.metrics.count("auth.login_failure")
        await c.audit.record(
            actor_id=None, action="auth.login_failed", target_type="account",
            target_id=_account_hash(body.email),
            metadata={"ipKey": ip[:48], "trustedDevice": trusted}, level="warning",
        )
        raise AppError("UNAUTHENTICATED", INVALID_CREDENTIALS)
    ip_ticket.refund()
    acct_ticket.refund()
    cap_ticket.refund()
    set_session_cookie(request, outcome.issued.token, outcome.issued.max_age_seconds)
    if outcome.kind == "mfa_required":
        await c.audit.record(
            actor_id=outcome.user.id, action="auth.mfa_challenge", target_type="user",
            target_id=outcome.user.id,
            metadata={"ipKey": ip[:48], "userAgent": describe_user_agent(user_agent_of(request))},
        )
        return send_data(request, LoginData(user=None, mfa_required=True))
    await _signed_in(request, c, outcome.user, device, mfa=False)
    return send_data(request, LoginData(user=to_session_user(outcome.user), mfa_required=False))


@router.post("/auth/login/mfa", response_model=Envelope[LoginData])
async def login_mfa(request: Request, body: MfaBody, c: Ctr):
    resolved = get_resolved(request)
    pending = resolved.session if resolved else None
    pending_user = pending.mfa_pending_user_id if pending else None
    key = f"mfa:{pending_user}" if pending_user else ip_key(client_ip_of(request))
    ticket = await _hit(c, "mfa", key, action="auth.mfa_locked",
                        target_type="user" if pending_user else "ip",
                        target_id=pending_user or key[:48], ip=_ip_meta(request), context="sign_in")
    try:
        issued, user, used_recovery = await c.auth.complete_mfa(
            pending, body.code, body.recovery_code, user_agent_of(request)
        )
    except MfaCodesUnavailable:
        ticket.refund()  # not a guess: keep the budget for the recovery code it asks for
        raise
    ticket.refund()
    set_session_cookie(request, issued.token, issued.max_age_seconds)
    await _signed_in(request, c, user, _read_device(request, c), mfa=True, recovery=used_recovery)
    return send_data(request, LoginData(user=to_session_user(user), mfa_required=False))


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, body: EmptyBody, c: Ctr):
    resolved = get_resolved(request)
    if resolved is not None:
        await c.auth.logout(resolved.session)
        if resolved.user:
            await c.audit.record(actor_id=resolved.user.id, action="auth.logout",
                                 target_type="user", target_id=resolved.user.id)
    clear_session_cookie(request)
    return no_content()


@router.get("/me", response_model=Envelope[MeData])
async def me(request: Request, user: CurrentUser, c: Ctr):
    return send_data(
        request,
        MeData(user=to_session_user(user), profile_summaries=await _profile_summaries(c, user)),
    )


# --- sign-up and email verification -------------------------------------------------------
@router.post("/auth/register", status_code=202, response_model=Envelope[AcceptedData])
async def register(request: Request, body: RegisterBody, c: Ctr):
    c.limits.signup_ip.hit(ip_key(client_ip_of(request)))
    if not _email_budget_ok(c, request, body.email):
        return send_data(request, AcceptedData(), 202)
    await c.auth.register(
        email=body.email, password=body.password, display_name=body.display_name, role=body.role
    )
    return send_data(request, AcceptedData(), 202)


@router.post("/auth/email/verify", response_model=Envelope[VerifiedData])
async def verify_email(request: Request, body: TokenBody, c: Ctr):
    ticket = c.limits.token_redeem_ip.hit(ip_key(client_ip_of(request)))
    await c.auth.verify_email(body.token)
    ticket.refund()
    return send_data(request, VerifiedData(verified=True))


@router.post("/auth/email/resend", status_code=202, response_model=Envelope[AcceptedData])
async def resend_verification(request: Request, body: EmailBody, c: Ctr):
    c.limits.signup_ip.hit(ip_key(client_ip_of(request)))
    if not _email_budget_ok(c, request, body.email):
        return send_data(request, AcceptedData(), 202)
    await c.auth.resend_verification(body.email)
    return send_data(request, AcceptedData(), 202)


# --- password recovery and change -------------------------------------------------------------
@router.post("/auth/password/forgot", status_code=202, response_model=Envelope[AcceptedData])
async def forgot_password(request: Request, body: EmailBody, c: Ctr):
    # The owner asking from a browser they signed in on always gets a link (3 per device per
    # hour), even while a flood of requests has used up the address's caps or the per-IP budget
    # of a network they share with strangers (CGNAT, the same /56): such a request is bounded
    # by its device budget instead of the per-IP one.
    device = _read_device(request, c)
    owner = (device is not None and await _device_owner(c, device, body.email)
             and _take_device_budget(c, "email_device", device))
    if not owner:
        c.limits.signup_ip.hit(ip_key(client_ip_of(request)))
    if not _email_budget_ok(c, request, body.email, owner_device=owner):
        return send_data(request, AcceptedData(), 202)
    await c.auth.request_password_reset(body.email)
    return send_data(request, AcceptedData(), 202)


def _take_device_budget(c, name: str, device: DeviceCookie) -> bool:
    try:
        c.limits.get(name).hit(device.limiter_key)
        return True
    except AppError:
        return False


@router.post("/auth/password/reset", status_code=204)
async def reset_password(request: Request, body: ResetBody, c: Ctr):
    ticket = c.limits.token_redeem_ip.hit(ip_key(client_ip_of(request)))
    user = await c.auth.reset_password(body.token, body.new_password)
    ticket.refund()
    await _refresh_device(request, c, user.id)
    # Whatever session this browser had is no longer valid.
    resolved = get_resolved(request)
    if resolved is not None:
        await c.auth.logout(resolved.session)
    clear_session_cookie(request)
    return no_content()


@router.post("/auth/password/change", response_model=Envelope[LoginData])
async def change_password(request: Request, body: ChangePasswordBody, user: CurrentUser,
                          session: CurrentSession, c: Ctr):
    ticket = await reauth_ticket(c, request, user, "password_change")
    issued = await c.auth.change_password(
        user, session, body.current_password, body.new_password, user_agent_of(request)
    )
    ticket.refund()
    fresh = await c.identity.find_user_by_id(user.id)
    _remember_device(request, c, _read_device(request, c), fresh or user)
    set_session_cookie(request, issued.token, issued.max_age_seconds)
    return send_data(request, LoginData(user=to_session_user(fresh or user), mfa_required=False))


# --- two-step verification ----------------------------------------------------------------
@router.post("/auth/mfa/totp/setup", response_model=Envelope[TotpSetupData])
async def totp_setup(request: Request, body: EmptyBody, user: CurrentUser, c: Ctr):
    data = await c.auth.begin_totp_setup(user)
    return send_data(request, TotpSetupData(
        secret=data["secret"], otpauth_uri=data["otpauthUri"], qr_svg_data_uri=data["qrSvgDataUri"]
    ))


async def _mfa_ticket(request: Request, c, user: UserRecord, context: str) -> Ticket:
    return await _hit(c, "mfa", f"mfa:{user.id}", action="auth.mfa_locked", target_type="user",
                      target_id=user.id, ip=_ip_meta(request), context=context)


@router.post("/auth/mfa/totp/enable", response_model=Envelope[RecoveryCodesData])
async def totp_enable(request: Request, body: EnableMfaBody, user: CurrentUser,
                      session: CurrentSession, c: Ctr):
    ticket = await _mfa_ticket(request, c, user, "enable")
    reauth = await reauth_ticket(c, request, user, "mfa_enable")
    codes, issued = await c.auth.enable_totp(user, session, body.code, body.password,
                                             user_agent_of(request))
    ticket.refund()
    reauth.refund()
    # Every earlier session ended; this browser continues on the new, verified one.
    set_session_cookie(request, issued.token, issued.max_age_seconds)
    return send_data(request, RecoveryCodesData(recovery_codes=codes))


@router.post("/auth/mfa/totp/disable", status_code=204)
async def totp_disable(request: Request, body: DisableMfaBody, user: CurrentUser, c: Ctr):
    ticket = await _mfa_ticket(request, c, user, "disable")
    reauth = await reauth_ticket(c, request, user, "mfa_disable")
    await c.auth.disable_totp(user, body.password, body.code)
    ticket.refund()
    reauth.refund()
    # The device epoch moved on (MFA off): this re-authenticated browser stays recognised.
    fresh = await c.identity.find_user_by_id(user.id)
    if fresh is not None:
        _remember_device(request, c, _read_device(request, c), fresh)
    clear_session_cookie(request)
    return no_content()


@router.post("/auth/mfa/recovery-codes", response_model=Envelope[RecoveryCodesData])
async def recovery_codes(request: Request, body: CodeBody, user: CurrentUser,
                         session: CurrentSession, c: Ctr):
    ticket = await _mfa_ticket(request, c, user, "recovery_codes")
    codes = await c.auth.regenerate_recovery_codes(user, session, body.code)
    ticket.refund()
    return send_data(request, RecoveryCodesData(recovery_codes=codes))


# --- sessions ---------------------------------------------------------------------------------
@router.get("/auth/sessions", response_model=Envelope[list[SessionView]])
async def list_sessions(request: Request, user: CurrentUser, session: CurrentSession, c: Ctr):
    rows = await c.identity.list_user_sessions(user.id)
    now = c.now()
    # Same rule as sign-in resolution: a device that already ended from inactivity (or expiry,
    # or an authVersion bump) is not shown, even before the sweeper deletes its row.
    views = [
        SessionView(
            id=s.id, created_at=s.created_at, last_seen_at=s.last_seen_at,
            expires_at=s.expires_at, current=s.id == session.id, user_agent=s.user_agent,
            mfa_verified=s.mfa_verified,
        )
        for s in rows
        if s.id == session.id or c.auth.is_live(s, user, now)
    ]
    return send_data(request, views)


@router.delete("/auth/sessions/{session_id}", status_code=204)
async def revoke_session(request: Request, session_id: str, user: CurrentUser,
                         session: CurrentSession, c: Ctr):
    if not await c.auth.revoke_session(user, session_id):
        raise AppError("NOT_FOUND", "The requested resource was not found.")
    await c.audit.record(actor_id=user.id, action="auth.session_revoked", target_type="user",
                         target_id=user.id)
    if session_id == session.id:
        clear_session_cookie(request)
    return no_content()


@router.post("/auth/sessions/revoke-others", status_code=204)
async def revoke_others(request: Request, body: EmptyBody, user: CurrentUser,
                        session: CurrentSession, c: Ctr):
    n = await c.auth.revoke_other_sessions(user, session)
    await _refresh_device(request, c, user.id)
    await c.audit.record(actor_id=user.id, action="auth.sessions_revoked", target_type="user",
                         target_id=user.id, metadata={"count": n})
    return no_content()
