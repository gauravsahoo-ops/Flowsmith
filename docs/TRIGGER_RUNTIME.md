# Native Trigger Runtime

**Status:** Phases 41-50 complete. The 94-key trigger audit is **88 external
native / 4 native trigger aliases / 0 unsupported / 2 deprecated**. The only
remaining catalog-only connector is one hidden internal test fixture.

## Why trigger aliases remain catalog-only

A native trigger is not a URL wrapper. It must provide at least one of:

- provider webhook receiver with signature/token verification
- webhook subscription registration and renewal
- polling cursor with overlap protection and deduplication
- broker/DB consumer with acknowledgement or offset commits
- event-stream reconnect and replay handling

Until that runtime exists, the alias stays catalog-only. Flowsmith does not
label a generic webhook as a vendor-native trigger.

## Trigger contract

Every native trigger implements:

```python
class NativeTrigger:
    provider: str
    trigger_key: str
    kind: str  # webhook | polling | stream | schedule

    def verify_request(raw_body, headers, config) -> bool: ...
    def register_subscription(config, credentials) -> dict | None: ...
    def unregister_subscription(config, credentials) -> None: ...
    def poll(cursor, credentials) -> PollResult: ...
    def normalize_event(payload) -> dict: ...
    def dedupe_key(event) -> str: ...
    def health_check(credentials) -> HealthResult: ...
```

The runtime owns:

- raw-body preservation before JSON parsing
- constant-time signature/token comparison
- timestamp/replay window
- tenant-scoped credentials and subscriptions
- event-id or payload deduplication
- one workflow execution per accepted event
- per-trigger health, errors, and rate-limit backoff

## Integration points

- `backend/app/api/webhooks.py` — public callback receiver, verification, challenge handshake
- `backend/app/triggers/registry.py` — active-workflow to webhook/schedule/polling row reconciliation
- `backend/app/models/webhook.py` — webhook, delivery, and polling state
- `backend/app/services/polling_triggers.py` — durable polling claim/lease loop
- `backend/app/triggers/native_providers.py` — signed webhook verifier catalog
- `backend/app/triggers/native_pollers.py` — provider polling request/cursor adapters
- `backend/app/triggers/native_streams.py` — broker/DB stream adapters

## Current implementation status

| Track | Implemented | Tests | Runtime status |
|---|---:|---:|---|
| Signed webhook SDK | 9 triggers | 25 passed | Wired into `/api/webhooks` |
| Remaining webhook presets | 34 verifier specs | 23 + integration passed | Wired into `/api/webhooks` |
| Secret-token triggers | 14 specs | 26 + integration passed | Wired into `/api/webhooks` |
| Secret-URL triggers | 8 specs | 53 + integration passed | Wired into `/api/webhooks` |
| Handshake/lifecycle triggers | 4 triggers | 50 + integration passed | Wired into `/api/webhooks` |
| Native polling | 13 pollers | 43 + 34 + 20 + 14 + integration passed | Wired into polling daemon |
| Broker/stream adapters | 6 adapters | 41 + integration passed | Wired into stream daemon |

**Final trigger audit:** 88 external native / 4 native trigger aliases / 0
unsupported / 2 deprecated = 94.

The only remaining catalog-only connector is the hidden internal test fixture.
The deprecated `flow`, `execute_command`, `form`, `flow_trigger`, and
`workflow_trigger` entries are hidden and are not counted as vendor
candidates or native triggers.

### Wave 1: signed webhook receivers

Meta/Facebook, WhatsApp, Telegram, HubSpot, Calendly, Twilio, Box, Airtable,
and the remaining provider-specific webhook presets with a documented stable
verification contract.

Definition of done:

- valid signed delivery accepted
- missing/invalid/replayed signature rejected
- challenge handshake where applicable
- event-id deduplication
- contract tests with official signing rules
- active-workflow webhook row created and delivery executes

### Wave 2: polling and subscription triggers

Gmail, Google Calendar, Outlook, IMAP, RSS, Google Drive/Sheets, OneDrive,
SharePoint, Teams, local file, and SSE.

Definition of done:

- OAuth refresh or provider credential exchange
- cursor persisted across polls
- overlap/lease protection
- deduplication and rate-limit backoff
- no duplicate workflow execution on replay

### Wave 3: broker and database listeners

PostgreSQL `LISTEN/NOTIFY`, Redis pub/sub, RabbitMQ, MQTT, Kafka, and AMQP.

Definition of done:

- durable consumer identity
- acknowledgement/offset commit
- reconnect and dead-letter behavior
- tenant-scoped queue/topic configuration
- no event loss on worker restart

## Explicit non-goals

These are not converted by relabeling:

- `flow` — upstream service retired
- `execute_command` — arbitrary shell execution is an RCE surface
- `form` — UI pause/resume surface, not a connector
- `e2e_test` — internal fixture

## Catalog impact

When a trigger passes the definition of done, its catalog entry moves from
`catalog_only` to `native_trigger` and the trigger alias count decreases. The
connector action counts do not change.
