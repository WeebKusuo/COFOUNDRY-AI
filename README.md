# CoFoundry AI

**Find the people your startup is missing. Test the fit. Build together.**

[![CI](https://github.com/WeebKusuo/COFOUNDRY-AI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/WeebKusuo/COFOUNDRY-AI/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/WeebKusuo/COFOUNDRY-AI?label=release)](https://github.com/WeebKusuo/COFOUNDRY-AI/tags)

CoFoundry AI helps early-stage founders find technical contributors and decide on evidence, not
gut feel. A founder publishes a brief and is matched with candidates by a deterministic, fully
explained score. Candidates are assessed in an AI-led technical interview. Both sides then agree paid
work in **Berry** (1 Berry = ₹1), backed by a double-entry ledger and escrow.

---

## How it works

1. **Brief.** The founder publishes a startup brief with fixed terms and the skills needed.
2. **Match.** A deterministic engine (`match-v3.0`, no AI) ranks candidates with hard gates and
   shows every score factor.
3. **Interview.** The candidate takes an adaptive, resume-aware voice or text interview with a
   coding round in a sandbox. Both sides receive an evidence-based report.
4. **Collaborate.** The two sides negotiate an offer and fund it in Berry. They run a paid
   trial sprint, with criterion-by-criterion review and two-party sign-off.
5. **Stay safe.** Users can block and report others. Moderators work a case queue, and every
   look at evidence is recorded in an audit trail.

## Features

| Area           | What is included                                                                                                                                                                  |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Accounts       | Sign-up with email verification, password reset, Argon2id passwords, HttpOnly sessions, CSRF protection, TOTP two-step verification, roles (founder, candidate, moderator, admin) |
| Profiles       | Skills with levels, projects, availability, versioned discovery consent, private resume PDFs with redaction                                                                       |
| Matching       | Hard gates, exact scoring, 15-minute recommendation batches, privacy re-checks on every read                                                                                      |
| AI interviews  | Live interview room, speech-to-text (faster-whisper), text-to-speech (Piper), Monaco coding round on Judge0, durable evaluation jobs, human review of scores                      |
| Payments       | Berry wallet, double-entry ledger, escrow, Razorpay top-ups, refunds and reconciliation, RazorpayX payouts, founder plan (3 free interviews, then a subscription)                 |
| Collaboration  | Collaboration requests, matches, offer negotiation, versioned paid trial sprints, submissions and reviews                                                                         |
| Trust & safety | Blocking, reports, corrections, a moderator case queue, quarantine, suspension, a full audit trail                                                                                |
| Admin          | Admin console for users, roles and Berry adjustments. Two-step verification is required for privileged roles in production.                                                       |

No video is analysed. The optional camera self-view is shown only to the candidate and is never
recorded or uploaded. Equity is never processed.

## Tech stack

| Layer    | Technology                                                                                                             |
| -------- | ---------------------------------------------------------------------------------------------------------------------- |
| Backend  | Python 3.12+, FastAPI, Pydantic 2, PyMongo (async), MongoDB replica set                                                |
| Frontend | React 19, TypeScript, Vite 8, Tailwind CSS 4, React Router 7, TanStack Query 5, Monaco Editor                          |
| AI       | Any OpenAI-compatible LLM (Groq recommended), faster-whisper and Piper in a separate speech service, Judge0 CE sandbox |
| Payments | Razorpay (Checkout, Orders, Refunds, Webhooks), RazorpayX payouts                                                      |
| Quality  | pytest, ruff, Vitest, Testing Library, Playwright, ESLint, Prettier, GitHub Actions                                    |

The interface follows **Design System v1**, a dark editorial theme
([spec](design/redesign/design-system/DESIGN_SYSTEM_V1.md)).

## Repository layout

```
apps/web          React single-page app: landing page, auth, role workspaces
apps/api          FastAPI backend: the /api/v1 contract, MongoDB, jobs, payments
packages/shared   Shared TypeScript contract: constants, API types, pure helpers
services/speech   Internal speech service (speech-to-text and text-to-speech)
e2e               Playwright browser tests against the real server
docs              Architecture, operations runbook, API spec, phase reports
scripts           Developer tooling: API runner, audits, release packaging
apps/server       Retired Express backend (reference only, never deployed)
```

## Getting started

### Requirements

- Node.js **22.13+** with npm 10+
- Python **3.12+**
- MongoDB **6+ running as a replica set**. The Berry ledger needs transactions.

### Quick look (no database setup)

Starts a throwaway in-memory database with mock AI and mock payments. All data is lost when it stops.

```bash
git clone https://github.com/WeebKusuo/COFOUNDRY-AI.git
cd COFOUNDRY-AI
npm install && npm run api:setup
npm run build && npx tsx e2e/start-server.ts
```

Open <http://localhost:5180> and sign in with password `e2e-demo-password-2026` as any of:

- `founder@demo.cofoundry.test`
- `asha@demo.cofoundry.test`
- `moderator@demo.cofoundry.test`
- `admin@e2e.cofoundry.test`

### Full development setup

```bash
npm install
npm run api:setup                 # creates apps/api/.venv with the Python dependencies
cp .env.example .env              # PowerShell: Copy-Item .env.example .env

# First time only: start a local single-node replica set
mongod --replSet rs0 --dbpath ./data --port 27017
mongosh --eval "rs.initiate({_id:'rs0',members:[{_id:0,host:'127.0.0.1:27017'}]})"

npm run db:migrate
npm run db:seed                   # demo accounts, profiles and a sample brief
npm run dev                       # API on :5000, web on http://localhost:5173
```

Prefer Docker for MongoDB? The container has no authentication, so publish it on loopback only.
A bare `-p 27017:27017` listens on every interface.

```bash
docker run -d -p 127.0.0.1:27017:27017 --name cofoundry-mongo mongo:8 --replSet rs0
docker exec cofoundry-mongo mongosh --eval "rs.initiate({_id: 'rs0', members: [{_id: 0, host: '127.0.0.1:27017'}]})"
```

Demo accounts use the password in `SEED_DEMO_PASSWORD`:

| Role       | Email                                                                              |
| ---------- | ---------------------------------------------------------------------------------- |
| Founder    | `founder@demo.cofoundry.test`                                                      |
| Candidates | `asha@`, `dev@`, `isha@`, `kabir@`, `mira@`, `nila@`, `hidden@demo.cofoundry.test` |
| Moderator  | `moderator@demo.cofoundry.test`                                                    |

Seeding runs only with `DEMO_MODE=true`, and it refuses any database that holds real accounts. In
development, emails are written to `apps/api/var/outbox/`.

For a step-by-step walkthrough, see the [setup guide](docs/SETUP_GUIDE.md).

### AI services

Every AI service is optional, and the app works honestly without each one.

| Service        | Setup                                                                                                       | Without it                                       |
| -------------- | ----------------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| LLM            | `LLM_PROVIDER=groq` with `LLM_API_KEY` and the model names (see `.env.example`)                             | Interviews are unavailable                       |
| Speech         | `npm run speech:setup` once (downloads about 0.5 GB of models). `npm run dev` then starts it automatically. | Typed answers; the browser reads questions aloud |
| Code execution | Self-hosted Judge0 CE ≥ 1.13.1 on an isolated host ([guide](docs/architecture/CODE_EXECUTION.md))           | No coding score in reports                       |

## Quality checks

```bash
npm run verify       # format, lint, ruff, typecheck, web/shared/script tests, API tests, build
npm run test:api     # API tests on a throwaway MongoDB replica set
npm run test:e2e     # build, start a real server, run the Playwright suite
npm run audit        # npm audit and pip-audit
```

CI runs on every push to `main`, on every pull request and once a week. It has four jobs:

- the web quality gate
- the API tests on a MongoDB replica set
- the speech service tests
- the dependency audits

API tests start their own `mongod` (on `PATH` or at `MONGOD_BINARY`), or use the replica set in
`MONGODB_TEST_URI`. E2E tests use an in-memory replica set, or the one in `E2E_MONGODB_URI`. Every
run works in its own `cofoundry_test_*` or `cofoundry_e2e_*` database and never touches your
data. For details on test databases and release packaging, see [docs/TESTING.md](docs/TESTING.md).

## Deployment

Production serves the SPA and the API from one HTTPS origin behind a TLS reverse proxy.

Startup is fail-safe: the server refuses to start when the configuration is unsafe. For example, it stops on:

- an http origin
- demo mode
- mock or test payments
- console email
- missing encryption keys
- placeholder secrets
- pending migrations

```bash
npm ci && npm run build && npm run api:setup:prod   # SPA build and hash-locked runtime dependencies
export NODE_ENV=production APP_ORIGIN=https://cofoundry.example.com TRUST_PROXY_HOPS=1 \
  MONGODB_URI='mongodb://cofoundry:<password>@db1.internal:27017,db2.internal:27017/cofoundry?replicaSet=rs0&authSource=admin' \
  DATA_ENCRYPTION_KEY='<32 random bytes, base64url>' RESUME_STORAGE_DIR=/srv/cofoundry/resumes \
  DEMO_MODE=false EMAIL_PROVIDER=smtp EMAIL_FROM='CoFoundry AI <no-reply@cofoundry.example.com>' \
  SMTP_HOST=smtp.example.com SMTP_PORT=587 SMTP_STARTTLS=true SMTP_USERNAME='<smtp user>' SMTP_PASSWORD='<smtp password>' \
  RAZORPAY_MODE=live RAZORPAY_KEY_ID='rzp_live_<key id>' RAZORPAY_KEY_SECRET='<key secret>' RAZORPAY_WEBHOOK_SECRET='<webhook secret>'
npm run db:migrate   # production refuses to start while migrations are pending
npm start            # API on 127.0.0.1:5000 for the proxy, probes on 127.0.0.1:5001
```

Replace each `<…>`. Generate `DATA_ENCRYPTION_KEY` once and keep it in a secret manager:

```bash
python -c "import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

- Configuration template: [docs/operations/production.env.example](docs/operations/production.env.example)
- Operations runbook, covering the proxy, health probes, Razorpay webhooks, backups, key rotation and incidents: [docs/operations/RUNBOOK.md](docs/operations/RUNBOOK.md)
- Create the first administrator with `node scripts/api.mjs create-admin EMAIL NAME`. It prompts for the password.

Run a single API instance: rate limits and scheduled jobs live in the process.

## Documentation

| Topic                    | Document                                                                                                      |
| ------------------------ | ------------------------------------------------------------------------------------------------------------- |
| Matching engine          | [docs/architecture/MATCHING.md](docs/architecture/MATCHING.md)                                                |
| AI interviews            | [docs/architecture/INTERVIEWS.md](docs/architecture/INTERVIEWS.md)                                            |
| Interview scoring        | [docs/architecture/INTERVIEW_SCORING.md](docs/architecture/INTERVIEW_SCORING.md)                              |
| AI providers             | [docs/architecture/AI_PROVIDER_ARCHITECTURE.md](docs/architecture/AI_PROVIDER_ARCHITECTURE.md)                |
| Berry and payments       | [docs/architecture/BERRY_AND_PAYMENTS.md](docs/architecture/BERRY_AND_PAYMENTS.md)                            |
| Collaboration and safety | [docs/architecture/COLLABORATION_AND_SAFETY.md](docs/architecture/COLLABORATION_AND_SAFETY.md)                |
| Code execution           | [docs/architecture/CODE_EXECUTION.md](docs/architecture/CODE_EXECUTION.md)                                    |
| Security                 | [docs/architecture/SECURITY.md](docs/architecture/SECURITY.md)                                                |
| Operations               | [docs/operations/RUNBOOK.md](docs/operations/RUNBOOK.md)                                                      |
| API reference            | [docs/api/openapi.fastapi.json](docs/api/openapi.fastapi.json), plus Swagger UI at `/api/docs` in development |
| Speech service           | [services/speech/README.md](services/speech/README.md)                                                        |
| Release readiness        | [docs/RELEASE_READINESS.md](docs/RELEASE_READINESS.md)                                                        |
| Phase history            | [docs/phases/](docs/phases/)                                                                                  |

## Project status

**v1.0** is the first complete release:

- the FastAPI backend
- the Berry wallet and payments
- AI interviews
- collaboration and safety tooling
- the Design System v1 interface

The Razorpay integration has been tested only against the mock gateway: run the go-live checklist
in the runbook (§7) with test keys before taking real payments. Berry withdrawals
are off by default (`BERRY_WITHDRAWALS_ENABLED=false`) until settlement rules are final.

Planned next:

- Self-service data export and account deletion (`GET /me/export`, `DELETE /me`)
- Scheduled retention jobs
- Terms, privacy and refund pages
- Production deployment

## Contributing

1. Branch from `main` (`git checkout -b feat/<topic>`).
2. Run `npm run verify` before pushing.
3. Open a pull request into `main`.

History is never rewritten. Code from before the FastAPI migration is kept at the tag
`old-version-before-fastapi`. `apps/server` is frozen: no new work goes there.

**Never commit `.env`, API keys or `data/`.** Report a security issue privately to the
maintainers, not in a public issue.
