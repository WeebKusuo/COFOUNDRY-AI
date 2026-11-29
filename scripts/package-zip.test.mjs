// Release ZIP contents (npm run test:scripts). The ZIP is shared with people outside the team,
// so private runtime data must never end up in it.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { walk } from './package-zip.mjs';

function tree(files) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'cofoundry-zip-test-'));
  for (const rel of files) {
    fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
    fs.writeFileSync(path.join(root, rel), 'x');
  }
  return root;
}

test('the README mongod --dbpath ./data directory is never packaged', () => {
  const root = tree([
    'README.md',
    'data/WiredTiger',
    'data/collection-0-123.wt',
    'data/journal/WiredTigerLog.0000000001',
    'apps/api/tests/shared/data/fixture.json', // nested data/ holds test fixtures: kept
  ]);
  try {
    const rels = walk(root)
      .map((f) => f.rel)
      .sort();
    assert.deepEqual(rels, ['README.md', 'apps/api/tests/shared/data/fixture.json'].sort());
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a MongoDB data directory is left out wherever it is, and reported', () => {
  const root = tree([
    'notes.txt',
    'mongo-db/mongod.lock',
    'mongo-db/sizeStorer.wt',
    'x/db/WiredTiger.wt',
  ]);
  try {
    const skipped = [];
    const rels = walk(root, '', skipped)
      .map((f) => f.rel)
      .sort();
    assert.deepEqual(rels, ['notes.txt']);
    assert.deepEqual(skipped, ['mongo-db', 'x/db']);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('secrets, virtualenvs, runtime data and caches stay out; .env.example stays in', () => {
  const root = tree([
    '.env',
    '.env.local',
    '.env.example',
    'apps/api/.venv/Lib/site.py',
    'apps/api/var/resumes/abc.pdf',
    'apps/api/cofoundry_api/__pycache__/x.pyc',
    'apps/api/.pytest_cache/v/cache/nodeids',
    'apps/api/.ruff_cache/0.17.6/10220420177246985046',
    'services/speech/.ruff_cache/.gitignore',
    'apps/api/.mypy_cache/3.12/cache.db',
    'services/speech/models/voice.onnx',
    'node_modules/pkg/index.js',
    'apps/api/cofoundry_api/main.py',
  ]);
  try {
    const rels = walk(root)
      .map((f) => f.rel)
      .sort();
    assert.deepEqual(rels, ['.env.example', 'apps/api/cofoundry_api/main.py'].sort());
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
