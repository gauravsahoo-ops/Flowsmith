# Flowsmith Phase 2 Technical Assessment

**Date:** 2026-11-12  
**Repository:** `C:\Flowsmith`  
**HEAD:** `f72e885` (`feat(engine): normalize execution durations ...`)  
**Scope:** backend, frontend, connectors, execution engine, queue/scheduler, auth/SSO/OAuth, deployment and CI  
**Mode:** read-only assessment. No remediation code was applied and nothing was committed or pushed.

> **Remediation status (2026-11-12):** P1-1 through P1-6 are fixed, along with
> P2-1, P2-2, P2-3, P2-7, P2-8 (partial), P2-13, and P2-14 (partial). See
> `docs/PHASE_2_REMEDIATION.md` for the change log and verification evidence.
> The architectural/scale items remain deferred and are addressed by
> `docs/PHASE_3_TARGET_ARCHITECTURE.md`.

---

## 1. Executive summary

This assessment found **26 actionable findings: 0 P0, 6 P1, 15 P2, and 5 P3**.

No new P0 issue was found. The critical and high issues from the 2026-10-22 audit
(cross-tenant secret disclosure, scheduler duplicate fires, inactive-user SSO,
public-chat pool exhaustion, code-node memory cap) are recorded as fixed in
`AUDIT_REPORT_2026-10-22.md` and covered by regression tests. This pass did not
find a regression of those fixes.

The highest residual risks are:

1. **The shipped dependency set is not the audited dependency set.** The image
   installs unpinned `backend/requirements.txt`, while CI audits
   `requirements-lock.txt`. The lock also contains 10 known CVEs in 5 packages.
2. **Test evidence is much narrower than the product surface.** Backend line
   coverage in the last generated report is 14.1% overall (25.9% for core
   packages), frontend statement coverage is 33.2%, no coverage gate exists, and
   there are zero live vendor tests.
3. **SSH host-key verification is disabled** (`AutoAddPolicy`), so a network
   attacker can impersonate an SSH target and capture credentials/commands.
4. **JWT revocation is only cluster-wide while Redis is healthy.** Without Redis,
   logout/revocation is per-process and can remain ineffective for up to the
   24-hour token lifetime.
5. **Several hot paths still perform unbounded or linear work:** 50,000-row
   Python scans in data tables, six-way `ILIKE` fan-out for execution search,
   materialized `accessible_ids` lists at 12 call sites, and per-row/per-node
   query loops.

Overall, the codebase has good defensive depth in several areas (SSRF guard,
code-node child sandbox, trigger reconciliation error isolation, trigram search
index, version-consistency gate), but release confidence is limited by the
testing and dependency evidence rather than by a single catastrophic defect.

**Release position:** conditionally releasable only if P1 items are fixed or
explicitly risk-accepted. Do not describe the current build as vendor-certified:
live HubSpot/Salesforce certification is still blocked on credentials and has not
been performed.

---

## 2. Priority definitions

| Priority | Definition | Target |
|---|---|---|
| **P0** | Actively exploitable in the default deployment, causing data loss, cross-tenant exposure, or a production outage. | Immediate hotfix |
| **P1** | High impact and realistic trigger; should be fixed before the next production release. | 0-14 days |
| **P2** | Medium impact or scale-dependent risk; schedule in the current hardening cycle. | 30-90 days |
| **P3** | Low impact, hygiene, or accepted-risk documentation. | Backlog |

Priority is based on impact and likelihood, not on scanner severity alone. A
Bandit "HIGH" on protocol-required MD5 is P3; an unpinned production build is P1
even though no scanner flags it.

---

## 3. P0 findings

**None found in this pass.**

The 2026-10-22 audit's critical finding (view-share workspace-secret
exfiltration via duplication) and its high findings are recorded as fixed and
have regression coverage in `backend/tests/test_audit_regressions.py`. This
assessment did not re-open those fixes.

What would create a P0: a working cross-tenant read/write path, an
unauthenticated code-execution path, or a default deployment that loses or
corrupts execution data. None was demonstrated.

---

## 4. P1 findings

### P1-1 - Production installs unpinned requirements; CI audits a different file

**Area:** Dependencies / supply chain  
**Evidence:**

- `Dockerfile:26-27` copies `backend/requirements.txt` and runs
  `pip install --no-cache-dir -r requirements.txt`.
- `.github/workflows/ci.yml:56` installs `-r requirements.txt`; `:62-63` runs
  `pip-audit` against `requirements-lock.txt`.
- `backend/requirements.txt` uses open floors such as `fastapi>=0.111`,
  `pymongo>=4.6`, `cryptography>=50.0`, `GitPython>=3.2.1`.
- `requirements-lock.txt` exists (125 lines) but is referenced only by audit and
  documentation, not by the image build.

**Impact:** Two builds from the same commit can install different versions. The
CVE report describes an artifact that is not shipped. A transitive dependency can
introduce a breaking change or vulnerability without a code change. This also
makes rollback and incident reproduction unreliable.

**Remediation:** Make the lock the only install source for image, CI, and
deployment. Use `pip-compile --generate-hashes` and
`pip install --require-hashes -r requirements-lock.txt`. Run `pip-audit` against
the same lock and fail the build on new findings. Delete or clearly mark
`backend/requirements.txt` as an input to the lock generator only.

**Effort:** 1-2 days.

---

### P1-2 - Ten known CVEs in five installed packages

**Area:** Dependencies / security  
**Evidence:** `pip-audit` against the lock reports 10 vulnerabilities in 5
packages:

| Package | Installed | CVE | Fix | Reachability |
|---|---|---|---|---|
| `dnspython` | 2.8.0 | CVE-2026-114605 | 2.9.0 | Indirect via `email-validator` and `pymongo`; DNS decompression CPU DoS |
| `oauthlib` | 4.0.0 | CVE-2026-49272 | 4.0.1 | OAuth device-code grant auth bypass; verify whether any flow uses device_code |
| `pyasn1` | 0.6.4 | CVE-2026-119194/195/196/197 | 0.6.5 | Indirect via `ldap3`, `pyasn1_modules`, `webauthn`; quadratic CPU/memory on crafted ASN.1 |
| `pymongo` | 4.18.2 | CVE-2026-106435 | 4.18.3 | Direct MongoDB connector dependency |
| `tornado` | 6.5.9 | CVE-2026-115927/116577/116578 | 6.6 | Not imported directly in `backend/app`; verify the transitive owner before deprioritizing |

**Impact:** The LDAP/WebAuthn path is relevant to enterprise deployments and
pyasn1 is directly in that path. A crafted assertion or directory response can
consume CPU and degrade authentication. The `oauthlib` issue is an
authentication bypass if the affected grant is enabled. The `pymongo` and
`dnspython` issues affect the MongoDB connector and any DNS-processing path.

**Remediation:** Upgrade all five to the fixed versions, regenerate the lock,
and run the auth/connector suites plus the live acceptance script where
credentials exist. Add a CI gate that fails on any new `pip-audit` finding, with
a time-bounded allowlist for accepted transitive issues.

**Effort:** 0.5-1 day plus regression testing.

---

### P1-3 - Coverage is low, stale, and unenforced

**Area:** Testing  
**Evidence:**

- Last generated backend report (`backend/coverage.xml`, 2026-10-06):
  **14.13% lines (4,673/33,067)**; excluding connectors **17.50%**; core
  `api/engine/security/services/nodes/queue/credentials/ai` packages **25.90%
  (3,515/13,571)**.
- A later local backend coverage run was interrupted during this assessment and
  its data file was overwritten, so the exact current number is unknown. The
  historical local figure (~30%) could not be reproduced.
- Frontend fresh run: **33.17% statements (3,265/9,842), 34.36% lines, 24.32%
  functions**.
- `.github/workflows/ci.yml:67` runs `pytest --cov=app` but has no
  `--cov-fail-under`; `frontend/vite.config.js` has no coverage thresholds;
  `:102` runs `vitest run --coverage` without a gate.
- Four frontend files have 0% statement coverage, including
  `components/ExecutionCompare.jsx` and `utils/webauthn.js`. Lowest areas also
  include `SalesforceOAuthModal.jsx` 11.9%, `HubSpotOAuthModal.jsx` 12.0%,
  `CredentialsPage.jsx` 12.6%, `SettingsPage.jsx` 14.8%, and
  `HttpRequestNodeEditor.jsx` 14.3%.

**Impact:** The most security-sensitive frontend flows (OAuth, credentials,
WebAuthn) and large parts of the backend are untested. A regression can ship
without any signal because coverage is published but never enforced. The
existing backend suite (3,893 passed, 21 skipped, 1 deselected, 0 failed) is
broad but does not translate into line coverage.

**Remediation:** Add a ratchet gate at the current measured baseline
(`--cov-fail-under` plus a per-PR patch-coverage check) so coverage cannot fall.
Prioritize tests for `utils/webauthn.js`, OAuth modals, credential CRUD,
execution list/detail search, and auth/token revocation. Publish coverage on
each PR. Do not chase a blanket 80% target before covering the risky paths.

**Effort:** 3-5 days for the gate and first tranche; ongoing.

---

### P1-4 - No live vendor tests; 23 connectors have no direct or generic test

**Area:** Testing / connector platform  
**Evidence:**

- `backend/pytest.ini` declares a `live` marker; **0 tests use
  `@pytest.mark.live`**.
- 8 native connectors have no direct test reference and are not in the
  50-entry `VENDOR_SPECS` generic contract suite: `clockify`, `convert_kit`,
  `invoice_ninja`, `iterable`, `jenkins`, `jina_ai`, `ko_bo_toolbox`,
  `magento2`.
- 15 generated connectors have no direct test reference and are not in
  `VENDOR_SPECS`: `coin_gecko`, `dummy_json`, `json_placeholder`, the ten
  `open_meteo*` variants, `open_notify`, `open_router`, `poke_api`.
- The remaining vendor-batch connectors are covered generically through
  `VENDOR_SPECS` and mocked HTTP responses, not against real vendor sandboxes.
- A live acceptance script/template exists (`backend/scripts/live_hubspot_acceptance.py`
  and `backend/.env.live-acceptance.example`) but has not been run with real
  credentials.

**Impact:** For a connector-first product, mocked contract tests prove wiring,
not vendor behavior. Authentication flows, pagination, rate limits, field
schemas, custom objects, and error mapping can drift silently. The 23 untested
connectors have no contract evidence at all.

**Remediation:** Add a nightly `live` job for the top 10 connectors with
vendor sandbox credentials, and a recorded-fixture contract test for every
connector that cannot be live-tested. Track a per-connector certification state
(`mocked`, `contract`, `live`) in the connector status document. Make "no
connector ships without at least one contract test" a release rule.

**Effort:** 1-2 weeks for top vendors; ongoing per connector.

---

### P1-5 - SSH host-key verification is disabled

**Area:** Security  
**Evidence:** `backend/app/providers/ssh.py:66` calls
`self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())`.
The client connects at `:96` and executes commands at `:124`. There is no
`known_hosts` path, fingerprint pinning, or host-key credential field in the
provider.

**Impact:** Any host that can intercept traffic to the SSH target can present
its own key and receive the configured username, password/key, and every command
and output. This defeats the main security property of SSH and can expose
downstream systems reachable from the worker. The workflow authoring permission
is not a sufficient control because the attacker is on the network path.

**Remediation:** Default to `paramiko.RejectPolicy()` with a per-credential
`known_hosts` file or pinned SHA-256 fingerprint. Provide an explicit
`allow_unknown_host_keys` opt-in with a prominent warning and audit event.
Add a regression test that an unknown key is rejected by default.

**Effort:** 1-2 days.

---

### P1-6 - JWT revocation falls back to per-process memory for up to 24 hours

**Area:** Security / architecture  
**Evidence:** `backend/app/security/jwt.py:22-24` defines an in-memory blacklist;
`:243-276` writes to Redis when available and otherwise to that dict. The
fallback logs a warning but continues. `:269-275` evicts the oldest 1,000
entries when the 10,000-entry cap is reached, even if they have not expired.
`backend/app/config.py:100` sets `jwt_expires_minutes = 60 * 24` (24 hours).

**Impact:** In a multi-worker or multi-replica deployment, a logout or
password-change revocation performed on one process is invisible to the others
when Redis is unavailable. A stolen token can remain valid for up to 24 hours.
Under heavy revocation volume, the cap can discard still-valid revocations,
making even the local process forget them.

**Remediation:** Do not silently degrade for revocation-required operations.
Options: fail closed when Redis is unavailable, persist revocations in the
database with a TTL index, or require Redis in any multi-worker configuration.
Replace the 1,000-entry eviction with TTL-based cleanup and an alert when the
cap is approached. Consider shorter access-token lifetimes plus refresh tokens.

**Effort:** 2-3 days.

---

## 5. P2 findings

### P2-1 - SQL and SOQL identifiers are interpolated without validation

**Area:** Security  
**Evidence:**

- `backend/app/connectors/mssql_connector.py:202-220` builds `INSERT`, `UPDATE`,
  `DELETE`, and `INFORMATION_SCHEMA` statements with `table`, column names, and
  a raw `where` string interpolated directly.
- `backend/app/connectors/sqlite_connector.py:145-165` interpolates `table`,
  column names, and `where` in insert/update/delete.
- `backend/app/providers/salesforce.py:572-575` and `:647-650` interpolate
  `object_name` and `search_field`/`key_field_name`; only the value is escaped
  through `escape_soql_string`.
- The safer pattern already exists: `backend/app/providers/sql_provider.py:147-155`
  validates identifiers with `re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ...)`, and
  `vectorstores/pgvector.py:50-59` validates quoted identifiers.

**Impact:** A workflow author (or an imported/shared malicious workflow) can
escape the intended table/object and read or modify data the connector
credential can reach. The raw query operation is intentionally arbitrary SQL, so
this is not a remote unauthenticated vector, but the DML/describe helpers imply
a narrower contract than they enforce. Shared service credentials increase the
blast radius across tenants.

**Remediation:** Validate identifiers against the connector catalog or a strict
regex before interpolation; quote them per dialect. Replace raw `where` strings
with a structured filter builder for DML helpers, and keep arbitrary SQL only
behind an explicit `query`/`execute` operation. Validate Salesforce object and
field names against discovery metadata.

**Effort:** 3-5 days.

---

### P2-2 - S3 connector parses untrusted XML with the standard library

**Area:** Security  
**Evidence:** `backend/app/connectors/s3_connector.py:100,406,416` use
`xml.etree.ElementTree.fromstring` on S3 response bodies. `defusedxml>=0.7` is
already a declared dependency and is used elsewhere for SAML/XML triggers.

**Impact:** A malicious or compromised S3-compatible endpoint can send crafted
XML with entity expansion that consumes CPU/memory in the connector process.
Standard-library ElementTree does not resolve external entities by default, so
the practical risk is denial of service, not file disclosure.

**Remediation:** Replace with `defusedxml.ElementTree.fromstring`, add a size cap
on response bodies before parsing, and add a regression test with an
entity-expansion payload.

**Effort:** 0.5 day.

---

### P2-3 - Code-node JavaScript fallback executes Python in-process without the child sandbox

**Area:** Security / reliability  
**Evidence:** `backend/app/nodes/code.py:520` defines synchronous
`_exec_javascript`; it is invoked through `asyncio.to_thread` at `:1201-1203`
and `:1231-1233`. When dukpy is unavailable or JS execution fails, the fallback
at `:667-714` transforms the source into Python and calls
`exec(py_code, {"__builtins__": _SAFE_BUILTINS}, namespace)` at `:710`, after an
AST allow-list check at `:700-706`. The primary Python path uses a killable
child process with a memory limit (`:725+`, `:878-912`).

**Impact:** The fallback runs in a worker thread with no process kill, no
memory cap, and no timeout on the final `exec`. A source that passes the AST
analyzer but consumes unbounded memory or CPU can degrade the worker until the
thread returns. The AST allow-list is
defense-in-depth, not a proven security boundary; a bypass would execute in the
main worker process rather than the sandbox.

**Remediation:** Route the fallback through the same child sandbox (or remove
the fallback and return a clear "JavaScript engine unavailable" error). Enforce
CPU and memory limits on every code path, and fuzz the AST analyzer with known
escape patterns.

**Effort:** 2-3 days.

---

### P2-4 - `accessible_ids` materializes every workflow ID at 12 hot call sites

**Area:** Performance / architecture  
**Evidence:** `backend/app/api/access.py:155-176` runs two full `SELECT id`
queries (owned + shared) and returns a Python `set`. Call sites include
`api/executions.py:847,1018,1059`, `api/mcp.py:183,291,371`,
`api/monitoring.py:79,227,263,333`, `api/workflows.py:263`, and
`services/telemetry_service.py:1557`. The execution list then binds that set
into `Execution.workflow_id.in_(ids)` at `api/executions.py:527`.

**Impact:** Every request repeats the same two queries and transfers the full
ID set. At a few thousand workflows, the `IN` list becomes large, planner
behavior degrades, and parameter limits become a risk. The pattern also makes
authorization logic easy to miss on new endpoints.

**Remediation:** Replace materialized ID sets with an `EXISTS`/join against
`workflow_shares` and ownership predicates, or cache a per-user permission set
with explicit invalidation. Add an authorization helper that returns a
SQLAlchemy predicate rather than a list. Add a scale test with 10k+ workflows.

**Effort:** 3-5 days.

---

### P2-5 - Data-table search/filter loads up to 50,000 rows into Python

**Area:** Performance / database  
**Evidence:** `backend/app/api/data_tables.py:626-700`. The fast path for plain
browsing is SQL-paginated (`:604-624`), but any `search`, `filters`, or custom
`sort_by` loads up to `_SCAN_CAP = 50_000` ORM rows (`:628-635`), then performs
Python substring search, multiple filter passes, and Python sorting. Above the
cap the endpoint returns 413 (`:636-640`).

**Impact:** A single filtered request can allocate hundreds of megabytes for
wide JSON rows and spend seconds in Python, holding a DB connection and an API
worker. Concurrent requests can exhaust the pool and cause 503s for unrelated
users. The 413 is an explicit failure mode rather than a scalable path.

**Remediation:** Move search/filter/sort into SQL using JSONB operators and GIN
indexes on the JSONB `data` column (or promoted columns for common fields).
Use keyset pagination. Lower the scan cap as an interim guard and add a
per-request time budget.

**Effort:** 1-2 weeks.

---

### P2-6 - Execution search fans out into six `ILIKE`/JSON-cast scans per request

**Area:** Performance / database  
**Evidence:** `backend/app/api/executions.py:579-720`. A search runs separate
queries against workflow names/descriptions (`:589-599`), user emails
(`:601-610`), execution steps (`:625-633`), API telemetry (`:649-657`), staged
contact records (`:684-692`), and error events (`:710-720`), each using
`icontains` and, for JSON columns, `cast(..., String).icontains(...)`
(`:618-619`, `:641-644`). The four telemetry subqueries use `DISTINCT LIMIT
500`; the workflow and user lookups are unbounded. The only covering trigram
index is on `executions.search_text`
(`backend/alembic/versions/e9f0a1b2c3d4_execution_search_index.py`).

**Impact:** Leading-wildcard `ILIKE` on unindexed text and JSON casts becomes a
sequential scan as telemetry grows. One user search can hold a connection for
six scans plus the main list/count query. Search latency will degrade sharply
with execution history, and the 500-row caps can silently omit matches.

**Remediation:** Build a denormalized search document/table (execution +
workflow + user + step + error fields) with a `tsvector` or trigram index, and
query it once. If the fan-out stays, add trigram indexes on the searched columns
and run the subqueries concurrently on a read replica. Document the 500-row cap
or remove it with pagination.

**Effort:** 1-2 weeks.

---

### P2-7 - N+1 query loops in bulk writes, workflow saves, and SCIM

**Area:** Performance / database  
**Evidence:**

- `backend/app/api/data_tables.py:827-845`: bulk update performs one `db.get`
  per row (up to 500) and one `db.refresh` per updated row.
- `backend/app/api/data_tables.py:858-862`: bulk delete performs one `db.get`
  per ID (up to 500).
- `backend/app/api/workflows.py:160-205`: `_validate_credential_refs` performs
  `db.get(Credential, ...)` per node and a `db.query(Credential)` fallback per
  unresolved node.
- `backend/app/api/scim_groups.py:100-106`: `_member_refs` performs
  `db.get(ScimGroup, ...)` per member.

**Impact:** Latency scales linearly with payload size and workflow node count.
A 500-row bulk operation issues at least 1,000 statements before commit. These
endpoints compete with execution traffic for the same 10+20 connection pool.

**Remediation:** Fetch all rows/credentials in one `WHERE id IN (...)` query,
validate in memory, use `bulk_update_mappings`/`bulk_delete` or a single
`UPDATE ... WHERE id IN (...)`, and batch SCIM member resolution. Add query-count
assertions to the tests.

**Effort:** 2-4 days.

---

### P2-8 - 131 swallowed exceptions and 21 bare `except:` blocks hide failures

**Area:** Error handling  
**Evidence:** Static scan of `backend/app` found **131**
`except Exception: pass` blocks and **21** bare `except:` blocks (905
`except Exception` handlers overall, 2 `except BaseException`). The largest
concentrations are `services/telemetry_service.py` (15), `api/executions.py`
(10), `nodes/code.py` (9), `nodes/http_request.py` (9), `oauth_providers.py` (7),
`credentials/registry.py` (6), and `providers/dynamics_crm.py` (6).

Concrete correctness impact:

- `api/executions.py:940-941`, `:965-966`, and `:986-987` swallow failures in
  three search subqueries, so the API returns a shorter result set as if the
  search succeeded.
- `api/executions.py:571-578` silently ignores invalid `start_date`/`end_date`
  values, returning unfiltered results.
- `api/data_tables.py:596` uses a bare `except` for JSON parsing, and
  `:677-692` uses bare `except` for comparison operators.

**Impact:** Partial failures look like success, which is worse than an error for
execution/debugging data. Security-relevant failures (revocation, credential
refresh, webhook verification) can be silently skipped. Production diagnosis
depends on reproducing with debug logs.

**Remediation:** Define an exception policy: catch the narrowest type, log with
operation/tenant/execution context, and mark responses as partial when a
degraded subquery fails. Replace bare `except` with specific exceptions. Enable
a lint rule for blind exception handling and allowlist deliberate best-effort
cleanup sites.

**Effort:** 3-5 days for the high-traffic modules; ongoing.

---

### P2-9 - Six import cycles and a 169-module connector fan-out

**Area:** Architecture / coupling  
**Evidence:** The import graph contains 6 cycles:

1. `engine.node_base -> security.ssrf -> security.safe_http_client -> engine.node_base`
2. `services.connector_pack_runtime <-> services.connector_pack_reconciler`
3. `api.auth <-> security.session_manager`
4. `execution_runtime <-> api.executions`
5. `api.executions -> queue.worker -> maintenance -> api.executions`
6. `execution_runtime -> api.executions -> queue.worker -> execution_runtime`

Top fan-in: `db` 106, `security.safe_http_client` 86, `nodes.registry` 85,
`engine.node_base` 78, `engine.errors` 71, `config` 65. Top fan-out:
`connectors.__init__` 169, `models.__init__` 32, `api.ai` 26, `api.credentials`
25, `execution_runtime` 24, `main` 24, `api.executions` 23.

**Impact:** Cycles force local imports, obscure initialization order, and make
unit testing require large application slices. `connectors.__init__` eagerly
pulls 169 modules, increasing startup time and making connector registration a
merge-conflict hotspot. `api.executions` is both a route module and a dependency
of the worker, so API changes can break background processing.

**Remediation:** Extract shared contracts into dependency-free modules
(`engine.contracts`, `security.http_protocol`), move execution query/serialization
logic into a service, and make connector registration lazy/data-driven. Add an
import-linter rule that forbids new cycles.

**Effort:** 1-2 weeks, phased.

---

### P2-10 - 262 complexity findings; several functions exceed 400 lines

**Area:** Code quality  
**Evidence:** Ruff `C901`/`PLR0912`/`PLR0915` at thresholds 15/20/80 reports
**262 findings**: `nodes` 76, `api` 44, `connectors` 35, `services` 34, `ai` 17,
`engine` 13. Largest functions:

| Function | Location | Lines |
|---|---|---|
| `_init_all_providers` | `backend/app/ai/llm_registry.py:236` | 923 |
| `extract_execution_search_matches` | `backend/app/services/telemetry_service.py:920` | 589 |
| `_run_one` | `backend/app/engine/executor.py:654` | 585 |
| `_run_single` | `backend/app/nodes/http_request.py:680` | 437 |
| `_build_execution_query` | `backend/app/api/executions.py:503` | 283 |
| `call_mcp_tool` | `backend/app/api/mcp.py:276` | 245 |
| `provider_callback` | `backend/app/api/oauth.py:354` | 214 |
| `login` | `backend/app/api/auth.py:1320` | 133 |
| `chat_with_agent` | `backend/app/api/ai.py:477` | 91 |

Other high-complexity AI paths include `ai/client.py:61 chat_completion`
(C901=39, 111 statements) and `ai/generation.py:122 _parse_candidate`
(C901=45, 115 statements).

**Impact:** These functions concentrate branching, I/O, and policy decisions.
A change to retry behavior, error mapping, or provider setup requires editing a
large block with many implicit invariants, which raises regression risk and
review cost. The executor and AI registry are on critical paths.

**Remediation:** Extract the execution query builder into a testable
`ExecutionQueryService`; convert provider initialization to a table-driven
registry; split `_run_one` into claim/execute/persist/finalize phases; split
`extract_execution_search_matches` into per-source matchers. Add a complexity
budget that fails only on new violations, then ratchet down.

**Effort:** 2-3 weeks, phased.

---

### P2-11 - No repository layer; database access is spread across routes and workers

**Area:** Architecture  
**Evidence:** `db` has fan-in 106. Route modules directly construct queries and
own transaction boundaries (for example `api/executions.py:503-720`,
`api/data_tables.py:565-730`, `api/monitoring.py:69-500`). The planned migration
is documented in `docs/REPOSITORY_LAYER_PLAN.md` but not implemented.

**Impact:** Authorization predicates, pagination, and serialization are
duplicated across API, worker, and telemetry modules. Testing a route requires a
real or fake session. Transaction boundaries are inconsistent, which makes
partial writes and pool retention harder to reason about.

**Remediation:** Execute the phased repository plan: start with read-only
repositories for executions, workflows, and credentials; move authorization
predicates into repository methods; keep routes thin. Do not do a blanket
rewrite; migrate one aggregate at a time with contract tests.

**Effort:** 4-6 weeks, phased.

---

### P2-12 - Throughput is proven only for one host topology

**Area:** Performance / scalability  
**Evidence:** `docs/BENCHMARK.md` records **15.5 runs/s** over 2,000 runs
(~1.34M/day) with 2 API processes and 5 workers, a single API process at ~10/s,
and a p95 of ~7.7s for 2,000 runs. It explicitly states that multi-host failover
and 50-node/distributed load remain unproven.

**Impact:** The 1M/day target is demonstrated for one isolated host, not for a
production HA topology. There is no evidence for behavior during database
failover, Redis loss, worker loss, or a 50-node workflow. Capacity planning
based on 15.5/s may over-provision or under-provision depending on the real
bottleneck (queue, DB, or API).

**Remediation:** Run multi-host benchmarks with the production queue/DB
topology, measure queue wait vs execution time, add backpressure and worker
autoscaling signals, and publish p95/p99 by workflow size. Treat the current
number as a lower-bound baseline, not a certification.

**Effort:** 1-2 weeks.

---

### P2-13 - No statement or lock timeout on application database sessions

**Area:** Performance / reliability  
**Evidence:** `backend/app/db.py:54-59` configures pool size, overflow, recycle,
and pre-ping only. `backend/app/config.py:80-84` exposes those settings but no
statement timeout. `statement_timeout` appears only in `backend/alembic/env.py`
and `backend/tests/conftest.py`.

**Impact:** A slow execution search, data-table scan, or lock wait can hold a
pooled connection indefinitely. With a pool of 10+20 per process, a handful of
such requests can starve the API and health checks. There is no server-side
bound on runaway queries.

**Remediation:** Set a conservative `statement_timeout` (for example 30s for
API sessions, longer for maintenance jobs) and `lock_timeout` via connection
options or a SQLAlchemy `connect` event. Add per-endpoint time budgets and
metrics for timeout counts. Ensure migrations/backups use a separate engine
configuration.

**Effort:** 1-2 days.

---

### P2-14 - 72 outdated Python packages and dev-only npm vulnerabilities

**Area:** Dependencies  
**Evidence:** `pip list --outdated` reports **72** packages. Notable gaps:
`fastapi 0.141.1 -> 0.162.5`, `croniter 6.2.4 -> 7.0.0`,
`cbor2 5.9.0 -> 6.2.1`, `GitPython 3.1.60 -> 3.2.1`,
`multidict 6.9.1 -> 7.2.1`, `cryptography 50.0.0 -> 50.0.2`.
`npm audit` reports 5 vulnerabilities: `vite` high (8.2.1 -> 8.3.8) and
`vitest`/`@vitest/*` moderate (4.1.11 -> 4.1.12). All are development
dependencies; the production bundle audit is clean.

**Impact:** The Python gaps include authentication, crypto, and HTTP stack
packages. FastAPI's 0.x minor jump can include behavior changes, so it cannot be
applied blindly. The current `vite` advisory fails
`npm audit --audit-level=high` locally and will fail `.github/workflows/ci.yml:97-98`
on the next run until `vite` is upgraded.

**Remediation:** Adopt a monthly upgrade cadence with a canary environment.
Upgrade patch/minor versions first (cryptography, pymongo, dnspython, pyasn1,
oauthlib, vite, vitest), then schedule the FastAPI/croniter/cbor2 majors with
regression runs. Keep dev and production dependency audits separate and fail
only on production-critical findings.

**Effort:** 2-3 days initially; ongoing.

---

### P2-15 - Frontend god components and weak coverage on sensitive flows

**Area:** Code quality / testing / architecture  
**Evidence:** Largest frontend files: `NodeIcons.jsx` 2,332 lines,
`CredentialsPage.jsx` 2,191, `SettingsPage.jsx` 2,075,
`HttpRequestNodeEditor.jsx` 1,593, `OutputPanel.jsx` 1,492,
`AIArchitectureSection.jsx` 1,351, `ExecutionsPage.jsx` 1,292,
`SmithDrawer.jsx` 1,282, `ExecutionDetailPage.jsx` 1,216, `InputPanel.jsx` 1,134.
Coverage is 33.17% statements / 34.36% lines / 24.32% functions, with 0% on
`utils/webauthn.js`, `ExecutionCompare.jsx`, `BinaryDataViewModal.jsx`, and
`ConnectionAuthSettingsModal.jsx`.

**Impact:** Credentials, OAuth, and execution-detail UI carry the highest
security and support cost, yet have the lowest coverage. A regression in token
handling or provider setup may only surface in production. Large components
also slow reviews and encourage duplicated state logic.

**Remediation:** Split `CredentialsPage`, `SettingsPage`, and the OAuth modals
into container + presentational components with hooks. Add tests for WebAuthn
helpers, credential CRUD, OAuth callback/error states, and first-load rendering.
Treat 2,000-line components as a review warning, not an automatic block.

**Effort:** 2-3 weeks.

---

## 6. P3 findings

### P3-1 - 670 duplicated 10-line blocks, mostly connector boilerplate

**Area:** Code quality  
**Evidence:** A normalized duplicate-block scan found **670** repeated 10-line
blocks (and 1,043 repeated 8-line blocks). Examples: 37 files share the same
module header, 33 share connector boilerplate, 22 repeat `op_list`, 20 repeat
the same output wrapper, and 17 generated connectors repeat
`connect`/`disconnect`.

**Impact:** Duplication inflates review and test surface. In generated
connectors it is acceptable if the generator is the source of truth; in
hand-written providers it hides inconsistent error handling.

**Remediation:** Move connector boilerplate into a base class or generator
template, exclude `connectors/generated/` and `templates/generated.py` from
duplication metrics, and add a `jscpd` threshold only for hand-written code.

**Effort:** 3-5 days.

---

### P3-2 - No global exception handlers or consistent error envelope

**Area:** Error handling / API contract  
**Evidence:** No `exception_handler`/`add_exception_handler` registration exists
in `backend/app`. FastAPI therefore returns its default 500 body. Route code
mixes `HTTPException(detail=str)`, structured `detail` dicts (for example
`api/salesforce_discovery.py:107`), and `ok(...)` envelopes.

**Impact:** Clients cannot rely on one error shape or correlation ID. Support
must join logs manually. Default 500s are safe (no stack trace) but unhelpful.

**Remediation:** Register handlers for `HTTPException`,
`RequestValidationError`, and unhandled `Exception` that emit
`{error: {code, message, correlation_id, retryable}}` and log with the request
ID. Add contract tests for 401/403/404/422/500 shapes.

**Effort:** 2-3 days.

---

### P3-3 - Protocol-required MD5/SHA1 and scanner findings need documented disposition

**Area:** Security / compliance  
**Evidence:** Bandit reports 7 HIGH and 36 MEDIUM findings (43 total).
Relevant protocol uses: `credentials/providers/digest.py:49-56` uses MD5 for
HTTP Digest auth (required by RFC 7616); `providers/mailchimp.py:106` uses MD5
for the Mailchimp subscriber hash (vendor requirement); `api/saml.py:276` tries
SHA-1 as a legacy RSA-OAEP decryption fallback. Other HIGH/MEDIUM items are the
SSH policy (P1-5), S3 XML (P2-2), code-node `exec` (P2-3), SQL construction
(P2-1), and FTP import.

**Impact:** Leaving these as unannotated scanner findings makes real regressions
hard to spot and makes audit evidence ambiguous.

**Remediation:** Add `# nosec` with a one-line rationale for protocol-required
crypto, document the SAML SHA-1 fallback and a removal date, and keep a
`docs/SECURITY_FINDINGS.md` disposition table. Do not change Digest/Mailchimp
hashing without vendor/protocol support.

**Effort:** 1 day.

---

### P3-4 - Test and lint tooling is installed in the production image

**Area:** Dependencies / operations  
**Evidence:** `backend/requirements.txt` includes `pytest`, `pytest-asyncio`,
`pytest-xdist`, `respx`, `fakeredis`, `pytest-cov`, and `ruff`. `Dockerfile:27`
installs the whole file into the runtime image.

**Impact:** Larger image, more CVEs to triage, and unnecessary tooling available
in production. It also obscures which dependencies are runtime-critical.

**Remediation:** Split into `requirements.txt` (runtime),
`requirements-dev.txt` (tests/lint), and the lock generated from both. Install
only runtime dependencies in the image.

**Effort:** 0.5 day.

---

### P3-5 - Logging/generated-artifact hygiene

**Area:** Code quality  
**Evidence:** 12 `print()` calls remain in backend code (mostly
`integrations/live_runner.py` and code-node debug paths), 4 `raise ... from None`
sites suppress causes, and generated artifacts are large:
`backend/app/templates/generated.py` 6,085 lines and
`frontend/src/components/NodeIcons.jsx` 2,332 lines.

**Impact:** `print()` bypasses structured logs and request correlation; `from
None` hides root causes; generated files dominate review metrics and can mask
hand-written hotspots.

**Remediation:** Replace `print()` with module loggers, use `from exc` unless
there is a deliberate reason, and exclude generated files from complexity and
duplication metrics while pinning their generators.

**Effort:** 1-2 days.

---

## 7. Findings by requested area

| Area | Findings | Headline |
|---|---|---|
| **Code quality** | P2-10, P3-1, P3-5 | 262 complexity findings; 923/589/585-line functions; 670 duplicate blocks; generated files dominate metrics |
| **Dependencies** | P1-1, P1-2, P2-14, P3-4 | Shipped set is unpinned and differs from the audited lock; 10 CVEs in 5 packages; 72 outdated packages; dev tooling in the image |
| **Testing** | P1-3, P1-4, P2-15 | 14.1% backend / 33.2% frontend statements; no coverage gate; 0 live tests; 23 connectors with no direct/generic test |
| **Security** | P1-5, P1-6, P2-1, P2-2, P2-3, P3-3 | SSH MITM; JWT revocation fallback; SQL/SOQL identifier injection; XML DoS; code fallback `exec` |
| **Performance** | P2-4, P2-5, P2-6, P2-7, P2-12, P2-13 | 50k-row Python scans; six-way search fan-out; materialized ID lists; N+1 writes; no statement timeout; single-host throughput proof |
| **Architecture** | P2-9, P2-11, P2-15 | 6 import cycles; 169-module connector fan-out; no repository layer; frontend god components |
| **Error handling** | P2-8, P3-2, P3-5 | 131 swallowed exceptions; 21 bare excepts; no global error envelope; debug `print()` calls |

---

## 8. Recommended remediation sequence

### Before the next production release (0-14 days)

1. **P1-1 / P1-2:** Install from the lock, regenerate it with fixed versions,
   and make `pip-audit` gate the same artifact. Verify LDAP/WebAuthn, OAuth, and
   MongoDB connector suites.
2. **P1-5:** Default SSH to `RejectPolicy` with known-host pinning; add an
   explicit insecure opt-in.
3. **P1-6:** Make JWT revocation fail closed or persist it; shorten the
   access-token lifetime; remove unexpired-entry eviction.
4. **P1-3:** Add a coverage ratchet and publish per-PR coverage; add tests for
   `utils/webauthn.js` and the OAuth/credential modals.
5. **P1-4:** Stand up a nightly live-smoke job for the top 10 vendors and track
   connector certification state.

### 30-60 days

- **P2-1/P2-2:** Identifier validation and defused XML.
- **P2-13:** Statement/lock timeouts.
- **P2-8:** Replace silent exception handling in executions, telemetry, and
  credential refresh.
- **P2-7:** Batch bulk writes and credential/SCIM lookups.
- **P2-5/P2-6:** Move data-table filters and execution search into indexed SQL.
- **P2-4:** Replace `accessible_ids` lists with authorization predicates.

### 60-90 days

- **P2-9/P2-10/P2-11:** Break cycles, split executor/telemetry/AI-registry god
  functions, and execute the repository-layer migration phase by phase.
- **P2-12:** Multi-host and 50-node benchmarks with failover tests.
- **P2-15/P3-1:** Frontend decomposition and duplication cleanup.
- **P3-2/P3-3/P3-4:** Error envelope, security disposition table, and runtime
  dependency split.

### Exit criteria for this assessment

- P1 items closed with regression tests and CI evidence.
- Coverage gate enforced at a ratcheted baseline, with the security-sensitive
  frontend modules covered.
- At least one live or recorded-fixture contract test per shipped connector.
- Re-run the full backend suite, all Playwright specs, and the production build
  on the final tree; record the results in this document or a successor.

---

## 9. Verification status and residual risk

**Verified in this pass:**

- Backend suite: 3,893 passed, 21 skipped, 1 deselected, 0 failed (normal run).
  This predates the latest docs/config/backup edits; the affected deployment
  suite (21 tests) and the mapped-DB backup test passed afterward.
- Frontend unit suite: 501 passed.
- Targeted Playwright regressions: 3 passed (first-load, HubSpot selectors,
  logs record rows). The full 20-spec E2E suite was not re-run.
- Production frontend build passed.
- Version consistency is now gated: `frontend/package.json` and lock are 1.6.0,
  and `scripts/check_version_consistency.py` is wired into CI.
- Compose app binding is loopback in root and staging files; `PG_DOCKER_PORT`
  fixes the backup transport.

**Not verified / blocked:**

- Live HubSpot and Salesforce certification: no real credentials in the
  workspace. Only mocked contract tests and the prepared live acceptance script
  exist. Do not claim vendor certification.
- Current full backend coverage: the instrumented run was stopped for time; the
  last report is stale. Treat the percentage as a lower-bound indicator.
- Production-scale data volumes: performance evidence is from a single isolated
  host, not a production HA topology.
- Penetration test / DAST: this was static review plus targeted manual
  inspection, not an adversarial security test.
- Import-graph, duplicate-block, and N+1 scans are heuristics. Every finding
  cited above was manually inspected at the referenced lines; uncited scanner
  output should be triaged before being treated as a defect.

**Working tree:** no assessment changes were committed or pushed. The
pre-existing Phase 1 docs, compose fixes, version gate, and config/backup changes
remain uncommitted and untouched.

---

## Appendix A - Evidence summary

### Backend size and complexity

- Largest backend files: `templates/generated.py` 6,085 lines,
  `services/telemetry_service.py` 2,380, `templates/library.py` 2,143,
  `api/auth.py` 1,692, `nodes/http_request.py` 1,581,
  `credentials/registry.py` 1,557, `integrations/catalog/master_builder.py` 1,537,
  `api/workflows.py` 1,408, `engine/executor.py` 1,353, `api/saml.py` 1,302.
- Complexity scan: 262 findings at `C901>15`, `PLR0912>20`, `PLR0915>80`.
- Duplicate blocks: 670 at 10 normalized lines; 1,043 at 8 lines.
- Backend error handling: 905 `except Exception`, 131 `except Exception: pass`,
  21 bare `except:`, 2 `except BaseException`.

### Frontend size and coverage

- 96 files in the coverage report.
- 33.17% statements (3,265/9,842), 34.36% lines, 24.32% functions.
- Lowest: `ExecutionCompare.jsx` 0%, `utils/webauthn.js` 0%,
  `BinaryDataViewModal.jsx` 0%, `ConnectionAuthSettingsModal.jsx` 0%,
  `WebhookDeliveryLog.jsx` 2.6%, `credentialStore.js` 7.7%,
  `brandingStore.js` 9.1%, `SalesforceOAuthModal.jsx` 11.9%,
  `HubSpotOAuthModal.jsx` 12.0%, `CredentialsPage.jsx` 12.6%.

### Connector test gaps

Native, no direct/generic test: `clockify`, `convert_kit`, `invoice_ninja`,
`iterable`, `jenkins`, `jina_ai`, `ko_bo_toolbox`, `magento2`.

Generated, no direct/generic test: `coin_gecko`, `dummy_json`, `json_placeholder`,
`open_meteo_air`, `open_meteo_climate`, `open_meteo`, `open_meteo_elevation`,
`open_meteo_ensemble`, `open_meteo_flood`, `open_meteo_historical_weather`,
`open_meteo_marine`, `open_meteo_seasonal`, `open_notify`, `open_router`,
`poke_api`.

Generic `VENDOR_SPECS` coverage: 50 vendor connectors.

### Benchmark baseline

- 15.5 runs/s over 2,000 runs with 2 API processes and 5 workers.
- Single API process: ~10 runs/s.
- p95: ~7.7s for 2,000 runs.
- Multi-host failover and 50-node load: unproven.

### Key commands used

```text
.venv\Scripts\python.exe -m pytest -q
npx vitest run --coverage
npx playwright test <targeted specs>
.venv\Scripts\pip-audit.exe -r <lock-without-local-paths> --no-deps --disable-pip
.venv\Scripts\bandit.exe -r backend/app -f json
.venv\Scripts\python.exe -m ruff check backend/app --select C901,PLR0915,PLR0912 ...
npm audit --json
```

Scan outputs were treated as candidates; the findings above cite manually
reviewed file/line evidence.
