#!/usr/bin/env node
// FastAPI backend helper (apps/api). Cross-platform wrapper around its virtualenv.
//   node scripts/api.mjs setup     development: create apps/api/.venv, install the hash-locked
//                                  runtime set (requirements-lock.txt), then the dev tools
//   node scripts/api.mjs setup-prod [--with-sentry]   production host: the hash-locked runtime
//                                  set ONLY (no test or lint tools, pip left as installed);
//                                  --with-sentry adds the pinned Sentry SDK
//                                  (requirements-sentry-lock.txt)
//   (setup and setup-prod accept --dry-run: print the commands instead of running them)
//   node scripts/api.mjs dev       run the API on PORT (default 5000) with the repo-root .env
//                                  (`start` is the same command; production reads its env too)
//   node scripts/api.mjs test      run the pytest suite (starts a throwaway mongod)
//   node scripts/api.mjs lint      ruff over apps/api and services/speech
//   node scripts/api.mjs audit [requirements file, relative to apps/api]   pip-audit (default:
//                                  requirements-sentry-lock.txt, the exact production set)
//   node scripts/api.mjs audit-speech   pip-audit of services/speech/requirements.txt and of
//                                  the packages installed in services/speech/.venv
//   node scripts/api.mjs migrate | status | seed [--reset] | create-admin EMAIL NAME
//                        | reset-mfa EMAIL --reason "..." | rotate-data-key [--dry-run]
//                                  operator commands (python -m cofoundry_api.cli ...)
import { spawnSync, spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const apiDir = path.join(root, 'apps', 'api');
const venv = path.join(apiDir, '.venv');
const venvPython =
  process.platform === 'win32'
    ? path.join(venv, 'Scripts', 'python.exe')
    : path.join(venv, 'bin', 'python');

function systemPython() {
  for (const cmd of process.platform === 'win32' ? ['python', 'py'] : ['python3', 'python']) {
    const r = spawnSync(cmd, ['-c', 'import sys; print(sys.version_info >= (3, 12))'], {
      encoding: 'utf8',
    });
    if (r.status === 0 && r.stdout.trim() === 'True') return cmd;
  }
  console.error('Python 3.12+ is required (python.org).');
  process.exit(1);
}

const [command = 'dev', ...args] = process.argv.slice(2);
const dryRun = ['setup', 'setup-prod'].includes(command) && args.includes('--dry-run');
const rest = args.filter((a) => !(dryRun && a === '--dry-run'));

function run(cmd, args, opts = {}) {
  if (dryRun) {
    console.log(`$ ${[cmd, ...args].join(' ')}`);
    return;
  }
  const r = spawnSync(cmd, args, { stdio: 'inherit', cwd: apiDir, ...opts });
  if (r.status !== 0) process.exit(r.status ?? 1);
}

// Every runtime package (direct and transitive) pinned with its sha256: pip refuses anything
// else, including a dependency the lock does not list.
const RUNTIME_LOCK = 'requirements-lock.txt';
const SENTRY_LOCK = 'requirements-sentry-lock.txt';
// A production venv must not hold the dev tools (their install hooks and .pth files run in
// the API process too): an earlier `npm run api:setup` venv is refused.
const NO_DEV_TOOLS = [
  'import importlib.util, sys',
  "found = [m for m in ('pytest', 'ruff', 'pip_audit') if importlib.util.find_spec(m)]",
  "sys.exit('apps/api/.venv holds development tools (' + ', '.join(found) + '): delete " +
    "apps/api/.venv and run npm run api:setup:prod again' if found else 0)",
].join('; ');

function createVenv() {
  if (!existsSync(venvPython)) run(dryRun ? 'python' : systemPython(), ['-m', 'venv', venv]);
}

function requireVenv() {
  if (!existsSync(venvPython)) {
    console.error('apps/api/.venv is missing. Run: npm run api:setup');
    process.exit(1);
  }
}

switch (command) {
  case 'setup':
    createVenv();
    run(venvPython, ['-m', 'pip', 'install', '--upgrade', 'pip']);
    // The runtime set first, from the lock: tests run against what production installs.
    run(venvPython, ['-m', 'pip', 'install', '--require-hashes', '-r', RUNTIME_LOCK]);
    run(venvPython, ['-m', 'pip', 'install', '-r', 'requirements-dev.txt']);
    console.log('API environment ready. Next: npm run db:migrate && npm run db:seed');
    break;
  case 'setup-prod':
    createVenv();
    run(venvPython, ['-c', NO_DEV_TOOLS]);
    run(venvPython, [
      '-m',
      'pip',
      'install',
      '--require-hashes',
      '-r',
      rest.includes('--with-sentry') ? SENTRY_LOCK : RUNTIME_LOCK,
    ]);
    console.log('API runtime installed (hash-locked). Next: npm run db:migrate');
    break;
  case 'dev':
  case 'start': {
    requireVenv();
    const child = spawn(venvPython, ['-m', 'cofoundry_api'], { stdio: 'inherit', cwd: apiDir });
    for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => child.kill(sig));
    child.on('exit', (code) => process.exit(code ?? 0));
    break;
  }
  case 'test':
    requireVenv();
    run(venvPython, ['-m', 'pytest', '-q', '-p', 'no:cacheprovider', ...rest]);
    break;
  case 'lint':
    requireVenv();
    if (spawnSync(venvPython, ['-m', 'ruff', '--version'], { cwd: apiDir }).status !== 0) {
      console.error('ruff is not installed in apps/api/.venv. Run: npm run api:setup');
      process.exit(1);
    }
    // Each tree uses its own settings (apps/api/pyproject.toml, services/speech/ruff.toml).
    run(venvPython, ['-m', 'ruff', 'check', '.', path.join('..', '..', 'services', 'speech')]);
    break;
  case 'audit': {
    requireVenv();
    // A lock file is audited exactly as pinned (hashes required, nothing re-resolved); any
    // other requirements file is resolved in a temporary environment.
    const file = rest[0] ?? SENTRY_LOCK;
    run(venvPython, [
      '-m',
      'pip_audit',
      '--progress-spinner',
      'off',
      ...(file.endsWith('-lock.txt') ? ['--require-hashes'] : []),
      '-r',
      file,
    ]);
    break;
  }
  case 'audit-speech': {
    requireVenv();
    const audit = ['-m', 'pip_audit', '--progress-spinner', 'off'];
    // The pinned direct dependencies (transitive ones resolve to their newest versions here).
    run(venvPython, [
      ...audit,
      '-r',
      path.join('..', '..', 'services', 'speech', 'requirements.txt'),
    ]);
    // What actually runs: every package installed in the speech service's virtualenv.
    const speechVenv = path.join(root, 'services', 'speech', '.venv');
    const speechPython =
      process.platform === 'win32'
        ? path.join(speechVenv, 'Scripts', 'python.exe')
        : path.join(speechVenv, 'bin', 'python');
    if (!existsSync(speechPython)) {
      console.log('services/speech/.venv is not set up; audited requirements.txt only.');
      break;
    }
    const site = spawnSync(
      speechPython,
      ['-c', "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
      { encoding: 'utf8' },
    );
    if (site.status !== 0) process.exit(site.status ?? 1);
    run(venvPython, [...audit, '--path', site.stdout.trim()]);
    break;
  }
  case 'migrate':
  case 'status':
  case 'seed':
  case 'create-admin':
  case 'reset-mfa':
  case 'rotate-data-key':
    requireVenv();
    run(venvPython, ['-m', 'cofoundry_api.cli', command, ...rest]);
    break;
  default:
    console.error(`unknown command ${command}`);
    process.exit(1);
}
