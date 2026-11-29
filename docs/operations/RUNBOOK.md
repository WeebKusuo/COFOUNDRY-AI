# Operations runbook (production)

For whoever deploys and runs CoFoundry AI. This system moves real money (Razorpay top-ups,
refunds, RazorpayX payouts) and stores personal data (accounts, resumes, interview reports):
follow the checklists in order and keep the secrets where this document says.

Related: [SECURITY.md](../architecture/SECURITY.md) (controls, residual risks),
[BERRY_AND_PAYMENTS.md](../architecture/BERRY_AND_PAYMENTS.md) (ledger, Razorpay flows),
[CODE_EXECUTION.md](../architecture/CODE_EXECUTION.md) (Judge0),
[services/speech/README.md](../../services/speech/README.md) (speech service),
[production.env.example](production.env.example) (every production variable).

## 1. What runs where

| Component           | What it is                                                                                 | Production notes                                                                                    |
| ------------------- | ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| API                 | `apps/api` (Python 3.12+, FastAPI on uvicorn): `/api/v1`, the Razorpay webhook and the SPA | **One instance** (rate limits and periodic jobs live in the process). Plain HTTP behind a TLS proxy |
| SPA                 | `apps/web/dist` (`npm run build`), served by the API from the same origin                  | Rebuilt on every deploy; `SERVE_WEB=true` refuses to start without `index.html`                     |
| MongoDB             | Replica set (6.0+; CI uses 8.0)                                                            | Transactions required: startup refuses without them and with pending migrations                     |
| Resume storage      | Directory `RESUME_STORAGE_DIR` (PDFs, random keys)                                         | Private, persistent, backed up; outside the web build                                               |
| Email               | Any SMTP relay with TLS                                                                    | SPF, DKIM and DMARC for the `EMAIL_FROM` domain                                                     |
| Razorpay, RazorpayX | Payments, refunds, payouts                                                                 | Live keys, webhook secret (§7)                                                                      |
| LLM provider        | Groq or an OpenAI-compatible server                                                        | Interviews cannot start while `LLM_PROVIDER=disabled`                                               |
| Speech (optional)   | `services/speech` (faster-whisper + Piper), internal HTTP                                  | Private network only; see §10                                                                       |
| Judge0 (optional)   | Code sandbox on its own isolated host                                                      | See CODE_EXECUTION.md                                                                               |

Periodic jobs inside the API process: session/idempotency/email-token purges, interview
deadlines and retention, the evaluation worker, recommendation refresh, offer and sprint
sweeps, Razorpay reconciliation (every 10 min) and payout retries (5 min), the ledger
integrity check (hourly). Running a second API instance would double them and split the rate
limits: move rate limits to a shared store before scaling out.

## 2. Configuration

Settings come from environment variables and, for anything not set there, from the
repository-root `.env`. On a server use the environment (systemd `EnvironmentFile`, container
secrets) or a production `.env` built from
[production.env.example](production.env.example) — **never the development `.env`** copied
from `.env.example`: its mock payments, console email and demo mode would fill every gap.

Startup refuses (and lists every problem without echoing secrets) when, in production:

- `APP_ORIGIN` is not an `https://` bare origin; `MONGODB_URI` is not a MongoDB URI;
- `DATA_ENCRYPTION_KEY` is missing or not 32 bytes (base64url); `RESUME_STORAGE_DIR` is
  missing or inside the web build; `SERVE_WEB` is on but the SPA build is missing;
- `TRUST_PROXY_HOPS=0` (unless `ALLOW_UNPROXIED_PRODUCTION=true`), `DEMO_MODE=true` (unless
  `ALLOW_DEMO_MODE_IN_PRODUCTION=true` for a public demo);
- `EMAIL_PROVIDER` is not `smtp`, or SMTP has no TLS (`SMTP_STARTTLS` or `SMTP_SSL`, not both);
- `RAZORPAY_MODE` is `mock`, `test` (unless `ALLOW_RAZORPAY_TEST_IN_PRODUCTION=true`, for
  staging) or `disabled` (unless `ALLOW_PAYMENTS_DISABLED_IN_PRODUCTION=true`); live keys must
  start with `rzp_live_`; Razorpay secrets shorter than 16 characters or still holding a template
  value (`change-me`, `mock`, `example`, `<…>`, the `.env.example` values) are refused, and the
  webhook secret needs 32+ characters (refund, payment-failure and payout webhooks are trusted on
  their signature alone);
  `BERRY_WITHDRAWALS_ENABLED=true` without `RAZORPAYX_ACCOUNT_NUMBER`;
- any `mock` provider (LLM, speech, code execution) is configured; service URLs are not
  `https` (http only on localhost);
- `HOST` is not loopback and `TRUSTED_PROXY_CIDRS` is not set (with `TRUST_PROXY_HOPS` ≥ 1);
- and at start-up: MongoDB has no working transactions or migrations are pending.

Every protection above keys on `NODE_ENV=production`, and a missing `NODE_ENV` means
development (startup warns). So that a service environment that forgot it cannot run as a
quiet development server, startup also refuses, **outside production**:

- `RAZORPAY_MODE=live` (real money needs production; no override);
- an `APP_ORIGIN` other than localhost, or a `HOST` other than loopback, unless
  `ALLOW_NON_PRODUCTION_DEPLOYMENT=true` (a deliberate LAN or tunnel demo; a staging server runs
  `NODE_ENV=production` with `ALLOW_RAZORPAY_TEST_IN_PRODUCTION=true`);
- the built-in development `DATA_ENCRYPTION_KEY` (it is in the source) with an `APP_ORIGIN`
  other than localhost, whatever else is allowed.

`apps/api/tests/ops/test_operations_docs.py` checks that the README's production variables and
`production.env.example` (with its placeholders filled in) pass these rules.

## 3. First deployment

1. **Host.** Linux, Python 3.12+, Node.js 22.13+ (build only), a user `cofoundry` without a
   shell. Clone the release into `/srv/cofoundry/app`.
2. **Build and install.** `npm ci` runs package install scripts: build as an unprivileged user
   that cannot read `/etc/cofoundry/api.env` (never as root), or build `apps/web/dist` in CI and
   deploy the result.
   ```bash
   cd /srv/cofoundry/app
   npm ci && npm run build           # apps/web/dist
   npm run api:setup:prod            # apps/api/.venv: the hash-locked runtime set only
   ```
   `api:setup:prod` installs `apps/api/requirements-lock.txt`: every runtime package, direct
   and transitive, pinned with the sha256 of its release files (pip refuses anything else). It
   never upgrades pip and never installs the test or lint tools; it refuses a venv that already
   holds them (left by the development setup: delete `apps/api/.venv` and run it again). With
   `SENTRY_DSN`, use `npm run api:setup:prod -- --with-sentry`
   (`requirements-sentry-lock.txt`). `npm run audit:api` audits exactly this set.
3. **MongoDB.** A three-member replica set (or a managed cluster) with authentication and
   TLS; a dedicated user with `readWrite` on the `cofoundry` database. Put the URI in
   `MONGODB_URI`.
4. **Secrets.** Generate `DATA_ENCRYPTION_KEY` once (command in production.env.example), store
   it and the Razorpay, SMTP and LLM secrets in your secret manager, and render them into
   `/etc/cofoundry/api.env` (mode 0600, owned by root, read by systemd).
5. **Migrate**, with the production environment loaded (startup refuses pending migrations):
   ```bash
   set -a && . /etc/cofoundry/api.env && set +a
   cd /srv/cofoundry/app/apps/api && .venv/bin/python -m cofoundry_api.cli migrate
   .venv/bin/python -m cofoundry_api.cli status   # {'current': N, 'expected': N, 'upToDate': True, ...}
   ```
6. **Service** (systemd example; adapt paths):
   ```ini
   [Unit]
   Description=CoFoundry AI API
   After=network-online.target
   Wants=network-online.target

   [Service]
   User=cofoundry
   WorkingDirectory=/srv/cofoundry/app/apps/api
   EnvironmentFile=/etc/cofoundry/api.env
   ExecStart=/srv/cofoundry/app/apps/api/.venv/bin/python -m cofoundry_api
   Restart=on-failure
   RestartSec=5
   # SIGTERM stops the listeners and flushes queued emails (up to 10 s).
   TimeoutStopSec=30
   NoNewPrivileges=true
   PrivateTmp=true

   [Install]
   WantedBy=multi-user.target
   ```
7. **Reverse proxy** (TLS termination). nginx example for `TRUST_PROXY_HOPS=1` (add one hop
   per extra proxy or CDN in front, and only let those reach nginx):
   ```nginx
   server {
     listen 443 ssl;
     server_name cofoundry.example.com;
     # ssl_certificate ... ; HSTS is sent by the API in production.
     client_max_body_size 6m;          # resume PDFs 5 MiB, interview audio 4 MiB, JSON 128 KiB
     location / {
       proxy_pass http://127.0.0.1:5000;
       proxy_set_header Host $host;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_read_timeout 120s;        # transcription may take up to SPEECH_TIMEOUT_MS (90 s)
     }
   }
   ```
   Never expose port 5001 (readiness/metrics) and never let clients reach port 5000 directly.
   The API binds `127.0.0.1` by default (also in production) and believes `X-Forwarded-For`
   only from `TRUSTED_PROXY_CIDRS` (default loopback); any other peer is keyed on its own
   address, so a client that reaches the listener cannot choose its rate-limit address. In a
   container set `HOST=0.0.0.0` and `TRUSTED_PROXY_CIDRS` to the proxy's network (for example
   `172.18.0.0/16`); production refuses a non-loopback `HOST` without it.
8. **Administrator** (§6), **webhooks** (§7), **monitoring and logs** (§8, §9), **backups**
   (§11). Then sign in, top up a small amount with a real card and refund it (§12).

## 4. Upgrades and rollback

1. Back up (§11) — migrations only move forward.
2. `git pull` (or unpack the release), `npm ci && npm run build` (unprivileged build user, §3.2),
   `npm run api:setup:prod` (add `-- --with-sentry` when `SENTRY_DSN` is set).
3. `python -m cofoundry_api.cli migrate` with the production environment, then restart the
   service. A new process refuses to start until migrations are applied.
4. Check `/ready`, the logs for `error` lines, and a sign-in.

Rollback: redeploy the previous release. If its schema is older than the applied migrations,
restore the pre-upgrade backup instead (and reconcile payments since the backup, §12).

## 5. Demo data (seed)

`npm run db:seed` / `python -m cofoundry_api.cli seed` creates the shared demo accounts and
only runs with `DEMO_MODE=true`; it refuses any database that holds pilot (real) accounts.
**Never seed a production database.** A public demo is a separate deployment with its own
database and `ALLOW_DEMO_MODE_IN_PRODUCTION=true`.

## 6. Administrators and two-step verification

- Create the first administrator on the server (password prompt, 12–128 characters; audited
  as `admin.created`):
  ```bash
  cd /srv/cofoundry/app/apps/api
  .venv/bin/python -m cofoundry_api.cli create-admin ops@example.com "Ops Admin"
  ```
- Sign in, turn on two-step verification (the _Account security_ page) and store the recovery codes
  offline. Admin and moderator routes refuse sessions without a verified second factor.
- Keep at least two administrators, so one can reset the other (§13).

## 7. Razorpay and RazorpayX

1. **Keys.** Dashboard > Account & Settings > API Keys (live mode): `RAZORPAY_KEY_ID`
   (`rzp_live_…`) and `RAZORPAY_KEY_SECRET`.
2. **Webhook.** Dashboard > Account & Settings > Webhooks > Add: URL
   `https://<your host>/api/webhooks/razorpay`, a random secret of 32+ characters (the same
   value as `RAZORPAY_WEBHOOK_SECRET`), events `payment.captured`, `payment.failed`,
   `payment.authorized`, `order.paid`, `refund.processed`, `refund.failed`,
   `payment.dispute.created`, `payment.dispute.won`, `payment.dispute.lost`,
   `payment.dispute.closed` (chargebacks hold the wallet and take the Berry back). Unsigned or
   mis-signed calls get 400 and change nothing (`cofoundry_events_total{event="security.webhook_signature_invalid"}`).
3. **RazorpayX payouts** (only when withdrawals are approved): a RazorpayX current account,
   `RAZORPAYX_ACCOUNT_NUMBER`, and a RazorpayX webhook to the same URL with the same secret for
   `payout.processed`, `payout.reversed`, `payout.failed`, `payout.rejected`, `payout.cancelled`,
   `fund_account.validation.completed`, `fund_account.validation.failed`. Then
   `BERRY_WITHDRAWALS_ENABLED=true` — after the settlement model has been confirmed with
   Razorpay and legal counsel (BERRY_AND_PAYMENTS.md).
4. **Test** with a small real top-up and refund; the receipt (`GET /payments/orders/{id}`)
   and the admin reconciliation screen must agree with the Razorpay dashboard.

### Before the first real payment (go-live checklist)

The Razorpay integration has been exercised **only with the mock gateway** (`RAZORPAY_MODE=mock`)
and against Razorpay's documented request/response shapes; no call has been made with real
test or live keys. Run this once on a staging deployment with test keys (`RAZORPAY_MODE=test`,
`ALLOW_RAZORPAY_TEST_IN_PRODUCTION=true`) and record the results in the deployment log:

- [ ] Top up through the real Checkout in **Chrome, Firefox and Safari** with: a **3-D Secure
      card** (the OTP page opens in a popup or redirect), **netbanking**, a **wallet** and
      **UPI** (collect and intent/QR). Each returns to the wallet credited exactly once, and the
      receipt matches the Razorpay dashboard. (When payments are on the API sends
      `Cross-Origin-Opener-Policy: same-origin-allow-popups`, so these popups can report back;
      a blank popup or a payment that never confirms points at COOP or the CSP.)
- [ ] Dismiss Checkout halfway and let one payment fail: nothing is credited and a retry works.
- [ ] Refund a top-up from the wallet and from the admin console: `refund.processed` settles it.
- [ ] Send the dashboard's test webhook with the real secret: 200; with a wrong secret: 400.
- [ ] Only before `BERRY_WITHDRAWALS_ENABLED=true`, with **live** RazorpayX keys and small
      amounts (account validation does not exist in test mode): add a bank account **and a UPI
      ID** — both must reach `verified` (the VPA validation request shape is unverified, see
      BERRY_AND_PAYMENTS.md "Contributor payouts"), then send one small payout to each and
      watch `payout.processed` arrive.

## 8. Health, readiness and metrics

| Endpoint                            | Where                           | Use                                                                    |
| ----------------------------------- | ------------------------------- | ---------------------------------------------------------------------- |
| `GET /api/v1/health`                | public listener (`PORT`)        | Liveness only (`{"data":{"status":"ok"}}`); no internals               |
| `GET http://127.0.0.1:5001/ready`   | loopback only (`INTERNAL_PORT`) | 200 when MongoDB answers, transactions work and migrations are current |
| `GET http://127.0.0.1:5001/metrics` | loopback only                   | Prometheus text format                                                 |

The internal listener is bound to 127.0.0.1 on purpose, so an orchestrator's HTTP probe from
outside the host or pod cannot reach it. Probe from inside instead:

```bash
# Docker HEALTHCHECK / Kubernetes exec readiness probe (exit 0 only on 200):
python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5001/ready', timeout=3).status == 200 else 1)"
```

Kubernetes: `livenessProbe` as `httpGet` on `/api/v1/health` (port 5000), `readinessProbe` as
the exec command above. Metrics: scrape `127.0.0.1:5001/metrics` from a sidecar or host agent
in the same network namespace (Prometheus agent, Grafana Alloy, OpenTelemetry Collector).

Alert on:

- `/ready` failing for more than 2 minutes; restarts of the service;
- `cofoundry_http_server_errors_total` increasing; `cofoundry_job_failures_total{job=...}`
  increasing (any periodic job; `evaluation_worker` also counts crashes the worker catches
  itself, `interview_background` crashed interview background tasks);
- `cofoundry_events_total` for `payments.mismatch`, `payments.duplicate_capture`,
  `payments.refund_stuck`, `payments.reconcile_errors`, `payments.extra_refund_failed`,
  `security.webhook_signature_invalid`, `security.payment_signature_invalid` (any increase);
  `security.rate_limited`, `security.forbidden` (role and self-action refusals, e.g. probing of
  the admin area), `security.mfa_required` and `cofoundry_rate_limited_total` well above their
  baseline;
- a log line `periodic job ran` with `job` = `ledger_integrity`: that job reports only when
  account balances no longer match the journal (§12).

## 9. Logs

The API writes one JSON object per line to stdout (`LOG_FORMAT=json`, the production default;
`LOG_FILE` adds a file): `time`, `level`, `service` (`cofoundry-api`), `component`, `msg`,
`requestId`, `userId` and structured fields. The speech service writes the same shape with
`service` = `cofoundry-speech`, the API's request id and the same `level` names (`debug`, `info`,
`warning`, `error`, `critical`), so one alert on `level="warning"` covers both. Ship stdout with your platform's
collector (journald, Docker or Kubernetes logging to Loki, ELK or CloudWatch) and search by
`requestId` across both services. Every response carries `X-Request-Id`; support asks users
for it.

Redaction masks passwords, codes, tokens, cookies, keys and bank details, but treat logs as
confidential and keep them 30–90 days. Audit events (security, payments, ledger, admin
actions) are stored in MongoDB (`audit_events`) and visible in the admin console.

## 10. Speech service and code sandbox

- **Speech** (`services/speech`): a separate process or container on a private network,
  `npm run speech:setup` or `pip install -r services/speech/requirements.txt` plus a Piper
  voice and the Whisper model (~0.5 GB; 1–2 GB RAM for `small.en` int8 on CPU). The API needs
  `SPEECH_PROVIDER=http`, `SPEECH_SERVICE_URL` (https, or http on localhost: on another host
  put a TLS proxy in front) and the same `SPEECH_SERVICE_TOKEN` (32+ random characters) on
  both sides. Its limits (`WHISPER_MAX_SECONDS`, connections, timeouts) are in its README;
  `503 busy` means all transcription slots are in use.
- **Judge0**: CODE_EXECUTION.md (dedicated isolated host, `JUDGE0_AUTH_TOKEN`).

## 11. Backups and restore

| What                                           | How                                                                                                                    | Notes                                                                     |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| MongoDB                                        | Managed continuous backup, or `mongodump --uri "$MONGODB_URI" --oplog --gzip --archive=cofoundry-$(date +%F).gz` daily | Keep 14 daily + 8 weekly, encrypted, off the database hosts               |
| `RESUME_STORAGE_DIR`                           | Snapshot or `rsync` at the same time as the database                                                                   | Documents point at the files: restore both from the same point in time    |
| `DATA_ENCRYPTION_KEY` (+ previous keys)        | Secret manager, with its own backup and access log                                                                     | **Never in the same backup as the database.** Without it TOTP cannot work |
| Razorpay, SMTP, LLM, speech and Judge0 secrets | Secret manager                                                                                                         | Can be re-issued by the providers                                         |

Restore: stop the API → `mongorestore --uri ... --oplogReplay --gzip --archive=...` → restore
the resume directory → start with the same `DATA_ENCRYPTION_KEY` → `cli status` and `/ready` →
reconcile payments made after the backup (§12). Rehearse a restore into a scratch environment
every quarter.

## 12. Payments: reconciliation, refunds, ledger

- Lost checkout confirmations are fulfilled automatically: `reconcile()` runs every 10 minutes
  for unpaid orders between 10 minutes and 3 days old; unpaid orders expire after 24 hours.
  Run it on demand from the admin console (`POST /api/v1/admin/payments/reconcile-now`); the
  reconciliation view is `GET /api/v1/admin/payments/reconciliation`.
- **Refunds**: the owner within `BERRY_TOPUP_REFUND_DAYS`, or an administrator at any time
  (`POST /api/v1/admin/payments/orders/{id}/refund`). Berry is taken back first; spent Berry
  cannot be refunded. A second captured payment on an already-paid order is never credited and
  is flagged (`extraPaymentIds`) for an administrator to refund.
- `refund_pending` that does not settle: Razorpay is the source of truth; the reconciliation
  settles it from Razorpay's refund list. Never mark refunds by hand in MongoDB.
- **After a database restore**, Razorpay may hold captured payments or refunds that the
  restored data does not know: compare the Razorpay dashboard (payments and refunds since the
  backup time) with the orders, run reconcile-now (covers orders up to 3 days old) and handle
  older ones with an audited admin adjustment.
- **Ledger integrity** (`ledger_integrity` job): balances are recomputed from the journal
  every hour. A report means money state is inconsistent: pause payouts
  (`BERRY_WITHDRAWALS_ENABLED=false`, restart), keep the database as it is, and investigate
  with the journal entries (`berry_journal`) and audit events before any correction.

## 13. Incidents

**Lost authenticator.** The person signs in with a recovery code (_Account security_ for staff, _Safety & account_ for founders and
candidates, then
regenerates codes). If they have none: verify their identity out of band, then an
administrator uses the admin console's _Reset two-step verification_
(`POST /api/v1/admin/users/{id}/mfa/reset`: turns TOTP off, ends every session, emails a
security notice, audited). For the last administrator, or when no administrator can sign in,
an operator runs on the server:

```bash
cd /srv/cofoundry/app/apps/api
.venv/bin/python -m cofoundry_api.cli reset-mfa person@example.com --reason "TICKET-123: identity checked by video call"
```

The person signs in with their password and enrols again immediately.

**Compromised account.** Suspend it in the admin console (ends its sessions), reset the
password through the forgot-password flow, check `audit_events` for its actions, review
payouts and payout-account changes (security emails were sent).

**Leaked secret.** Rotate it at the source and restart:

- Razorpay key secret: generate new live keys, update both values, restart, revoke the old.
- Webhook secret: set the new secret in the dashboard(s) and `RAZORPAY_WEBHOOK_SECRET` at the
  same time; events signed with the old secret are refused and Razorpay retries them.
- `SPEECH_SERVICE_TOKEN`, `JUDGE0_AUTH_TOKEN`, SMTP password, LLM key: replace on both sides.
- `DATA_ENCRYPTION_KEY` (also as a routine rotation): put the new key in
  `DATA_ENCRYPTION_KEY` and the old one in `DATA_ENCRYPTION_KEYS_PREVIOUS`, restart (old TOTP
  seeds still open and are re-sealed on use), then
  `python -m cofoundry_api.cli rotate-data-key` (`--dry-run` first). Keep the old key listed
  while the command still reports recovery codes keyed with it; remove it afterwards. If the
  key leaked together with the database, also reset every second factor.

**Payment provider outage.** Top-ups fail cleanly; nothing to do. Afterwards run
reconcile-now and check `payments.*` events.

**Speech service overloaded or down.** Interviews fall back to typed answers; restart or scale
the speech host; look for `speech.request` lines with `status` 503/422 and for
`speech.connections_exhausted`.

**Privacy requests.** Data export (`GET /me/export`), account deletion (`DELETE /me`) and the
retention jobs are **not implemented yet** (Phases 15–18). Until they are, handle requests
manually with an administrator and record each one.
