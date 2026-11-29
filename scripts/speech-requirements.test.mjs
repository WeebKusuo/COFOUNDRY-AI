// services/speech/requirements.txt (audit L47): `pip-audit -r` audits the versions a file names,
// so every direct dependency must be an exact pin for each supported Python version (a range
// such as numpy>=1.24,<3 resolves to the newest release while an older one may be installed).
// The unpinned transitive set is covered by auditing the installed environment.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const PYTHONS = ['3.9', '3.10', '3.11', '3.12', '3.13', '3.14'];

function parse(text) {
  return text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith('#'))
    .map((line) => {
      const m =
        /^([A-Za-z0-9._-]+)==([0-9][A-Za-z0-9.]*)(?:\s*;\s*python_version\s*(<=|>=|==|<|>)\s*"(\d+\.\d+)")?$/.exec(
          line,
        );
      assert.ok(m, `not an exact pin: ${line}`);
      return { name: m[1].toLowerCase(), version: m[2], op: m[3], py: m[4] };
    });
}

function applies(req, python) {
  if (!req.op) return true;
  const [a, b] = [python, req.py].map((v) => v.split('.').map(Number));
  const cmp = a[0] - b[0] || a[1] - b[1];
  return { '<': cmp < 0, '<=': cmp <= 0, '==': cmp === 0, '>=': cmp >= 0, '>': cmp > 0 }[req.op];
}

test('every speech dependency is pinned exactly, once per supported Python version', () => {
  const reqs = parse(read('services/speech/requirements.txt'));
  const names = [...new Set(reqs.map((r) => r.name))];
  assert.ok(names.includes('numpy') && names.includes('av') && names.includes('faster-whisper'));
  for (const python of PYTHONS) {
    for (const name of names) {
      const pins = reqs.filter((r) => r.name === name && applies(r, python));
      assert.equal(pins.length, 1, `${name} on Python ${python}: ${pins.length} pins`);
    }
  }
});

test('the speech audit also covers the installed environment (transitive dependencies)', () => {
  const pkg = JSON.parse(read('package.json'));
  assert.equal(pkg.scripts['audit:speech'], 'node scripts/api.mjs audit-speech');
  assert.match(read('scripts/api.mjs'), /case 'audit-speech'[\s\S]*'--path'/);
  const speechJob = read('.github/workflows/ci.yml')
    .split(/\n {2}audit:\n/)[0]
    .split(/\n {2}speech:\n/)[1];
  assert.ok(speechJob, 'ci.yml has a speech job before the audit job');
  assert.match(speechJob, /pip_audit[\s\S]*--path/);
});
