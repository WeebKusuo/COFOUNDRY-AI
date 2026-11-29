"""Password hashing, opaque tokens and at-rest encryption.

Port of apps/server/src/auth/crypto.ts. Argon2id with memory 64 MiB, iterations 3,
parallelism 1 and a unique salt per hash (PHC string) — the same parameters as
@node-rs/argon2, so password hashes created by the Express server verify here unchanged.

Data key rotation: ``DATA_ENCRYPTION_KEY`` is the primary key and
``DATA_ENCRYPTION_KEYS_PREVIOUS`` lists keys that are still accepted for reading. ``SecretBox``
seals with the primary key and opens with any of them; ``KeyedHasher`` and ``MacSigner``
derive one sub-key per purpose from every key in the same way.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets
from collections.abc import Iterable

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PASSWORD_MIN = 12
PASSWORD_MAX = 128

_hasher = PasswordHasher(
    time_cost=3, memory_cost=65_536, parallelism=1, hash_len=32, salt_len=16, type=Type.ID
)


class PasswordPolicyError(ValueError):
    pass


def assert_password_policy(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise PasswordPolicyError(f"Passwords must be {PASSWORD_MIN}-{PASSWORD_MAX} characters.")


def _hash_sync(password: str) -> str:
    return _hasher.hash(password)


def _verify_sync(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError):
        return False


async def hash_password(password: str) -> str:
    """Argon2 is CPU/memory heavy: run it off the event loop."""
    assert_password_policy(password)
    return await asyncio.to_thread(_hash_sync, password)


async def verify_password(password_hash: str, password: str) -> bool:
    return await asyncio.to_thread(_verify_sync, password_hash, password)


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


_dummy_hash: str | None = None


async def burn_password_check(password: str) -> None:
    """Verify against a fixed dummy hash so unknown accounts take as long as wrong passwords."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = await asyncio.to_thread(_hash_sync, "dummy-password-for-timing")
    await verify_password(_dummy_hash, password)


def random_token(nbytes: int = 32) -> str:
    """Random bytes, base64url without padding (same as Node's toString('base64url'))."""
    return base64.urlsafe_b64encode(secrets.token_bytes(nbytes)).rstrip(b"=").decode("ascii")


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def matches_hash(presented: str, stored_hash_hex: str) -> bool:
    """Constant-time comparison of a presented secret against a stored SHA-256 hex digest."""
    return hmac.compare_digest(sha256(presented), stored_hash_hex or "")


def hmac_sha256_hex(key: str | bytes, message: str | bytes) -> str:
    k = key.encode("utf-8") if isinstance(key, str) else key
    m = message.encode("utf-8") if isinstance(message, str) else message
    return hmac.new(k, m, hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _key_ring(primary: bytes, previous: Iterable[bytes]) -> list[bytes]:
    keys = [primary]
    for k in previous:
        if k not in keys:
            keys.append(k)
    for k in keys:
        if len(k) != 32:
            raise ValueError("data keys must be 32 bytes")
    return keys


def derive_key(master: bytes, purpose: str) -> bytes:
    """A 32-byte sub-key for one purpose (HMAC-SHA256 as a PRF), so the data key itself is only
    ever used for encryption and one purpose's key reveals nothing about another's."""
    return hmac.new(master, b"cofoundry-subkey:" + purpose.encode("utf-8"), hashlib.sha256).digest()


def key_id(key: bytes) -> str:
    """Short public fingerprint of a key (which key produced a digest); not reversible."""
    return hashlib.sha256(b"cofoundry-key-id:" + key).hexdigest()[:8]


class SecretBoxError(ValueError):
    """A sealed value is malformed or none of the configured keys opens it."""


class SecretBox:
    """AES-256-GCM for small secrets at rest (TOTP seeds). Output: base64url(nonce||ct).

    ``seal`` always uses the primary key; ``open`` also accepts values sealed with a
    ``previous`` key so secrets keep working during a key rotation and can be re-sealed with the
    primary key (on use, or all at once with ``cli rotate-data-key``). Values carry no key id:
    the GCM tag check tells the keys apart, and the context (AAD) binds each value to its
    purpose and owner. The format is unchanged, so existing values open as before."""

    def __init__(self, key: bytes, previous: Iterable[bytes] = ()):
        if len(key) != 32:
            raise ValueError("SecretBox key must be 32 bytes")
        ring = _key_ring(key, previous)
        self._aead = AESGCM(key)
        self._previous = [AESGCM(k) for k in ring[1:]]

    def seal(self, plaintext: str, context: str) -> str:
        nonce = secrets.token_bytes(12)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), context.encode("utf-8"))
        return base64.urlsafe_b64encode(nonce + ct).rstrip(b"=").decode("ascii")

    def open_with_status(self, sealed: str, context: str) -> tuple[str, bool]:
        """(plaintext, sealed_with_a_previous_key). Raises ``SecretBoxError``."""
        try:
            raw = base64.urlsafe_b64decode((sealed or "") + "=" * (-len(sealed or "") % 4))
        except ValueError:
            raise SecretBoxError("malformed sealed value") from None
        if len(raw) < 12 + 16:
            raise SecretBoxError("malformed sealed value")
        nonce, ct, aad = raw[:12], raw[12:], context.encode("utf-8")
        for i, aead in enumerate([self._aead, *self._previous]):
            try:
                return aead.decrypt(nonce, ct, aad).decode("utf-8"), i > 0
            except InvalidTag:
                continue
        raise SecretBoxError("no configured data key opens this value")

    def open(self, sealed: str, context: str) -> str:
        return self.open_with_status(sealed, context)[0]


class KeyedHasher:
    """Keyed one-way digests of low-entropy secrets (recovery codes): HMAC-SHA256 under a
    per-purpose sub-key of the data key, so a database dump alone cannot be brute-forced
    offline. Digests are ``hmac1:<keyId>:<hex>``; ``candidates`` lists the digest under every
    configured key, so values stored before a key rotation keep verifying while the previous key
    stays in ``DATA_ENCRYPTION_KEYS_PREVIOUS``."""

    PREFIX = "hmac1"

    def __init__(self, purpose: str, primary: bytes, previous: Iterable[bytes] = ()):
        self._keys = [(key_id(k), derive_key(k, purpose)) for k in _key_ring(primary, previous)]

    @property
    def key_ids(self) -> list[str]:
        """Fingerprints of the configured keys, primary first."""
        return [kid for kid, _ in self._keys]

    def _digest(self, kid: str, key: bytes, message: str) -> str:
        return f"{self.PREFIX}:{kid}:{hmac_sha256_hex(key, message)}"

    def digest(self, message: str) -> str:
        kid, key = self._keys[0]
        return self._digest(kid, key, message)

    def candidates(self, message: str) -> list[str]:
        return [self._digest(kid, key, message) for kid, key in self._keys]

    @classmethod
    def key_id_of(cls, digest: str) -> str | None:
        parts = digest.split(":")
        return parts[1] if len(parts) == 3 and parts[0] == cls.PREFIX else None


class MacSigner:
    """Truncated HMAC-SHA256 tags for values the server hands out and reads back (device
    cookies). ``sign`` uses the primary key; ``verify`` returns the index of the key that
    matched (0 = primary) or None."""

    def __init__(self, purpose: str, primary: bytes, previous: Iterable[bytes] = (),
                 *, tag_bytes: int = 16):
        self._keys = [derive_key(k, purpose) for k in _key_ring(primary, previous)]
        self.tag_bytes = tag_bytes

    def sign(self, data: bytes) -> bytes:
        return hmac.new(self._keys[0], data, hashlib.sha256).digest()[: self.tag_bytes]

    def verify(self, data: bytes, tag: bytes) -> int | None:
        found = None
        for i, key in enumerate(self._keys):
            expected = hmac.new(key, data, hashlib.sha256).digest()[: self.tag_bytes]
            if hmac.compare_digest(expected, tag) and found is None:
                found = i
        return found
