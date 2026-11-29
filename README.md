# CoFoundry AI

Find the people your startup is missing. Test the fit. Build together.

CoFoundry AI helps a founder find a backend contributor, assess fit with a transparent,
evidence-backed interview, agree paid work in Berry (🍓, 1 Berry = ₹1) and collaborate. The
engineering source of truth is **Implementation Contract v3.0** (PDF shared with the team, not
stored in this repository), amended by the FastAPI migration below.

## FastAPI migration (backend v0.2)

The backend now runs on **Python + FastAPI** in `apps/api` with the **same `/api/v1` contract**
and the **same MongoDB documents**, so the React app and existing data keep working. The Express
server in `apps/server` is retired (kept only for reference: `npm run dev:legacy-server`).

| Area                                                                                                                                          | Where to read                                                                                  |
| --------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| Porting conventions, foundation APIs                                                                                                          | [apps/api/PORTING.md](apps/api/PORTING.md)                                                     |
| Accounts: sign-up, email verification, password reset, TOTP two-step verification, sessions, RBAC (founder / contributor / moderator / admin) | `apps/api/cofoundry_api/auth/`                                                                 |
| Berry wallet, double-entry ledger, escrow, Razorpay top-ups/refunds/reconciliation, RazorpayX payouts, negotiation, founder plan              | [docs/architecture/BERRY_AND_PAYMENTS.md](docs/architecture/BERRY_AND_PAYMENTS.md)             |
| Interview reliability: skill breakdown, evidence strength, founder human review                                                               | [docs/architecture/INTERVIEW_SCORING.md](docs/architecture/INTERVIEW_SCORING.md)               |
| Paid trial sprints (no unpaid trial work)                                                                                                     | [docs/architecture/COLLABORATION_AND_SAFETY.md](docs/architecture/COLLABORATION_AND_SAFETY.md) |
| Security controls, review findings and fixes                                                                                                  | [docs/architecture/SECURITY.md](docs/architecture/SECURITY.md)                                 |
| Deployment, configuration, backups, monitoring, incidents                                                                                     | [docs/operations/RUNBOOK.md](docs/operations/RUNBOOK.md)                                       |
| API reference                                                                                                                                 | Swagger UI at `/api/docs` (development), `docs/api/openapi.fastapi.json`                       |

## Project status

| Phase | Scope                                                                                                          | Status                                                                                                 |
| ----- | -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| 01    | Foundation: monorepo, design system, landing, role layouts, API foundations, MongoDB, AI-provider architecture | Done — [PHASE_01_README](docs/phases/PHASE_01_README.md)                                               |
| 02    | Authentication and security: seeded accounts, sessions, CSRF, RBAC, sign-in UI, E2E tests                      | Done — [PHASE_02_README](docs/phases/PHASE_02_README.md)                                               |
| 03    | Candidate and founder profiles: skills, projects, availability, discovery consent, privacy-safe projection     | Done — [PHASE_03_README](docs/phases/PHASE_03_README.md)                                               |
| 04    | Startup briefs (draft/publish/close/clone), private resume PDFs, AI interview contracts                        | Done — [PHASE_04_README](docs/phases/PHASE_04_README.md)                                               |
| 05    | Deterministic matching engine match-v3.0: hard gates, exact scoring, grouping                                  | Done — [PHASE_05_README](docs/phases/PHASE_05_README.md)                                               |
| 06    | Recommendation batches (15-minute freshness, privacy re-checks) and founder dashboard                          | Done — [PHASE_06_README](docs/phases/PHASE_06_README.md)                                               |
| 07    | Interview invitations, consent, resume readiness, secure sessions (reconnect, one live window)                 | Done — [PHASE_07_README](docs/phases/PHASE_07_README.md)                                               |
| 08    | Live voice interview: AI interviewer room, adaptive questions, speech-to-text, text-to-speech                  | Done — [PHASE_08_README](docs/phases/PHASE_08_README.md)                                               |
| 09    | Answer and communication evaluation, PII minimisation, coding round (Monaco, Judge0 sandbox)                   | Done — [PHASE_09_README](docs/phases/PHASE_09_README.md)                                               |
| 10    | Rubric, durable evaluation jobs, founder/candidate report, AI reliability                                      | Done — [PHASE_10_README](docs/phases/PHASE_10_README.md)                                               |
| 11    | Collaboration requests from evaluated reports, atomic match creation, match lifecycle                          | Done — [PHASE_11_README](docs/phases/PHASE_11_README.md)                                               |
| 12    | Versioned trial sprint terms, canonical hash, two-party approval                                               | Done — [PHASE_12_README](docs/phases/PHASE_12_README.md)                                               |
| 13    | Sprint submission (HTTPS link, never fetched), criterion review, acknowledgements, completion                  | Done — [PHASE_13_README](docs/phases/PHASE_13_README.md)                                               |
| 14    | Blocking, reports, corrections, moderator case queue, quarantine, suspension, audit trail                      | Done — [PHASE_14_README](docs/phases/PHASE_14_README.md)                                               |
| 15–18 | Privacy (export, deletion), retention jobs, deployment, release                                                | Not implemented yet (see below); deployment is documented in the [runbook](docs/operations/RUNBOOK.md) |

What exists today versus what is deferred:

- **Implemented:** health; `GET /auth/csrf`, `POST /auth/login`, `POST /auth/logout`, `GET /me`;
  Argon2id passwords; HttpOnly session cookies (8 h absolute, 30 min idle); CSRF tokens; exact
  Origin checks; login and general rate limits; deny-by-default route protection and server-side
  role checks; users/sessions collections with migrations; idempotent demo seeding; sign-in page;
  protected founder / candidate / moderator workspaces; AI-provider registry (`disabled` by default; `groq`, `openai-compatible`, `mock`).
  Profiles: `GET/PUT /candidate/profile`, `GET/PUT /founder/profile`, `GET /profiles/:userId`
  (public projection); skills with levels, up to 5 projects with skill tags and optional HTTPS
  link, interests, availability, contributor preference; versioned discovery consent; profile
  editor with live preview; seeded Section 26 demo profiles.
  Briefs: `GET/POST /startups`, `GET/PATCH /startups/:id`, `POST /startups/:id/{publish,close,clone}`
  with Idempotency-Key; draft → open (immutable version 1) → closed; confidential problem/solution
  visible only to the owner, teaser projection for cohort candidates; founder brief dashboard and
  editor; seeded PayPilot brief.
  Resume (Phase 4 amendment): `GET/PUT/DELETE /candidate/resume`, `GET /candidate/resume/file`,
  `GET /candidate/resume/text`; private PDF storage, bounded text extraction, consent, redaction;
  resume section on the candidate profile. AI interview data contracts and integration points.
  Matching (match-v3.0, deterministic, no AI) and recommendations:
  `POST/GET /startups/:id/recommendations` with stored 15-minute batches, privacy re-checks on
  every read and the founder Candidates dashboard with explained scores
  ([docs/architecture/MATCHING.md](docs/architecture/MATCHING.md)).
  AI technical interviews (Phases 7–10): invitations from a fresh recommendation batch,
  confidentiality acknowledgement and consent, resume readiness, a live interview room with an
  animated voice visualizer, spoken questions (Piper), voice answers (faster-whisper) or typed
  answers, adaptive resume-based questioning, a coding round in the Monaco editor with sandboxed
  test runs (Judge0), durable evaluation jobs and an evidence-based report for both participants
  ([docs/architecture/INTERVIEWS.md](docs/architecture/INTERVIEWS.md)). **No video analysis**:
  an optional camera self-view is shown only to the candidate and is never recorded, uploaded or
  analysed.
  Collaboration and safety (Phases 11–14): collaboration requests from an evaluated report (one
  per brief/candidate pair, 7-day expiry), transactional match creation, matches, one versioned
  trial sprint per match approved by both participants on the same version and terms hash,
  HTTPS-link submission (never fetched), criterion-by-criterion review, two acknowledgements,
  blocking with cascading effects, reports and corrections, a moderator case queue with audited
  evidence access, report quarantine, attributed display corrections and account suspension
  ([docs/architecture/COLLABORATION_AND_SAFETY.md](docs/architecture/COLLABORATION_AND_SAFETY.md)).
- **Not yet implemented:** general brief access grants outside an invitation
  (`POST/DELETE /startups/:id/access`), `GET /me/export`, `DELETE /me`,
  `DELETE /consents/assessment/:interviewId`, scheduled retention/deletion jobs for Phases 11–14
  records (Phase 15+). Equity is never processed (records of promises only).
- **Added by the FastAPI migration:** public sign-up with email verification, password reset,
  TOTP two-step verification, session management, admin role and console, Berry wallet and
  Razorpay payments, compensation negotiation with escrow, paid trial sprints, founder plan
  (3 free interview requests, then a subscription), interview reliability and human review.
- **Off by default until settlement rules are final:** Berry withdrawals (`BERRY_WITHDRAWALS_ENABLED`).
- **Off-platform:** live walkthroughs.

## Stack

Backend: Python 3.12+, FastAPI, Pydantic 2, PyMongo (async), argon2-cffi, pyotp, httpx, pypdf,
cryptography; pytest against a real MongoDB replica set, ruff. Frontend: TypeScript (npm workspaces),
React 19, Vite 8, Tailwind CSS 4, React Router 7, TanStack Query 5, Monaco Editor 0.56 (MIT,
bundled locally, lazy-loaded); Vitest, Testing Library, Playwright. Payments: Razorpay Standard
Checkout, Orders, Refunds, Webhooks; RazorpayX payouts. Interviews use a configurable OpenAI-compatible LLM provider
(`LLM_PROVIDER` defaults to `disabled`; Groq's free tier is the suggested option), and an optional Python speech service (`services/speech`: faster-whisper MIT,
Piper GPL-3.0 run as a separate process) and a self-hosted Judge0 CE sandbox (GPL-3.0, separate
service).

```
apps/web         React SPA (design system, landing, sign-in, workspaces)
apps/api         FastAPI backend: auth, profiles, briefs, resumes, matching, interviews, payments...
apps/server      Retired Express backend (reference only; never deployed)
packages/shared  Contract constants, API and auth types, pure helpers (used by both)
services/speech  Internal Python speech service (STT + TTS) for the interview room
e2e/             Playwright browser tests against the real server and built SPA
docs/            Phase reports, OpenAPI spec, architecture notes, operations runbook
scripts/         API/speech helpers, npm audit gate, release ZIP (with node:test tests)
.github/         CI workflow (quality gate, dependency audits) and Dependabot
```

## Requirements

- Python **3.12 or newer** and Node.js **22.13 or newer** with npm 10+
- MongoDB **as a replica set** (production refuses to start without transactions; the Berry
  ledger depends on them). API tests start a throwaway `mongod` replica set automatically (the
  `mongod` binary must be installed; or set `MONGODB_TEST_URI`).
- A private, persistent directory for resume PDFs in production (`RESUME_STORAGE_DIR`, outside
  the web build). Development defaults to `apps/api/var/resumes` (git-ignored).
- For real payments: Razorpay test/live keys and a webhook secret (`RAZORPAY_*` in `.env.example`).
  Without keys, `RAZORPAY_MODE=mock` gives a clearly labelled test checkout where no money moves.
  The Razorpay integration has been tested **only with this mock gateway**: run the go-live
  checklist in the [runbook](docs/operations/RUNBOOK.md) (§7) with test keys before taking real
  payments. Berry withdrawals stay off (`BERRY_WITHDRAWALS_ENABLED=false`) by default.

## Setup

```bash
npm install
npm run api:setup             # creates apps/api/.venv and installs the Python dependencies
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
```

Start a local single-node replica set once (any MongoDB 6+), then migrate and seed. `./data` is
git-ignored and never packaged into release ZIPs (it holds accounts, password hashes and
payments):

```bash
mkdir data                           # first time only
mongod --replSet rs0 --dbpath ./data --port 27017
mongosh --eval "rs.initiate({_id:'rs0',members:[{_id:0,host:'127.0.0.1:27017'}]})"   # first time only
npm run db:migrate
npm run db:seed                      # demo accounts, profiles and the PayPilot brief (idempotent)
```

Docker alternative. The container has no authentication, so publish it on this machine's
loopback only: a bare `-p 27017:27017` listens on every interface (Docker's rules bypass ufw and
firewalld), and anyone on the network could read or wipe the database. On a shared machine use
an authenticated replica set instead (runbook §3).

```bash
docker run -d -p 127.0.0.1:27017:27017 --name cofoundry-mongo mongo:8 --replSet rs0
docker exec cofoundry-mongo mongosh --eval "rs.initiate({_id: 'rs0', members: [{_id: 0, host: '127.0.0.1:27017'}]})"
```

`npm run db:seed -- --reset` deletes and recreates demo accounts, their profiles, consent records,
briefs and resumes (including stored resume files); it asks for confirmation. Seeding
runs only with `DEMO_MODE=true` and refuses any database containing pilot accounts.

### Demo accounts

Password: the value of `SEED_DEMO_PASSWORD` (`.env.example` uses `cofoundry-demo-2026`). These are
shared demo identities — never use them for real people.

| Role               | Email                                                                              |
| ------------------ | ---------------------------------------------------------------------------------- |
| Founder (PayPilot) | `founder@demo.cofoundry.test`                                                      |
| Candidates         | `asha@`, `dev@`, `isha@`, `kabir@`, `mira@`, `nila@`, `hidden@demo.cofoundry.test` |
| Moderator          | `moderator@demo.cofoundry.test`                                                    |

## Run

```bash
npm run dev        # FastAPI on :5000, web on http://localhost:5173 (Vite proxies /api), speech service if set up
```

Open the app at **http://localhost:5173** (or over https). Browsers only allow the microphone and
camera on secure pages: `http://<your-LAN-IP>:5173` blocks them, and the readiness screen says so.
Serving the development app on another origin (a LAN https address, a tunnel) needs `APP_ORIGIN`
set to it, `ALLOW_NON_PRODUCTION_DEPLOYMENT=true` and your own `DATA_ENCRYPTION_KEY`: startup
refuses it otherwise, because outside production admin routes skip two-step verification and
cookies are not Secure.

Production (one HTTPS origin serves SPA and API, behind a TLS reverse proxy). Every variable
below is required: startup refuses anything missing or unsafe (http origin, demo mode, console
email, mock or test payments, no proxy hop, placeholder secrets) and lists each problem.
Without `NODE_ENV=production` the API serves localhost only (a public `APP_ORIGIN`, a non-loopback
`HOST` and live Razorpay keys are refused), so a server that lost it never starts as a development
server. The API listens on `127.0.0.1:5000` behind a proxy on the same host; a container sets
`HOST=0.0.0.0` and `TRUSTED_PROXY_CIDRS` (runbook §3.7). Set
them in the service environment or in a `.env` written for the server — not the development
`.env` from `.env.example`, whose values fill any gap. Replace each `<…>`; the full template
with the optional settings (LLM, speech, Judge0, withdrawals, logs) is
[docs/operations/production.env.example](docs/operations/production.env.example), and the
[operations runbook](docs/operations/RUNBOOK.md) covers the proxy, probes, Razorpay webhooks,
backups, key rotation and incidents.

```bash
npm ci && npm run build && npm run api:setup:prod   # SPA build; hash-locked runtime deps only (runbook §3)
export NODE_ENV=production APP_ORIGIN=https://cofoundry.example.com TRUST_PROXY_HOPS=1 \
  MONGODB_URI='mongodb://cofoundry:<password>@db1.internal:27017,db2.internal:27017/cofoundry?replicaSet=rs0&authSource=admin' \
  DATA_ENCRYPTION_KEY='<32 random bytes, base64url>' RESUME_STORAGE_DIR=/srv/cofoundry/resumes \
  DEMO_MODE=false EMAIL_PROVIDER=smtp EMAIL_FROM='CoFoundry AI <no-reply@cofoundry.example.com>' \
  SMTP_HOST=smtp.example.com SMTP_PORT=587 SMTP_STARTTLS=true SMTP_USERNAME='<smtp user>' SMTP_PASSWORD='<smtp password>' \
  RAZORPAY_MODE=live RAZORPAY_KEY_ID='rzp_live_<key id>' RAZORPAY_KEY_SECRET='<key secret>' RAZORPAY_WEBHOOK_SECRET='<webhook secret>'
npm run db:migrate   # production refuses to start while migrations are pending
npm start            # python -m cofoundry_api: 127.0.0.1:5000 for the proxy, probes on 127.0.0.1:5001
```

Generate `DATA_ENCRYPTION_KEY` once with
`python -c "import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`
and keep it in a secret manager (it encrypts two-step verification secrets; back it up apart
from the database). The Razorpay webhook is `https://<your host>/api/webhooks/razorpay` with
`RAZORPAY_WEBHOOK_SECRET` as its secret: 32+ random characters, e.g.
`python -c "import secrets;print(secrets.token_urlsafe(32))"` (events: runbook §7).

Internal endpoints (loopback only, so probe from inside the host or container — runbook §8):
readiness `curl http://127.0.0.1:5001/ready`, Prometheus-style metrics
`curl http://127.0.0.1:5001/metrics`; public liveness `GET /api/v1/health`. Logs are JSON lines on
stdout (set `LOG_FILE` to also write a file) with `requestId`/`userId` on every line — ship them
to your log platform. Provision an administrator with
`node scripts/api.mjs create-admin EMAIL NAME` (it prompts for the password; then turn on two-step verification, which admin routes require in production).
With `EMAIL_PROVIDER=console` (development), verification and reset emails are written to
`apps/api/var/outbox/*.eml`.

## AI interview services

Interviews need an LLM provider; voice and code execution are optional and degrade honestly
(typed answers, no coding score). Nothing paid is required. Details and licences:
[docs/architecture/AI_PROVIDER_ARCHITECTURE.md](docs/architecture/AI_PROVIDER_ARCHITECTURE.md).

1. **LLM (Groq free tier).** Create a key at console.groq.com, then set `LLM_PROVIDER=groq`,
   `LLM_API_KEY`, `LLM_INTERVIEWER_MODEL` and `LLM_EVALUATOR_MODEL` (see `.env.example`; check
   the model list first). A self-hosted OpenAI-compatible server works with
   `LLM_PROVIDER=openai-compatible` and `LLM_BASE_URL`.
2. **Speech (voice answers and the server voice).** Needs Python 3.9+; runs on your own
   computer (free, no API key). Once: `npm run speech:setup` — creates `services/speech/.venv`,
   installs faster-whisper and Piper, downloads the voice and the Whisper model (about 0.5 GB)
   and sets `SPEECH_PROVIDER=http`, `SPEECH_SERVICE_URL` and a generated `SPEECH_SERVICE_TOKEN` in
   `.env`. Afterwards `npm run dev` starts it with the API and web app (`npm run speech:dev` runs
   it alone). Without it, answers are typed and questions are read by the browser's on-device
   voice (when the browser has one). See [services/speech/README.md](services/speech/README.md).
3. **Code execution (optional).** Run Judge0 CE ≥ 1.13.1 on a dedicated, isolated host and set
   `CODE_EXECUTION_PROVIDER=judge0`, `JUDGE0_URL`, `JUDGE0_AUTH_TOKEN`
   ([docs/architecture/CODE_EXECUTION.md](docs/architecture/CODE_EXECUTION.md)). Without it, runs are
   disabled and reports show no coding score.

## Quality checks

```bash
npm run verify       # Prettier check, ESLint, ruff (lint:api), typecheck, web/shared/script tests,
                     # API tests (pytest), build
npm run test:api     # FastAPI tests only (real MongoDB replica set, started automatically)
npm run lint:api     # ruff over apps/api and services/speech (defect rules: pyproject.toml)
npm run test:speech  # speech-service tests (Python 3.9+, no models; real-media tests need its .venv)
npm run audit        # audit:web (npm, gate with allow-list), audit:api and audit:speech (pip-audit)
npm run e2e:install  # once: downloads Playwright's Chromium
npm run test:e2e     # builds, starts a real server + in-memory MongoDB, runs browser tests
```

CI (`.github/workflows/ci.yml`) runs the same checks on every push to `main`, every pull request
and weekly: the web job (format, lint, typecheck, web/shared/script tests, build), the API job
(ruff and pytest on MongoDB 8.0), the speech job (with PyAV, including the decompression-bomb
tests) and the dependency audits. `audit:web` fails on high or critical advisories in the
shipped workspaces unless `scripts/audit-allowlist.json` allows them with a reason and an expiry
date; the retired `apps/server` is listed for information only. Dependabot proposes updates
weekly (`.github/dependabot.yml`).

Automated tests and E2E use deterministic **test doubles** for the LLM, speech service and
sandbox (`mock` providers, refused in production); reports they produce say so.

API tests (pytest) start a throwaway single-node `mongod` replica set per run, with a fresh
database (the `mongod` binary must be installed: on `PATH`, at `MONGOD_BINARY`, or the default
Windows install path). To use an existing **replica set** instead set `MONGODB_TEST_URI`. Only
its server is used: the URI's database path is dropped, and each run creates and drops its own
`cofoundry_test_<random>` database plus a few short-lived ones that also carry a random suffix
(`cofoundry_fresh_*`, `cofoundry_e2e_*`, `cofoundry_main_*`, `old_e2e_*`, `victim_*`). The
database the URI names is never migrated, emptied or dropped. Point it at a server you can spare
anyway: the E2E guard tests also sweep `cofoundry_e2e_<random>` databases left behind there more
than a day ago. E2E tests use an in-memory
MongoDB replica set (`mongodb-memory-server`, which downloads a `mongod` binary on first run)
or the server in `E2E_MONGODB_URI`; either way each run creates its own `cofoundry_e2e_<random>`
database and drops it when the server stops on SIGTERM, which Playwright sends on Linux and macOS
(`webServer.gracefulShutdown` in `e2e/playwright.config.ts`; set `E2E_KEEP_DATABASE=1` to keep
the database). On Windows Playwright kills the server's process tree without a signal, so the
database stays behind there (as after any SIGKILL) until a later run drops it a day later. The E2E server refuses to drop a database without `e2e` in its name or one holding
non-demo accounts, so pointing `E2E_MONGODB_URI` at a development server never touches its
`cofoundry` database.

## Packaging

```bash
npm run package:zip -- 14-amendment # writes release/cofoundry-ai-phase-14-amendment.zip
```

The ZIP excludes `node_modules`, `.git`, `.env*` (except `.env.example`), build output, caches and
private runtime data (`var/`, e.g. uploaded resumes), the local MongoDB `data/` directory and any
other directory holding MongoDB data files, Python virtualenvs, caches and downloaded speech
models.

## Team quick start (after cloning)

Old code before the FastAPI migration is kept at the git tag `old-version-before-fastapi`; the
migration lives on the branch `feat/fastapi-migration` until it is merged.

```bash
git clone https://github.com/WeebKusuo/COFOUNDRY-AI.git
cd COFOUNDRY-AI
git checkout feat/fastapi-migration
npm install
npm run api:setup
```

- **Quick look, no MongoDB setup:** `npm run build` then `npx tsx e2e/start-server.ts` and open
  <http://localhost:5180>. It starts a throwaway in-memory database with mock AI and payments; demo
  password `e2e-demo-password-2026` (`founder@demo.cofoundry.test`, `asha@demo.cofoundry.test`,
  `moderator@demo.cofoundry.test`, admin `admin@e2e.cofoundry.test`). Data is gone when it stops.
- **Full development setup:** follow [docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md) (`.env`, MongoDB
  replica set, migrate, seed, `npm run dev` on <http://localhost:5173>).
- Work on your own branch, open a pull request, and run `npm run verify` before pushing. Never
  commit `.env`, API keys or `data/`.

## Team and Git rules

Each developer works on a feature branch and opens a pull request into `main`. History is never
rewritten (no force-push).
Each phase report lists who commits which files, in which order, with suggested messages.

| Developer       | Responsibility                                           | Main areas                                                                                   |
| --------------- | -------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Dev 1 — AI      | AI architecture, model integration, evaluation           | `apps/api/cofoundry_api/{ai,interviews,coding}`, `services/speech`, `docs/architecture`      |
| Dev 2 — AI      | Question generation, follow-ups, AI testing, calibration | `apps/api/cofoundry_api/{ai,interviews}` prompts and evaluation, `apps/api/tests/interviews` |
| Dev 3 — Backend | APIs, database, auth, security, business logic           | `apps/api`, `packages/shared`, `e2e`, CI and tooling (`.github`, `scripts`)                  |
| Dev 4 — UI/UX   | Frontend, design system, UX                              | `apps/web`                                                                                   |

`apps/server` (the retired Express backend) is frozen: no new work goes there.
