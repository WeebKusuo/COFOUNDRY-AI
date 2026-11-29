"""Device cookies (the OWASP "device cookie" lockout protection) and new-device detection.

After a complete sign-in the browser receives a long-lived, signed, HttpOnly cookie
(``__Host-cofoundry-device`` + Secure in production, ``cofoundry-device`` otherwise) listing up
to five accounts that signed in on it. It grants nothing by itself (no session, no bypass of the
password check); it only marks the browser as one the account owner has used, so:

* a sign-in attempt for a listed account skips the per-address cap (``login_account_global``)
  that strangers can trip by guessing from many networks, so they cannot lock the owner out;
  the per-IP and per-(address, IP) limits still apply, and failures made with one device
  cookie are counted per device (``login_device``, 5 per 15 minutes), after which it is treated
  like any other browser until the window ends (a stolen cookie is not a free pass);
* the owner's own password-reset request skips the per-address mail cap (``email_device``,
  3 per hour per device), so a flood of requests cannot suppress the owner's link;
* a complete sign-in from a browser whose cookie does not list the account is a *new device*:
  the owner is emailed and ``auth.new_device`` is audited (``AuthService.note_sign_in``).

Each entry is bound to the account's *device epoch* (``users.deviceEpoch``), which a password
reset or change, "sign out other devices", turning two-step verification off and an operator or
administrator MFA reset all bump: after the owner reacts to a "new sign-in" notice, the
attacker's browser is no longer recognised (a new notice next time, no cap exemptions). The
browser that made the change is re-issued a current entry.

Format (base64url): version byte, 8-byte random device id, 1-5 entries of (12-byte user id,
4-byte issue time in Unix seconds, 2-byte device epoch mod 65536; version 1 cookies have no
epoch and read as epoch 0), 16-byte HMAC-SHA256 tag under a sub-key of the PRIMARY data key
only. Cookies signed with a previous key are not accepted: a leaked previous key could
otherwise mint "trusted" cookies for any account. After a key rotation every browser simply
re-earns its cookie at its next sign-in (one new-sign-in notice per browser at most).
"""

from __future__ import annotations

import base64
import secrets
import struct
from dataclasses import dataclass, field
from datetime import datetime

from bson import ObjectId

from ..core.crypto import MacSigner

VERSION = 2
_LEGACY_VERSION = 1
DEVICE_TTL_SECONDS = 365 * 24 * 3600
MAX_ACCOUNTS = 5
_DEVICE_ID_BYTES = 8
_ENTRY = struct.Struct(">12sIH")
_LEGACY_ENTRY = struct.Struct(">12sI")
_EPOCH_MOD = 1 << 16
_HEAD = 1 + _DEVICE_ID_BYTES
_TAG_BYTES = 16
_MAX_COOKIE_CHARS = 256


def device_cookie_name(is_production: bool) -> str:
    return "__Host-cofoundry-device" if is_production else "cofoundry-device"


@dataclass
class DeviceCookie:
    device_id: bytes
    #: user id -> issue time (Unix seconds), most recent sign-in first.
    accounts: dict[str, int] = field(default_factory=dict)
    #: user id -> device epoch (mod 65536) of the account when the entry was issued.
    epochs: dict[str, int] = field(default_factory=dict)

    @property
    def limiter_key(self) -> str:
        return f"dev:{self.device_id.hex()}"

    def lists(self, user_id: str | None) -> bool:
        """The cookie has an entry for the account, current or not."""
        return bool(user_id) and user_id in self.accounts

    def knows(self, user_id: str | None, epoch: int) -> bool:
        """The cookie has a CURRENT entry for the account (issued in its present device
        epoch): only such an entry counts as the owner's browser."""
        return self.lists(user_id) and self.epochs.get(user_id or "", 0) == epoch % _EPOCH_MOD

    def with_account(self, user_id: str, at: int, epoch: int = 0) -> DeviceCookie:
        accounts = {user_id: at}
        epochs = {user_id: epoch % _EPOCH_MOD}
        for uid, issued in self.accounts.items():
            if uid != user_id and len(accounts) < MAX_ACCOUNTS:
                accounts[uid] = issued
                epochs[uid] = self.epochs.get(uid, 0)
        return DeviceCookie(self.device_id, accounts, epochs)


class DeviceCookies:
    def __init__(self, primary: bytes, *, secure: bool):
        # Primary key only (see the module docstring): never DATA_ENCRYPTION_KEYS_PREVIOUS.
        self._signer = MacSigner("device-cookie/v1", primary, tag_bytes=_TAG_BYTES)
        self.name = device_cookie_name(secure)
        self.secure = secure

    @staticmethod
    def new() -> DeviceCookie:
        return DeviceCookie(secrets.token_bytes(_DEVICE_ID_BYTES))

    def encode(self, cookie: DeviceCookie) -> str:
        body = bytes([VERSION]) + cookie.device_id + b"".join(
            _ENTRY.pack(ObjectId(uid).binary, issued, cookie.epochs.get(uid, 0) % _EPOCH_MOD)
            for uid, issued in cookie.accounts.items()
        )
        raw = body + self._signer.sign(body)
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    def decode(self, value: str | None, now: datetime) -> DeviceCookie | None:
        """The verified cookie (expired entries dropped), or None when absent/forged/stale."""
        if not value or len(value) > _MAX_COOKIE_CHARS:
            return None
        try:
            raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        except ValueError:
            return None
        entry = {bytes([VERSION]): _ENTRY, bytes([_LEGACY_VERSION]): _LEGACY_ENTRY}.get(raw[:1])
        if entry is None:
            return None
        n, rest = divmod(len(raw) - _HEAD - _TAG_BYTES, entry.size)
        if rest or not 1 <= n <= MAX_ACCOUNTS:
            return None
        body, tag = raw[:-_TAG_BYTES], raw[-_TAG_BYTES:]
        if self._signer.verify(body, tag) is None:
            return None
        now_s = int(now.timestamp())
        accounts: dict[str, int] = {}
        epochs: dict[str, int] = {}
        for i in range(n):
            oid, issued, *epoch = entry.unpack_from(body, _HEAD + i * entry.size)
            uid = str(ObjectId(oid))
            if issued <= now_s + 300 and now_s - issued <= DEVICE_TTL_SECONDS and uid not in accounts:
                accounts[uid] = issued
                epochs[uid] = epoch[0] if epoch else 0
        return DeviceCookie(raw[1:_HEAD], accounts, epochs)

    def set_cookie_header(self, cookie: DeviceCookie) -> str:
        parts = [f"{self.name}={self.encode(cookie)}", "Path=/", f"Max-Age={DEVICE_TTL_SECONDS}",
                 "HttpOnly", "SameSite=Strict"]
        if self.secure:
            parts.append("Secure")
        return "; ".join(parts)


# ---------------------------------------------------------------- user-agent family
# Only these fixed strings ever reach an email or the audit trail: the raw User-Agent header is
# attacker-controlled text and must never be echoed to the account owner.
_BROWSERS = (
    ("Edg/", "Edge"), ("EdgA/", "Edge"), ("EdgiOS/", "Edge"), ("OPR/", "Opera"),
    ("SamsungBrowser/", "Samsung Internet"), ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
    ("CriOS/", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
)
_SYSTEMS = (
    ("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iPadOS"),
    ("CrOS", "ChromeOS"), ("Mac OS X", "macOS"), ("Macintosh", "macOS"), ("Linux", "Linux"),
)


def describe_user_agent(user_agent: str | None) -> str:
    ua = user_agent or ""
    browser = next((name for token, name in _BROWSERS if token in ua), None)
    system = next((name for token, name in _SYSTEMS if token in ua), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser:
        return browser
    if system:
        return f"a browser on {system}"
    return "an unrecognised browser"
