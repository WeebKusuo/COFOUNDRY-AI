// withDatabase (e2e/shared.ts, audit L48): every E2E run gets its own cofoundry_e2e_<random>
// database on the E2E_MONGODB_URI server, so a run never drops the database the URI names.
// e2e/shared.ts is TypeScript, loaded through tsx (npm run test:scripts).
import assert from 'node:assert/strict';
import test from 'node:test';
import { tsImport } from 'tsx/esm/api';

const { withDatabase } = await tsImport('../e2e/shared.ts', import.meta.url);
const DB = 'cofoundry_e2e_1a2b3c4d';

test('a URI without a database path gets the run database', () => {
  assert.equal(withDatabase('mongodb://127.0.0.1:27017', DB), `mongodb://127.0.0.1:27017/${DB}`);
  assert.equal(withDatabase('mongodb://127.0.0.1:27017/', DB), `mongodb://127.0.0.1:27017/${DB}`);
});

test('the audit case /?replicaSet= (which resolved to the main cofoundry database) is redirected', () => {
  assert.equal(
    withDatabase('mongodb://127.0.0.1:27017/?replicaSet=rs0', DB),
    `mongodb://127.0.0.1:27017/${DB}?replicaSet=rs0`,
  );
  assert.equal(
    withDatabase('mongodb://h1:27017,h2:27017/cofoundry?replicaSet=rs0&w=majority', DB),
    `mongodb://h1:27017,h2:27017/${DB}?replicaSet=rs0&w=majority`,
  );
});

test('credentials without authSource keep authenticating against the old database (or admin)', () => {
  assert.equal(
    withDatabase('mongodb://u:p@db.internal:27017/cofoundry?replicaSet=rs0', DB),
    `mongodb://u:p@db.internal:27017/${DB}?replicaSet=rs0&authSource=cofoundry`,
  );
  assert.equal(
    withDatabase('mongodb://u:p@db.internal:27017', DB),
    `mongodb://u:p@db.internal:27017/${DB}?authSource=admin`,
  );
  assert.equal(
    withDatabase('mongodb://u:p@db.internal:27017/?tls=true', DB),
    `mongodb://u:p@db.internal:27017/${DB}?tls=true&authSource=admin`,
  );
});

test('an existing authSource is kept as it is', () => {
  assert.equal(
    withDatabase('mongodb://u:p@db.internal/cofoundry?authSource=users&tls=true', DB),
    `mongodb://u:p@db.internal/${DB}?authSource=users&tls=true`,
  );
  assert.equal(
    withDatabase('mongodb://u:p@db.internal/cofoundry?AuthSource=users', DB),
    `mongodb://u:p@db.internal/${DB}?AuthSource=users`,
  );
});

test('mongodb+srv URIs are supported; anything else is refused', () => {
  assert.equal(
    withDatabase(' mongodb+srv://u:p@cluster0.example.net/prod?retryWrites=true ', DB),
    `mongodb+srv://u:p@cluster0.example.net/${DB}?retryWrites=true&authSource=prod`,
  );
  assert.equal(
    withDatabase('mongodb+srv://cluster0.example.net', DB),
    `mongodb+srv://cluster0.example.net/${DB}`,
  );
  for (const bad of ['', 'postgres://h/db', 'http://127.0.0.1:27017/cofoundry', 'mongodb://']) {
    assert.throws(() => withDatabase(bad, DB), /mongodb:\/\/ or mongodb\+srv:\/\//);
  }
});
