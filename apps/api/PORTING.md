# Porting a feature module from `apps/server` (Express/TS) to `apps/api` (FastAPI)

The Python backend must be a **drop-in replacement**: the React app in `apps/web` and existing
MongoDB data keep working unchanged. Behaviour, status codes, error codes, wire field names and
document shapes must match the TypeScript implementation. The TS tests are the specification.

## Layout and wiring

- One package per feature: `cofoundry_api/<feature>/` with e.g. `models.py` (records + wire
  models), `store.py` (MongoDB), `service.py` (rules), `routes.py` (HTTP), `module.py`.
- `cofoundry_api/<feature>/module.py` exposes `setup(container)` and `router` (an
  `APIRouter`, paths relative to `/api/v1`). The module list is `cofoundry_api/modules.py`
  (already contains every planned module — do not edit it). Stubs exist; replace them.
- `setup` builds stores/services and attaches them: `container.profiles = ProfileService(...)`.
  Modules are set up in list order, so you may use services of EARLIER modules. For LATER
  modules (cascades such as "brief closed → cancel interviews"), look them up lazily at call
  time: `svc = getattr(container, "interviews", None)`; `if svc: await svc.on_brief_closed(id)`.
- Periodic sweeps: `container.add_periodic("name", seconds, coroutine_fn)` (same intervals as
  `apps/server/src/index.ts`). The clock is `container.now()` — never call `datetime.now()` in
  services (tests inject `FakeClock`).

## Foundation you must use (read these files first)

| Need                    | Use                                                                                                                                                                                                                                                    |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Settings                | `container.settings` (`cofoundry_api/config.py`)                                                                                                                                                                                                       |
| Errors                  | `raise AppError("CODE", "message", field_errors=...)` (`core/errors.py`) — never HTTPException                                                                                                                                                         |
| Responses               | `send_data(request, data, status)`, `send_list(request, items, next_cursor)`, `no_content()` (`core/respond.py`)                                                                                                                                       |
| Models                  | `ApiModel` (camelCase wire/DB aliases), `StrictInput` (request bodies, unknown fields → 422), `UtcDateTime`, `ObjectIdStr`, `new_id()`, `utcnow()`, `iso()` (`core/models.py`)                                                                         |
| Validation              | FastAPI params + `StrictInput`; field errors are mapped automatically. `core/validation.py` has `validate_model` and `ObjectIdPath`                                                                                                                    |
| Pagination              | `core/pagination.py` (`CursorParam`, `LimitParam`, `page_request`, `page_filter`, `split_page`, `encode_cursor`) — same cursor format as TS                                                                                                            |
| Auth / RBAC             | `CurrentUser`, `CurrentSession`, `require_role("founder")`, `assert_owned_by`, `assert_allowed`, `Ctr` (container) (`core/deps.py`). Identity store: `container.identity`                                                                              |
| Idempotency             | `run_idempotent(...)` + `Outcome` (`core/idempotency.py`), store `container.idempotency`                                                                                                                                                               |
| Rate limits             | `container.limits` (`core/ratelimit.py`); add your own with `container.limits.extra["name"] = RateLimiter(...)` in `setup`, then `.hit(key)` in the route                                                                                              |
| Raw bodies              | `register_raw_body_route(method, full_path_regex, content_types, max_bytes)` from `core/http.py` (call at import time of routes.py)                                                                                                                    |
| Public routes           | `register_public_route("GET /path")` — only if the TS route was public (almost never)                                                                                                                                                                  |
| DB                      | `container.mongo.db[...]` (PyMongo **async** API: `await col.find_one(...)`, `async for d in col.find(...)`), `RecordCollection` (`db/records.py`), transactions `await container.tx.run(fn)` with `tx.opt` / `session_opt(tx)` (`db/transactions.py`) |
| Audit                   | `await container.audit.record(actor_id=..., action=..., target_type=..., target_id=..., metadata={...}, tx=tx)` (`core/audit.py`)                                                                                                                      |
| Logging                 | `log = get_logger("component")`; `log.info("msg", key=value)`; never log content, tokens, answers, emails                                                                                                                                              |
| Canonical JSON / hashes | `core/canonical.py` (`canonical_json`, `sha256_hex`, `UNDEFINED`) — byte-identical to TS                                                                                                                                                               |
| Shared contract         | `cofoundry_api.shared` — Python port of `packages/shared` (constants, Literals, pure helpers; snake_case function names, same UPPER_CASE constants)                                                                                                    |

## Compatibility rules (important)

1. **Wire and document field names stay camelCase** (via `ApiModel` aliases). Always dump with
   `by_alias=True` (helpers do). Collection names, index names and document shapes are
   unchanged. `db/migrations.py` is versioned and **append-only**: versions 1–8 are
   byte-for-byte the Express server's (so either backend sees the other's database as up to
   date) and later versions add the FastAPI-era collections (accounts, Berry ledger, payments,
   plans, offers, report reviews, …). Never edit, renumber or reorder an applied migration;
   a new collection, index or backfill is a new idempotent migration appended with the next
   number (agree on the number when several people add one). Production refuses to start while
   migrations are pending (`python -m cofoundry_api.cli migrate`).
2. **Ids**: `_id` is an ObjectId; id-valued fields listed in the TS store as ObjectIds stay
   ObjectIds in Mongo (`RecordCollection(id_fields=(...))`) and are 24-hex strings in Python
   and on the wire. Check each TS store: some id fields are strings, some ObjectIds.
3. **Sparse unique indexes** (`seedKey`, `activeKey`): never store `null` — omit the field
   (`RecordCollection(omit_if_none=(...))` or build the doc yourself).
4. **Datetimes** are timezone-aware UTC, millisecond precision, serialised with `UtcDateTime`
   (`2026-01-02T03:04:05.678Z`). Use `container.now()`.
5. **JS vs Python semantics**: `Math.round` (half up, not banker's), integer division,
   `Array.from(s).length` (= `len`), regex flavour, `String.normalize('NFKC')`,
   `localeCompare`/sort stability, `JSON.stringify` number formatting. Port pure logic exactly.
6. Optional fields missing from old documents must read as their TS default.
7. Errors that were 404-for-unrelated (anti-IDOR) stay 404; ownership is always checked against
   the session user — never trust ids from the body for identity.
8. Keep the TS comments that explain product rules (contract section references).

## Tests

- Put tests in `apps/api/tests/<feature>/` (add an empty `__init__.py`). Port every relevant TS
  test case (`apps/server/test/*<feature>*.test.ts`) — same scenarios, same expectations. The TS
  tests used in-memory stores; ours run against a real MongoDB replica set (see
  `tests/conftest.py`: `make_app`, `app_ctx`, `client`, `api_client_factory`, `create_user`,
  `FakeClock`, `ApiClient.post/put/patch/delete(..., idempotent=True)`).
- Service-level tests may build services directly from `container` (`app_ctx[1]`).
- Run: `cd apps/api && .venv/Scripts/python -m pytest tests/<feature> -q -p no:cacheprovider`.
  Every pytest process starts its own throwaway mongod (the `mongod` binary on `PATH` or at
  `MONGOD_BINARY`; `MONGODB_TEST_URI` uses an existing replica set instead), so parallel runs
  do not collide.
- Before finishing run the WHOLE suite (`tests/`) to make sure you did not break anything, and
  `npm run lint:api` (ruff; the defect-only rule set is in `pyproject.toml`). CI runs both.

## Do not

- edit files outside your feature packages/tests unless the task says so (if a foundation
  change is truly needed, keep it minimal, backwards compatible, and report it);
- change `apps/server`, `apps/web` or `packages/shared`;
- add dependencies without a strong reason (report any you add; pin them in requirements.txt).
