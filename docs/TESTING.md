# Testing and packaging

How the test suites use MongoDB, and how to build a release ZIP. For the commands themselves,
see [Quality checks](../README.md#quality-checks) in the README.

## API tests (pytest)

API tests start a throwaway single-node `mongod` replica set for each run, with a fresh
database. The `mongod` binary must be installed: on `PATH`, at `MONGOD_BINARY`, or at the default
Windows install path.

To use an existing **replica set** instead, set `MONGODB_TEST_URI`. Only its server is used:

- The database path in the URI is ignored.
- Each run creates and drops its own `cofoundry_test_<random>` database.
- Each run also creates a few short-lived databases that carry a random suffix (`cofoundry_fresh_*`, `cofoundry_e2e_*`, `cofoundry_main_*`, `old_e2e_*`, `victim_*`).
- The database the URI names is never migrated, emptied or dropped.

Point it at a server you can spare anyway: the E2E guard tests also sweep `cofoundry_e2e_<random>`
databases left there more than a day ago.

## E2E tests (Playwright)

E2E tests use an in-memory MongoDB replica set (`mongodb-memory-server`, which downloads a
`mongod` binary on first run), or the server in `E2E_MONGODB_URI`. Either way, each run creates its
own `cofoundry_e2e_<random>` database.

The database is dropped when the server stops on SIGTERM. Playwright sends SIGTERM on Linux and macOS (`webServer.gracefulShutdown` in `e2e/playwright.config.ts`). Set `E2E_KEEP_DATABASE=1` to keep the database.

On Windows, Playwright kills the server's process tree without a signal. The database therefore stays behind, as after any SIGKILL, until a later run drops it a day later.

The E2E server refuses to drop a database without `e2e` in its name, or one that holds non-demo accounts. Pointing `E2E_MONGODB_URI` at a development server therefore never touches its `cofoundry` database.

## Test doubles

Automated tests and E2E use deterministic **test doubles** for the LLM, the speech service and
the code sandbox (the `mock` providers). Production refuses these providers, and reports that they
produce say so.

## Packaging a release ZIP

```bash
npm run package:zip -- 14-amendment   # writes release/cofoundry-ai-phase-14-amendment.zip
```

The ZIP leaves out:

- `node_modules` and `.git`
- `.env*`, except `.env.example`
- build output and caches
- private runtime data (`var/`, for example uploaded resumes)
- the local MongoDB `data/` directory, and any other directory that holds MongoDB data files
- Python virtualenvs
- downloaded speech models
