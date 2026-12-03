# Architecture Decision Records

Architecture Decision Records (ADRs) capture decisions that constrain the
Phase 3 target architecture. An accepted ADR is immutable: supersede it with a
new record instead of rewriting history.

## Index

| ADR | Decision | Status |
|---|---|---|
| [ADR-001](ADR-001-modular-monolith.md) | Modular monolith with an extractable execution plane | Accepted |
| [ADR-002](ADR-002-postgres-system-of-record.md) | Postgres is the system of record; Redis is transport/cache | Accepted |
| [ADR-003](ADR-003-transactional-outbox.md) | Transactional outbox with at-least-once events | Accepted |
| [ADR-004](ADR-004-tool-gateway.md) | Tool Gateway is the only side-effect path | Accepted |
| [ADR-005](ADR-005-durable-approvals.md) | Approvals are first-class durable entities | Accepted |
| [ADR-006](ADR-006-untrusted-mcp.md) | MCP servers are untrusted by default | Accepted |
| [ADR-007](ADR-007-secrets.md) | No raw secrets in agent context | Accepted |
| [ADR-008](ADR-008-repository-layer.md) | Repository layer per aggregate | Accepted |
| [ADR-009](ADR-009-event-versioning.md) | Versioned event and command contracts | Accepted |
| [ADR-010](ADR-010-feature-flagged-migration.md) | Feature-flagged strangler migration | Accepted |

ADR-006 through ADR-010 are recorded. The source material is
[`docs/PHASE_3_TARGET_ARCHITECTURE.md`](../PHASE_3_TARGET_ARCHITECTURE.md),
sections 2, 9, 12, and 14.

## Format

Each record contains:

- **Status** - Proposed, Accepted, Superseded, or Deprecated.
- **Context** - the forces and constraints that require a decision.
- **Decision** - the rule the implementation must follow.
- **Consequences** - trade-offs, follow-up work, and what becomes harder.

Keep records to one page. Link code and tests that enforce the decision.

## Enforcement

The dependency direction in ADR-001 is checked by
[`scripts/check_architecture.py`](../../scripts/check_architecture.py) and
[`backend/tests/test_architecture_boundaries.py`](../../backend/tests/test_architecture_boundaries.py).
CI runs both as required gates.

## Adding a record

1. Copy the section structure of an existing ADR.
2. Use the next number; never reuse a retired number.
3. State the decision as a rule, not as an option list.
4. Record the operational and testing consequences.
5. Add the record to the index above.
