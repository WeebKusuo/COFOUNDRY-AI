/**
 * E2E server launcher: provides a real MongoDB (in-memory replica set by default, or the server
 * named by E2E_MONGODB_URI), then runs the FastAPI E2E server (apps/api/scripts/e2e_server.py) on
 * http://localhost:5180, which serves the built SPA and the API from one origin on a freshly
 * migrated and demo-seeded database. Started by Playwright's webServer.
 *
 * Every run uses its own database, `cofoundry_e2e_<random>`, whatever database E2E_MONGODB_URI
 * names (see `withDatabase` in shared.ts), so pointing E2E_MONGODB_URI at a development or shared
 * server never wipes the `cofoundry` database. The E2E server drops that database when it stops
 * on SIGTERM/SIGINT: Playwright sends SIGTERM on POSIX (`webServer.gracefulShutdown` in
 * playwright.config.ts) and forwards nothing on Windows, where it kills the process tree; a
 * database left that way is dropped by a later run once it is a day old.
 */
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  ACCOUNTS,
  E2E_PASSWORD,
  E2E_PORT,
  OUTBOX_DIR,
  STATE_FILE,
  withDatabase,
} from './shared.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const apiDir = path.resolve(here, '../apps/api');
const venvPython =
  process.platform === 'win32'
    ? path.join(apiDir, '.venv', 'Scripts', 'python.exe')
    : path.join(apiDir, '.venv', 'bin', 'python');

async function main() {
  let serverUri = process.env.E2E_MONGODB_URI;
  let stopMongo: (() => Promise<unknown>) | null = null;
  if (!serverUri) {
    const { MongoMemoryReplSet } = await import('mongodb-memory-server');
    // A fixed data directory, cleared at every start: on Windows Playwright kills this process
    // tree, so stopMongo() never runs and a random per-run directory (about 200 MB) would leak
    // each time. E2E is single-instance (fixed port), so the previous run's directory is stale.
    const dbPath = path.join(os.tmpdir(), 'cofoundry-e2e-mongo');
    fs.rmSync(dbPath, { recursive: true, force: true });
    fs.mkdirSync(dbPath, { recursive: true });
    const replSet = await MongoMemoryReplSet.create({
      replSet: { count: 1 },
      instanceOpts: [{ dbPath }],
    });
    serverUri = replSet.getUri();
    stopMongo = () => replSet.stop();
  }
  const dbName = `cofoundry_e2e_${randomBytes(4).toString('hex')}`;
  const uri = withDatabase(serverUri, dbName);
  process.stdout.write(`e2e database: ${dbName}\n`);

  const webDistDir = path.resolve(here, '../apps/web/dist');
  if (!fs.existsSync(path.join(webDistDir, 'index.html'))) {
    throw new Error('apps/web/dist is missing; run `npm run build` first.');
  }
  if (!fs.existsSync(venvPython)) {
    throw new Error('apps/api/.venv is missing; run `npm run api:setup` first.');
  }

  // Real local-disk resume storage in a fresh temporary directory.
  const resumeDir = path.join(os.tmpdir(), 'cofoundry-e2e-resumes');
  fs.rmSync(resumeDir, { recursive: true, force: true });
  fs.mkdirSync(resumeDir, { recursive: true });
  fs.writeFileSync(STATE_FILE, JSON.stringify({ mongodbUri: uri }));
  // Emails (verification, password reset) land here; the sign-up spec reads the newest one.
  fs.rmSync(OUTBOX_DIR, { recursive: true, force: true });
  fs.mkdirSync(OUTBOX_DIR, { recursive: true });

  const child = spawn(venvPython, ['scripts/e2e_server.py'], {
    cwd: apiDir,
    stdio: 'inherit',
    env: {
      ...process.env,
      E2E_PORT: String(E2E_PORT),
      E2E_MONGODB_URI: uri,
      E2E_WEB_DIST_DIR: webDistDir,
      E2E_RESUME_DIR: resumeDir,
      E2E_PASSWORD,
      E2E_ADMIN_EMAIL: ACCOUNTS.admin,
      E2E_OUTBOX_DIR: OUTBOX_DIR,
    },
  });
  const stop = () => {
    child.kill('SIGTERM');
  };
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
  child.on('exit', (code) => {
    void (stopMongo ? stopMongo() : Promise.resolve()).finally(() => process.exit(code ?? 0));
  });
}

main().catch((err: unknown) => {
  process.stderr.write(`e2e server failed: ${err instanceof Error ? err.stack : String(err)}\n`);
  process.exit(1);
});
