// scripts/api.mjs setup commands (security review S10): the production install is the
// hash-locked runtime set only. It used to be `npm run api:setup` on the server: pip upgraded to
// whatever was newest, then requirements-dev.txt (pytest, pip-audit, ruff and their trees) with
// every transitive dependency floating, inside the process that holds the live secrets.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function planned(...args) {
  const r = spawnSync(process.execPath, [path.join(root, 'scripts', 'api.mjs'), ...args], {
    encoding: 'utf8',
  });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout
    .split(/\r?\n/)
    .filter((line) => line.startsWith('$ '))
    .map((line) => line.slice(2));
}

const pipInstalls = (commands) => commands.filter((c) => c.includes(' -m pip install'));

test('setup-prod installs the hash-locked runtime set and nothing else', () => {
  const commands = planned('setup-prod', '--dry-run');
  assert.deepEqual(
    pipInstalls(commands).map((c) => c.slice(c.indexOf(' -m pip'))),
    [' -m pip install --require-hashes -r requirements-lock.txt'],
  );
  for (const c of commands) {
    assert.ok(!c.includes('requirements-dev.txt'), c);
    assert.ok(!c.includes('--upgrade'), c); // pip itself is not fetched from the index either
  }
  // A venv left by the development setup (pytest, ruff, pip-audit) is refused first.
  const check = commands.findIndex((c) => c.includes('find_spec') && c.includes('pip_audit'));
  assert.ok(check >= 0 && check < commands.indexOf(pipInstalls(commands)[0]), commands.join('\n'));
});

test('setup-prod --with-sentry adds only the pinned, hashed Sentry SDK', () => {
  assert.deepEqual(
    pipInstalls(planned('setup-prod', '--with-sentry', '--dry-run')).map((c) =>
      c.slice(c.indexOf(' -m pip')),
    ),
    [' -m pip install --require-hashes -r requirements-sentry-lock.txt'],
  );
  const lock = readFileSync(path.join(root, 'apps', 'api', 'requirements-sentry-lock.txt'), 'utf8');
  assert.match(lock, /^-r requirements-lock\.txt$/m);
  assert.match(lock, /^sentry-sdk==\d+\.\d+\.\d+ \\$/m);
});

test('the development setup installs the same lock before the dev tools', () => {
  const installs = pipInstalls(planned('setup', '--dry-run')).map((c) =>
    c.slice(c.indexOf(' -m pip')),
  );
  assert.deepEqual(installs, [
    ' -m pip install --upgrade pip',
    ' -m pip install --require-hashes -r requirements-lock.txt',
    ' -m pip install -r requirements-dev.txt',
  ]);
});

test('the production docs install with api:setup:prod, never the development setup', () => {
  const pkg = JSON.parse(readFileSync(path.join(root, 'package.json'), 'utf8'));
  assert.equal(pkg.scripts['api:setup:prod'], 'node scripts/api.mjs setup-prod');
  const runbook = readFileSync(path.join(root, 'docs', 'operations', 'RUNBOOK.md'), 'utf8');
  const deploy = runbook.split('## 3. First deployment')[1].split('\n## 5.')[0];
  assert.ok(deploy.includes('npm run api:setup:prod'));
  assert.ok(!/npm run api:setup(?!:prod)/.test(deploy), 'RUNBOOK §3-4 still run npm run api:setup');
  const readme = readFileSync(path.join(root, 'README.md'), 'utf8');
  const production = readme.split('export NODE_ENV=production')[0].split('```bash').at(-1);
  assert.ok(production.includes('npm run api:setup:prod'), production);
});
