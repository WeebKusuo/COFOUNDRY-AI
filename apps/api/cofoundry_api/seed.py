"""Demo seeding (port of apps/server/src/db/{seed,seed-cli,demo-accounts}.ts).

Idempotent demo seeding by seedKey (Section 26). Refuses outside DEMO_MODE and refuses any
database that holds pilot accounts. Re-running produces the same state; a changed demo password
re-hashes and bumps authVersion so old sessions stop working.

    python -m cofoundry_api.cli seed            create or update the shared demo accounts
    python -m cofoundry_api.cli seed --reset    remove demo accounts first (asks to confirm;
                                                --yes for non-interactive use)

Never touches pilot accounts.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from bson import ObjectId

from .auth.models import UserRecord
from .auth.store import IdentityStore
from .briefs.models import BriefDraftFields
from .briefs.store import BriefStore
from .core.crypto import PasswordPolicyError, assert_password_policy, hash_password, verify_password
from .core.logs import get_logger
from .core.models import new_id, utcnow
from .db.migrations import migration_status
from .db.mongo import Mongo, connect_mongo
from .profiles.models import (
    CandidateProfileFields,
    FounderProfileFields,
    ProjectRecord,
    SkillEntry,
)
from .profiles.service import discovery_key
from .profiles.store import ProfileStore
from .resumes.storage import LocalFileStorage
from .shared import PROFILE_DISCLOSURE_POLICY_VERSION, brief_publish_gaps, has_skill_gap

log = get_logger("seed")


class SeedRefusedError(Exception):
    pass


# ------------------------------------------------------------------ demo fixtures
@dataclass(frozen=True)
class DemoAccount:
    seed_key: str
    email: str
    display_name: str
    roles: tuple[str, ...]


DEMO_COHORT_ID = "demo-v3.0"
DEMO_EMAIL_DOMAIN = "demo.cofoundry.test"


def _at(local: str) -> str:
    return f"{local}@{DEMO_EMAIL_DOMAIN}"


#: Seeded demo identities (Section 26). Shared demo accounts for the controlled demo, labelled
#: "demo account" in the UI and never reused for real users. Candidate names follow the
#: PayPilot matching fixture.
DEMO_ACCOUNTS: tuple[DemoAccount, ...] = (
    DemoAccount("demo:founder:paypilot", _at("founder"), "Rohan (PayPilot)", ("founder",)),
    DemoAccount("demo:candidate:asha", _at("asha"), "Asha", ("candidate",)),
    DemoAccount("demo:candidate:dev", _at("dev"), "Dev", ("candidate",)),
    DemoAccount("demo:candidate:isha", _at("isha"), "Isha", ("candidate",)),
    DemoAccount("demo:candidate:kabir", _at("kabir"), "Kabir", ("candidate",)),
    DemoAccount("demo:candidate:mira", _at("mira"), "Mira", ("candidate",)),
    DemoAccount("demo:candidate:nila", _at("nila"), "Nila", ("candidate",)),
    DemoAccount("demo:candidate:hidden", _at("hidden"), "Hidden candidate", ("candidate",)),
    DemoAccount("demo:moderator", _at("moderator"), "Demo moderator", ("moderator",)),
)

#: Development-only default; production seeding requires SEED_DEMO_PASSWORD explicitly.
DEV_DEFAULT_DEMO_PASSWORD = "cofoundry-demo-2026"

_PAYMENTS_PROJECT = {
    "title": "Payments reconciliation API",
    "description": (
        "Node.js and Express service exposing REST endpoints that reconcile bank statement "
        "lines with ledger entries, with idempotent imports."
    ),
    "skillTags": ["nodejs", "rest-api"],
    "url": None,
}

#: Section 26 PayPilot matching fixture, stored as the demo candidates' profiles. Candidate
#: inputs are exactly the fixture's (skills, levels, hours, months, interests, project tags);
#: headlines, bios and project wording are illustrative seeded text.
_ASHA: dict[str, Any] = {
    "headline": "Backend developer building reliable Node.js APIs",
    "bio": "I enjoy designing small, well-tested services and documenting them so others can "
           "build on them.",
    "skills": [{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 3}],
    "industryTags": ["fintech"],
    "missionTags": ["reliability", "automation"],
    "availableHoursPerWeek": 10,
    "commitmentMonths": 3,
    "projects": [_PAYMENTS_PROJECT],
    "discoverable": True,
}

DEMO_CANDIDATE_PROFILES: dict[str, dict[str, Any]] = {
    "demo:candidate:asha": _ASHA,
    "demo:candidate:dev": {
        "headline": "API developer learning Node.js in depth",
        "bio": "Comfortable designing REST resources; growing my Node.js runtime knowledge.",
        "skills": [{"skillId": "nodejs", "level": 2}, {"skillId": "rest-api", "level": 3}],
        "industryTags": ["fintech"],
        "missionTags": ["reliability"],
        "availableHoursPerWeek": 8,
        "commitmentMonths": 3,
        "projects": [{
            "title": "Invoice status REST API",
            "description": (
                "Designed resource endpoints, validation and error responses for an invoice "
                "tracking API used in a course project."
            ),
            "skillTags": ["rest-api"],
            "url": None,
        }],
        "discoverable": True,
    },
    "demo:candidate:isha": {**_ASHA, "headline": "Node.js developer", "projects": []},
    "demo:candidate:kabir": {
        **_ASHA, "headline": "Node.js developer with limited hours", "availableHoursPerWeek": 6,
    },
    "demo:candidate:mira": {
        **_ASHA,
        "headline": "Node.js developer",
        "skills": [{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 2}],
    },
    "demo:candidate:nila": {
        **_ASHA, "headline": "Node.js developer, two-month window", "commitmentMonths": 2,
    },
    "demo:candidate:hidden": {**_ASHA, "headline": "Not looking right now", "discoverable": False},
}

DEMO_FOUNDER_PROFILES: dict[str, dict[str, Any]] = {
    "demo:founder:paypilot": {
        "bio": "Founder of PayPilot, a payments reliability tool for small Indian businesses. "
               "Looking for a backend contributor for a bounded trial.",
        "companyUrl": "https://paypilot.example",
    },
}


@dataclass(frozen=True)
class DemoBrief:
    seed_key: str
    founder_seed_key: str
    fields: dict[str, Any]


#: Section 26 PayPilot brief: contributor/backend-node-v1; remote; hours 8, months 3;
#: mandatoryAvailability=true, mandatoryCommitment=false; fintech; reliability + automation;
#: Node 4 / importance 2 / team 2 / preferred; REST 3 / importance 1 / team 0 / mandatory;
#: paid INR 2,000 (amountMinor 200000), due 7 days, method note as specified; creator-owned IP.
#: Title, teaser, problem and solution are fixture text (the contract does not prescribe them).
DEMO_BRIEFS: tuple[DemoBrief, ...] = (
    DemoBrief(
        seed_key="demo:brief:paypilot",
        founder_seed_key="demo:founder:paypilot",
        fields={
            "title": "PayPilot payment reconciliation API",
            "teaser": (
                "PayPilot helps small Indian businesses match UPI and bank payments to invoices. "
                "We need a backend contributor to harden our Node.js reconciliation API in a "
                "bounded trial."
            ),
            "problem": (
                "Small merchants reconcile UPI and bank-transfer payments by hand. Our current "
                "matching service misses partial payments and processes repeated webhooks "
                "inconsistently, so merchants see duplicate or missing ledger entries."
            ),
            "solution": (
                "A REST reconciliation service in Node.js with idempotent webhook ingestion, "
                "partial-payment matching rules and an audit trail, backed by MongoDB. The trial "
                "focuses on the webhook ingestion path."
            ),
            "industryTags": ["fintech"],
            "missionTags": ["reliability", "automation"],
            "teamSkills": [{"skillId": "nodejs", "level": 2}, {"skillId": "rest-api", "level": 0}],
            "requiredSkills": [
                {"skillId": "nodejs", "level": 4, "importance": 2, "mandatory": False},
                {"skillId": "rest-api", "level": 3, "importance": 1, "mandatory": True},
            ],
            "hoursRequiredPerWeek": 8,
            "commitmentMonths": 3,
            "mandatoryAvailability": True,
            "mandatoryCommitment": False,
            "compensation": {
                "type": "paid",
                "amountMinor": 200_000,
                "paymentDueDays": 7,
                "methodNote": "External bank/UPI transfer agreed directly.",
                "benefitDescription": "",
            },
        },
    ),
)


# ------------------------------------------------------------------ seeding
@dataclass
class SeedSummary:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: int = 0
    profiles_created: int = 0
    briefs_created: int = 0


async def seed_demo(
    mongo: Mongo,
    *,
    demo_mode: bool,
    password: str,
    reset: bool = False,
    accounts: Sequence[DemoAccount] | None = None,
    delete_resume_file: Callable[[str], Awaitable[None]] | None = None,
    now: Callable[[], datetime] = utcnow,
) -> SeedSummary:
    """Seeds (or with ``reset``, first deletes and then recreates) the demo accounts, their
    fixture profiles and the Section 26 brief. ``delete_resume_file`` removes stored resume
    originals on reset (they live outside MongoDB)."""
    if not demo_mode:
        raise SeedRefusedError("Seeding is only allowed with DEMO_MODE=true.")
    assert_password_policy(password)
    status = await migration_status(mongo)
    if not status["upToDate"]:
        pending = ", ".join(str(p) for p in status["pending"])  # type: ignore[union-attr]
        raise SeedRefusedError(f"Run migrations first (pending: {pending}).")

    db = mongo.db
    users = db["users"]
    if await users.find_one({"accountMode": "pilot"}, {"_id": 1}):
        raise SeedRefusedError("This database contains pilot accounts; demo seeding is refused.")

    summary = SeedSummary()
    accounts = list(accounts if accounts is not None else DEMO_ACCOUNTS)

    if reset:
        ids = [d["_id"] async for d in users.find({"accountMode": "demo"}, {"_id": 1})]
        q_user = {"userId": {"$in": ids}}
        await db["sessions"].delete_many(q_user)
        await db["candidate_profiles"].delete_many(q_user)
        await db["founder_profiles"].delete_many(q_user)
        await db["consent_records"].delete_many(q_user)
        await db["startup_briefs"].delete_many({"founderUserId": {"$in": ids}})
        await db["recommendation_batches"].delete_many({"founderUserId": {"$in": ids}})
        await db["idempotency_records"].delete_many({"actorUserId": {"$in": ids}})
        async for r in db["candidate_resumes"].find(
            {"userId": {"$in": ids}, "current": {"$ne": None}}, {"current.storageKey": 1}
        ):
            key = (r.get("current") or {}).get("storageKey")
            if key and delete_resume_file is not None:
                await delete_resume_file(key)
        await db["candidate_resumes"].delete_many(q_user)
        res = await users.delete_many({"_id": {"$in": ids}})
        summary.removed = res.deleted_count
        log.info("demo accounts removed", removed=summary.removed)

    identity = IdentityStore(mongo)
    for account in accounts:
        email_lower = account.email.lower()
        existing = await users.find_one({"seedKey": account.seed_key})
        if existing is None:
            at = now()
            await identity.create_user(UserRecord(
                id=new_id(),
                seed_key=account.seed_key,
                email_lower=email_lower,
                password_hash=await hash_password(password),
                display_name=account.display_name,
                roles=list(account.roles),  # type: ignore[arg-type]
                cohort_id=DEMO_COHORT_ID,
                status="active",
                account_mode="demo",
                auth_version=1,
                email_verified_at=None,
                created_at=at,
                updated_at=at,
            ))
            summary.created.append(email_lower)
            continue

        changes: dict[str, Any] = {}
        auth_version = int(existing.get("authVersion", 1))
        for key, value in (("emailLower", email_lower), ("displayName", account.display_name),
                           ("cohortId", DEMO_COHORT_ID)):
            if existing.get(key) != value:
                changes[key] = value
        if sorted(existing.get("roles") or []) != sorted(account.roles):
            changes["roles"] = list(account.roles)
            auth_version += 1
        if existing.get("status") != "active" or existing.get("accountMode") != "demo":
            changes["status"] = "active"
            changes["accountMode"] = "demo"
        if existing.get("emailVerifiedAt") is not None:
            changes["emailVerifiedAt"] = None
        if not await verify_password(existing.get("passwordHash") or "", password):
            changes["passwordHash"] = await hash_password(password)
            auth_version += 1
        if changes:
            if auth_version != int(existing.get("authVersion", 1)):
                changes["authVersion"] = auth_version
            changes["updatedAt"] = now()
            await users.update_one({"_id": existing["_id"]}, {"$set": changes})
            summary.updated.append(email_lower)
        else:
            summary.unchanged.append(email_lower)

    summary.profiles_created = await _seed_demo_profiles(mongo, accounts, now)
    summary.briefs_created = await _seed_demo_briefs(mongo, now)
    return summary


async def _seed_demo_profiles(
    mongo: Mongo, accounts: Sequence[DemoAccount], now: Callable[[], datetime]
) -> int:
    """Creates the fixture profiles for demo accounts that have none yet (revision 1).
    Existing profiles are left alone so demo edits survive a re-run; ``--reset`` recreates
    them. Consent is written before a profile is made discoverable, matching ProfileService."""
    store = ProfileStore(mongo, now=now)
    created = 0
    at = now()
    for account in accounts:
        user = await mongo.db["users"].find_one({"seedKey": account.seed_key}, {"_id": 1})
        if user is None:
            continue
        uid = str(user["_id"])
        candidate = DEMO_CANDIDATE_PROFILES.get(account.seed_key)
        if candidate is not None and await store.find_candidate(uid) is None:
            if candidate["discoverable"]:
                await store.grant_consent(discovery_key(uid), PROFILE_DISCLOSURE_POLICY_VERSION, at)
            fields = CandidateProfileFields(
                headline=candidate["headline"],
                bio=candidate["bio"],
                skills=[SkillEntry(skill_id=s["skillId"], level=s["level"])
                        for s in candidate["skills"]],
                industry_tags=list(candidate["industryTags"]),
                mission_tags=list(candidate["missionTags"]),
                available_hours_per_week=candidate["availableHoursPerWeek"],
                commitment_months=candidate["commitmentMonths"],
                opportunity_types=["contributor"],
                projects=[
                    ProjectRecord(
                        id=str(ObjectId()), title=p["title"], description=p["description"],
                        skill_tags=list(p["skillTags"]), url=p["url"],
                        evidence_status="project_linked" if p["url"] else "self_reported",
                    )
                    for p in candidate["projects"]
                ],
                discovery_enabled=candidate["discoverable"],
            )
            if await store.save_candidate(uid, 0, fields) != "conflict":
                created += 1
        founder = DEMO_FOUNDER_PROFILES.get(account.seed_key)
        if founder is not None and await store.find_founder(uid) is None:
            saved = await store.save_founder(
                uid, 0, FounderProfileFields(bio=founder["bio"], company_url=founder["companyUrl"])
            )
            if saved != "conflict":
                created += 1
    return created


async def _seed_demo_briefs(mongo: Mongo, now: Callable[[], datetime]) -> int:
    """Creates the Section 26 briefs that do not exist yet (by seedKey) as published version 1.
    Existing briefs are never modified: published briefs are immutable."""
    store = BriefStore(mongo, now=now)
    created = 0
    for brief in DEMO_BRIEFS:
        if await store.col.find_one({"seedKey": brief.seed_key}, {"_id": 1}):
            continue
        founder = await mongo.db["users"].find_one({"seedKey": brief.founder_seed_key}, {"_id": 1})
        if founder is None:
            continue
        if brief_publish_gaps(brief.fields) or not has_skill_gap(brief.fields):
            raise RuntimeError(f"Demo brief {brief.seed_key} does not pass the publish validator.")
        await store.insert_seeded(brief.seed_key, str(founder["_id"]),
                                  BriefDraftFields.model_validate(brief.fields), now())
        created += 1
    return created


# ------------------------------------------------------------------ CLI
async def run_seed_cli(settings, *, reset: bool, assume_yes: bool) -> int:
    """``python -m cofoundry_api.cli seed [--reset] [--yes]``."""
    env_password = (os.environ.get("SEED_DEMO_PASSWORD") or "").strip()
    password = env_password or ("" if settings.is_production else DEV_DEFAULT_DEMO_PASSWORD)
    if not password:
        print("Set SEED_DEMO_PASSWORD to seed in production.", file=sys.stderr)
        return 1
    if reset and not assume_yes:
        try:
            answer = input('Delete and recreate ALL demo accounts? Type "reset": ')
        except EOFError:
            answer = ""
        if answer.strip() != "reset":
            print("Reset cancelled.", file=sys.stderr)
            return 1

    mongo = connect_mongo(settings.mongodb_uri)
    storage = LocalFileStorage(settings.resume_storage_dir)
    try:
        summary = await seed_demo(
            mongo, demo_mode=settings.demo_mode, password=password, reset=reset,
            delete_resume_file=storage.delete,
        )
    except (SeedRefusedError, PasswordPolicyError) as err:
        print(str(err), file=sys.stderr)
        return 1
    except Exception as err:  # noqa: BLE001
        print(f"Seed failed: {err}", file=sys.stderr)
        return 1
    finally:
        await mongo.client.close()
    log.info(
        "demo accounts seeded",
        created=len(summary.created), updated=len(summary.updated),
        unchanged=len(summary.unchanged), removed=summary.removed,
        profilesCreated=summary.profiles_created, briefsCreated=summary.briefs_created,
    )
    source = "" if env_password else ", development default"
    lines = "\n".join(f"  {'+'.join(a.roles):<10} {a.email}" for a in DEMO_ACCOUNTS)
    print(f"Demo accounts (password from SEED_DEMO_PASSWORD{source}):\n{lines}")
    return 0
