# Phase 2 Remediation Log

**Date:** 2026-11-12  
**Base commit:** `f72e885`  
**Scope:** P1 release blockers plus the low-risk P2 hardening items from
`docs/PHASE_2_TECHNICAL_ASSESSMENT.md`. Architectural/scale items are listed as
deferred, not silently closed.

---

## 1. Status summary

| Finding | Status | Main change |
|---|---|---|
| P1-1 unpinned production install | **Fixed** | Docker/CI now install `requirements-lock.txt` |
| P1-2 10 CVEs in 5 packages | **Fixed** | Upgraded `dnspython`, `oauthlib`, `pyasn1`, `pymongo`, `tornado`; `pip-audit` clean |
| P1-3 coverage unenforced | **Fixed (gate)** | Backend `--cov-fail-under=14`; frontend thresholds 33/34/24; added WebAuthn helper tests |
| P1-4 no live vendor tests | **Fixed (harness)** | Added opt-in `@pytest.mark.live` wrappers for HubSpot/Salesforce acceptance scripts |
| P1-5 SSH `AutoAddPolicy` | **Fixed** | Strict host-key verification by default; known_hosts/fingerprint/opt-in fields |
| P1-6 JWT revocation fallback | **Fixed** | DB-authoritative AuthSession check; renewal tombstones; no unexpired eviction |
| P2-1 SQL/SOQL identifier injection | **Fixed** | Identifier validation/quoting in MSSQL, SQLite, Salesforce |
| P2-2 S3 XML parsing | **Fixed** | `defusedxml.ElementTree` |
| P2-3 code-node fallback `exec` | **Fixed** | JS fallback now runs in the killable child sandbox |
| P2-4 `accessible_ids` materialization | Deferred | Requires authorization-query refactor across 12 call sites |
| P2-5 data-table 50k Python scan | Deferred | Requires JSONB/GIN schema work and SQL filter rewrite |
| P2-6 execution-search fan-out | Deferred | Requires denormalized search index |
| P2-7 N+1 bulk/save/SCIM loops | **Partially fixed** | Bulk data-table update/delete batched; workflow/SCIM loops remain |
| P2-8 swallowed exceptions | **Partially fixed** | Execution search/date errors now logged or rejected; 100+ best-effort sites remain |
| P2-9 import cycles / 169 fan-out | Deferred | Architecture refactor |
| P2-10 complexity / god functions | Deferred | Architecture refactor |
| P2-11 no repository layer | Deferred | Planned in `docs/REPOSITORY_LAYER_PLAN.md` |
| P2-12 single-host throughput proof | Deferred | Needs multi-host benchmark infrastructure |
| P2-13 no statement/lock timeout | **Fixed** | PostgreSQL `statement_timeout=30s`, `lock_timeout=10s` |
| P2-14 outdated packages / npm CVEs | **Partially fixed** | Vite/Vitest upgraded, `npm audit` clean; remaining Python upgrades deferred |
| P2-15 frontend god components | Deferred | Component decomposition |
| P3-1...P3-5 | Deferred | Hygiene/documentation backlog |

---

## 2. P1 changes

### P1-1 - Locked production install

- `Dockerfile` now copies `requirements-lock.txt` and installs it.
- `.github/workflows/ci.yml` installs from `../requirements-lock.txt`, including
  the E2E job; the pip cache key is the lock.
- `backend/requirements.txt` remains the dependency input used to regenerate
  the lock, not the runtime install source.
- `pip install --dry-run -r requirements-lock.txt` reports no pending changes in
  the verified environment.

### P1-2 - CVE upgrades

`requirements-lock.txt` and the local environment now use:

| Package | Before | After |
|---|---|---|
| `dnspython` | 2.8.0 | 2.9.2 |
| `oauthlib` | 4.0.0 | 4.0.1 |
| `pyasn1` | 0.6.4 | 0.6.5 |
| `pymongo` | 4.18.2 | 4.18.3 |
| `tornado` | 6.5.9 | 6.6 |

`pip-audit -r requirements-lock.txt --no-deps` reports **no known
vulnerabilities**. `pip check` reports no broken requirements.

### P1-3 - Coverage gates

- Backend CI: `pytest --cov=app ... --cov-fail-under=14`.
- Frontend `vite.config.js`: global thresholds `statements: 33`, `lines: 34`,
  `functions: 24`.
- Added `frontend/src/utils/webauthn.test.js` covering base64url conversion,
  creation/request option preparation, attestation/assertion serialization, and
  passkey support detection.
- These are floors, not targets; they should be ratcheted upward.

### P1-4 - Live vendor test harness

Added `backend/tests/test_live_vendor_smoke.py`:

- Marked `@pytest.mark.live`.
- Wraps `scripts/live_hubspot_acceptance.py` and
  `scripts/live_salesforce_acceptance.py`.
- Skips when the corresponding credentials file has no non-empty credentials.
- Run explicitly with `pytest -m live tests/test_live_vendor_smoke.py`.

This is a harness, not vendor certification. Real credentials are still
required to execute the checks.

### P1-5 - SSH host-key verification

`backend/app/providers/ssh.py` now:

- Loads system host keys and optional `known_hosts_path` / inline `known_hosts`.
- Defaults to `paramiko.RejectPolicy()`.
- Supports a pinned SHA-256 `host_key_fingerprint`.
- Requires an explicit `allow_unknown_host_keys=True` credential opt-in for
  the old `AutoAddPolicy` behavior, and logs a warning when used.
- Maps host-key failures to a non-retryable `AUTH_FAILED` connector error.

`SshCredential` in `backend/app/credentials/registry.py` exposes the new fields,
which are rendered by the existing JSON-schema-driven credential form.

**Operational note:** existing SSH credentials without a known host key will
fail closed until a known_hosts entry/fingerprint is configured or the insecure
opt-in is set.

### P1-6 - JWT revocation

- `authenticate_token` now checks the authoritative `AuthSession` row for the
  token's `jti`; an inactive, revoked, or expired session is rejected even when
  Redis is unavailable or another worker performed the logout.
- `SessionManager.renew_session` writes a DB tombstone for the rotated old
  `jti` before updating the session, so the old token is rejected across
  workers without Redis.
- `revoke_token` no longer evicts unexpired in-memory entries when the soft cap
  is reached; it prunes only expired entries and logs an error if the cap is
  exceeded.

**Trade-off:** bearer authentication now performs one indexed `auth_sessions`
lookup per request. This is the cost of DB-authoritative revocation.

---

## 3. P2 changes completed

### P2-1 - SQL/SOQL identifiers

- `mssql_connector.py`: validated/quoted table and column identifiers; describe
  query now uses a parameter; positional `%s` placeholders replace named
  placeholders passed with a tuple.
- `sqlite_connector.py`: validated/quoted table and column identifiers.
- `salesforce.py`: validated object names, search fields, external-ID fields,
  and bulk object names before URL/SOQL interpolation.

Raw `where` clauses remain an explicit part of the SQL connector contract; the
fix prevents identifier escape, not arbitrary predicate authoring.

### P2-2 - XML

`s3_connector.py` now imports `defusedxml.ElementTree` instead of
`xml.etree.ElementTree`.

### P2-3 - Code-node fallback

The JS-to-Python fallback in `nodes/code.py` no longer calls `exec` in the
worker process. It passes the translated source to `_exec_python_code`, which
runs in the killable, memory-capped child sandbox. Added a regression test that
forces dukpy/js2py to be unavailable.

### P2-7 - Bulk data-table N+1

`api/data_tables.py` now:

- Loads all bulk-update rows in one `WHERE id IN (...)` query.
- Removes the per-row `db.refresh` loop.
- Validates and deletes bulk-delete rows with one lookup and one
  `DELETE ... WHERE id IN (...)`.

### P2-8 - Error handling

- Invalid execution `start_date`/`end_date` now returns HTTP 422 instead of
  silently returning unfiltered results.
- Execution search/enrichment failures are logged with context instead of
  `pass`.
- Data-table filter JSON/comparison handlers catch specific
  `ValueError`/`TypeError` instead of bare `except`.

### P2-13 - Database timeouts

`config.py` adds:

- `db_statement_timeout_ms = 30000`
- `db_lock_timeout_ms = 10000`

`db.py` applies them as PostgreSQL `connect_args` connection options for both
the application engine and `init_db(url)`.

### P2-14 - Frontend toolchain

- `vite` 8.3.8, `vitest` 4.1.12, `@vitest/coverage-v8` 4.1.12,
  `@vitest/ui` 4.1.12.
- `npm audit --audit-level=high` reports **0 vulnerabilities**.
- Frontend production build and lint pass.

---

## 4. Verification evidence

| Check | Result |
|---|---|
| `pytest tests/test_nodes/test_ssh.py` | 15 passed |
| `pytest tests/test_smart_session_and_recovery.py::TestSessionManager` | 6 passed |
| `pytest tests/test_api/test_auth.py tests/test_api/test_auth_lifecycle.py` | 24 passed |
| `pytest tests/test_new_connectors_suite.py tests/test_salesforce_provider.py tests/test_new_connectors.py` | 63 passed |
| `pytest tests/test_data_tables.py` | 7 passed |
| `pytest tests/test_code_node_audit.py` | 32 passed |
| `pytest -m live tests/test_live_vendor_smoke.py` | 2 skipped (no live credentials) |
| `npx vitest run --coverage` | thresholds passed: 33.17% statements, 34.36% lines, 24.32% functions |
| `npm run lint` / `npm run build` | passed |
| `npm audit --audit-level=high` | 0 vulnerabilities |
| `pip-audit -r requirements-lock.txt --no-deps` | no known vulnerabilities |
| `pip check` | no broken requirements |
| `ruff check backend/app` | passed |
| `pyright` on modified Python files | 0 errors |
| YAML parse / version consistency | passed |

**Full backend suite:** see the completion note in the final response. Targeted
suites above were run after the last changes to their modules.

---

## 5. Deferred work

The following are real findings, not closed:

- **P2-4:** `accessible_ids` still materializes ID sets. Needs a permission
  predicate/EXISTS refactor across execution, monitoring, MCP, workflow, and
  telemetry endpoints.
- **P2-5:** data-table filtered/search path still scans up to 50,000 rows in
  Python. Needs JSONB/GIN indexes and SQL filtering.
- **P2-6:** execution search still fans out across six sources. Needs a
  denormalized search document/index.
- **P2-9/P2-10/P2-11:** import cycles, complexity hotspots, and the repository
  layer remain the planned architecture work. Target design and sequencing are
  in `docs/PHASE_3_TARGET_ARCHITECTURE.md`.
- **P2-12:** multi-host/50-node benchmark still needs infrastructure.
- **P2-14:** 72 Python packages remain outdated; the security-relevant CVEs are
  fixed. Schedule the FastAPI/croniter/cbor2 majors separately.
- **P2-15:** frontend component decomposition remains.
- **P3:** duplication, global error envelope, crypto disposition table, runtime
  dependency split, and logging hygiene remain.

---

## 6. Rollout notes

1. Rebuild the API/worker image; it now installs the lock.
2. Set `DB_STATEMENT_TIMEOUT_MS` / `DB_LOCK_TIMEOUT_MS` only if the 30s/10s
   defaults are unsuitable for a deployment.
3. Existing SSH credentials must add `known_hosts`, `known_hosts_path`,
   `host_key_fingerprint`, or explicitly set `allow_unknown_host_keys=true`.
4. Live vendor checks require the existing acceptance credential files; a
   missing/empty file is reported as skipped.
5. No database migration is required for the JWT change: it reuses the existing
   `auth_sessions` table for revocation tombstones.
6. No commit or push was performed.
