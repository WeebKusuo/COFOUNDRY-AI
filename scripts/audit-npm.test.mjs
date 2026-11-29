// npm audit gate logic (npm run test:scripts). `npm audit --omit=dev` used to fail forever on
// the retired Express server's advisories, so it could not serve as a gate.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  advisoriesFrom,
  auditArgs,
  evaluate,
  shippedWorkspaces,
  workspaceNames,
} from './audit-npm.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const allowlist = JSON.parse(fs.readFileSync(path.join(here, 'audit-allowlist.json'), 'utf8'));

// Shape of `npm audit --json` (npm 10/11): advisories sit in `via` objects; strings point at the
// dependency that carries the advisory.
const REPORT = {
  vulnerabilities: {
    dompurify: {
      name: 'dompurify',
      severity: 'low',
      via: [
        {
          source: 1242882,
          name: 'dompurify',
          title: 'SMIL attributeName=href guard',
          url: 'https://github.com/advisories/GHSA-c6gr-qvv4-5v3f',
          severity: 'low',
          range: '<=3.4.16',
        },
      ],
    },
    'monaco-editor': { name: 'monaco-editor', severity: 'low', via: ['dompurify'] },
    'left-pad': {
      name: 'left-pad',
      severity: 'high',
      via: [
        {
          source: 1,
          name: 'left-pad',
          title: 'Prototype pollution',
          url: 'https://github.com/advisories/GHSA-aaaa-bbbb-cccc',
          severity: 'high',
          range: '<2.0.0',
        },
      ],
    },
  },
};

test('the retired Express server is not part of the shipped audit scope', () => {
  const names = workspaceNames();
  assert.ok(names.includes('@cofoundry/server'));
  const shipped = shippedWorkspaces(names, allowlist);
  assert.ok(!shipped.includes('@cofoundry/server'));
  assert.ok(shipped.includes('@cofoundry/web') && shipped.includes('@cofoundry/shared'));
  assert.deepEqual(auditArgs(['@cofoundry/shared', '@cofoundry/web']), [
    'audit',
    '--omit=dev',
    '--json',
    '--include-workspace-root',
    '--workspace=@cofoundry/shared',
    '--workspace=@cofoundry/web',
  ]);
});

test('advisories are read from via objects, one per advisory', () => {
  const ids = advisoriesFrom(REPORT).map((a) => `${a.package} ${a.id} ${a.severity}`);
  assert.deepEqual(ids, ['left-pad GHSA-aaaa-bbbb-cccc high', 'dompurify GHSA-c6gr-qvv4-5v3f low']);
});

test('high advisories fail unless allow-listed; lower ones are reported only', () => {
  const today = new Date('2026-12-01T00:00:00Z');
  const result = evaluate(advisoriesFrom(REPORT), allowlist, { today });
  assert.deepEqual(
    result.failing.map((a) => a.id),
    ['GHSA-aaaa-bbbb-cccc'],
  );
  assert.deepEqual(
    result.allowed.map((a) => a.id),
    ['GHSA-c6gr-qvv4-5v3f'],
  );
  assert.ok(result.stale.some((e) => e.id === 'GHSA-mrv2-3pqr-j5jr')); // not in this report

  const strict = evaluate(advisoriesFrom(REPORT), { advisories: [] }, { level: 'low', today });
  assert.equal(strict.failing.length, 2);
  const lenient = evaluate(
    advisoriesFrom(REPORT),
    { advisories: [] },
    { level: 'critical', today },
  );
  assert.equal(lenient.failing.length, 0);
  assert.equal(lenient.below.length, 2);
});

test('an expired allow-list entry no longer hides its advisory', () => {
  const list = {
    advisories: [
      { id: 'GHSA-aaaa-bbbb-cccc', package: 'left-pad', reason: 'r', expires: '2026-11-30' },
    ],
  };
  const before = evaluate(advisoriesFrom(REPORT), list, {
    today: new Date('2026-11-30T12:00:00Z'),
  });
  assert.equal(before.failing.length, 0);
  const after = evaluate(advisoriesFrom(REPORT), list, { today: new Date('2026-12-01T00:00:01Z') });
  assert.deepEqual(
    after.failing.map((a) => a.id),
    ['GHSA-aaaa-bbbb-cccc'],
  );
  assert.equal(after.expired.length, 1);
});

test('every allow-list entry has a reason, and advisory entries an expiry date', () => {
  for (const w of allowlist.excludedWorkspaces) assert.ok(w.workspace && w.reason.length > 40);
  for (const a of allowlist.advisories) {
    assert.match(a.id, /^GHSA-/);
    assert.ok(a.package && a.reason.length > 40);
    assert.match(a.expires, /^\d{4}-\d\d-\d\d$/);
  }
});
