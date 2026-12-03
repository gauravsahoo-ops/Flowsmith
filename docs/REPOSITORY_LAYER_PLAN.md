# Repository Layer Remediation Plan

**Status:** Proposed, not implemented  
**Context:** Phase 1 found that Flowsmith currently has no repository abstraction. FastAPI routers, services, and the execution engine use SQLAlchemy 2.0 `Session` objects directly. There are 51 tables and roughly 290 route decorators.

## Why this is not a mechanical refactor

Adding a repository package for every table would add indirection without improving correctness. The real problems to solve are:

- duplicate query/permission logic across routers;
- transaction boundaries that are implicit and inconsistent;
- difficulty testing persistence behavior without a full API/DB setup;
- cross-tenant query conditions being repeated at call sites;
- no single place to enforce soft-delete/tenant filters.

A safe migration must happen in vertical slices, with the existing behavior preserved by contract tests.

## Target architecture

```
FastAPI router
  -> application service (transaction boundary, authorization)
      -> repository interface (domain-specific)
          -> SQLAlchemy implementation
              -> Session
```

Rules:

1. Repositories own queries and persistence for one aggregate, not one table.
2. Repositories never commit or roll back; the service owns the transaction.
3. Repositories accept an explicit `Session` or unit-of-work.
4. Tenant/workspace filters are mandatory parameters, not optional call-site conventions.
5. No router imports a repository implementation directly; it depends on the interface.
6. Existing raw-SQL/model access remains until a slice is migrated and covered.

## Proposed slices (ordered by risk/value)

### Slice 1 - Executions and jobs

Repositories:

- `ExecutionRepository`: create, get-for-user, list/filter, status update, trace/result update, node output, search.
- `JobRepository`: enqueue, claim, heartbeat, complete/fail/retry, stale sweep.

Why first: high query volume, many duplicated filters, telemetry joins, and the queue worker already needs a clean persistence seam. This also makes the DB/Redis queue implementations easier to test.

### Slice 2 - Workflows, versions, and shares

Repositories:

- `WorkflowRepository`: CRUD, activation, soft-delete, tenant-scoped lookup.
- `WorkflowVersionRepository`: append/list/get/rollback snapshots.
- `WorkflowShareRepository`: share permissions.

Why: workflow access control and version history are core business flows and have repeated permission joins.

### Slice 3 - Credentials and recovery

Repositories:

- `CredentialRepository`: create/update/list/delete, type/provider filters, encryption metadata.
- `CredentialRecoveryRepository`: recovery jobs, audit events, auth state.

Why: security-sensitive; centralizing access reduces the chance of a missing tenant filter.

### Slice 4 - Identity and tenancy

Repositories:

- `UserRepository`, `OrganizationRepository`, `WorkspaceRepository`, membership repositories.
- `AuthSessionRepository`, `ApiKeyRepository`, MFA/WebAuthn repositories.

Why: authorization queries are spread across access helpers and routers; a repository makes tenancy rules testable.

### Slice 5 - Data tables, files, RAG, templates

Repositories:

- `DataTableRepository` (table/column/row aggregate).
- `FileRepository` and object-store adapter boundary.
- `RagCollectionRepository`, `TemplateRepository`, `WorkflowTestRepository`.

Why: lower risk, but valuable for reducing ad-hoc JSON/row handling.

## Migration protocol

For each slice:

1. Write characterization tests against the current router/service behavior.
2. Add the repository interface and SQLAlchemy implementation.
3. Add a unit-of-work boundary in the service.
4. Migrate one route group.
5. Run the existing API/engine suite plus new repository tests.
6. Remove the old query code only after no call sites remain.
7. Add a static check that routers do not import `Session` query helpers directly (where practical).

No schema changes are required for this refactor.

## Acceptance criteria

- No behavior changes in API responses, permissions, execution traces, or audit events.
- Repository tests run without FastAPI.
- Tenant isolation is asserted for every aggregate.
- Transaction boundaries are explicit in services.
- Full backend suite remains green.
- The migration is incremental; a partially migrated codebase remains shippable.

## Non-goals

- Rewriting the execution engine.
- Replacing SQLAlchemy with another ORM.
- Collapsing the DB and Redis queue backends into one implementation.
- Changing API routes or workflow JSON formats.
