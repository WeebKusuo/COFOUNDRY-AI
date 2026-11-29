"""Operator commands.

    python -m cofoundry_api.cli migrate            apply pending migrations
    python -m cofoundry_api.cli status             show migration status
    python -m cofoundry_api.cli seed [--reset]     demo data (DEMO_MODE=true only)
    python -m cofoundry_api.cli create-admin EMAIL NAME   provision an admin (password prompt)
    python -m cofoundry_api.cli reset-mfa EMAIL --reason "TICKET-123: identity checked by call"
                                                   turn off two-step verification for a person
                                                   who lost both the authenticator and every
                                                   recovery code (the last-admin case; admins
                                                   use POST /admin/users/{id}/mfa/reset)
    python -m cofoundry_api.cli rotate-data-key [--dry-run]
                                                   re-encrypt every TOTP seed with
                                                   DATA_ENCRYPTION_KEY after a key change

Security-relevant commands write an audit event (actor "cli") at warning level.

Key rotation: put the new key in DATA_ENCRYPTION_KEY and the old one in
DATA_ENCRYPTION_KEYS_PREVIOUS, restart (everything keeps working: old seeds open and are
re-sealed on use), run ``rotate-data-key``, and keep the old key listed while
``rotate-data-key`` still reports recovery codes keyed with it (one-way digests cannot be
re-keyed; they move to the new key when people regenerate their codes).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable

from .config import ConfigError, load_settings
from .core.logs import configure_logging, get_logger
from .db.migrations import migration_status, run_migrations
from .db.mongo import connect_mongo

log = get_logger("cli")


async def _migrate(settings) -> int:
    m = connect_mongo(settings.mongodb_uri)
    try:
        applied = await run_migrations(m)
        print(f"applied: {applied or 'nothing (up to date)'}")
        return 0
    finally:
        await m.client.close()


async def _status(settings) -> int:
    m = connect_mongo(settings.mongodb_uri)
    try:
        print(await migration_status(m))
        return 0
    finally:
        await m.client.close()


async def _create_admin(settings, email: str, name: str, *,
                        read_password: Callable[[str], str] = getpass.getpass) -> int:
    from .auth.models import UserRecord
    from .auth.service import normalize_email
    from .auth.store import EmailTaken, IdentityStore
    from .core.audit import AuditLog
    from .core.crypto import PasswordPolicyError, hash_password
    from .core.models import new_id, utcnow

    password = read_password("Password (12-128 characters): ")
    if password != read_password("Repeat: "):
        print("passwords differ", file=sys.stderr)
        return 1
    m = connect_mongo(settings.mongodb_uri)
    try:
        now = utcnow()
        user = UserRecord(
            id=new_id(), email_lower=normalize_email(email), password_hash=await hash_password(password),
            display_name=name, roles=["admin"], cohort_id=settings.default_cohort_id, status="active",
            account_mode="pilot", auth_version=1, email_verified_at=now, created_at=now,
            updated_at=now, password_changed_at=now,
        )
        await IdentityStore(m).create_user(user)
        # A new privileged account is a security event: audited like admin actions.
        await AuditLog(m).record(actor_id=None, action="admin.created", target_type="user",
                                 target_id=user.id, metadata={"actor": "cli", "roles": "admin"},
                                 level="warning")
        print(f"admin created: {user.id} — sign in and turn on two-step verification")
        return 0
    except PasswordPolicyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except EmailTaken:
        print("an account with that email exists", file=sys.stderr)
        return 1
    finally:
        await m.client.close()


REASON_MIN, REASON_MAX = 10, 200


async def _reset_mfa(settings, email: str, reason: str, *, assume_yes: bool = False,
                     prompt: Callable[[str], str] = input, sender=None) -> int:
    """Operator reset of two-step verification (SECURITY.md "Lost authenticator and recovery
    codes"): only after the person's identity was checked out of band. Turns TOTP off and clears
    its failure streak and lock (``IdentityStore.disable_totp``, which bumps authVersion), ends
    every session, audits ``admin.mfa_reset`` (the action the administrators' route records;
    here with actor "cli" and the reason) and emails the account a security notice so an
    unrequested reset does not go unnoticed."""
    from .auth.service import normalize_email
    from .auth.store import IdentityStore
    from .auth.tokens import EmailTokenStore
    from .core.audit import AuditLog
    from .core.email import EmailSender, OutgoingEmail

    reason = " ".join(reason.split())
    if not REASON_MIN <= len(reason) <= REASON_MAX:
        print(f"--reason must be {REASON_MIN}-{REASON_MAX} characters: the support ticket and how "
              "the person's identity was checked (no personal data)", file=sys.stderr)
        return 2
    m = connect_mongo(settings.mongodb_uri)
    try:
        store = IdentityStore(m)
        user = await store.find_user_by_email(normalize_email(email))
        if user is None:
            print("no account with that email", file=sys.stderr)
            return 1
        if not (user.mfa_enabled or user.totp_pending_secret_enc or user.mfa_failures
                or user.mfa_locked_at):
            print("two-step verification is not on for this account; nothing changed")
            return 0
        if not assume_yes:
            answer = prompt(f"Turn off two-step verification for {user.email_lower} "
                            f"(roles: {', '.join(user.roles)}) and sign out every device? "
                            "Type the email address to confirm: ")
            if normalize_email(answer) != user.email_lower:
                print("cancelled; nothing changed", file=sys.stderr)
                return 1
        await store.disable_totp(user.id)
        ended = await store.delete_sessions_for_user(user.id)
        # A reset link that leaked before the recovery must not outlive it.
        await EmailTokenStore(m).retire(user.id, "reset_password")
        await AuditLog(m).record(
            actor_id=None, action="admin.mfa_reset", target_type="user", target_id=user.id,
            metadata={"actor": "cli", "reason": reason, "sessionsEnded": ended},
            level="warning",
        )
        if user.account_mode != "demo":
            mail = OutgoingEmail(
                to=user.email_lower,
                subject="Two-step verification was reset on your CoFoundry AI account",
                text=(
                    "Hi,\n\nAt a support request, two-step verification was turned off for your "
                    "account and every device was signed out. Sign in with your password and "
                    "turn two-step verification on again under Account > Security.\n\nIf you "
                    "did not ask for this, reset your password now at "
                    f"{settings.app_origin}/forgot-password and contact support."
                ),
                kind="security_notice",
            )
            if not await (sender or EmailSender(settings.email)).send(mail):
                print("warning: the security notice email could not be sent", file=sys.stderr)
        print(f"two-step verification reset for user {user.id}; {ended} session(s) ended. "
              "They sign in with their password and enrol again.")
        return 0
    finally:
        await m.client.close()


async def _rotate_data_key(settings, *, dry_run: bool = False) -> int:
    """Re-seals every TOTP seed (active and pending) with the primary DATA_ENCRYPTION_KEY and
    reports what still depends on a previous key. Exit 1 when some seed opens with no key."""
    from .auth.store import IdentityStore
    from .core.crypto import KeyedHasher, SecretBox, SecretBoxError

    keys = (settings.data_encryption_key, settings.data_encryption_keys_previous)
    box = SecretBox(*keys)
    primary_kid = KeyedHasher("recovery-codes/v1", *keys).key_ids[0]
    resealed = current = broken = 0
    codes_on_previous_key = codes_legacy = 0
    m = connect_mongo(settings.mongodb_uri)
    try:
        store = IdentityStore(m)
        async for doc in store.users_with_sealed_secrets():
            uid = str(doc["_id"])
            for field, context, pending in (("totpSecretEnc", f"totp:{uid}", False),
                                            ("totpPendingSecretEnc", f"totp-pending:{uid}", True)):
                sealed = doc.get(field)
                if not isinstance(sealed, str):
                    continue
                try:
                    plain, stale = box.open_with_status(sealed, context)
                except SecretBoxError:
                    broken += 1
                    print(f"user {uid}: {field} opens with no configured key "
                          "(they need a recovery code or `reset-mfa`)", file=sys.stderr)
                    continue
                if not stale:
                    current += 1
                elif dry_run or await store.reseal_totp_secret(uid, sealed, box.seal(plain, context),
                                                               pending=pending):
                    resealed += 1
            kids = {KeyedHasher.key_id_of(h) for h in doc.get("recoveryCodeHashes") or []}
            if None in kids:
                codes_legacy += 1
            if kids - {None, primary_kid}:
                codes_on_previous_key += 1
        verb = "would re-seal" if dry_run else "re-sealed"
        print(f"TOTP seeds: {verb} {resealed}, already on the primary key {current}, "
              f"unreadable {broken}")
        if codes_on_previous_key:
            print(f"{codes_on_previous_key} user(s) have recovery codes keyed with a previous key: "
                  "keep it in DATA_ENCRYPTION_KEYS_PREVIOUS until they regenerate their codes")
        if codes_legacy:
            print(f"{codes_legacy} user(s) still have recovery codes in the legacy unkeyed format "
                  "(they keep working; regenerating them upgrades the storage)")
        return 1 if broken else 0
    finally:
        await m.client.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cofoundry_api.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("status")
    seed = sub.add_parser("seed")
    seed.add_argument("--reset", action="store_true")
    seed.add_argument("--yes", action="store_true", help="skip the --reset confirmation")
    admin = sub.add_parser("create-admin")
    admin.add_argument("email")
    admin.add_argument("name")
    reset = sub.add_parser("reset-mfa", help="turn off two-step verification for one account")
    reset.add_argument("email")
    reset.add_argument("--reason", required=True,
                       help="support ticket and how identity was verified (stored in the audit)")
    reset.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    rotate = sub.add_parser("rotate-data-key", help="re-encrypt TOTP seeds with the primary key")
    rotate.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as err:
        print(err, file=sys.stderr)
        return 1
    configure_logging("info", "console")
    if args.cmd == "migrate":
        return asyncio.run(_migrate(settings))
    if args.cmd == "status":
        return asyncio.run(_status(settings))
    if args.cmd == "create-admin":
        return asyncio.run(_create_admin(settings, args.email, args.name))
    if args.cmd == "reset-mfa":
        return asyncio.run(_reset_mfa(settings, args.email, args.reason, assume_yes=args.yes))
    if args.cmd == "rotate-data-key":
        return asyncio.run(_rotate_data_key(settings, dry_run=args.dry_run))
    if args.cmd == "seed":
        try:
            from .seed import run_seed_cli  # provided by the profiles/briefs port
        except ImportError:
            print("seeding is not available yet", file=sys.stderr)
            return 1
        return asyncio.run(run_seed_cli(settings, reset=args.reset, assume_yes=args.yes))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
