"""Section 26 PayPilot fixture (copied from apps/server/src/db/demo-accounts.ts)."""

from __future__ import annotations

from typing import Any

DEMO_COHORT_ID = "demo-v3.0"
DEMO_EMAIL_DOMAIN = "demo.cofoundry.test"


def at(local: str) -> str:
    return f"{local}@{DEMO_EMAIL_DOMAIN}"


DEMO_ACCOUNTS: list[dict[str, Any]] = [
    {"seedKey": "demo:founder:paypilot", "email": at("founder"),
     "displayName": "Rohan (PayPilot)", "roles": ["founder"]},
    {"seedKey": "demo:candidate:asha", "email": at("asha"), "displayName": "Asha", "roles": ["candidate"]},
    {"seedKey": "demo:candidate:dev", "email": at("dev"), "displayName": "Dev", "roles": ["candidate"]},
    {"seedKey": "demo:candidate:isha", "email": at("isha"), "displayName": "Isha", "roles": ["candidate"]},
    {"seedKey": "demo:candidate:kabir", "email": at("kabir"), "displayName": "Kabir", "roles": ["candidate"]},
    {"seedKey": "demo:candidate:mira", "email": at("mira"), "displayName": "Mira", "roles": ["candidate"]},
    {"seedKey": "demo:candidate:nila", "email": at("nila"), "displayName": "Nila", "roles": ["candidate"]},
    {"seedKey": "demo:candidate:hidden", "email": at("hidden"),
     "displayName": "Hidden candidate", "roles": ["candidate"]},
    {"seedKey": "demo:moderator", "email": at("moderator"),
     "displayName": "Demo moderator", "roles": ["moderator"]},
]

PAYMENTS_PROJECT = {
    "title": "Payments reconciliation API",
    "description": (
        "Node.js and Express service exposing REST endpoints that reconcile bank statement lines "
        "with ledger entries, with idempotent imports."
    ),
    "skillTags": ["nodejs", "rest-api"],
    "url": None,
}

ASHA = {
    "headline": "Backend developer building reliable Node.js APIs",
    "bio": (
        "I enjoy designing small, well-tested services and documenting them so others can build "
        "on them."
    ),
    "skills": [{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 3}],
    "industryTags": ["fintech"],
    "missionTags": ["reliability", "automation"],
    "availableHoursPerWeek": 10,
    "commitmentMonths": 3,
    "projects": [PAYMENTS_PROJECT],
    "discoverable": True,
}

DEMO_CANDIDATE_PROFILES: dict[str, dict[str, Any]] = {
    "demo:candidate:asha": ASHA,
    "demo:candidate:dev": {
        "headline": "API developer learning Node.js in depth",
        "bio": "Comfortable designing REST resources; growing my Node.js runtime knowledge.",
        "skills": [{"skillId": "nodejs", "level": 2}, {"skillId": "rest-api", "level": 3}],
        "industryTags": ["fintech"],
        "missionTags": ["reliability"],
        "availableHoursPerWeek": 8,
        "commitmentMonths": 3,
        "projects": [
            {
                "title": "Invoice status REST API",
                "description": (
                    "Designed resource endpoints, validation and error responses for an invoice "
                    "tracking API used in a course project."
                ),
                "skillTags": ["rest-api"],
                "url": None,
            }
        ],
        "discoverable": True,
    },
    "demo:candidate:isha": {**ASHA, "headline": "Node.js developer", "projects": []},
    "demo:candidate:kabir": {
        **ASHA, "headline": "Node.js developer with limited hours", "availableHoursPerWeek": 6,
    },
    "demo:candidate:mira": {
        **ASHA,
        "headline": "Node.js developer",
        "skills": [{"skillId": "nodejs", "level": 4}, {"skillId": "rest-api", "level": 2}],
    },
    "demo:candidate:nila": {
        **ASHA, "headline": "Node.js developer, two-month window", "commitmentMonths": 2,
    },
    "demo:candidate:hidden": {**ASHA, "headline": "Not looking right now", "discoverable": False},
}

PAYPILOT_FIELDS: dict[str, Any] = {
    "title": "PayPilot payment reconciliation API",
    "teaser": (
        "PayPilot helps small Indian businesses match UPI and bank payments to invoices. We need "
        "a backend contributor to harden our Node.js reconciliation API in a bounded trial."
    ),
    "problem": (
        "Small merchants reconcile UPI and bank-transfer payments by hand. Our current matching "
        "service misses partial payments and processes repeated webhooks inconsistently, so "
        "merchants see duplicate or missing ledger entries."
    ),
    "solution": (
        "A REST reconciliation service in Node.js with idempotent webhook ingestion, "
        "partial-payment matching rules and an audit trail, backed by MongoDB. The trial focuses "
        "on the webhook ingestion path."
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
}
