"""Operator commands for identity (audit gaps M4, L19 and L67).

* M4: a person who lost both the authenticator and every recovery code (including the last
  administrator) had no way back except direct database edits.
* L19: ``create-admin`` created a privileged account with only a print(), no audit event.
* L67: there was no supported way to re-encrypt TOTP seeds after a data key change.
"""

from __future__ import annotations

import base64
import secrets

import pytest
from bson import ObjectId

from cofoundry_api import cli
from cofoundry_api.core.crypto import KeyedHasher, SecretBox
from tests.auth.test_accounts import WallClock, _enable_totp, pilot
from tests.conftest import TEST_PASSWORD

EMAIL = "root@example.test"
REASON = "TICKET-42: identity checked on a video call"


async def _admin_with_totp(make_app, api_client_factory, create_user, **make_kw):
    clock = WallClock()
    app, c = make_app(overrides={"auth_options": {"wall_clock": clock}}, **make_kw)
    user = await create_user(EMAIL, ["admin"], container_override=c, **pilot())
    client = api_client_factory(app)
    await client.login(EMAIL)
    await _enable_totp(client, c, clock)
    return app, c, user, client


async def test_reset_mfa_turns_two_step_off_and_ends_every_session(make_app, api_client_factory,
                                                                   create_user):
    app, c, user, client = await _admin_with_totp(make_app, api_client_factory, create_user)
    await c.mongo.db["users"].update_one({"emailLower": EMAIL}, {"$set": {"mfaFailures": 7}})
    before = await c.identity.find_user_by_id(user.id)
    assert before.mfa_enabled
    code = await cli._reset_mfa(c.settings, "  ROOT@example.test ", REASON, assume_yes=True,
                                sender=c.email)
    assert code == 0
    after = await c.identity.find_user_by_id(user.id)
    assert not after.mfa_enabled and after.recovery_code_hashes == [] and after.mfa_failures == 0
    assert after.auth_version == before.auth_version + 1
    assert await c.mongo.db["sessions"].count_documents({"userId": ObjectId(user.id)}) == 0
    assert (await client.get("/me")).status_code == 401
    (event,) = [e async for e in c.mongo.db["audit_events"].find({"action": "admin.mfa_reset"})]
    assert event["actorId"] is None and event["metadata"]["actor"] == "cli"
    assert event["metadata"]["reason"] == REASON and event["targetId"] == user.id
    notice = [m for m in c.email.sent if m.subject.startswith("Two-step verification was reset")]
    assert len(notice) == 1 and notice[0].to == EMAIL
    # they can sign in with the password alone and enrol again
    fresh = api_client_factory(app)
    r = await fresh.login(EMAIL)
    assert r.status_code == 200 and r.json()["data"]["mfaRequired"] is False


async def test_reset_mfa_needs_a_reason_and_a_confirmation(make_app, api_client_factory,
                                                          create_user, capsys):
    _, c, user, _ = await _admin_with_totp(make_app, api_client_factory, create_user)
    assert await cli._reset_mfa(c.settings, EMAIL, "lost", assume_yes=True) == 2
    assert await cli._reset_mfa(c.settings, "nobody@example.test", REASON, assume_yes=True) == 1
    answers = iter(["someone-else@example.test"])
    assert await cli._reset_mfa(c.settings, EMAIL, REASON, prompt=lambda _: next(answers)) == 1
    assert (await c.identity.find_user_by_id(user.id)).mfa_enabled  # nothing changed
    assert not [e async for e in c.mongo.db["audit_events"].find({"action": "admin.mfa_reset"})]
    answers = iter([EMAIL.upper()])
    assert await cli._reset_mfa(c.settings, EMAIL, REASON, prompt=lambda _: next(answers),
                                sender=c.email) == 0
    assert not (await c.identity.find_user_by_id(user.id)).mfa_enabled
    assert await cli._reset_mfa(c.settings, EMAIL, REASON, assume_yes=True) == 0  # idempotent
    assert "nothing changed" in capsys.readouterr().out


def test_cli_parser_knows_the_new_commands():
    args = cli.build_parser().parse_args(["reset-mfa", EMAIL, "--reason", REASON, "--yes"])
    assert (args.cmd, args.email, args.reason, args.yes) == ("reset-mfa", EMAIL, REASON, True)
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["reset-mfa", EMAIL])  # --reason is required
    assert cli.build_parser().parse_args(["rotate-data-key", "--dry-run"]).dry_run is True


async def test_create_admin_is_audited(make_app, settings_factory):
    _, c = make_app()
    assert await cli._create_admin(c.settings, "New.Admin@example.test", "New Admin",
                                   read_password=lambda _: TEST_PASSWORD) == 0
    user = await c.identity.find_user_by_email("new.admin@example.test")
    assert user.roles == ["admin"]
    (event,) = [e async for e in c.mongo.db["audit_events"].find({"action": "admin.created"})]
    assert event["targetId"] == user.id and event["metadata"]["actor"] == "cli"


async def test_rotate_data_key_reseals_every_seed(make_app, api_client_factory, create_user,
                                                  settings_factory, capsys):
    k1, k2 = secrets.token_bytes(32), secrets.token_bytes(32)

    def b64(k: bytes) -> str:
        return base64.urlsafe_b64encode(k).rstrip(b"=").decode()

    old = settings_factory(DATA_ENCRYPTION_KEY=b64(k1))
    _, c, user, _ = await _admin_with_totp(make_app, api_client_factory, create_user,
                                           settings=old)
    pending = await create_user("pending@example.test", ["founder"], container_override=c,
                                **pilot())
    await c.mongo.db["users"].update_one(  # a setup that was started but not finished
        {"emailLower": "pending@example.test"},
        {"$set": {"totpPendingSecretEnc": SecretBox(k1).seal("PENDINGSEED",
                                                             f"totp-pending:{pending.id}")}})
    new = settings_factory(DATA_ENCRYPTION_KEY=b64(k2), DATA_ENCRYPTION_KEYS_PREVIOUS=b64(k1))

    assert await cli._rotate_data_key(new, dry_run=True) == 0
    assert "would re-seal 2" in capsys.readouterr().out
    sealed = (await c.identity.find_user_by_id(user.id)).totp_secret_enc
    with pytest.raises(ValueError):
        SecretBox(k2).open(sealed, f"totp:{user.id}")  # dry run changed nothing

    assert await cli._rotate_data_key(new) == 0
    out = capsys.readouterr().out
    assert "re-sealed 2" in out and "keyed with a previous key" in out
    seed = SecretBox(k2).open((await c.identity.find_user_by_id(user.id)).totp_secret_enc,
                              f"totp:{user.id}")
    assert seed == SecretBox(k1).open(sealed, f"totp:{user.id}")
    assert SecretBox(k2).open((await c.identity.find_user_by_id(pending.id)).totp_pending_secret_enc,
                              f"totp-pending:{pending.id}") == "PENDINGSEED"
    assert await cli._rotate_data_key(new) == 0
    assert "re-sealed 0, already on the primary key 2" in capsys.readouterr().out
    # a seed no configured key opens is reported (exit 1), never silently dropped
    assert await cli._rotate_data_key(settings_factory(DATA_ENCRYPTION_KEY=b64(k1))) == 1
    assert KeyedHasher.key_id_of((await c.identity.find_user_by_id(user.id)).recovery_code_hashes[0]) \
        == KeyedHasher("recovery-codes/v1", k1).key_ids[0]
