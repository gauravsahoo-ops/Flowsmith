# Platform Stabilization — 2026-11-18

This pass covered the locally runnable platform: login, workflows, nodes,
connectors, executions, queue, security, and the live HubSpot chain.

## Verified green

| Area | Result |
|---|---|
| Frontend production build | PASS (`vite build`) |
| Frontend lint | PASS (`oxlint`) |
| Backend auth / MFA / password / security | 78 passed |
| Backend queue / reliability / repositories / services / DR | 175 passed, 1 skipped |
| Backend node suite | 243 passed |
| Backend API — workflows, credentials, executions, trace | 65 passed |
| HubSpot connector / pagination / sync workflow | 33 passed |
| Live HubSpot CRUD, associations, cleanup | PASS |
| Live HubSpot child workflow | PASS |
| Containers | app, worker, Postgres, Redis healthy |
| `/api/health`, `/api/readyz` | ok / ready |

### Playwright

The host-backend run was **59 passed / 7 failed**. All 7 failures were fixed
and re-run individually:

- AI Architecture & MCP tab — 3/3 passed
- Full-chain live execution — passed
- Salesforce all-ops (Opportunity Get/Delete, Case Create) — 21/21 passed
- Salesforce search/update/create — 3/3 passed
- Login-page system audit — passed

## Fixes in this pass

1. **Provider webhook reaper shutdown**  
   Container restart no longer raises “Task attached to a different loop.”

2. **HubSpot unresolved expressions**  
   A missing `company_properties` now returns an actionable message instead of
   a bare Pydantic `dict_type` error.

3. **E2E reliability**
   - Login-mode email field is `type="text"`; selector fixed.
   - AI tabs use `role="tab"`.
   - Full-chain asserts the execution record, not virtualized canvas nodes.
   - Salesforce tests reuse one token and start from isolated workflows.
   - Duplicate-named test credentials no longer break the picker.
   - Raw-trace assertions use the execution trace API.
   - Screenshots write under `test-results/`.

4. **Earlier fixes retained**
   - HubSpot private token wins over a stale OAuth flag.
   - Saving a private token clears `oauth` / `refresh_token`.
   - HubSpot OAuth app config can live encrypted in PostgreSQL.
   - HubSpot numeric ID coercion.
   - SQLite queue naive-datetime fix.

## Outbox relay

`docker-compose.yml` now defaults `OUTBOX_RELAY_ENABLED=true` for app and
worker. The container’s internal readiness probe reports:

```json
"outbox_relay": "ok"
```

Use `http://localhost:8000` (IPv6/dual-stack) for the current container. A
stale IPv4-only development process may still answer on `127.0.0.1:8000`;
it does not affect `localhost` or the deployed server.

## Server: remaining HubSpot workflow step

The server’s OAuth credential error is gone. The remaining server error is the
old child workflow being run without `company_properties` (or an old parent).

On the server, use the two scripts:

```bash
# 1. Convert the existing HubSpot credential to the static token
docker cp scripts/fix_server_hubspot_static_credential.py mat-app:/tmp/fix_hubspot.py
docker exec -e HUBSPOT_STATIC_TOKEN='pat-...' mat-app python /tmp/fix_hubspot.py --apply

# 2. Install the current parent + child workflows and bind credentials
docker cp scripts/install_server_salesforce_hubspot_workflows.py mat-app:/tmp/install.py
docker cp docs/examples/salesforce_to_hubspot_contact_sync.json mat-app:/tmp/parent.json
docker cp docs/examples/salesforce_hubspot_contact_upsert.json mat-app:/tmp/child.json
docker exec mat-app python /tmp/install.py \
  --parent /tmp/parent.json --child /tmp/child.json --apply
```

Then run the **parent** workflow, not the child on its own.

The installer is idempotent, prints no secrets, and supports `--user-id`,
`--salesforce-credential-id`, and `--hubspot-credential-id` overrides.

## Not applicable / limits

- **Custom HubSpot objects**: the portal has 0, so custom-object read is
  SKIPPED. The workflow does not use them.
- **OAuth refresh**: production uses the private-app token; OAuth refresh is
  unit-tested, not live-exercised.
- **Full 3,115-test backend suite**: the local machine is memory-constrained;
  the critical suites above are green. Run the full suite in CI for exhaustive
  coverage.
