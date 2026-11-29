# CoFoundry AI — release-readiness report

Date: 2026-11-29. Scope: the FastAPI backend migration (`apps/api`), the new product features, the
frontend integration (`apps/web`, `packages/shared`), and the security work. The work is committed on the
branch `feat/fastapi-migration` (draft pull request #1); `main` still holds the old code, which is
also tagged `old-version-before-fastapi`.

## Verdict

**Ready for review and for a staging deployment with Razorpay test keys. Not yet ready for live
money.** The code, tests and quality gates are green. Going live with real payments still needs
the external steps in "Before going live" below. None of them can be done or proven from this
environment.

## Exact test and quality-gate results (final run, current working tree)

| Suite / gate                                                 | Command                                              | Result                                                                                                                        |
| ------------------------------------------------------------ | ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Backend (pytest, real MongoDB 9.0.4 replica set)             | `npm run test:api`                                   | **1681 passed**, 0 failed, 0 skipped (437.8 s), re-run after the final test-harness change                                    |
| Web unit/integration (vitest)                                | `npm run test -w @cofoundry/web`                     | **359 passed**, 0 failed, 28 files                                                                                            |
| Shared contract (vitest)                                     | `npm run test -w @cofoundry/shared`                  | **67 passed**, 0 failed                                                                                                       |
| Speech service (unittest)                                    | `npm run test:speech`                                | **32 passed**, 0 failed                                                                                                       |
| End-to-end (Playwright, real FastAPI backend, mock payments) | `npm run test:e2e`                                   | **33 passed** in each of 2 consecutive runs (27 desktop + 6 mobile), 0 flaky. Re-run after the last harness change: 33 passed |
| TypeScript                                                   | `npm run typecheck`                                  | pass (shared, web, e2e)                                                                                                       |
| ESLint                                                       | `npm run lint`                                       | pass, 0 warnings                                                                                                              |
| Python lint (ruff)                                           | `npm run lint:api`                                   | pass                                                                                                                          |
| Formatting (Prettier)                                        | `npm run format:check`                               | pass                                                                                                                          |
| OpenAPI drift and completeness                               | `pytest tests/test_openapi.py`                       | 7 passed; 140 paths / 156 operations, every success response has a schema                                                     |
| Python dependency audit                                      | `npm run audit:api`                                  | no known vulnerabilities (hash-locked runtime)                                                                                |
| Speech dependency audit                                      | `npm run audit:speech`                               | no known vulnerabilities (requirements and installed venv)                                                                    |
| npm dependency audit (shipped code)                          | `npm run audit:web`                                  | pass. Allow-listed: 3 **low** DOMPurify advisories in the copy Monaco 0.56 vendors (allow-list expires 2027-02-28)            |
| Full pipeline                                                | `npm run verify`                                     | exit 0 (format, lint, lint:api, typecheck, all tests, build)                                                                  |
| Legacy Express backend preserved                             | `git status --short apps/server`                     | empty, untouched                                                                                                              |
| Withdrawals off                                              | `config.py: BERRY_WITHDRAWALS_ENABLED: bool = False` | confirmed                                                                                                                     |

Environment: Windows 11, Node 24.13.0, npm 11.6.2, Python 3.14.2, MongoDB 9.0.4, Playwright 1.64.1.

## What was delivered (by requirement)

| #   | Requirement                                                                                                                                                                                                                                 | Status                                                                                                                                                                    |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | Backend migrated to **Python + FastAPI**: Pydantic validation and response schemas, routing, service layer, dependency injection, migrations; same `/api/v1` contract and MongoDB documents, so the existing frontend and data keep working | Done. Every Express route has a FastAPI equivalent; Swagger UI at `/api/docs` in development                                                                              |
| 2   | Auth: sign-up, login, sessions, **RBAC** (founder, contributor, moderator, admin), **TOTP** with recovery codes, email verification, account recovery, expiry/logout/revocation, Argon2id, hashed tokens                                    | Done, plus a device-cookie lockout defence, new-device notices, MFA brute-force lock, admin and CLI MFA reset, data-key rotation                                          |
| 3   | Centralized structured logging: levels, correlation ids, redaction (no passwords, OTPs, tokens or bank details), monitoring and error tracking                                                                                              | Done. JSON logs with `requestId`/`userId`, audit trail, `/metrics` and `/ready` on loopback, optional Sentry, browser error reporting                                     |
| 4   | **Berry** (1 Berry = ₹1): wallet, top-up through a gateway, history, status, refunds, auditable double-entry ledger; not a withdrawable balance by default                                                                                  | Done. Ledger with non-negative balances, escrow, integrity check. Withdrawals implemented but **off**                                                                     |
| 5   | Compensation negotiation: offer → accept/reject/counter → finalized agreement; no pricing formula; no unpaid trial work                                                                                                                     | Done. Funded escrow, claim window when a founder cancels started work, `OfferRules` extension point, trial sprints paid only                                              |
| 6   | Razorpay: Checkout top-ups, verified webhooks, idempotency, refunds, reconciliation, receipts, tokenized payment info, RazorpayX payout details (Route vs RazorpayX evaluated)                                                              | Implemented and tested **against the mock gateway only** (see below)                                                                                                      |
| 7   | 3 free interview requests, then a paid subscription; enforced on the backend; allowance, status, renewal date and benefits shown; configurable                                                                                              | Done. Per-paid-period quota; unstarted invitations give the request back                                                                                                  |
| 8   | Assessment trust: evidence per answer, consistent rubric, executed coding tests, human review and override, reliability without fake probabilities                                                                                          | Done. Skill breakdown, evidence strength, cautions, founder-only human review. **No recordings are stored** (deliberate; transcripts, answers and code are shown instead) |
| 9   | Security review and testing                                                                                                                                                                                                                 | Done: **three independent reviews** (see below), each finding fixed and covered by a regression test                                                                      |
| 10  | Modular architecture, tests, OpenAPI, environment configuration                                                                                                                                                                             | Done. One FastAPI app (no microservices); production refuses unsafe configuration                                                                                         |

## Audit findings — all 93 accounted for

A full audit against the requirements found 93 gaps: 0 high, 22 medium, 71 low. After the
remediation, **two independent verifiers checked each one against the current code**. A
finding counts as resolved only when both agree and the fix is covered by a test.

| Outcome                                         |  Count | Findings                                                                                                                                                                                                                                                                                                                                                                 |
| ----------------------------------------------- | -----: | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Resolved (fix + test, confirmed by 2 verifiers) | **91** | all except the two below                                                                                                                                                                                                                                                                                                                                                 |
| Documented with justification                   |  **2** | **M22**: real Razorpay Checkout popups (3-D Secure, netbanking) cannot be exercised without live test keys; the COOP header part is fixed in code. **L34**: the RazorpayX VPA-validation request shape cannot be confirmed in test mode. Both are in `docs/architecture/SECURITY.md` "Accepted limitations" and the go-live checklist in `docs/operations/RUNBOOK.md` §7 |
| Unresolved                                      |  **0** |                                                                                                                                                                                                                                                                                                                                                                          |

## Security reviews

| Review                                                                                     | Confirmed findings                                                                          | State                                         |
| ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------- | --------------------------------------------- |
| 1 — auth, payments, platform                                                               | 9 (1 high: refund retry double-spend)                                                       | fixed, regression tests                       |
| 2 — interviews, collaboration, safety                                                      | 7 (1 high: submit-junk-then-cancel payout)                                                  | fixed, regression tests                       |
| 3 — fresh six-lens audit after remediation (authn, authz, money, input/DoS, frontend, ops) | 17 (0 critical/high, 10 medium, 7 low), from 28 reported; the rest were refuted by skeptics | **all 17 fixed**, each independently verified |

Details, controls and accepted limitations: `docs/architecture/SECURITY.md`.

## Remaining limitations (honest list)

1. **The real Razorpay integration is not verified.** Every payment path (Checkout, capture,
   webhooks, refunds, disputes, reconciliation, RazorpayX payouts and validation) has run only
   against the in-repo mock gateway and Razorpay's documented API shapes. Run the RUNBOOK §7
   go-live checklist with test keys in real browsers before taking money.
2. **The real AI services are not verified end to end.** Tests and E2E use the `mock` LLM, speech
   and code-execution providers. A real Groq (or other OpenAI-compatible) model, the local speech
   models and a Judge0 server must each be configured and tried once before a live demo; the mock
   interviewer repeats a question after two answers and the mock code runner returns no result.
3. **Withdrawals are disabled** (`BERRY_WITHDRAWALS_ENABLED=false`). Paying contributors out of
   pooled founder money may fall under RBI payment-aggregator rules. Confirm the settlement model
   with Razorpay and legal counsel first.
4. **Interview recordings are not stored** (privacy by design). Founders review transcripts,
   answers, code and evidence. Recording with consent would be new work.
5. **No maker-checker for admin Berry adjustments.** They are capped per adjustment and per day,
   audited and emailed, but one administrator can still act alone.
6. **Rate limits are in process memory**: one API instance only, or move them to Redis.
7. **Monaco 0.56 vendors DOMPurify 3.4.8** (3 low advisories). Upgrade to Monaco ≥ 0.58 and
   re-test the coding round.
8. **The legacy Express backend (`apps/server`)** is kept untouched as requested. It still
   carries npm advisories (body-parser, mongoose) and typecheck errors against the updated shared
   contract. It is excluded from the gates and never shipped.
9. Not implemented (pre-existing roadmap): data export (`GET /me/export`), account deletion
   (`DELETE /me`), and the Phase 15+ retention jobs.
10. **Operational:** `NODE_ENV` defaults to `development`. Production deployments must set it, and
    startup refuses unsafe public shapes otherwise. Run behind a TLS proxy with `TRUSTED_PROXY_CIDRS`.
    Configure SMTP with SPF/DKIM. Keep `DATA_ENCRYPTION_KEY` in a secret manager.

## Before going live (checklist)

- [ ] Razorpay **test keys** in staging: top-up via card with 3-D Secure, UPI, netbanking and a
      wallet, in Chrome, Firefox and Safari behind the production headers; webhooks subscribed
      (including `payment.dispute.*`); refunds and reconciliation observed end to end.
- [ ] Settlement and withdrawal rules decided (legal/RBI); only then consider enabling
      withdrawals, with a live RazorpayX validation.
- [ ] Production `.env` from `docs/operations/production.env.example`; `npm run api:setup:prod`;
      migrations; `cli create-admin` for at least two admins with TOTP.
- [ ] Decide what to do with `apps/server` (keep or remove).
- [ ] Review the working-tree changes, then commit.
