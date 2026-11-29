"""Recovery codes are keyed (audit gap L9) and the data key can be rotated (audit gap L67).

Exploits before the fix:
* L9: recovery codes were stored as unsalted SHA-256, so one offline pass over the ~5.9e14 code
  space recovered every user's codes from a database dump.
* L67: SecretBox had a single key; after DATA_ENCRYPTION_KEY changed, every TOTP sign-in,
  disable and code regeneration answered 500 and there was no supported rotation.
"""

from __future__ import annotations

import base64
import secrets

import pyotp
import pytest

from cofoundry_api.core.crypto import KeyedHasher, SecretBox, SecretBoxError, sha256
from tests.auth.test_accounts import WallClock, _enable_totp, pilot

EMAIL = "ada@example.test"


def _b64(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).rstrip(b"=").decode()


K1, K2 = secrets.token_bytes(32), secrets.token_bytes(32)


def _normal(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


# ---------------------------------------------------------------- SecretBox key ring (unit)
def test_secret_box_opens_previous_keys_and_seals_with_the_primary():
    old = SecretBox(K1)
    sealed_old = old.seal("seed", "totp:u1")
    ring = SecretBox(K2, previous=[K1])
    assert ring.open_with_status(sealed_old, "totp:u1") == ("seed", True)
    sealed_new = ring.seal("seed", "totp:u1")
    assert SecretBox(K2).open_with_status(sealed_new, "totp:u1") == ("seed", False)
    with pytest.raises(SecretBoxError):
        SecretBox(K2).open(sealed_old, "totp:u1")  # previous key not configured
    with pytest.raises(SecretBoxError):
        ring.open(sealed_old, "totp:u2")  # bound to its owner (AAD)
    for junk in ("", "abc", "!!!!", "é"):
        with pytest.raises(SecretBoxError):
            ring.open(junk, "totp:u1")


def test_keyed_hasher_tags_digests_with_the_key_and_verifies_previous_keys():
    h1 = KeyedHasher("recovery-codes/v1", K1)
    h21 = KeyedHasher("recovery-codes/v1", K2, [K1])
    d1 = h1.digest("u1:abcde12345")
    assert d1.startswith("hmac1:") and KeyedHasher.key_id_of(d1) == h1.key_ids[0]
    assert d1 in h21.candidates("u1:abcde12345") and d1 != h21.digest("u1:abcde12345")
    assert d1 != h1.digest("u2:abcde12345")  # bound to the user
    assert KeyedHasher.key_id_of(sha256("abcde12345")) is None  # legacy format


# ---------------------------------------------------------------- recovery codes (L9)
async def test_recovery_codes_are_stored_as_keyed_hmac(make_app, api_client_factory, create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login(EMAIL)
    _, codes = await _enable_totp(client, c, clock)
    stored = (await c.identity.find_user_by_id(user.id)).recovery_code_hashes
    hasher = KeyedHasher("recovery-codes/v1", c.settings.data_encryption_key)
    assert sorted(stored) == sorted(hasher.digest(f"{user.id}:{_normal(x)}") for x in codes)
    # the old, offline-brute-forceable format is not written any more
    assert not {sha256(_normal(x)) for x in codes} & set(stored)
    d = api_client_factory(app)
    await d.login(EMAIL)
    assert (await d.post("/auth/login/mfa", {"recoveryCode": codes[3]})).status_code == 200
    assert len((await c.identity.find_user_by_id(user.id)).recovery_code_hashes) == 9


async def test_legacy_sha256_recovery_codes_still_work_once(make_app, api_client_factory,
                                                            create_user):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}})
    await create_user(EMAIL, ["founder"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login(EMAIL)
    await _enable_totp(client, c, clock)
    legacy = "abcde-23456"
    await c.mongo.db["users"].update_one({"emailLower": EMAIL},
                                         {"$set": {"recoveryCodeHashes": [sha256(_normal(legacy))]}})
    for expected in (200, 422):
        d = api_client_factory(app)
        await d.login(EMAIL)
        assert (await d.post("/auth/login/mfa", {"recoveryCode": legacy})).status_code == expected


# ---------------------------------------------------------------- key rotation (L67)
async def _enrolled_under(make_app, api_client_factory, create_user, settings_factory, env,
                          clock):
    app, c = make_app(settings=settings_factory(**env),
                      overrides={"auth_options": {"wall_clock": clock}})
    user = await create_user(EMAIL, ["admin"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login(EMAIL)
    secret, codes = await _enable_totp(client, c, clock)
    return c, user, secret, codes


async def test_totp_survives_rotation_and_is_resealed_on_use(make_app, api_client_factory,
                                                             create_user, settings_factory):
    clock = WallClock()
    c1, user, secret, codes = await _enrolled_under(
        make_app, api_client_factory, create_user, settings_factory,
        {"DATA_ENCRYPTION_KEY": _b64(K1)}, clock)
    old_sealed = (await c1.identity.find_user_by_id(user.id)).totp_secret_enc

    app, c = make_app(settings=settings_factory(DATA_ENCRYPTION_KEY=_b64(K2),
                                                DATA_ENCRYPTION_KEYS_PREVIOUS=_b64(K1)),
                      overrides={"auth_options": {"wall_clock": clock}})
    clock.step()
    d = api_client_factory(app)
    await d.login(EMAIL)
    r = await d.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200, r.text
    new_sealed = (await c.identity.find_user_by_id(user.id)).totp_secret_enc
    assert new_sealed != old_sealed
    assert SecretBox(K2).open(new_sealed, f"totp:{user.id}") == secret  # on the new key now
    # recovery codes keyed under the previous key keep working while it is configured
    e = api_client_factory(app)
    await e.login(EMAIL)
    assert (await e.post("/auth/login/mfa", {"recoveryCode": codes[0]})).status_code == 200
    # regenerating moves the codes to the primary key
    e.csrf = None
    clock.step()
    r = await e.post("/auth/mfa/recovery-codes", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 200
    kids = {KeyedHasher.key_id_of(h) for h in (await c.identity.find_user_by_id(user.id)).recovery_code_hashes}
    assert kids == {KeyedHasher("recovery-codes/v1", K2).key_ids[0]}


async def test_unreadable_seed_answers_a_clear_error_not_500(make_app, api_client_factory,
                                                             create_user, settings_factory):
    clock = WallClock()
    _, user, secret, _ = await _enrolled_under(
        make_app, api_client_factory, create_user, settings_factory,
        {"DATA_ENCRYPTION_KEY": _b64(K1)}, clock)
    # the operator changed the key without listing the old one in DATA_ENCRYPTION_KEYS_PREVIOUS
    app, c = make_app(settings=settings_factory(DATA_ENCRYPTION_KEY=_b64(K2)),
                      overrides={"auth_options": {"wall_clock": clock}})
    d = api_client_factory(app)
    assert (await d.login(EMAIL)).json()["data"]["mfaRequired"] is True
    clock.step()
    for _ in range(6):  # never counted as wrong codes: no 429, no dead pending sign-in
        r = await d.post("/auth/login/mfa", {"code": pyotp.TOTP(secret).at(clock())})
        assert r.status_code == 422, r.text
        assert "recovery codes" in r.json()["error"]["fieldErrors"]["body.code"][0]
    assert (await c.identity.find_user_by_id(user.id)).mfa_failures == 0
    assert c.limits.mfa.peek(f"mfa:{user.id}") == 0
    # A recovery code whose storage does not depend on the key (legacy format) still signs in;
    # signed-in actions that need an authenticator code answer clearly as well.
    legacy = "abcde-23456"
    await c.mongo.db["users"].update_one({"emailLower": EMAIL},
                                         {"$set": {"recoveryCodeHashes": [sha256(_normal(legacy))]}})
    assert (await d.post("/auth/login/mfa", {"recoveryCode": legacy})).status_code == 200
    d.csrf = None
    clock.step()
    r = await d.post("/auth/mfa/recovery-codes", {"code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 422 and "support" in r.json()["error"]["fieldErrors"]["body.code"][0]
    r = await d.post("/auth/mfa/totp/disable", {"password": "correct-horse-battery",
                                                "code": pyotp.TOTP(secret).at(clock())})
    assert r.status_code == 422 and "support" in r.json()["error"]["fieldErrors"]["body.code"][0]
