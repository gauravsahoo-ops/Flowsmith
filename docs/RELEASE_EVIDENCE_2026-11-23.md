# Flowsmith Release Evidence - 2026-11-23

**Purpose:** Reproducible evidence for the current release candidate. This is an
evidence log, not a certification. Unless a row names a command and a result, it
is not a release claim.

**Environment:** Windows 11 Docker Desktop; Linux containers built from
`flowsmith-app` (Python 3.12, Debian slim, production dependency lock). Tests
use an isolated, disk-backed PostgreSQL 16 container and a dedicated Redis
logical database. The repository is mounted into the test container; a clean
empty `.env` shadow prevents local development and live vendor credentials from
changing test behavior.

---

## 1. Application and static checks

| Check | Command | Result |
|---|---|---|
| Version consistency | `python scripts/check_version_consistency.py` | Passed |
| Backend lint | `ruff check backend/app` | Passed |
| Backend types | `pyright backend/app` | 0 errors |
| Architecture boundaries | `python scripts/check_architecture.py` | Passed |
| Schema parity | `python backend/scripts/check_schema_parity.py` | 58 tables, head `d5e6f7a8b9c0` (2026-11-26) |
| Frontend lint | `npm run lint` (from `frontend`) | Passed |
| Frontend unit tests | `npx vitest run` | 535 passed / 61 files |
| Frontend production build | `npm run build` | Passed |
| Python dependency audit | `pip-audit` on the lock file | 0 vulnerabilities |
| Static security scan | `bandit` 0 high; 35 medium findings are SQL-identifier f-strings with parameterized values (`# noqa: S608` reviewed) |
| Node dependency audit | `npm audit --audit-level=high` | 0 vulnerabilities |

## 2. Focused security suites

| Suite | Result |
|---|---|
| `tests/test_sso.py`, `tests/test_saml.py` | Passed; single-use, cookie-bound exchange; JWT never in URL |
| `tests/test_safe_http_client_hardening.py` | Passed; resolve/validate/pin regression |
| `tests/test_nodes/test_ssh.py` | Passed; unknown host keys rejected |
| `tests/test_sso.py tests/test_saml.py tests/test_scim.py tests/test_scim_groups.py` | 42 passed after personal-workspace provisioning fix |
| `tests/test_mcp_docker_sandbox.py -m docker` | 1 passed; live Docker stdio round-trip with `network=none` |
| `tests/test_api/test_connector_packs.py` | 28 passed; signing, revocation, upgrade, and rollback paths |
| `tests/test_secret_files.py` | 4 passed; `<NAME>_FILE` loading, env precedence, fail-closed, arbitrary-file rejection |
| `tests/test_api/test_help.py` | 2 passed; authenticated user-manual endpoint |
| Live HubSpot acceptance | **10/10 PASS** on 2026-11-24; full-stack contacts read/create/update/search, custom-object discovery/read/create/update/search, auth pause, and worker execution; report in `docs/ACCEPTANCE_LIVE_HUBSPOT.md` |
| Live HubSpot OAuth | OAuth config `cfg_15a0151a48b0`, credential `cred_46acda1082c1`; refresh + contacts read/create/update/delete passed 2026-11-25; report in `docs/ACCEPTANCE_HUBSPOT_OAUTH.md` |
| Live Salesforce acceptance | **10/10 PASS** revalidated 2026-12-02; real org create/update/search/IF/history/worker paths, auth pause, and cleanup; report in `docs/ACCEPTANCE_LIVE_SALESFORCE.md` |
| Salesforce storage cleanup | Bulk-deleted and SOAP-purged 2,893 `products__c` test records; `DataStorageMB` returned from 0/5 MB to 5/5 MB; 10 historical acceptance leads purged |
| Combined focused run | 60 passed |

### 2.1 Live Salesforce acceptance (2026-11-24)

- **Result:** 10/10 PASS against the real org; report in
  `docs/ACCEPTANCE_LIVE_SALESFORCE.md`.
- **Coverage:** authentication, search/get, create, update, both IF branches,
  invalid-credential auth pause (`waiting_auth`), invalid SOQL, execution
  history, and worker execution.
- **Storage cleanup:** the org was at 0/5 MB because of 2,893 `products__c` test
  records. An approved Bulk API delete removed all 2,893 (0 failures); SOAP
  `emptyRecycleBin` purged them, returning `DataStorageMB` to 5/5. Ten historical
  acceptance leads were also deleted and purged.
- **Harness fixes:** rotated refresh tokens are written back to
  `backend/.env.live-acceptance`; 18-character Salesforce IDs are accepted;
  auth failures assert the `waiting_auth` pause state; each run deletes its
  unique acceptance leads.

### 2.2 Live HubSpot acceptance (2026-11-24)

- **Result:** 10/10 PASS against portal 248020517; report in
  `docs/ACCEPTANCE_LIVE_HUBSPOT.md`.
- **Coverage:** contacts read, standard + custom object discovery, custom-object
  read, contact create/update/search, custom-record create/update/search,
  invalid-credential pause (`waiting_auth`), and worker/queue execution.
- **Fixture cleanup:** the harness deleted its test contact and two custom
  records; the disposable `Flowsmith Acceptance Test` schema was removed after
  the run, leaving no custom schemas in the portal.
- **Harness fixes:** isolated SQLite server with the DB queue and no Redis
  dependency; explicit property reads for update assertions; a 10-second
  indexing wait before the custom-record search; the invalid credential uses a
  valid-format token so HubSpot returns 401 (auth pause), not 400.

## 3. Backend regression

| Pass | Result |
|---|---|
| Fast pass (`pytest -q -m "not timing and not live and not docker"`) | **4,090 passed, 11 skipped, 0 failed** in 16:06 on the final tree, isolated disk-backed test DB |
| Timing pass (`pytest -q -m timing`) | **246 passed, 0 failed** in 3:42 |

The fast pass runs against the current tree with the production image's Python
dependencies, an isolated disk-backed PostgreSQL container, and Redis DB 8.
The timing pass uses its own database and Redis DB 9. Both exclude `timing`,
`live`, and `docker` markers as appropriate; live vendor acceptance is run
separately when credentials are available.

Reproduction (PowerShell, from the repository root):

```powershell
$key = .venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
docker run --rm --name flowsmith-final-fast --network flowsmith_backend `
  -e DATABASE_URL='postgresql://automate:automate@flowsmith-test-pg:5432/automate' `
  -e TEST_DATABASE_URL='postgresql://automate:automate@flowsmith-test-pg:5432/final_test' `
  -e REDIS_URL='redis://redis:6379/0' `
  -e PUBLIC_URL='http://localhost:8000' `
  -e JWT_SECRET='0123456789abcdef0123456789abcdef0123456789abcdef' `
  -e "CREDENTIALS_ENCRYPTION_KEY=$key" `
  -v "${PWD}:/app" `
  -v "$env:TEMP\opencode\empty.env:/app/.env:ro" `
  -v "$env:TEMP\opencode\empty.env:/app/backend/.env:ro" `
  flowsmith-app python -m pytest tests -q -m "not timing and not live and not docker" --tb=short
```

The two empty-file mounts are deliberate: they prevent local development and
live vendor credentials in `.env` files from changing test behavior.

Timing pass:

```powershell
docker run --rm --network flowsmith_backend `
  -e DATABASE_URL='postgresql://automate:automate@flowsmith-test-pg:5432/automate' `
  -e TEST_DATABASE_URL='postgresql://automate:automate@flowsmith-test-pg:5432/timing_test' `
  -e REDIS_URL='redis://redis:6379/0' -e PUBLIC_URL='http://localhost:8000' `
  -e JWT_SECRET='0123456789abcdef0123456789abcdef0123456789abcdef' `
  -e "CREDENTIALS_ENCRYPTION_KEY=$key" `
  -v "${PWD}:/app" `
  -v "$env:TEMP\opencode\empty.env:/app/.env:ro" `
  -v "$env:TEMP\opencode\empty.env:/app/backend/.env:ro" `
  flowsmith-app python -m pytest tests -q -m timing --tb=short
```

## 4. Browser end-to-end

| Suite | Result |
|---|---|
| Playwright full suite | **66 passed / 0 failed** in 11.0m (2026-11-23) |
| Current-change E2E rechecks | Graph execution **2/2**, accessibility **5/5** including a 9-surface tab-order pass and the OpenAPI modal focus-trap fix/test (2026-11-25), system audit/manual **1/1** |
| Accessibility `accessibility.spec.ts` | 3 passed: axe 0 critical/serious on login + 9 authenticated surfaces, keyboard focus indicator verified |
| In-app manual | `tests/test_api/test_help.py` 2 passed; authenticated endpoint and Help-page render captured; final image endpoint returned 200 (74,200 chars) |
| Visual audit screenshots | 15 captured, including canvas, node editor, executions, approvals, credentials, monitoring, and rendered manual |

The E2E backend is started by Playwright with `PUBLIC_URL=http://localhost:5173`,
`RATE_LIMIT_ENABLED=false`, `QUEUE_BACKEND=db`, `QUEUE_EMBEDDED_CONSUMER=true`,
and the local Salesforce/enterprise stub allowlists. The Docker `app`/`worker`
containers are stopped first so Playwright owns port 8000 and no second worker
consumes the same queued jobs.

## 5. Deployment and recovery

| Check | Result |
|---|---|
| Production config validation | Passed with a clean production environment |
| Production-mode staging boot | `rc-app`/`rc-worker` healthy; `/api/readyz` safe on `127.0.0.1:18000` |
| Migration downgrade/upgrade | `e7f8a9b0c1d2` → `c3d4e5f6a7b8` → head; readiness green |
| Backup/restore drill | Passed: dump 0.12s, restore 0.26s, damaged-target repair 0.30s, total 1.73s |
| Credential recovery | Restored credential decrypts with the configured key; wrong key hard-fails |
| Helm chart | `helm lint`, `helm template`, kubeconform strict: 13/13 resources valid |
| Helm in-cluster acceptance | k3d install deployed; migration Job complete; app/worker 1/1; PostgreSQL/Redis 1/1; health and readiness green |
| Vault Agent secret injection | Vault 1.18 dev + Agent `token_file` rendered JWT/encryption/DB/Redis files; isolated app started with only `*_FILE` inputs; health/ready and credential encryption roundtrip passed (2026-11-25) |
| Helm chart fix | Pre-install migration Job no longer references the ServiceAccount before Helm creates it |
| Container image | Final image rebuilt on 2026-11-25 from the final tree (clean no-cache base rebuild plus the HubSpot OAuth credential-persistence fix), including the in-app manual, help endpoint, and OpenAPI modal focus-trap fix; app/worker healthy after recreate; final image has no Node binary; non-root `appuser`; source probes return 404; no `.git`, tests, or source maps |
| MCP Docker sandbox | Live stdio round-trip passed with `network=none`; no host Docker socket in the app image |
| Capacity decision | `docs/CAPACITY_SIZING_2026-11-23.md`: 2 API processes, 5 workers, 4 vCPU/16 GB minimum; launch assumption ≤100k/day |
| Image vulnerability scan | **0 critical / 0 high** (final image, 2026-12-01; Docker Scout SARIF). Playwright/pytest and the bundled Node runtime were removed from the production image, eliminating the 10 Node high findings; the image has **no Node binary** and `import app.main` passes. App dependency audits remain 0 |

## 6. Monitoring

| Check | Result |
|---|---|
| Alert rules | `promtool check rules`: 5 rules valid |
| Scrape authentication | `METRICS_TOKEN` service token scoped to `/api/metrics` |
| Queue gauges | `queue_jobs_queued`, `queue_jobs_claimed` emitted at scrape time |
| Grafana dashboard | 7 panels; datasource UID matched to provisioning |
| Live scrape and dashboard load | **Passed**: Prometheus target `up`, 5 alert rules loaded, Grafana dashboard `Flowsmith` loaded with 7 panels (revalidated 2026-11-24) |

## 7. Documentation assets

| Check | Result |
|---|---|
| Browser audit screenshots | 15 captured: login, overview, canvas, node editor, integrations marketplace/drawer, OpenAPI import, AI Copilot, workflows, executions, approvals, credentials, monitoring, help, data tables |
| Remaining screenshots | None for the core surfaces |
| Video walkthrough | `docs/media/flowsmith-walkthrough.webm` (43s, 1280×720) covering the core product surfaces |

| Demo seed | `scripts/seed_demo.py`: demo user, deterministic lead-intake workflow, completed + waiting-approval executions, 3-row data table, knowledge collection, metadata-only credential; backup 2.19 GB | 2026-11-25 |

## 8. Defects found during release validation

| Defect | Fix |
|---|---|
| New users could execute before `GET /api/workspaces` created their personal workspace, so workspace env resolution was denied | Password, SSO, SAML, and SCIM provisioning now create the personal workspace/membership immediately; SAML/SCIM keep the configured default scope when present |
| Python code-node sandbox inherited the parent's peak RSS and could emit two JSON objects on memory exhaustion | Child memory is read from `/proc/self/status` VmRSS; `MemoryError` maps to `CODE_MEMORY_LIMIT`; user code is no longer echoed to stdout |
| Prometheus scrape config pointed `bearer_token_file` at `/dev/null` and could not authenticate | Added metrics-only `METRICS_TOKEN`, Compose secret mount, queue gauges, and validated alert rules |
| Certification evidence was not present in the runtime image and the Linux docs path was wrong | Evidence file is copied into the image and the repository-root path is resolved correctly |
| The default CI fast pass did not exclude `live` and `docker` tests | CI and release evidence now use `-m "not timing and not live and not docker"` |
| Compose app port was published on all interfaces after a UI/compose edit | Restored `127.0.0.1:${APP_PORT}:8000` in dev and staging; deployment-hardening tests pass |
| SQL test fake lacked `dialect`, causing false workflow failures | Fake engine now exposes a PostgreSQL dialect |
| Credential metadata allowlist in the security test was stale | Test now allows only the current non-secret metadata keys |

---

| HubSpot OAuth modal saved the connection but not the OAuth app client ID/secret, causing refresh failures | Modal now persists the app configuration on Connect; existing connections need a one-time Save Configuration/re-entry of the client secret |

## 9. Known limitations

- Live Salesforce acceptance is closed at **10/10**; the org storage was freed
  by deleting and purging 2,893 `products__c` test records.
- Live HubSpot acceptance is closed at **10/10**; the test contact, custom
  records, and disposable schema were removed from the portal. HubSpot OAuth
  (contact sync) and Salesforce OAuth (10/10) are verified; the HubSpot OAuth
  app does not claim custom-object/schema scopes. The shared HubSpot PAK and
  historical token still need portal deactivation/rotation (B5).
- External penetration testing and an independent WCAG 2.2 AA audit have not
  been performed.
- Vault Agent file injection is demonstrated in dev mode (`scripts/vault_secret_demo.py`); production Vault HA/TLS/workload identity remains an ops deployment.
- Connector coverage remains 13 live / 61 contract / 453 mock (527 total).
- Image scan has **0 critical / 0 high** on the final 2026-11-30 rescan.
  Application dependency audits are clean. The production image contains no
  Node binary; Playwright/pytest are removed from the runtime image and remain
  development/test tooling only.
- The historical HubSpot token must still be rotated/revoked in the provider;
  the procedure is in `docs/HUBSPOT_TOKEN_ROTATION.md`.
- The Salesforce org rotates refresh tokens; the acceptance harness now writes
  rotated replacements back to `backend/.env.live-acceptance`. The app and the
  harness use separate token stores, so re-copy the current credential before a
  later acceptance run if the app has refreshed first.

These limitations are also tracked in
[LAUNCH_READINESS_CHECKLIST.md](LAUNCH_READINESS_CHECKLIST.md). Secret handling
and rotation guidance is in [SECRET_MANAGER.md](SECRET_MANAGER.md).

---


## 10. 2026-11-26 addendum - per-user tenancy

The branding/white-labeling setting was installation-wide. The follow-up audit
found the same global pattern in audit, user management, connector packs,
OpenAPI imports, public templates, and MCP backup tools. The account boundary is
now the **individual authenticated user**, not the organization.

### Scope decision

- Branding, audit history, templates, generated connectors/packs, and account
  exports are private to the signed-in user.
- Every authenticated user can change their own branding and manage their own
  connector packs/OpenAPI imports; no administrator gate.
- Connector packs/generated connectors are namespaced per user. The first
  account to use a name keeps the plain key; later accounts get `u<id>_...`.
  Workflow save/run rejects another account's connector key.
- Templates created by a user (including rows marked public) are visible only
  to that user. The built-in template library remains visible to everyone.
- MCP `create_backup`/`list_backups` are private account exports. They are
  encrypted at rest, retained under a per-account quota, never include
  credential secrets, and no longer dump the whole database.
- Production operator account changes require MFA and are written to both the
  operator and affected-account audit trails.
- Organizations/workspaces remain explicit workflow-collaboration containers;
  they do not merge account settings.

### Verification

| Check | Command / request | Result |
|---|---|---|
| Migration applied | `alembic upgrade head` | `f9a0b1c2d3e4 -> b2c3d4e5f6a7` (per-user) `-> d5e6f7a8b9c0` (emerald default) |
| Readiness | `GET /api/readyz` | `200`, `schema: ok (d5e6f7a8b9c0)` |
| Schema parity | `backend/scripts/check_schema_parity.py` | 58 tables match models |
| Full backend fast suite (parallel) | `pytest tests -m "not timing and not live and not docker" -n 4` | **4,113 passed / 8 skipped** (79m27s) on the release tree; the subsequent 502 and Redis queue/restore hardening is covered by 31 focused queue/DR/security tests, 4 serve tests, and a 100-run live load |
| AI credential-only + RAG | 8 focused suites | **87 passed** |
| Hardening (MCP/security/packs/OpenAPI) | 4 focused suites | **65 passed** |
| Adjacent (templates/env/AI/nodes/credentials) | 6 focused suites | **52 passed** |
| Branding/security/templates/MCP | 4 focused suites | **34 passed** |
| Connector packs + OpenAPI catalog | 2 focused suites | **36 passed** |
| Workflow/audit/MCP regression | 6 suites | **45 passed** |
| Node/credential/AI catalog | 5 focused suites | **55 passed** |
| Frontend | AI/Smith + Settings/Integrations/Login + build + lint | 18 AI + 13 settings tests passed; build/lint passed |
| Live branding | A set `Tenant A Brand` | A saw it; B and public page saw `Flowsmith` |
| Live users/audit | A and B `GET /api/users`, `/api/audit` | Each saw only its own ID and events |
| Live packs | A and B installed the same manifest | Keys `live_iso_...` and `u2839_live_iso_...`; lists isolated |
| Live OpenAPI | A imported `live_openapi_...` | A listed it; B did not; B GET returned 404 |
| Live workflow connector | B saved A's connector key | `422`; A's own save returned 201 |
| Live node/credential metadata | B listed nodes, schemas, parameters, credential auth metadata | A's imported key absent; schema/parameters returned 404 |
| Live exports | A created `acct_....json.enc` | A listed it; B's list was empty; export encrypted at rest |

### Runtime image

- Rebuilt `flowsmith-app`/`flowsmith-worker`; both healthy. Image size 3.08 GB
  and includes CPU PyTorch, `sentence-transformers`, and `all-MiniLM-L6-v2`.
- The app and worker preload the embedding model during startup; the health
  start-period is 150s. The image runs with `HF_HUB_OFFLINE=1` /
  `TRANSFORMERS_OFFLINE=1`; logs confirm the Hub check is blocked and the baked
  model loads from cache. First Knowledge ingest 0.20s / query 0.10s after
  preload (worst observed 1.71s / 1.46s on a cold rebuild).
- Playwright/pytest and the bundled Node runtime remain removed. `pip check`
  reports no broken requirements; `app.ai.providers.builtin_provider` is absent
  from the image and `get_provider("builtin")` raises.
- Image digest: `sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce`.
- Docker Scout `critical,high`: **0 critical / 0 high** (2026-12-03 rescan of `fc6ec9a4`).
- Phase 27/28/29 focused connector/node/workflow verification: **779 passed**
  (21m11s) on an isolated PostgreSQL test database.
- Trigger-runtime verification: **487 passed** (14m35s) covering signed
  webhooks, secret/token receivers, polling, streams, handshake/lifecycle,
  Teams, Google Business Profile, parity, and target certification.
- Generated-to-native verification: **137 passed** (17 connectors, 49 native
  operations, native-first shadowing of generated keys).
- Native trigger runtime phases 41-50 are complete: **88 external native triggers /
  4 native trigger aliases / 0 unsupported / 2 deprecated**. The only
  catalog-only connector left is one hidden internal test fixture. Trigger
  modules are wired into `/api/webhooks`, the polling daemon, and the stream
  daemon with advisory-lock replica safety.
- Standalone connector surface: the n8n native connector, n8n trigger alias,
  credential type, marketplace catalog entries, and brand assets were removed.
  No runtime code imports or calls n8n. Focused standalone verification:
  **69 passed** (connector registry, batch 14, native triggers, certification,
  and diagnostic checks).
- Credential catalog cleanup: removed **391 placeholder predefined credential
  types** and hid five legacy schemas; the credential picker now shows **305
  connector/node-backed types**, including eight real generic presets. Database
  cleanup removed **242 demo/E2E credentials**, leaving **8 real credentials**
  (Salesforce, HubSpot, and local Ollama). The removed rows are backed up under
  `.runtime/credential_cleanup/` and are not shipped in the image. Focused
  credential verification: **51 passed** (catalog, management, API, connector
  credential tests, and business connector contracts). Contract invariants:
  **9 passed** (node/connector registry, idempotency, and execution schema
  contracts).
- HubSpot setup guide: verified 2026-12-01 against official HubSpot OAuth,
  scopes, app, and service-key documentation. The in-product guide covers
  OAuth 2.0 and service keys, exact redirect URLs, core/optional scopes,
  rotation, and troubleshooting; the default `HUBSPOT_SCOPES` now covers
  contacts, companies, deals, tickets, products, owners, and schemas.
  Verification: **18 backend HubSpot/credential tests** and **31 frontend
  tests** passed.
- Credential setup coverage: every one of the **305** credential types now has
  setup guidance. **8** have provider-specific guides (HubSpot,
  Salesforce, five Google Workspace OAuth types, Dynamics 365); the other
  **297** show an honest generic setup checklist generated from the declared
  auth method and required fields, with official provider links for common
  integrations. Google API-key and service-account types get API-key or
  service-account steps rather than OAuth-app steps. See
  [`CREDENTIAL_SETUP_GUIDES.md`](CREDENTIAL_SETUP_GUIDES.md).
- Connector/credential test run (2026-12-01): **93 targeted mock/contract
  tests passed** (86 core + 7 HubSpot OAuth, including 2 refresh regressions,
  the Salesforce Test Connection no-rotation regression, and the access-token-only regression); public live
  certification **15 PASS / 0 FAIL / 1 SKIPPED** (`coin_gecko` has no key);
  stored credentials **3 PASS / 2 FAIL / 3 internal configs skipped**.
  **HubSpot, Salesforce, and local Ollama pass live**. Salesforce full harness
  **10/10**, read-only **6/6**, and write **7/7** (create -> update -> SOQL
  re-read -> delete -> verify);
  Test Connection passed without rotating either token. The first write run
  hit `STORAGE_LIMIT_EXCEEDED` at 0/5 MB; 568 junk Accounts and 2,133
  `Healthcare__c` records containing literal `$json...` placeholders were
  deleted and purged, restoring 5 MB. The two older Salesforce credentials
  need reauthorization. Ollama passes through `host.docker.internal:11434` after
  allowing that exact host in `SAFE_HTTP_ALLOWED_HOSTS`. Full evidence:
  [`CONNECTOR_CREDENTIAL_TEST_REPORT_2026-12-01.md`](CONNECTOR_CREDENTIAL_TEST_REPORT_2026-12-01.md).
- Salesforce Test Connection regression fixed: the probe no longer forces a
  token refresh, so a healthy credential is not invalidated by testing it.
  Regression test: **1 passed**.
- HubSpot refresh regression fixed: saving a new tenant client secret now updates
  existing credentials, and background refresh prefers the tenant OAuth config
  over stale bundle values. Regression tests: **2 passed**.
- Visible marketplace: **303 native connectors**, with **0 aliases, 0 generated,
  and 0 catalog-only** entries shown.

---

## 11. 2026-11-26 live feature stability checks

Run against the final dev stack as the demo account and two temporary accounts.
All temporary accounts, workflows, tables, collections, shares, and exports were
cleaned up afterwards.

| Area | Result |
|---|---|
| Shared with you | Create workflow -> share view -> recipient sees it in `GET /api/workflows` with `permission=view` -> view works, edit/run denied -> upgrade to edit -> edit works -> revoke -> recipient no longer sees it. **Pass** |
| MCP | 12 tools listed; `list_workflows`, `get_workflow`, `trigger_workflow`, `get_execution`, `list_executions`, `list_connectors`, `query_data_table`, `search_knowledge`, `create_backup`, `list_backups` exercised. Triggered execution finished `success`. **Pass** |
| Data Tables | Create table with typed columns, insert row, list rows, MCP `query_data_table`. **Pass** |
| Knowledge / RAG | Real `sentence-transformers` + `all-MiniLM-L6-v2` installed in the image. `semantic_available:true`; startup preload keeps first post-restart ingest at **0.20s** (worst observed 1.71s) and query at **0.10s** (worst 1.46s); query returned a **0.6290** similarity hit. **Pass** |
| AI Studio | Credential-only. With no LLM credential, `/api/ai/status` reports `configured:false`, `models:[]`, and generate/chat return **422**. A live legacy `provider=builtin` credential was created via the API; it was filtered out (`configured:false`) and generate/chat still returned **422**. With a real credential, the fake-LLM API suite passes generation/chat/memory. **Pass (credential required)** |
| Canvas Smith | Smith shows `No LLM credential` and blocks chat without one; with a credential it uses the AI status/generate/chat/memory endpoints. Workflow create/edit/save/share/trigger/execute passed. **Pass (credential required)** |
| Overall | **28/28 live checks passed.** No real vendor LLM key was present, so live AI checks cover status, no-credential `422`, legacy-builtin rejection, and Smith UI gating; real-provider generation/chat is covered by the fake-LLM API suite. |

Knowledge is not required for workflow automation. Data Tables are core and
work without optional AI extras. The release image includes the semantic
embedding stack and preloads `all-MiniLM-L6-v2`; slim builds without the AI
extra report `semantic_available:false` and hide Knowledge instead of exposing
hash search.

---

## 12. 2026-11-26 load and cross-tenant abuse checks

Run against the final `e8c75db` image as the demo and load-test accounts.
Temporary workflows, credentials, and tables were deleted afterwards.

| Check | Result |
|---|---|
| Load test (100 runs, concurrency 10) | **0 errors**, 10.2 runs/s, p50 986 ms, p95 2025 ms, p99 2106 ms. **Pass** |
| Burst test (300 runs, concurrency 20) | The burst immediately followed the 100-run test and hit the configured 300 requests/min per-user budget (`429 rate_limit_exceeded`, retry-after 41s), confirming admission control and queue backpressure. It is not an execution failure. |
| Paced soak (10 minutes, two accounts) | **598 runs, 0 failures**, p50 1.16 s, p95 1.22 s. Two accounts submitted every 2 s, staying under the per-user budget. Workflows cleaned up. Multi-hour/high-volume soak remains an ops exercise. |
| Cross-tenant workflows | 5/5 attempts denied (`404`): get, update, delete, run, and list shares of another account's workflow. |
| Cross-tenant credentials | 2/2 attempts denied (`404`): delete and test another account's credential; credential lists are account-scoped. |
| Cross-tenant data tables | 7/7 attempts denied (`404`): get table, list rows, insert row, update table, delete table, and list another account's workspace tables. |
| Integrity after abuse | The owner could still read the workflow, credential metadata, and data table; no cross-account mutation occurred. **21/21 checks passed.** |
| DR drill (`app.dr.run_drill`) | Seed -> pg_dump -> restore -> damage -> restore-over-damage -> verify through app models. Users, workflows, credential decryption, executions, and damage repair all **true**; dump 0.25s, restore 1.13s, restore-over-damage 1.20s, verify 0.09s, total 4.92s. Scratch databases cleaned. |
| Full-size DR | Live `automate` database: **2.8 GB** dump in **416 s**, restore into a fresh scratch DB in **586 s (9.8 min)**, total drill **16.8 min**; restore exit 0 and all key tables present. Live writes during the dump (one accessibility test account) caused a 4-user/4-workflow count drift; the small seeded drill verifies exact consistency. Off-host storage and production RPO still need an ops exercise. |
| Automated accessibility | Playwright + axe-core WCAG 2.2 AA: **5/5 passed** across login and nine authenticated surfaces, visible keyboard focus, tab order, and the OpenAPI modal focus trap. Serious color-contrast failures on primary actions were fixed with a darker emerald. Manual screen-reader review remains external. |
| Built UI routes | `/approvals` was incorrectly caught by the `/app` source-probe prefix and returned a bare 404 in the built image. Fixed the prefix match and added a regression test; all ten built surfaces now serve the SPA and pass axe. |
| Key rotation | Scratch-database drill rotated and verified **7/7** encrypted stores with the new key alone: credentials, environment values, MFA secrets, workflow auth state, provider webhook secrets, agent checkpoints, and account exports. `--apply` refuses a single-key ring. |
| Queue / restore hardening | 31 focused queue/DR/security tests passed. Redis enqueue/claim/requeue are transactional and stale recovery rechecks leases; a failed fresh restore rolls back and preserves the previous database. |
| Live load after queue change | 100 runs / concurrency 10: **0 errors**, 9.5 runs/s, p95 2.08s against the rebuilt image. |
## Full regression and soak (2026-12-03)

- Full fast backend suite: **5,654 passed / 8 skipped / 0 failed** in
  **1:21:59** (`-n 4`, timeout-guarded, isolated test DBs).
- Timing suite: **251 passed / 0 failed**.
- DR/deployment drills (marked `docker`): **6 passed** individually.
- Targeted suites: **93** connector/credential, **22** AI, **35** pagination,
  **47** connector/catalog.
- Soak: **1,800 runs at 1 run/s for 30m01s**, **0 errors**, p95 **2,225 ms**,
  no restarts/OOM, memory stable.
- Fixes: valid JSON for oversized AI tool results; removed 10 stale templates;
  corrected stale catalog/naming tests; bound PostgreSQL/Redis ports to
  loopback; isolated DR drills from parallel workers.
- Image digest: `sha256:fc6ec9a4...`; Docker Scout critical/high: **0 / 0**.
- Evidence: [`FULL_REGRESSION_2026-12-03.md`](FULL_REGRESSION_2026-12-03.md),
  [`SOAK_TEST_2026-12-02.md`](SOAK_TEST_2026-12-02.md).
