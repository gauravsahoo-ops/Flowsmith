# Flowsmith Project Status - 2026-11-23

**To:** Project Sponsor, Client Stakeholders, Engineering Leadership, Security, QA, and Operations  
**From:** Flowsmith Engineering - Platform, Security, and Reliability  
**Date:** 2026-11-27 (updated)  
**Subject:** AI credential-only, semantic Knowledge, tenant isolation, key rotation, DR, load/soak, and automated accessibility green; external certification, manual screen-reader, production Vault, and commercial gates remain  
**Classification:** Internal / client-shareable after review - no credential or secret material included

---

## 1. Executive summary

The security and deployment blockers identified in the 2026-11-17 status are
closed on the current tree. Flowsmith now uses a browser-bound SSO exchange
instead of a URL-fragment JWT, pins validated outbound IPs against DNS
rebinding, rejects unknown SSH host keys unconditionally, passes a clean
production-mode configuration check, and boots a production-mode staging stack
with migrations at head.

The product is **not yet release-certified**. The engineering evidence is now
green: full backend fast/timing passes, 66/66 browser E2E, backup/restore and
credential recovery, and live Prometheus/Grafana validation. Remaining work is
external or operational: live vendor acceptance, accessibility review,
production Vault hardening and commercial sign-off; Helm in-cluster
acceptance and Vault Agent file injection are now green.

The 2026-11-27 pass added credential-only AI (the zero-LLM provider is gone),
real semantic Knowledge with offline-preloaded embeddings, full key-rotation
coverage, a 2.8 GB production-size restore drill, a 10-minute paced soak, and
automated WCAG AA checks. The remaining items are documented in
[`RELEASE_GAP_REGISTER_2026-11-27.md`](RELEASE_GAP_REGISTER_2026-11-27.md).

This document supersedes the [2026-11-17 status](PROJECT_STATUS_2026-11-17.md).
The gate-by-gate register remains [LAUNCH_READINESS_CHECKLIST.md](LAUNCH_READINESS_CHECKLIST.md).
Reproducible commands and results are in [RELEASE_EVIDENCE_2026-11-23.md](RELEASE_EVIDENCE_2026-11-23.md).

### Direct answers

**Are the previously open security blockers fixed?**

Yes, on the current tree:

- SSO and SAML callbacks issue a short-lived, single-use exchange code bound to
  an HttpOnly cookie. The session JWT is never placed in a URL.
- `SafeHTTPClient` resolves once, validates every resolved address, and connects
  to the validated IP, closing the DNS-rebinding TOCTOU window.
- SSH host keys are verified strictly. Unknown keys are rejected; the legacy
  `allow_unknown_host_keys` opt-in is ignored.
- Production configuration validation rejects default secrets and SSRF-bypass
  environment values.

**Is the product release-ready today?**

Not yet. The security and deployment blockers are closed, but the release
decision still requires the evidence gates in section 4. A green build alone is
not a production certification.

**What is externally blocked?**

- Live Salesforce acceptance is **10/10 PASS**; the org storage was freed by
  deleting and purging 2,893 `products__c` test records.
  **Update 2026-12-02:** after reconnecting with the write scope, the full
  Salesforce harness passed 10/10, read-only certification passed 6/6, and the
  write round-trip passed 7/7 (create -> update -> re-read -> delete -> verify).
  Test Connection no longer rotates the access or refresh token. See the current
  [`CONNECTOR_CREDENTIAL_TEST_REPORT_2026-12-01.md`](CONNECTOR_CREDENTIAL_TEST_REPORT_2026-12-01.md).
- Live HubSpot acceptance is **10/10 PASS** full-stack; the test contact,
  custom records, and disposable schema were removed from the portal. HubSpot
  OAuth contact sync is verified; Salesforce OAuth is covered by the 10/10 run.
- Independent penetration testing and a WCAG 2.2 AA audit have not been
  performed.
- HubSpot portal token deactivation/rotation (B5) remains: the app credential
  reconnected successfully, but it still uses the shared certification token
  (same hash) and that key is still active.
- Commercial terms, support targets, DPA/privacy review, client sign-off, and
  the client demo meeting remain open.

---

## 2. Closed since the 2026-11-17 status

| Area | Change | Evidence |
|---|---|---|
| SSO/SAML | Browser-bound exchange code; no JWT in URL; replay and cookie-binding tests | `backend/tests/test_sso.py`, `backend/tests/test_saml.py` |
| Outbound HTTP | DNS resolve-and-pin transport; all resolved addresses validated | `backend/app/security/safe_http_client.py`, `test_safe_http_client_hardening.py` |
| SSH | Strict host-key verification; unknown-key opt-in ignored | `backend/app/providers/ssh.py`, `test_nodes/test_ssh.py` |
| Dependencies | OpenTelemetry, soupsieve, tornado upgraded; audits clean | `requirements-lock.txt`, `pip-audit`, `npm audit` |
| Production config | Clean production environment passes validation; local E2E SSRF allowlist correctly rejected | `app/config.py` validation run |
| Staging boot | Production-mode Compose stack built from current source; app/worker healthy; readiness green | `rc-app`/`rc-worker`, `127.0.0.1:18000/api/readyz` |
| Migration rollback | `e7f8a9b0c1d2` downgraded to `c3d4e5f6a7b8` and upgraded back to head | staging migration run; readiness green after restart |
| Backup/restore | Full dump/restore/damage/repair drill and credential-decryption check passed | `docs/RELEASE_EVIDENCE_2026-11-23.md` |
| Monitoring auth and alerts | `METRICS_TOKEN` scraper token, queue gauges, 5 Prometheus rules, 7-panel Grafana dashboard | `deploy/alerts.yml`, `promtool check rules` |
| Code-node sandbox | Child memory budget measures VmRSS; `MemoryError` maps to `CODE_MEMORY_LIMIT`; no user code echoed to stdout | `tests/test_code_node_audit.py` |
| Frontend | Unit tests, lint, and production build pass | 535 tests / 61 files; oxlint clean; build passed |
| Static analysis | Pyright and Ruff clean | Pyright 0 errors; Ruff pass |
| Secret scanning | Pre-commit gitleaks hook and narrow fixture allowlist added | `.pre-commit-config.yaml`, `.gitleaks.toml` |

---

## 3. Current verification evidence

| Check | Result | Date |
|---|---|---|
| Frontend unit tests | 535 passed / 61 files | 2026-11-23 |
| Frontend lint and build | Passed | 2026-11-23 |
| Backend lint and type check | Ruff pass; Pyright 0 errors | 2026-11-23 |
| Focused security suites | 60 passed (`test_sso`, `test_saml`, safe-HTTP hardening, SSH) | 2026-11-23 |
| Dependency audits | `pip-audit` 0 vulnerabilities; `npm audit` 0 vulnerabilities | 2026-11-23 |
| Schema parity | 58 tables; Alembic head `d5e6f7a8b9c0` | 2026-11-26 |
| Version consistency / architecture checks | Passed | 2026-11-23 |
| Production config validation | Passed with a clean production environment | 2026-11-23 |
| Container build and dev readiness | Final image built 2026-11-24; `mat-app` healthy; `/api/readyz` ready; source probes 404; non-root UID 1000; no `.git`/tests/source maps | 2026-11-24 |
| Image vulnerability scan | 0 critical / 0 high on the final 2026-11-30 rescan. Playwright/pytest and the bundled Node runtime were removed from the production image; no Node binary remains; application dependency audits 0 | 2026-11-27 |
| Staging production-mode boot | App/worker healthy; Postgres, schema, Redis, outbox relay OK | 2026-11-23 |
| Migration downgrade/upgrade | One revision down, back to head; readiness green | 2026-11-23 |
| Helm in-cluster acceptance | k3d: migration complete, app/worker 1/1, PostgreSQL/Redis 1/1, health and readiness green | 2026-11-24 |
| Full backend fast pass | **4,090 passed, 11 skipped, 0 failed** in 16:06 on isolated disk-backed `final_test` + Redis DB 8 | 2026-11-23 |
| Backend timing pass | **246 passed, 0 failed** in 3:42 on isolated `timing_test` + Redis DB 9 | 2026-11-23 |
| Current Playwright E2E | **66 passed / 0 failed** full suite; changed surfaces rechecked 2026-11-24 (graph 2/2, accessibility 3/3, system audit 1/1) | 2026-11-23/24 |
| Backup/restore drill | Passed: dump 0.12s, restore 0.26s, damaged-target repair 0.30s, credential decrypt with the configured key; wrong key hard-fails | 2026-11-23 |
| Monitoring stack validation | **Passed**: Prometheus target up, 5 alert rules loaded, Grafana dashboard with 7 panels (revalidated 2026-11-24) | 2026-11-24 |

---

## 4. Remaining launch gates

The critical path is:

1. **Secret-manager path** - the app-side integration is closed with a Vault
   Agent file-injection demo; production Vault HA/TLS/workload identity remains
   an ops deployment.
2. **Accessibility** - run a WCAG 2.2 AA audit (axe-core, keyboard, contrast,
   screen-reader state announcements) and fix findings.
3. **Vendor evidence** - Salesforce and HubSpot live acceptance are both 10/10;
   Salesforce and HubSpot OAuth are verified for the launch paths. Keep
   catalog-only expectations explicit.
4. **Deployment breadth** - connector pack signing evidence is closed; Helm
   in-cluster acceptance is now green.
5. **Commercial** - obtain client acceptance of scope, support boundary, DPA,
   and known limitations.
6. **Screenshots/video** - 15 screenshots and a 43-second walkthrough are
   captured for the demo and documentation package.

Backend fast/timing, browser E2E, recovery, monitoring, Helm in-cluster, and
connector-pack signing evidence are closed.

---

## 5. Release decision

The launch rule is unchanged: do not call this release-certified until every
blocked gate is passed or accepted in writing, every open security/quality/
deployment gate has evidence and an owner, and no critical security defect is
open. The full rule is in
[LAUNCH_READINESS_CHECKLIST.md](LAUNCH_READINESS_CHECKLIST.md#6-launch-decision-rule).

A green demo is not a launch decision. A passing test suite is not a line-by-line
audit. A catalog entry is not a live-certified connector.

---

## 6. Revision history

| Date | Change |
|---|---|
| 2026-11-23 | Current status created; security and staging blockers recorded as closed; remaining evidence gates listed |
| 2026-11-26 | Per-user tenancy addendum: branding/audit/templates/connector packs/OpenAPI imports/account exports are private to each user, migration `b2c3d4e5f6a7` applied, runtime image stripped of test tooling and rescanned to 0 critical / 0 high |
| 2026-12-01 | Standalone cleanup: n8n connector/trigger/credential/branding removed; 17 generated connectors converted to native; credential picker pruned from 712 to 305 connector/node-backed types; 242 demo/E2E credentials removed, leaving 8 real credentials; HubSpot OAuth/service-key setup guide researched; all 305 credential types now have setup guidance (8 provider-specific guides + 297 labelled generic checklists); final image scanned 0 critical / 0 high |

---


## 7. Addendum - 2026-11-26: per-user tenancy

Branding/white-labeling was installation-wide and editable by any signed-in
user; a newly registered account inherited another account's brand. The account
boundary is now the individual authenticated user, not the organization.

| Surface | Scope now |
|---|---|
| Branding update/reset | Own account |
| Audit trail | Own events |
| User list | Self (operator: all accounts for support) |
| Account role/activation | Platform-level; users cannot change their own |
| Manual retention prune | Workflows owned by the caller |
| Connector packs, OpenAPI import | Own account; user-namespaced keys |
| Workflow connector use | Own connectors only (save/run rejects another account) |
| Workflow templates | Own templates + built-in library |
| MCP account exports | Own exports only; no whole-database dump |

Migration `b2c3d4e5f6a7` adds `branding_settings.user_id` and the
`generated_connectors` ownership table; `d5e6f7a8b9c0` sets the platform
default accent to emerald `#10b981` (58 tables total). `/api/readyz` reports
`schema: ok (d5e6f7a8b9c0)`.

Verification on 2026-11-26: the final full parallel backend fast suite reported
**4,113 passed / 8 skipped, 0 failed** (79m27s); the later 502 and queue/restore hardening is covered by 4 serve tests, 31 focused queue/DR/security tests, and a 100-run live load. An earlier run had two
test-isolation failures (shared Redis rate-limit budget and generated-connector
registry pollution); both were fixed and pass on rerun. Focused evidence:
87 AI/approval/RAG tests and 65 hardening tests (encrypted exports,
retention/quota, operator MFA/target audit, pack/OpenAPI quotas, connector
isolation), 52 adjacent template/env/AI/node/credential tests, 34
branding/security/templates/MCP tests, 36 connector/openapi tests, 45
workflow/audit/MCP regression tests, 55 node/credential/AI catalog tests, and 13
frontend tests passed; the production build and lint passed. A live two-account
check confirmed separate branding, user lists, audit events, pack keys/lists,
OpenAPI catalogs, workflow connector access, and encrypted account exports.

Live feature stability checks on 2026-11-26 passed **28/28**: workflow sharing
(view/edit/revoke), 12 MCP tools including trigger/execution/table/knowledge/
export, Data Tables CRUD and MCP query, AI Studio status/credential gating, and
Canvas Smith/workflow execution. (No vendor key was present; real-provider
generation/chat is covered by the fake-LLM suite.) AI Studio and Smith are now credential-only: without an LLM
credential, status reports `configured:false` and generation/chat return `422`;
the zero-LLM/builtin fallback has been removed. Knowledge now uses real
`sentence-transformers` + `all-MiniLM-L6-v2` baked into the image; the startup
preload keeps first post-restart ingest at 0.20s (worst observed 1.71s) and query at
0.10s (worst 1.46s), with a 0.6290 similarity hit.

Additional live hardening on 2026-11-26: **21/21** cross-tenant workflow,
credential, and data-table abuse attempts were denied with owner data intact.
A 100-run load test completed with **0 errors at 10.2 runs/s, p95 2.0s**. A
300-run burst immediately after it hit the designed per-user budget (300 req/min,
`429` retry-after 41s), confirming rate limiting/backpressure; long-duration
soak remains an ops test. The DR drill (seed -> dump -> restore -> damage ->
restore -> verify) passed every check with a small-dataset RTO of 4.92s; the
live dump was 2.8 GB, so production-size RTO/RPO and off-host backup storage
still need an ops drill. Key rotation was extended and drilled across all seven
encrypted stores (credentials, environments, MFA, workflow auth, provider
webhooks, agent checkpoints, account exports); the new key alone decrypted all
seven after rotation. The 2.8 GB live database restored into a fresh scratch DB
in 586 s (9.8 min; 16.8 min total drill) with exit 0; four-row count drift came
from a test account created during the dump, not restore loss. Automated axe
WCAG 2.2 AA checks passed 5/5 across login and nine authenticated surfaces;
manual screen-reader review remains external. A 10-minute paced two-account soak
completed **598 runs with 0 failures** (p50 1.16s, p95 1.22s). Redis queue
enqueue/claim/requeue are now transactional and a failed fresh restore preserves
the prior database; 31 focused queue/DR/security tests and a 100-run live load
(0 errors, p95 2.08s) passed after the change.

The rebuilt 3.08 GB runtime image includes CPU PyTorch,
`sentence-transformers`, and `all-MiniLM-L6-v2` for semantic Knowledge,
preloaded at startup in app and worker with Hugging Face offline mode, while
removing Playwright/pytest and the bundled Node runtime. Docker Scout reports **0 critical / 0 high** on the final rescan;
image digest
`sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce`.
