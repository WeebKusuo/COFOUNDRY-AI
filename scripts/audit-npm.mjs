#!/usr/bin/env node
// npm dependency audit gate (npm run audit:web; CI on every push and weekly).
//
// Audits the PRODUCTION dependencies of the workspaces that ship (the web bundle, the shared
// package and the root) and fails on any advisory at or above --level (default: high) that
// scripts/audit-allowlist.json does not allow. Workspaces listed there as excluded (the retired
// Express server) never ship: their advisories are printed for information and never fail.
//
// Usage: node scripts/audit-npm.mjs [--level low|moderate|high|critical]
// Exit codes: 0 ok, 1 advisories need attention, 2 the audit itself could not run.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(here, '..');
export const SEVERITY = { info: 0, low: 1, moderate: 2, high: 3, critical: 4 };

/** Workspace package names declared by the root package.json (`apps/*`, `packages/*`...). */
export function workspaceNames(root = ROOT) {
  const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
  const names = [];
  for (const pattern of pkg.workspaces ?? []) {
    const dirs = pattern.endsWith('/*')
      ? fs
          .readdirSync(path.join(root, pattern.slice(0, -2)), { withFileTypes: true })
          .filter((d) => d.isDirectory())
          .map((d) => path.join(pattern.slice(0, -2), d.name))
      : [pattern];
    for (const dir of dirs) {
      const file = path.join(root, dir, 'package.json');
      if (fs.existsSync(file)) names.push(JSON.parse(fs.readFileSync(file, 'utf8')).name);
    }
  }
  return names.sort();
}

/** Workspaces whose production dependencies ship (all minus the allow-list's exclusions). */
export function shippedWorkspaces(names, allowlist) {
  const excluded = new Set((allowlist.excludedWorkspaces ?? []).map((w) => w.workspace));
  return names.filter((n) => !excluded.has(n));
}

export function auditArgs(workspaces) {
  return [
    'audit',
    '--omit=dev',
    '--json',
    ...(workspaces
      ? ['--include-workspace-root', ...workspaces.map((w) => `--workspace=${w}`)]
      : []),
  ];
}

function advisoryId(via) {
  const m = /GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}/i.exec(via.url ?? '');
  return m ? m[0] : String(via.source);
}

/** Advisories in an `npm audit --json` report (one per advisory and package). */
export function advisoriesFrom(report) {
  const seen = new Map();
  for (const [name, vuln] of Object.entries(report.vulnerabilities ?? {})) {
    for (const via of vuln.via ?? []) {
      if (typeof via !== 'object' || via === null) continue; // "via <package>": listed there
      const adv = {
        id: advisoryId(via),
        package: via.name ?? name,
        severity: via.severity ?? vuln.severity ?? 'info',
        title: via.title ?? '',
        url: via.url ?? '',
        range: via.range ?? '',
      };
      seen.set(`${adv.id} ${adv.package}`, adv);
    }
  }
  return [...seen.values()].sort((a, b) => a.id.localeCompare(b.id));
}

function expired(entry, today) {
  return !entry.expires || !(new Date(`${entry.expires}T23:59:59Z`) >= today);
}

/**
 * Splits advisories into `failing` (at or above `level`, not allowed), `allowed`, `expired`
 * (allowed until a date that has passed: counted as not allowed) and `below` (under `level`).
 * `stale` lists allow-list entries that matched nothing.
 */
export function evaluate(advisories, allowlist, { level = 'high', today = new Date() } = {}) {
  const min = SEVERITY[level];
  if (min === undefined) throw new Error(`unknown level ${level}`);
  const entries = allowlist.advisories ?? [];
  const used = new Set();
  const out = { failing: [], allowed: [], expired: [], below: [], stale: [] };
  for (const adv of advisories) {
    const entry = entries.find((e) => e.id === adv.id && (!e.package || e.package === adv.package));
    if (entry) used.add(entry);
    if (entry && !expired(entry, today)) {
      out.allowed.push({ ...adv, reason: entry.reason });
      continue;
    }
    if (entry) out.expired.push({ ...adv, expires: entry.expires ?? '(no expiry date)' });
    if ((SEVERITY[adv.severity] ?? 0) >= min) out.failing.push(adv);
    else out.below.push(adv);
  }
  out.stale = entries.filter((e) => !used.has(e));
  return out;
}

function runAudit(args) {
  const options = { cwd: ROOT, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 };
  // npm is npm.cmd on Windows, which needs a shell; the arguments are fixed flags and workspace
  // names from package.json, so the command line is built here rather than escaped by Node.
  const res =
    process.platform === 'win32'
      ? spawnSync(`npm ${args.join(' ')}`, { ...options, shell: true })
      : spawnSync('npm', args, options);
  let report;
  try {
    report = JSON.parse(res.stdout);
  } catch {
    throw new Error(`npm audit did not return JSON (exit ${res.status}): ${res.stderr.trim()}`);
  }
  if (report.error)
    throw new Error(`npm audit failed: ${report.error.summary ?? report.error.code}`);
  return report;
}

const line = (a) => `  ${a.severity.padEnd(8)} ${a.package.padEnd(22)} ${a.id}  ${a.title}`;

function main() {
  const i = process.argv.indexOf('--level');
  const level = i > 0 ? process.argv[i + 1] : 'high';
  const allowlist = JSON.parse(fs.readFileSync(path.join(here, 'audit-allowlist.json'), 'utf8'));
  const shipped = shippedWorkspaces(workspaceNames(), allowlist);
  let shippedAdvisories;
  let everything;
  try {
    shippedAdvisories = advisoriesFrom(runAudit(auditArgs(shipped)));
    everything = advisoriesFrom(runAudit(auditArgs(null)));
  } catch (err) {
    console.error(String(err instanceof Error ? err.message : err));
    process.exit(2);
  }
  const result = evaluate(shippedAdvisories, allowlist, { level });
  const shippedKeys = new Set(shippedAdvisories.map((a) => `${a.id} ${a.package}`));
  const notShipped = everything.filter((a) => !shippedKeys.has(`${a.id} ${a.package}`));

  console.log(`npm audit (production dependencies of ${shipped.join(', ')} and the root)`);
  console.log(`Fails on: ${level} and above, unless allow-listed in scripts/audit-allowlist.json`);
  if (result.allowed.length) {
    console.log('\nAllowed (see the reasons in scripts/audit-allowlist.json):');
    result.allowed.forEach((a) => console.log(line(a)));
  }
  if (result.below.length) {
    console.log(`\nBelow ${level} (not failing):`);
    result.below.forEach((a) => console.log(line(a)));
  }
  if (notShipped.length) {
    console.log('\nOnly in workspaces that never ship (information):');
    notShipped.forEach((a) => console.log(line(a)));
  }
  result.expired.forEach((a) =>
    console.log(`\nAllow-list entry for ${a.id} expired on ${a.expires}: re-review it.`),
  );
  result.stale.forEach((e) =>
    console.log(`\nAllow-list entry ${e.id} (${e.package}) no longer matches: remove it.`),
  );
  if (result.failing.length) {
    console.log(
      `\nFAIL: ${result.failing.length} advisor${result.failing.length === 1 ? 'y' : 'ies'}:`,
    );
    result.failing.forEach((a) => console.log(`${line(a)}\n           ${a.url}`));
    process.exit(1);
  }
  console.log('\nOK: no unallowed advisories at or above the threshold.');
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
