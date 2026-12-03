# Flowsmith Deployment and CD Pipeline

**Status:** Phase 3 design + partial automation  
**Applies to:** `.github/workflows/ci.yml`,
`.github/workflows/ci-postgres.yml`, `.github/workflows/loadtest.yml`,
`.github/workflows/deploy.yml`, `deploy/helm/flowsmith`, and
`Dockerfile`  
**Related:** [Phase 3 target architecture](PHASE_3_TARGET_ARCHITECTURE.md),
[deployment guide](DEPLOYMENT.md), [Helm chart README](../deploy/helm/flowsmith/README.md),
[production readiness](PRODUCTION_READINESS.md)

---

## 1. Purpose and scope

This document defines how Flowsmith moves a change from pull request to
staging and production:

- the four pipeline stages (pull request, main, nightly, release),
- required gates and which ones currently block a merge or deploy,
- the expand/contract database migration policy,
- image immutability, SBOM, scanning, and signing,
- staging and production environment contracts and approvals,
- canary and rollback behavior, including what is still a documented
  placeholder.

It does **not** provision Kubernetes clusters, DNS, TLS, PostgreSQL, Redis, or
GitHub environment protection rules. Those are operator responsibilities and
are described in [DEPLOYMENT.md](DEPLOYMENT.md).

### 1.1 Design rules

1. **Build once, promote the digest.** The same image built from one commit is
   deployed to staging and production. Production never rebuilds a different
   artifact from the same tag.
2. **Immutable tags.** Every build publishes `sha-<full 40-character commit
   SHA>`. Release tags such as `v1.6.0` are convenience aliases; the deploy
   workflow deploys the SHA tag and records the digest.
3. **No long-lived cloud keys in the workflow.** Registry authentication uses
   `GITHUB_TOKEN`; image signing uses GitHub OIDC keyless signing. Cluster
   credentials are environment secrets, never repository-wide secrets.
4. **Production is a protected environment.** The `production` job cannot run
   until GitHub environment protection (required reviewers and, preferably, a
   wait timer and tag policy) approves it.
5. **Migrations are forward-compatible.** Application rollback must not require
   a schema rollback during the same incident.
6. **Unverified deployments are not called successful.** If staging is not
   configured, production is skipped. If a smoke check fails, the release is
   rolled back or the job fails; the workflow never prints a success message
   for work it did not perform.

---

## 2. Pipeline topology

```mermaid
flowchart LR
    PR[Pull request] --> G1[Lint + typecheck]
    G1 --> G2[Unit + contract + coverage]
    G2 --> G3[SAST + secret + dependency audit]
    G3 --> G4[Migration up/down + schema parity]
    G4 --> G5[Frontend build + E2E smoke + Helm validation]
    G5 --> RV[Review + required checks]
    RV --> MAIN[Merge to main]
    MAIN --> CI[Full CI + nightly suites]
    TAG[Release tag v* or manual dispatch] --> BUILD[Build once + immutable SHA tag]
    BUILD --> SCAN[Trivy + SBOM]
    SCAN --> SIGN[cosign keyless sign]
    SIGN --> STG[Deploy staging]
    STG --> SMOKE[Health, readiness, smoke]
    SMOKE --> APPROVE{Protected production environment approval}
    APPROVE --> CANARY[Canary placeholder / analysis]
    CANARY --> PROD[Helm production rollout]
    PROD --> OBS[Observe SLOs]
    OBS -->|breach| RB[Automatic or manual rollback]
```

The deployment path is intentionally release-driven: a merge to `main` runs
CI, but it does not deploy production. Staging and production deployments are
started by a `v*.*.*` tag push or an explicit `workflow_dispatch`.

---

## 3. Stage 1 - Pull request

### 3.1 Trigger

Every pull request to `main` runs the required checks in
[`ci.yml`](../.github/workflows/ci.yml) and
[`ci-postgres.yml`](../.github/workflows/ci-postgres.yml). A PR is mergeable
only when every blocking check is green and at least one code owner has
reviewed it.

### 3.2 Required gates

| Gate | Command / tooling | Blocking | Current automation |
|---|---|:---:|---|
| Version consistency | `python scripts/check_version_consistency.py` | Yes | `ci.yml` backend job |
| Backend lint | `ruff check app` | Yes | `ci.yml` backend job |
| Backend typecheck | `pyright` | Yes | `ci.yml`, `ci-postgres.yml` |
| Backend unit/contract tests | `pytest -q -m "not timing"`, Phase 3 contract tests, `pytest -q -m timing` | Yes | `ci.yml`; full suite also in `ci-postgres.yml` |
| Backend coverage ratchet | `pytest --cov=app --cov-fail-under=14` | Yes | `ci.yml`; floor is 14% today and must never decrease |
| Frontend lint | `npm run lint` (`oxlint`) | Yes | `ci.yml` frontend job |
| Frontend tests | `npx vitest run --coverage` | Yes | `ci.yml` |
| Frontend production build | `npm run build` | Yes | `ci.yml` |
| E2E smoke | `npx playwright test` | Yes | `ci.yml` e2e job |
| Helm lint and render | `helm lint`, `helm template`, `kubeconform` | Yes | `ci.yml` helm job |
| Container smoke | build image, start container, `/api/health`, `/api/readyz`, `backend/scripts/ci_smoke.py` | Yes | `ci.yml` docker job |
| Dependency audit | `pip-audit`, `npm audit --audit-level=high` | Yes | `ci.yml` |
| SAST | `bandit` (or equivalent) | Yes (new policy) | **Not yet wired**; add before Phase 3 exit |
| Secret scan | `gitleaks`/`detect-secrets`/equivalent | Yes (new policy) | **Not yet wired**; add before Phase 3 exit |
| Migration up/down | `alembic upgrade head`, `alembic downgrade -1`, `upgrade head` on an empty database | Yes | Upgrade is exercised in e2e; downgrade is **not yet automated** |
| Schema parity | `python scripts/check_schema_parity.py` | Yes | `ci.yml` backend job |
| Architecture rules | `python scripts/check_architecture.py` | Yes | `ci.yml` backend job |
| OpenAPI breaking-change diff | OpenAPI diff tool | Yes (new policy) | **Not yet wired** |
| Container scan | Trivy, HIGH/CRITICAL | Yes for deployment | `deploy.yml` build job |
| SBOM and license report | Syft CycloneDX/SPDX | Report | `deploy.yml` build job; license policy not enforced yet |

Notes:

- The coverage floor is currently **14%** because that is the measured backend
  baseline. The ratchet rule is: a PR may not lower the floor; raise it when
  coverage improves. New Phase 3 modules should carry focused contract tests
  rather than relying on the global percentage.
- The Phase 3 contract suite is
  `tests/test_phase3_foundation.py`, `tests/test_approvals.py`,
  `tests/test_mcp_registry.py`, `tests/test_mcp_discovery.py`,
  `tests/test_outbox.py`, and `tests/test_architecture_boundaries.py`.
- Missing gates in the table above are tracked work, not implied coverage. They
  must be added to CI before they are described as enforced.
- Container scanning and SBOM generation are **release gates** in `deploy.yml`;
  the PR `docker` job builds and smoke-tests the image but does not scan it.

### 3.3 Review requirements

- At least one approval for ordinary changes.
- Two approvals for authentication, authorization, credential handling,
  migration, or deployment workflow changes.
- No self-approval of a production deployment.
- Security-sensitive changes require the `security` reviewer group.

### 3.4 Outbox relay production enablement

- `docker-compose.staging.yml` defaults `OUTBOX_RELAY_ENABLED=true` for both
  the app and worker services. Production deployments must set the same value
  explicitly in the environment contract.
- `/api/readyz` now reports `checks.outbox_relay`:
  - `disabled` when the relay is not configured;
  - `ok` when enabled and the relay task is running;
  - `not_running` (HTTP 503) when enabled but the relay task is absent or
    stopped.
- The relay uses `SELECT ... FOR UPDATE SKIP LOCKED` and retries pending rows
  on the next interval, so startup ordering and worker restarts are safe.
- Alert on outbox row age/backlog when the relay is enabled. The target metric
  is `flowsmith_outbox_pending` and the target SLO is in
  [OBSERVABILITY.md](OBSERVABILITY.md).

### 3.5 MCP stdio sandbox deployment

MCP stdio servers must use the Docker sandbox in production. The operator
contract, Docker-daemon topology, image-digest policy, workspace mounts, orphan
reaper, and preflight command are in
[MCP_SANDBOX_DEPLOYMENT.md](MCP_SANDBOX_DEPLOYMENT.md).

Run `python scripts/check_mcp_sandbox_deployment.py` before enabling stdio MCP
servers in any environment. It exits non-zero when production is configured
for unsandboxed subprocess mode or when the Docker daemon/image contract is
incomplete.

---

## 4. Stage 2 - Main

On merge to `main`:

1. The full CI matrix runs again on the merge commit.
2. A container image is built and smoke-tested.
3. The main branch is expected to remain releasable, but it is **not**
   automatically deployed to production.
4. A release tag or manual dispatch starts the deployment pipeline in
   [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml).

The main-branch contract is: every commit on `main` must be able to build the
image, run migrations on an empty database, and pass the fast and contract test
suites. If it cannot, the release is blocked.

---

## 5. Stage 3 - Nightly

The nightly job currently runs
[`loadtest.yml`](../.github/workflows/loadtest.yml) at **03:00 UTC**:

- 100 workflow runs at concurrency 10,
- p95 latency at or below 8,000 ms,
- error rate at or below 1%.

Target nightly coverage (Phase 3 workstream 6):

| Job | Purpose | Failure handling |
|---|---|---|
| Live vendor acceptance | `pytest -m live` against sandbox tenants | Open P2 issue; block next release if the failing vendor is in the release scope |
| MCP contract tests | HTTP/SSE transports, allowlist, schema drift | Block release; treat schema drift as a security review item |
| Migration round-trip | Upgrade/downgrade/upgrade on a production-like snapshot | Block release |
| DR drill | Backup, restore, `/api/readyz` verification | Block release until restored |
| Dependency and image scan | Re-scan the released digest and base image | Security review; rebuild if a fix is available |
| Soak/load | Longer run than the current 100-run acceptance | Capacity review |

Nightly failures create a tracked issue and notify the on-call owner. A red
nightly does not silently roll back production; it blocks the next promotion.

---

## 6. Stage 4 - Release and production

### 6.1 Triggers

`.github/workflows/deploy.yml` runs on:

- a tag push matching `v*.*.*`, or
- `workflow_dispatch`, using the branch or tag selected in the GitHub
  "Use workflow from" control (the workflow builds that ref; there is no
  separate ref input), with:
  - `rollback_revision` - rollback-only mode; leave empty for a normal deploy.

A normal release always runs `build -> staging -> production`. A rollback
dispatch with `rollback_revision` set skips build/staging/production and runs
only the protected `rollback` job.

Release tags are immutable. The tag should be `v<MAJOR>.<MINOR>.<PATCH>` and
must match `VERSION`; the build fails when the tag, Dockerfile label, Helm
`appVersion`, frontend package metadata, or health payload drift apart. Never
move or reuse a published tag; cut a new patch release instead.

A manual production deploy must be dispatched from the release tag (select the
tag in the workflow's "Use workflow from" control). The production job also has
a `v*` tag guard, and the environment policy provides a second check.
Dispatching from `main` still builds and deploys staging, then skips
production.

### 6.2 Build job

The build job:

1. Checks out the triggering ref with full history.
2. Runs `scripts/check_version_consistency.py` against `VERSION`.
3. On a `v*` tag ref, verifies the tag matches `VERSION`.
4. Lints the Helm chart with the chart CI values.
5. Resolves the immutable tag `sha-<full SHA>` and, for a tag ref, the
   human-readable release tag as an additional alias.
6. Pushes to GHCR (`ghcr.io/<owner>/<repo>`).
7. Pulls the published digest to prove the push is readable.
8. Runs Trivy and blocks HIGH/CRITICAL findings (`ignore-unfixed` is enabled).
   Accepted risk exceptions belong in a reviewed policy file; changing the
   blocking threshold requires a security review.
9. Generates CycloneDX and SPDX SBOMs with Syft and uploads them as a
   90-day artifact.
10. Signs the image **digest** with cosign keyless. If OIDC signing is
    unavailable, the step warns and the production verification step blocks the
    release unless `REQUIRE_IMAGE_SIGNATURE=false` is explicitly set.

### 6.3 Staging job

The staging job:

1. Requires the `staging` environment secrets.
2. Writes the kubeconfig and Helm values from environment secrets to
   permission-restricted temporary files.
3. Runs `helm upgrade --install ... --atomic --wait --timeout 15m`. The chart's
   pre-install/pre-upgrade Job runs `python -m app.scripts.migrate`.
4. Waits for every deployment selected by
   `app.kubernetes.io/instance=<release>` to roll out.
5. Runs `/api/health` and `/api/readyz` against `STAGING_URL`, or through a
   local port-forward when no URL is configured.
6. Rolls back with `helm rollback <release> 0` if smoke fails after Helm
   reported success.

If `KUBE_CONFIG_STAGING` or `STAGING_VALUES` is missing, the job emits a notice
and skips. It does **not** claim a staging deployment occurred. Production is
then skipped because it requires `needs.staging.outputs.deployed == 'true'`.

### 6.4 Production job

The production job:

1. Declares `environment: production` and only runs for a `v*` tag ref. GitHub
   must be configured with required reviewers; approval happens before any step
   runs.
2. Requires `KUBE_CONFIG_PRODUCTION` and `PRODUCTION_VALUES`; it fails clearly
   if either is missing.
3. Resolves the immutable SHA tag and verifies it still points at the digest
   that was scanned and signed.
4. Verifies the cosign signature against the workflow identity and the GitHub
   OIDC issuer (unless `REQUIRE_IMAGE_SIGNATURE=false`).
5. Optionally validates a separately managed canary endpoint
   (`CANARY_ENABLED=true`, `CANARY_URL=...`). This is an observation hook, not
   a traffic-splitting implementation; see section 8.
6. Runs `helm upgrade --install ... --atomic --wait --timeout 20m`.
7. Waits for deployments and runs production health/readiness smoke checks.
8. Rolls back with `helm rollback <release> 0` if smoke fails after Helm
   reported success.

### 6.5 Production environment protection

Configure these in **Settings -> Environments -> production**:

| Control | Required setting |
|---|---|
| Required reviewers | At least one team or user; two recommended for regulated deployments |
| Prevent self-review | Enabled |
| Wait timer | 5-10 minutes, enough to abort a bad release |
| Deployment branches and tags | Tags matching `v*` only; do not allow arbitrary branches |
| Admin bypass | Disabled |
| Environment secrets | `KUBE_CONFIG_PRODUCTION`, `PRODUCTION_VALUES` |
| Environment variables | `PRODUCTION_URL`, `PRODUCTION_NAMESPACE`, `PRODUCTION_RELEASE`, `REQUIRE_IMAGE_SIGNATURE`, `CANARY_ENABLED`, `CANARY_URL` |

The workflow cannot enforce reviewer identity or the tag policy by itself. If
environment protection is misconfigured, the production job is weaker than this
document claims.

### 6.6 Workflow permissions and concurrency

| Scope | Permission | Why |
|---|---|---|
| Workflow default | `contents: read` | Checkout only; no repository writes |
| Build job | `contents: read`, `packages: write`, `id-token: write` | Push to GHCR and sign with keyless OIDC; nothing else needs write access |
| Staging job | `contents: read` | Helm and kubectl use the environment kubeconfig secret |
| Production job | `contents: read`, `packages: read` | Resolve the digest and verify the cosign signature |
| Rollback job | `contents: read` | Helm rollback only |

The workflow has a single concurrency group, `flowsmith-deploy`, with
`cancel-in-progress: false`. A second deployment waits rather than interrupting
a production rollout. No secret values are stored in the workflow; all
credentials come from environment secrets or `GITHUB_TOKEN`.

---

## 7. Expand/contract migration policy

Flowsmith uses Alembic with a single head. The goal is that the previous
application image can run against the new schema during a rollback window.

### 7.1 Rules

1. **Expand first.** Add tables, nullable columns, defaults, and indexes in a
   backward-compatible migration. Do not drop or rename anything the running
   application still reads.
2. **Deploy compatible code.** New code writes both old and new shapes where
   necessary, or reads the old shape behind a feature flag.
3. **Backfill in batches.** Backfills are idempotent, resumable, and committed
   in bounded batches. They must not hold a long transaction or a table lock.
4. **Switch reads.** Move reads to the new shape only after the backfill is
   verified. Keep the old path for at least one release.
5. **Contract last.** Drop or rename old columns/tables in a later release,
   after a backup and a verified period with no readers. A contract migration
   is never shipped in the same release as the expand migration.
6. **No destructive DDL in a feature release.** `DROP`, `ALTER TYPE`, adding a
   `NOT NULL` column without a default, and large table rewrites require a
   dedicated migration plan and an explicit approval.
7. **Migrations run before app rollout.** The Helm chart runs them as a
   pre-install/pre-upgrade Job. Application containers keep
   `RUN_MIGRATIONS_ON_STARTUP=false` and never issue DDL.
8. **One head.** `alembic heads` must report exactly one head. Merge revisions
   are allowed only with a documented order.

### 7.2 Release timeline

| Release | Schema action | Application action | Rollback expectation |
|---|---|---|---|
| N | Expand: add new nullable columns/tables/indexes | Dual-write or feature flag off | Previous image runs on new schema |
| N+1 | Backfill new shape in batches | Read new shape behind a flag; keep old path | Previous image still runs |
| N+2 | Contract: drop old columns/tables | Remove old path | Rollback requires the N+2 image; schema is no longer N+1-compatible |

### 7.3 Required migration checks

On an empty database:

```bash
cd backend
alembic upgrade head
alembic downgrade -1
alembic upgrade head
alembic heads          # exactly one head
python scripts/check_schema_parity.py
```

On a production-like snapshot:

```bash
cd backend
alembic upgrade head
python scripts/check_schema_parity.py
python -m app.scripts.migrate --check-only
```

The current CI runs `alembic upgrade head` in the e2e job and schema parity in
the backend job. The downgrade/upgrade round-trip is a required gate that is
not yet automated; add it before relying on this policy as enforced.

### 7.4 Migration failure handling

1. Do not let the application start against a partially migrated schema.
   `/api/readyz` reports schema drift and returns 503.
2. Inspect the migration Job logs:
   `kubectl -n <namespace> logs job/<helm-fullname>-migrate` (for the default
   release name `flowsmith`, the Job is `flowsmith-migrate`).
3. If the migration is additive and safe to retry, fix forward with a new
   revision. Do not edit an already-applied migration in place.
4. If data corruption is possible, stop writes, take a backup, and escalate to
   the incident commander. A database restore is a last resort, not the normal
   rollback path.
5. Record the revision, image digest, and decision in the incident timeline.

---

## 8. Canary and progressive delivery

### 8.1 What the workflow does today

`deploy.yml` includes a **canary observation** step:

- It runs only when `CANARY_ENABLED=true`.
- If `CANARY_URL` is unset, it emits a notice and performs no canary analysis.
- If `CANARY_URL` is set, it polls `/api/health` and `/api/readyz` on that
  endpoint and aborts the stable rollout if the endpoint is unhealthy.

This is deliberately honest: the workflow does **not** shift traffic, create a
weighted service, or deploy a separate canary release. The Helm chart does not
include Argo Rollouts, Flagger, or a service-mesh traffic split.

### 8.2 Target canary policy

When progressive delivery is added, use this policy:

| Phase | Traffic | Duration | Promotion gate |
|---|---:|---|---|
| Canary | 10% | 15 minutes | 5xx < 1%, p95 < 2x baseline, run success > 99% |
| Ramp | 50% | 15 minutes | Same gates, no new error codes |
| Full | 100% | - | Stable for one observation window |

Canary scope should be by tenant/workspace, not by random request, so a bad
release cannot affect every tenant at once. Compare against the stable release
for:

- HTTP 5xx rate and p95 latency,
- run success rate excluding user errors,
- queue wait p95,
- tool/MCP error rate,
- approval backlog,
- worker restarts and lease expiry.

Abort immediately on any P1 security signal, a new error code with material
volume, or a 2x latency regression. A canary that cannot be measured is not a
canary; keep the placeholder notice rather than pretending.

### 8.3 Enabling real canary later

Choose one mechanism and document it before use:

- Argo Rollouts with an analysis template and a canary Service,
- Flagger with an ingress or service-mesh provider,
- an ingress controller with weighted backends,
- a service mesh with traffic splitting.

The deployment workflow must then deploy an immutable digest to the canary
workload, run analysis, promote or abort, and record the result. Until that
exists, `CANARY_URL` only observes an independently managed endpoint.

---

## 9. Rollback

### 9.1 Automatic rollback

| Trigger | Action |
|---|---|
| `helm upgrade --atomic` fails (migration Job, rollout, readiness) | Helm restores the previous release automatically |
| Staging smoke fails after Helm success | `helm rollback <release> 0` in the staging job |
| Production smoke fails after Helm success | `helm rollback <release> 0` in the production job |

The rollout is not considered successful until health/readiness checks pass.
A failed smoke check fails the job, which makes the release visible as failed
and prevents a later job from assuming success.

### 9.2 Manual rollback

Dispatch the workflow from the release tag with `rollback_revision` set to a
Helm revision number (`0` restores the previous revision). The `rollback` job
requires approval from the same protected `production` environment and the
`KUBE_CONFIG_PRODUCTION` secret. Dispatch from a `v*` tag so the environment's
tag policy permits the job.

Equivalent commands for an operator with cluster access:

```bash
helm history flowsmith --namespace flowsmith
helm rollback flowsmith 0 --namespace flowsmith --wait --timeout 20m
kubectl --namespace flowsmith rollout status deployment/flowsmith --timeout=240s
kubectl --namespace flowsmith rollout status deployment/flowsmith-worker --timeout=240s
curl -fsS https://flowsmith.example.com/api/health
curl -fsS https://flowsmith.example.com/api/readyz
```

### 9.3 Rollback decision matrix

| Symptom | First action | Schema action |
|---|---|---|
| Bad application image or config | Roll back the Helm release | None; schema is forward-compatible |
| Migration failed before app rollout | Fix forward with a new revision; Helm `--atomic` already restored the release | Inspect and repair the migration |
| Migration succeeded but app is wrong | Roll back the image | Do not downgrade unless the migration was explicitly reversible and approved |
| Data corruption | Stop writes, restore from backup, incident commander approval | Restore is a separate DR procedure |
| Security regression | Disable the feature flag, revoke credentials, roll back | Follow the security incident runbook |

Feature flags are the first rollback tool for behavior changes that do not
require a new image. `AGENT_TOOL_POLICY_ENABLED` is the existing example; the
orchestrator, agent runtime, MCP, and approval flags follow the same pattern.

### 9.4 Rollback verification

After a rollback:

1. `/api/health` returns 200.
2. `/api/readyz` returns 200 and the expected schema revision.
3. The staging/production smoke workflow passes.
4. Error rate and queue wait return to baseline.
5. No duplicate side effects were produced; check idempotency keys and the
   dead-letter queue.
6. The incident record includes the failed digest, rollback revision, and
   root-cause ticket.

---

## 10. Environment and secret contract

### 10.1 Staging

| Name | Type | Purpose |
|---|---|---|
| `KUBE_CONFIG_STAGING` | Environment secret | Base64-encoded kubeconfig for the staging cluster |
| `STAGING_VALUES` | Environment secret | Full Helm values YAML for staging, including chart secrets or `secrets.existingSecret`, database/Redis URLs, ingress, and `imagePullSecrets` |
| `STAGING_URL` | Environment variable | Public staging base URL used by the smoke check; optional if port-forward is acceptable |
| `STAGING_NAMESPACE` | Environment variable | Defaults to `flowsmith-staging` |
| `STAGING_RELEASE` | Environment variable | Defaults to `flowsmith` |

### 10.2 Production

| Name | Type | Purpose |
|---|---|---|
| `KUBE_CONFIG_PRODUCTION` | Environment secret | Base64-encoded kubeconfig for the production cluster |
| `PRODUCTION_VALUES` | Environment secret | Full production values YAML; secret material stays under `secrets.*`, `externalDatabase`, `externalRedis`, or an existing Secret, never under `config.*` |
| `PRODUCTION_URL` | Environment variable | Public production base URL for smoke checks |
| `PRODUCTION_NAMESPACE` | Environment variable | Defaults to `flowsmith` |
| `PRODUCTION_RELEASE` | Environment variable | Defaults to `flowsmith` |
| `REQUIRE_IMAGE_SIGNATURE` | Environment variable | Set to `false` only for a registry/GHES setup where keyless signing is unavailable; default behavior is to require it |
| `CANARY_ENABLED` | Environment variable | Enables the canary observation step |
| `CANARY_URL` | Environment variable | Health endpoint of a separately managed canary workload |

### 10.3 Values requirements

`STAGING_VALUES` and `PRODUCTION_VALUES` must satisfy the chart contract:

- `secrets.create=true` with `secrets.jwtSecret` and
  `secrets.credentialsEncryptionKey`, **or**
  `secrets.create=false` with `secrets.existingSecret`.
- `postgresql.password` / `redis.password` when bundled data services are
  enabled, or `externalDatabase.url` / `externalRedis.url` when disabled.
- `config.publicUrl`, explicit `config.corsOrigins`, and ingress/TLS settings.
- `imagePullSecrets` for GHCR if the package is private.
- `app.replicaCount`, `worker.replicaCount`, resources, PDB, and HPA as
  appropriate for the environment.

Do not store secret values in repository variables, workflow files, or
committed values files. The chart README documents the full values reference:
[deploy/helm/flowsmith/README.md](../deploy/helm/flowsmith/README.md).

### 10.4 GHCR pull access

The cluster needs read access to the GHCR package. Create a pull secret in the
target namespace (or use an existing secret) and reference it through
`imagePullSecrets` in the environment values:

```bash
kubectl -n flowsmith create secret docker-registry ghcr-pull \
  --docker-server=ghcr.io \
  --docker-username=<service-account> \
  --docker-password=<read-only-package-token>
```

Use a dedicated read-only package token, not a developer PAT.

---

## 11. Release checklist

Before tagging a release:

- [ ] `VERSION` and all version markers pass
      `scripts/check_version_consistency.py`.
- [ ] CI is green on the merge commit, including contract, architecture,
      migration, and schema parity checks.
- [ ] Nightly is green or failures are triaged and out of scope.
- [ ] New migrations are expand-only, have a single Alembic head, and have a
      tested rollback/forward-fix plan.
- [ ] The chart renders with the target values:
      `helm template flowsmith deploy/helm/flowsmith -n <namespace> -f <values>`.
- [ ] The image digest is scanned and the SBOM is available as a workflow
      artifact.
- [ ] Signing succeeded, or `REQUIRE_IMAGE_SIGNATURE=false` is an approved
      exception.
- [ ] Staging was deployed from the same digest and passed smoke.
- [ ] The production environment has the required reviewers and tag policy.
- [ ] Dashboards and alerts are open during the rollout
      ([OBSERVABILITY.md](OBSERVABILITY.md)).
- [ ] Rollback revision and database backup are known.
- [ ] Release notes record the image digest, chart version, migration
      revisions, and feature flags changed.

After the rollout:

- [ ] `/api/health` and `/api/readyz` pass.
- [ ] Error rate, latency, queue wait, and run success are at baseline for one
      observation window.
- [ ] No new P1/P2 alerts.
- [ ] The deployment record includes the approver, digest, and outcome.

---

## 12. Known gaps

These are honest gaps in the current tree, not claims of coverage:

1. **SAST, secret scanning, and OpenAPI diff** are required policy but are not
   yet wired into `ci.yml`.
2. **Migration downgrade/upgrade round-trip** is not yet a CI gate. The e2e job
   upgrades to head and schema parity is checked, but a downgrade is not
   exercised automatically.
3. **Canary is an observation placeholder.** The workflow does not shift
   traffic. A progressive-delivery controller must be added for a real canary.
4. **Chart defaults are not production HA.** Bundled PostgreSQL and Redis are
   single-replica; use managed or operator-managed services for production.
5. **The chart has no built-in canary, backup, or observability stack.** It
   documents these as external dependencies.
6. **Keyless signing depends on GitHub OIDC.** GHES or restricted environments
   may need an approved key-based cosign setup.
7. **Environment protection is external configuration.** A misconfigured
   GitHub environment weakens the production gate.
8. **License policy is not enforced.** SBOMs are generated and retained, but
   license allow/deny review is manual.
9. **The image platform is fixed to `linux/amd64`.** Add a platform
   input/variable and multi-arch build before targeting arm64 nodes.

---

## 13. References

- [Phase 3 target architecture, section 10](PHASE_3_TARGET_ARCHITECTURE.md#10-cicd-workflow)
- [Deployment guide](DEPLOYMENT.md)
- [Helm chart README](../deploy/helm/flowsmith/README.md)
- [CI workflow](../.github/workflows/ci.yml)
- [Deployment workflow](../.github/workflows/deploy.yml)
- [Nightly load acceptance](../.github/workflows/loadtest.yml)
- [Observability architecture](OBSERVABILITY.md)
- [Production readiness](PRODUCTION_READINESS.md)
- [Security guide](SECURITY_GUIDE.md)
- [ADR-002: Postgres is the system of record](adr/ADR-002-postgres-system-of-record.md)
- [ADR-003: Transactional outbox](adr/ADR-003-transactional-outbox.md)
- [ADR-008: Repository layer](adr/ADR-008-repository-layer.md)
