import os from 'node:os';
import path from 'node:path';

export const E2E_PORT = 5180;
export const BASE_URL = `http://localhost:${E2E_PORT}`;
export const E2E_PASSWORD = 'e2e-demo-password-2026';
/** Written by start-server.ts so tests can reach the same database (e.g. to expire sessions). */
export const STATE_FILE = path.join(os.tmpdir(), 'cofoundry-e2e-state.json');
/** The console email provider writes every email here as an .eml file (cleared on start). */
export const OUTBOX_DIR = path.join(os.tmpdir(), 'cofoundry-e2e-outbox');

export const ACCOUNTS = {
  founder: 'founder@demo.cofoundry.test',
  candidate: 'asha@demo.cofoundry.test',
  moderator: 'moderator@demo.cofoundry.test',
  dev: 'dev@demo.cofoundry.test',
  mira: 'mira@demo.cofoundry.test',
  nila: 'nila@demo.cofoundry.test',
  hidden: 'hidden@demo.cofoundry.test',
  /** Not a demo account: created by apps/api/scripts/e2e_server.py at startup (E2E_ADMIN_EMAIL). */
  admin: 'admin@e2e.cofoundry.test',
} as const;

/**
 * The same server and options as `serverUri`, with the database path replaced by `dbName` (each
 * E2E run gets its own `cofoundry_e2e_<random>` database, whatever database the URI names). When
 * the URI carries credentials without `authSource`, the database it named (or `admin`) is kept
 * as `authSource`, because MongoDB authenticates against the URI's database by default.
 * Tested by scripts/e2e-shared.test.mjs.
 */
export function withDatabase(serverUri: string, dbName: string): string {
  const m = /^(mongodb(?:\+srv)?:\/\/[^/?]+)(?:\/([^?]*))?(?:\?(.*))?$/.exec(serverUri.trim());
  if (!m) throw new Error('E2E_MONGODB_URI must start with mongodb:// or mongodb+srv://');
  const [, authority = '', previousDb = '', query = ''] = m;
  const params = query ? query.split('&').filter(Boolean) : [];
  if (authority.includes('@') && !params.some((p) => p.toLowerCase().startsWith('authsource='))) {
    params.push(`authSource=${previousDb || 'admin'}`);
  }
  return `${authority}/${dbName}${params.length ? `?${params.join('&')}` : ''}`;
}
