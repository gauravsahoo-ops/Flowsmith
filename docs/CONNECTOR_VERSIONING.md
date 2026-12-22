# Connector Versioning and Lifecycle Management

Flowsmith connector updates are **opt-in**. Publishing or deploying a new
connector version never rewrites existing installations, workflow pins or
running executions. Users review release notes and impact analysis, then choose
when to upgrade — or explicitly stay on their current version.

This document is the operational and technical reference for the lifecycle
subsystem. It describes the architecture as implemented in this repository,
how releases are published through CI/CD, the API/UI surface, and known
limitations.

---

## 1. Architecture overview

| Layer | Module | Responsibility |
|---|---|---|
| Data model | `backend/app/models/connector_lifecycle.py` | Immutable releases, workspace installations, workflow dependency index, update decisions, upgrade requests, migration/rollback history |
| Version primitives | `backend/app/connectors/versioning/` | SemVer validation, structured definition diff, release integrity/signatures, declarative migration rules, immutable built-in source bundles |
| Release catalog | `backend/app/services/connector_releases.py` | Publish/verify/restore releases, baseline bootstrap, deprecation/EOL/yank metadata, lazy materialization of exact version implementations |
| Installations & pins | `backend/app/services/connector_installations.py` | Workspace installation resolution, default version resolution, dependency indexing, update detection, remain decisions |
| Upgrade orchestration | `backend/app/services/connector_upgrades.py` | Impact preview, durable 12-step async upgrade state machine, atomic activation, verification, automatic/manual rollback |
| Async processing | `backend/app/services/connector_upgrade_reconciler.py`, `backend/app/queue/worker.py` | Queue dispatch of `_job_type=connector_upgrade` jobs, retry/backoff, timeout/stale recovery in API and worker processes |
| API | `backend/app/api/connector_versioning.py` | Release catalog, installation, preview/upgrade/remain/rollback, upgrade status/retry/cancel endpoints |
| UI | `frontend/src/components/ConnectorVersionManager.jsx`, `ConnectorUpdateNotifier.jsx` | Version management tab, update badges, release notes, confirmation dialog, progress polling, retry/rollback, global update notification |

The design follows the existing modular monolith, repository/service layering,
PostgreSQL system-of-record, transactional outbox/queue worker and RBAC
conventions. No external infrastructure was added.

### Version resolution and inheritance rules

1. **Workflow nodes own explicit pins.** Every connector node stores
   `connector_version`. Existing pins are preserved on save and are never
   changed by publishing a release or upgrading a workspace installation.
2. **Workspace installation is the default for new nodes.** New connector
   nodes inherit the user's personal preferred release version when set;
   otherwise they inherit the workspace installation's `active_version`. If a
   connector has no installation yet, the latest published active release is
   used (or the baseline release is bootstrapped for a connector with no
   release history). Code-only connector versions that were never published
   are ignored once a connector has release history. Every workspace member
   can set their own default version and defer notifications without changing
   the shared installation or other members' preferences.
3. **Installation upgrades are safe by default.** `migrate_workflows=false`
   changes only the workspace installation version; every workflow continues
   running with its existing pin. `migrate_workflows=true` explicitly migrates
   selected compatible workflows in the same atomic activation transaction.
4. **Running executions are immutable snapshots.** Queue jobs carry the
   workflow snapshot at enqueue time. The execution engine resolves the
   node's exact pinned release implementation (`connector_for_node_type` +
   `load_release_instance`); it never falls back to the active implementation
   when a pinned version is unavailable. Failures surface as
   `CONNECTOR_VERSION_UNAVAILABLE`.
5. **Multiple versions coexist.** Built-in releases store an isolated,
   import-rewritten source bundle (connector modules + transitive local
   provider modules) plus constructor state. Generated connector releases store
   their provider/definition/connector source triple. Both are materialized
   under `app/connectors/generated/versions/` on demand and registered as
   historical registry versions keyed by `(connector_key, version)`.
6. **Unpublished code never becomes a user-visible version.** Startup
   bootstrap only seeds a baseline release for connectors with **no releases at
   all**. After that, publishing is an explicit superadmin API call or the
   protected deploy-pipeline task. If code changes under an already-published
   version, publication fails with an immutability conflict.

### Release immutability and integrity

Every release stores:

- canonical `definition_json` and implementation artifact `source_json`;
- `content_sha256` over `{connector_key, version, implementation,
  definition_json, source_json}`;
- changelog metadata: summary, changelog, features, bug fixes, security fixes,
  breaking changes, compatibility, declarative migrations, deprecation policy;
- optional Ed25519 `signature` + `signing_key_id`.

Existing `(connector_key, version)` content cannot be mutated. Re-publishing
identical content/metadata is idempotent; differing content returns `409`.
Integrity digests are verified before a release definition or implementation
is loaded; tampered rows are refused. Set
`CONNECTOR_RELEASE_REQUIRE_SIGNATURE=true` and
`CONNECTOR_RELEASE_TRUSTED_KEYS` (same key map format as connector packs) to
require signatures; publish script signs with
`CONNECTOR_RELEASE_SIGNING_KEY` / `CONNECTOR_RELEASE_SIGNING_KEY_ID`.
`CONNECTOR_RELEASE_REVOKED_KEYS` rejects compromised key IDs.

### Deprecation and end-of-life

Release lifecycle states are `active`, `deprecated`, `eol`, `yanked`.
Superadmins transition them via
`PATCH /api/connectors/{key}/releases/{version}/lifecycle`.

- Installed workflows keep running on deprecated/EOL/yanked versions (existing
  pins are never broken) and the UI shows warnings.
- Non-active releases cannot be selected as upgrade targets or newly
  installed; yanked releases cannot be rollback targets.
- Existing deployments remain usable subject to the communicated policy;
  security fixes and deprecation messages are highlighted in the UI.

---

## 2. Database schema

Migration chain: `backend/alembic/versions/e1f2a3b4c5d6_connector_lifecycle.py`
(`down_revision = f1e2d3c4b5a6`) + `f2a3b4c5d6e7_connector_user_preferences.py`
(`down_revision = e1f2a3b4c5d6`). New tables:

| Table | Purpose / key constraints |
|---|---|
| `connector_releases` | Unique `(connector_key, version)`; index `(connector_key, status)`, `release_date`. Immutable release content + metadata. |
| `connector_installations` | Unique `(workspace_id, connector_key)`; composite FK `(connector_key, active_version)` → `connector_releases`; indexes on `(organization_id, connector_key)` and `connector_key`. |
| `connector_workflow_dependencies` | Unique `(workflow_id, node_id)`; indexed by `(connector_key, connector_version)` and `(workspace_id, connector_key)`. Stores per-node pin, operation and config hash. |
| `connector_user_preferences` | Unique `(user_id, workspace_id, connector_key)`; indexed by `(workspace_id, connector_key)` and `user_id`. Per-user preferred default version + personal update deferral target/note. |
| `connector_upgrade_requests` | Durable state machine: status, 12-step progress, impact/snapshot/staged/error JSON. Unique `active_key` prevents concurrent upgrades; unique `(installation_id, idempotency_key)` makes requests idempotent; indexes status/backoff and workspace history. |
| `connector_migration_history` | One row per completed upgrade migration with applied descriptors, irreversible actions, external side effects. |
| `connector_rollback_history` | Manual and automatic rollback/recovery records, restored workflows, irreversible/external caveats. |

All schema changes are mirrored in SQLAlchemy models; `scripts/check_schema_parity.py`
passes (71 tables). Migrations are reversible (`alembic downgrade -1` /
`upgrade head` verified). No sensitive credential data is stored in lifecycle
tables.

---

## 3. Upgrade lifecycle (12 steps)

`connector_upgrade_requests` is processed asynchronously by the shared job
queue (`jobs` table or Redis) in API/worker processes. Each step persists
progress so the UI can poll near-real-time without long-held locks.

1. **Initialize** — load request/installation, recover idempotently if a
   previous worker crashed after activation.
2. **Authorize** — re-check requesting user active + workspace edit permission
   + organization active (authorization is not trusted from enqueue time).
3. **Analyze dependencies** — validate target release integrity/status,
   version ordering, migration metadata.
4. **Assess workflow impact** — re-run impact analysis against current
   workflows; block incompatible migrations or unacknowledged breaking changes.
5. **Validate configuration compatibility** — removed operations/parameters,
   required parameters, credential type changes, graph validation of staged
   workflow documents.
6. **Validate credentials** — check referenced credentials exist, match target
   credential types and decrypt successfully; secrets are never decrypted into
   logs/snapshots/API responses.
7. **Create snapshot** — persist installation state, full workflow snapshots
   for workflows being migrated, credential metadata (IDs/types/ownership/health
   only) and migration side-effect metadata.
8. **Execute version-specific migrations** — apply generic declarative rules
   (`rename_operation`, `rename_parameter`, `set_parameter_default`,
   `remove_parameter`, `rename_credential_type`, `rename_field_mapping`) and
   optional registered Python handlers. Irreversible/external-side-effect
   descriptors are recorded.
9. **Validate health/functionality** — materialize/load the exact target
   implementation, verify definition + operation handler, call
   `op_health_check` if available, validate staged workflows against target
   operations.
10. **Atomic activation** — one transaction with advisory lock + row lock:
    verify installation/workflow versions still match the plan, write new
    immutable `workflow_versions` rows for migrated workflows, update
    installation `active_version/previous_version`, record migration history.
    Any failure rolls back everything; the old version remains active.
11. **Post-upgrade verification** — re-check active version, release integrity,
    implementation loadability and migrated workflow pins. Failure triggers
    automatic rollback + snapshot restoration.
12. **Notify / complete** — mark request complete, clear active lock, emit
    audit event; UI polling detects completion and shows success/failure
    notification.

Reliability controls:

- **Concurrency**: `active_key` unique index + PostgreSQL advisory transaction
  locks serialize request creation and activation; row locks guard installation
  and workflow rows.
- **Idempotency**: client `idempotency_key` returns the existing request;
  re-running a crashed request before activation recomputes plans safely;
  activation checks versions and is skipped/completed idempotently.
- **Retries/backoff**: transient internal errors are re-queued up to
  `CONNECTOR_UPGRADE_MAX_ATTEMPTS` with exponential backoff; manual retry is
  available for failed/rolled-back requests.
- **Timeout**: `CONNECTOR_UPGRADE_TIMEOUT_SECONDS` (default 300s) enforced in
  the worker and reconciler.
- **Recovery**: `connector_upgrade_reconciler` runs in API and worker
  processes, enqueues due retries, recovers stale running requests and times
  out expired ones.
- **Queue dispatch**: `QueueWorker` recognizes `_job_type=connector_upgrade`
  jobs and does not create execution event sinks for them. Existing execution
  job behaviour is unchanged.

### Rollback and failure recovery

- **Automatic recovery on failure**: before activation the active version is
  unchanged; any partially staged workflow differences are restored from the
  snapshot and an automatic `automatic_recovery` rollback-history row is
  written with diagnostics.
- **Automatic rollback on post-upgrade verification failure**: installation
  and workflow snapshot are restored atomically, history reason
  `post_upgrade_verification_failed`.
- **Manual rollback** (`POST /api/connector-installations/{key}/rollback`):
  chooses `previous_version` or an explicit `target_version`, restores
  configuration/workflow snapshot when available, creates a new immutable
  workflow version rather than rewriting history, and records rollback history
  + audit.
- **Irreversible actions / external side effects**: declared per migration in
  release metadata. They are surfaced in preview, migration history, rollback
  history and UI warnings; rollback changes Flowsmith version/configuration but
  **does not undo external side effects or irreversible migrations**.

---

## 4. API reference

All endpoints require authentication. Release mutation requires platform
superadmin. Installation mutations require workspace edit access; reads require
workspace view access. Tenant/workspace isolation returns `404` for
unauthorized workspaces/upgrades.

| Method & path | Purpose |
|---|---|
| `GET /api/connectors/{key}/releases` | Release history/changelogs/compatibility |
| `GET /api/connectors/{key}/releases/{version}` | Release detail + definition summary |
| `POST /api/connectors/{key}/releases` | Publish immutable release (superadmin) |
| `PATCH /api/connectors/{key}/releases/{version}/lifecycle` | Deprecate/EOL/yank/reactivate (superadmin) |
| `GET /api/connectors/{key}/versions` | Release catalog + legacy artifacts (existing endpoint extended) |
| `GET /api/connector-installations?workspace_id=&updates_only=&all_workspaces=` | Installed versions, per-user update indicators, accessible workspace list, affected counts (`all_workspaces=true` aggregates across every workspace the caller can access) |
| `POST /api/connector-installations` | Install connector at explicit/latest version |
| `GET /api/connector-installations/{key}` | Installation detail, workflows, releases, history (deep-link fallback finds an accessible workspace installation when `workspace_id` is omitted) |
| `POST /api/connector-installations/{key}/upgrade/preview` | Side-effect-free impact/compatibility/credential assessment |
| `POST /api/connector-installations/{key}/upgrade` | Queue upgrade (`target_version`, `migrate_workflows`, `workflow_ids`, `acknowledge_breaking_changes`, `idempotency_key`) |
| `POST /api/connector-installations/{key}/remain` | Per-user deferral of update notifications for a target release (any workspace member) |
| `PUT /api/connector-installations/{key}/preference` | Set/clear caller's personal default version for their new workflow nodes (`{"version": "1.1.0"}` or `null` to follow workspace default; any workspace member) |
| `POST /api/connector-installations/{key}/rollback` | Manual rollback (optional snapshot restoration) |
| `GET /api/connector-installations/{key}/upgrades` | Upgrade request history |
| `GET /api/connector-installations/{key}/history` | Migration + rollback history |
| `GET /api/connector-installations/{key}/rollbacks` | Rollback history |
| `GET /api/connector-upgrades/{id}` | Live progress, 12 steps, diagnostics |
| `POST /api/connector-upgrades/{id}/retry` | Retry failed/rolled-back request |
| `POST /api/connector-upgrades/{id}/cancel` | Cancel queued request |

Error responses use `{"detail": {"code": "...", "message": "...", ...}}`.

---

## 5. Release pipeline and CI/CD integration

### Metadata contract

New connector versions require a manifest under
`backend/release/connectors/<connector_key>/<version>.json` (see
`backend/release/connectors/README.md`). The shipped baseline versions are
recorded in `backend/release/connector_baseline_versions.json`.

`python -m app.scripts.validate_connector_releases` runs in CI (`.github/workflows/ci.yml`)
and fails when:

- a manifest is malformed/mismatched or missing required summary/changelog;
- a connector code version differs from the shipped baseline and has no
  manifest (forces a version bump + changelog for connector changes).

### Publishing

`python -m app.scripts.publish_releases` runs inside a running application pod
as an explicit step in `.github/workflows/deploy.yml`:

- staging job, after Helm rollout before staging smoke;
- production job, only after protected `production` environment approval,
  image signature verification and Helm rollout, before production smoke.

It compares current code definition **and implementation artifact** against the
immutable catalog:

- identical → no-op;
- changed without version bump → fails (forces immutability);
- new version → requires metadata, signs if configured, publishes release and
  snapshot bundle/source;
- never modifies existing installations, workflow pins or unrelated connectors.

A merge alone does not run publication; the app startup bootstrap never
auto-publishes new versions once release history exists. This satisfies the
“merged + deployed + approved” lifecycle and gives staging/production
environment approval gates control over when a release becomes available.

### Deployment/migration steps

1. Apply migrations `e1f2a3b4c5d6` and `f2a3b4c5d6e7`
   (`alembic upgrade head` / `python -m app.scripts.migrate`; Helm migrate
   hook / Compose migrate service do this automatically).
2. Start API/worker; startup seeds baseline releases for connectors with no
   release history, restores release definition snapshots and indexes existing
   workflow dependency pins. Baseline capture for the full built-in catalog is
   a one-time startup cost; later starts only load catalog rows.
3. Deploy pipeline runs `publish_releases`; users see update notices in the UI
   and notification toast; no installation changes until user action.
4. Rollback of application code does not require connector version rollback;
   connector catalog rows remain and installations keep their chosen versions.

Environment/config additions:

- `CONNECTOR_RELEASE_REQUIRE_SIGNATURE`, `CONNECTOR_RELEASE_TRUSTED_KEYS`,
  `CONNECTOR_RELEASE_REVOKED_KEYS` (Helm `connectorReleases.*`, Compose env)
- `CONNECTOR_RELEASE_SIGNING_KEY`, `CONNECTOR_RELEASE_SIGNING_KEY_ID` (publish
  task only)
- `CONNECTOR_UPGRADE_MAX_ATTEMPTS` (default 3),
  `CONNECTOR_UPGRADE_TIMEOUT_SECONDS` (300),
  `CONNECTOR_UPGRADE_RETRY_BACKOFF_SECONDS` (5),
  `CONNECTOR_UPGRADE_STALE_SECONDS` (120),
  `CONNECTOR_UPGRADE_RECONCILE_INTERVAL_SECONDS` (5)

---

## 6. Frontend experience

- **Integrations → Version Management** tab lists installations across
  **all workspaces the user can access** (with a workspace selector and
  workspace labels) including installed/latest versions, per-user update
  badges, deprecation/EOL warnings, workflow counts and status.
- Detail panel shows release date, summary, changelog, features, bug fixes,
  security fixes, breaking changes, compatibility, version history, migration
  and rollback history, plus a **My default for new workflows** selector.
  Every workspace member can choose their own default version and defer
  notifications; workspace editors/admins additionally control the shared
  workspace installation upgrade/rollback.
- **Release notes** modal exposes full changelog, migrations, integrity digest
  and signature state.
- **Update now** opens an accessible confirmation dialog showing the impact
  summary, affected workflows and node-level issues, optional workflow
  migration selection, credential validation results, irreversible/external
  side-effect warnings and mandatory breaking-change acknowledgement.
- **Remain on current version** records a per-target deferral; notifications
  for that target disappear until a newer release is published.
- Upgrade progress shows all 12 steps, progress bar, error diagnostics, retry
  and cancel; on completion/failure a status notification appears and
  rollback is offered.
- A global **update notifier** aggregates updates from all accessible
  workspaces, polls every 60s + focus + version-change events and links to
  Version Management; per-user deferrals hide only that user's notification.
- Connector cards show installed version, update badge, deprecation/EOL
  badges; connector detail drawer has a direct **Manage Versions** link.

Accessibility: dialogs use `role=dialog`/`aria-modal`/labelled titles, Escape
closes, progress uses `role=progressbar`, notifications use `aria-live`,
buttons have explicit labels, responsive layout collapses to one column.

---

## 7. Testing and verification

Backend (`backend/tests/test_connector_lifecycle.py`, 22 tests) covers:

- superadmin-only publish, SemVer validation, immutable duplicates/conflicts;
- integrity tamper detection and refusal; Ed25519 signature verification and
  tampered-payload rejection;
- deprecation/EOL/yank lifecycle and upgrade rejection;
- publish notifications without auto-upgrading installations or workflows;
- per-user remain-on-current deferral and new-target re-notification;
- per-user preferred default versions affecting new workflow pins without
  changing workspace installations/other users;
- aggregate `all_workspaces` listings/update counts and workspace metadata;
- unrelated connectors unaffected;
- idempotent/concurrent upgrade requests, DB queue job enqueue + worker
  dispatch, all 12 steps, installation upgrade while workflow pins stay;
- breaking-change review requirement and incompatible workflow blocking;
- selective workflow migration leaving incompatible workflows pinned to their
  previous version;
- declarative version migration, workflow versioning and snapshot rollback;
- failure diagnostics, automatic recovery, manual retry;
- post-activation verification failure automatic rollback;
- irreversible/external side-effect recording;
- timeout enforcement;
- RBAC and tenant isolation (404/403);
- credential preservation and no secret exposure;
- multiple built-in versions executing independently;
- generated connector release materialization/execution;
- release metadata validation + publish script immutability guard.

Frontend: `ConnectorVersionManager.test.jsx` (helper/component tests),
`IntegrationsPage.test.jsx`, build/bundle budget, and E2E
`frontend/tests/e2e/connector-versioning.spec.ts` (real browser: publish
update, notification/badge, release notes, confirmation dialog, async progress,
pin preservation, manual rollback).

Verification also includes schema parity (`check_schema_parity.py` — 71 tables
match), migration upgrade/downgrade/upgrade, ruff, frontend lint/typecheck,
and existing workflow/connector/queue/tenant regression suites.

---

## 8. Assumptions, limitations and decisions needing approval

1. **Installations are workspace-scoped** (organization/workspace ownership),
   matching workflow and credential scoping, while **personal version control
   and deferrals are per-user**. Every workspace member can set their own
   default version for new workflow nodes, defer update notifications, and keep
   existing pins; edit access (workspace editor/admin or tenant admin) is
   required to change the shared installation version (upgrade/rollback).
   Existing workflows stay pinned regardless of workspace installation changes.
2. **Workspace resolution is consistent across tenant/personal accounts.**
   Tenant users default to the tenant General workspace used by default
   workflow creation, even if `user.workspace_id` points elsewhere; personal
   users use their personal workspace. Aggregate listing returns every
   accessible workspace (tenant-scoped for tenant users, personal/shared for
   personal accounts).
3. **Existing workflow rows with `workspace_id = NULL`** (legacy personal
   workflows) are associated with the owner's personal workspace for dependency
   tracking/installations while their `workspace_id` field is left unchanged.
4. **Built-in implementation bundles** snapshot the connector and transitive
   local `app.providers.*`/`app.connectors.*` modules plus constructor state.
   They do not freeze shared core modules (`app.connectors` SDK, security/HTTP
   client, third-party packages); future runtime changes there are assumed
   backward compatible. Capture is generic and was verified across the
   built-in catalog during development. If a future connector uses
   non-serializable constructor state beyond the supported dataclass/enum/
   primitive serializer, publication fails fast (never silently unversioned).
5. **Baseline bootstrap** seeds releases for connectors with no history; this
   is the only automatic publication and exists to migrate existing
   deployments. New connectors or version bumps require metadata + pipeline.
6. **Connector packs** (user-installed OpenAPI packs) retain their existing
   signed-pack lifecycle and PEP 440 versioning subsystem; this release adds
   snapshot + historical instance restoration so pinned pack workflows keep
   executing old generated code, but pack manifests are not published into the
   global `connector_releases` catalog. Extending packs into the same catalog
   would require aligning pack versions with generated definition versions
   (currently emitted as `1.0.0`) and is a product decision.
7. **Migrations** shipped here are declarative parameter/operation/credential/
   field-mapping transforms plus an optional Python handler registry for custom
   logic. Migrations do not call external APIs or mutate provider-side data;
   external side effects/irreversible flags exist so future handlers can
   declare them and rollback warnings remain truthful.
8. **Credential validation** checks record existence, type compatibility,
   ownership metadata and decryptability without network calls or secret
   exposure. It does not live-test provider connectivity during upgrade.
9. **Notifications** are in-app (badges, toasts, progress/polling, per-user
   deferrals, audit events) and cover all accessible workspaces. Email/SMS
   delivery of upgrade availability/completion is not wired to the existing
   SMTP notification system; if required by compliance, subscribe to the
   audit/outbox events and configure email.
10. **Rate limiting/polling**: UI polls only while an upgrade is active (1.5s)
   and global update summaries every 60s/focus/event; no WebSocket-specific
   connector progress channel was added.
11. **Release signatures** are optional by default to preserve existing
    deployments; turning on `CONNECTOR_RELEASE_REQUIRE_SIGNATURE` is a policy
    decision requiring trusted keys/release-signing secret provisioning in
    deployment environments.

---

## 9. Verification log (this implementation)

Executed against PostgreSQL 16 (container) with the repository test harness:

| Check | Result |
|---|---|
| `pytest -q tests/test_connector_lifecycle.py` | 22 passed (after per-user/workspace completion changes) |
| `pytest -q tests/test_api/test_workflows.py tests/test_api/test_workflow_lifecycle.py tests/test_api/test_connector_packs.py tests/test_api/test_connector_trust_options.py` | 78 passed (post-completion regression) |
| `pytest -q tests/test_connector_platform_v2.py tests/test_connector_registry.py tests/test_api/test_connectors.py tests/test_api/test_connector_trust_options.py` | 41 passed (stale `record_events` trigger assertion updated) |
| `pytest -q tests/test_api/test_workflows.py tests/test_api/test_workflow_api.py tests/test_api/test_workflow_lifecycle.py tests/test_api/test_importexport.py tests/test_api/test_connector_packs.py tests/test_queue/test_worker_recovery.py tests/test_startup_lifecycle_and_migration.py` | 102 passed |
| `pytest -q tests/test_source_control.py tests/test_api/test_workflow_delete.py tests/test_workflow_presence.py tests/test_api/test_auth.py tests/test_api/test_tenants.py tests/test_api/test_org_workspace.py tests/test_api/test_workspace_access_parity.py` | 53 passed |
| `pytest -q tests/test_connector_runtime_hardening.py tests/test_api/test_workflows.py tests/test_api/test_workflow_delete.py tests/test_queue/test_worker_recovery.py` | 54 passed |
| `pytest -q tests/test_engine.py tests/test_workflow_engine_audit.py tests/test_embedded_consumer.py tests/test_queue_audit.py` | 45 passed |
| `pytest -q tests/test_connector_lifecycle.py tests/test_all_connectors_and_nodes_operational.py tests/test_contracts.py tests/test_database_and_data_integrity_audit.py` | 45 passed |
| `pytest -q tests/test_startup_lifecycle_and_migration.py tests/test_backend_and_apis_audit.py` | 23 passed |
| `python scripts/check_schema_parity.py` | OK — 71 tables match |
| `alembic upgrade head` → `downgrade -1` → `upgrade head` (scratch DB) | Passed |
| `ruff check app` | All checks passed |
| `pyright` | 0 errors |
| `python -m app.scripts.validate_connector_releases` | OK |
| `python scripts/check_version_consistency.py` / `check_architecture.py` | Passed |
| Frontend `npx vitest run` | 90 files / 690 tests passed |
| Frontend `npm run lint`, `npx tsc --noEmit`, `npm run build` (bundle budget) | Passed |
| Playwright `tests/e2e/connector-versioning.spec.ts` | Passed after completion changes (real browser: update badge, release notes, confirmation, async progress, pin preservation, rollback) |

The unfiltered 232-file backend suite is very large (observed ~1% progress
after several minutes in this environment); the relevant subsystems above were
executed instead. No claim of a fully exhausted unfiltered suite is made.
