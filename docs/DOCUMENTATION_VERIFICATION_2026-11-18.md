# Documentation Verification Report - 2026-11-18

> **HISTORICAL (2026-11-18).** Retained as the documentation verification record.
> Counts and gate states may have moved; see the
> [2026-11-23 project status](PROJECT_STATUS_2026-11-23.md) and the
> [launch checklist](LAUNCH_READINESS_CHECKLIST.md) for current status.

**Scope:** End-to-end completeness and accuracy of the Flowsmith documentation package  
**Baseline:** Application 1.6.0, revision `4339430` plus documented working-tree changes  
**Verdict:** **Documentation coverage is verified end-to-end. Product certification is not.**

---

## 1. What "fully verified" means

There are two different questions:

| Question | Answer |
|---|---|
| Is every current product area documented, indexed, and linked? | **Yes.** The coverage matrix below accounts for every user-facing route and every API operation. |
| Is every product claim proven with live evidence? | **No.** Live Salesforce/HubSpot acceptance, staging/production-mode validation, and a clean full backend suite are still open gates. |

A documentation package can be complete without the product being certified. This
report separates those claims so the client is not given a misleading "fully
verified" statement.

---

## 2. Verification results

| Check | Method | Result |
|---|---|---|
| Documentation inventory | File count under `docs/` | **151 Markdown files** |
| Documentation volume | Word count | **~239,000 words** |
| Relative-link integrity | Script scan of every Markdown link (`scripts/check_docs.py`) | **0 broken links/anchors in product docs**; 1 known unrelated exception in `GSD-STYLE.md` |
| User-manual anchors | Script comparison of TOC anchors to headings | **41 anchors, 0 broken** |
| Documentation-hub anchors | Script comparison | **1 anchor, 0 broken** |
| Referenced file paths | Extract 43 backticked paths from the new package and check existence | **43/43 exist** |
| API reference coverage | Compare `docs/API_REFERENCE.md` to `docs/openapi.json` | **247 paths / 304 operations / 96 schemas**, exact match |
| API reference generation | Run `scripts/generate_api_reference.py` | Regenerated successfully from code |
| Connector counts | Run `backend/scripts/connector_status.py` | **529 registered / 504 discovery / 201 native / 17 generated / 311 catalog-only / 2,084 operations** |
| Template counts | Import `DEFAULT_TEMPLATES` and `CONNECTOR_TEMPLATES` | **330 total: 322 connector-backed + 8 generic** |
| Schema parity | Run `backend/scripts/check_schema_parity.py` | **57 tables**, head `e7f8a9b0c1d2` |
| Frontend verification | `npx vitest run`, `npm run lint`, `npm run build` | **536 tests / 61 files passed**, lint passed, build passed |
| Backend lint | `ruff check backend/app` | **Passed** |
| Architecture boundaries | `scripts/check_architecture.py` | **Passed** |
| SQLite queue portability | `pytest backend/tests/test_queue/test_db_queue_sqlite.py` | **3 passed** |
| Runtime health | `GET /api/health`, `GET /api/readyz` | **200**, PostgreSQL/schema/Redis OK |
| Live Salesforce acceptance | `scripts/live_salesforce_acceptance.py` | **Blocked** on expired sandbox access/refresh token; the SQLite queue timeout root cause is fixed |
| Live HubSpot acceptance | `scripts/live_hubspot_acceptance.py` | Contact read passes; custom-object discovery **403** for current token scope |
| Staging/production-mode | Compose/Helm profile | **Not validated in this cycle** |
| Full backend suite | Current HEAD | **Not green**; test harness needs an isolated database |

---

## 3. User-manual route coverage

Every user-facing route in `frontend/src/App.jsx` maps to a manual chapter:

| Route | Manual coverage | Status |
|---|---|---|
| `/overview` | Chapter 3 (interface tour) | Covered |
| `/workflows` | Chapters 3, 5, 15 | Covered |
| `/workflows/:id` | Chapters 3, 5, 15 | Covered |
| `/integrations` | Chapters 16, 21 | Covered |
| `/credentials` | Chapter 8 (including OAuth callback behavior) | Covered |
| `/executions` | Chapters 15, 22 | Covered |
| `/executions/:id` | Chapters 15, 22 | Covered |
| `/templates` | Chapter 14 | Covered |
| `/variables` | Chapter 10 | Covered |
| `/data-tables` | Chapter 11 | Covered |
| `/data-tables/:tableId` | Chapter 11 | Covered |
| `/knowledge` | Chapter 13 | Covered |
| `/approvals` | Chapter 12 | Covered |
| `/shared` | Chapter 23 | Covered |
| `/monitoring` | Chapters 15, 22 | Covered |
| `/monitoring/alerts` and notification redirects | Chapter 22 | Covered |
| `/ai` | Chapter 6 | Covered |
| `/settings` | Chapters 17, 25 | Covered |
| `/help` | Chapters 18, 27.4 | Covered |
| `/oauth/callback` | Chapter 8 | Covered |
| `/forms/:slug` | Chapter 26 | Covered |
| `/chat/:slug` | Chapter 26 | Covered |
| `*` (not found) | Not a product surface; no manual section required | N/A |

### Manual chapter inventory

1. Big picture
2. Everyday examples
3. Interface tour
4. Building blocks
5. Quick start
6. AI copilot and in-canvas orchestration
7. Node catalog
8. Credentials and OAuth
9. Expressions
10. Variables and secrets
11. Data tables
12. Approvals
13. Knowledge and RAG
14. Templates, sharing, import/export
15. Testing, debugging, monitoring
16. OpenAPI/cURL integrations
17. White-labeling
18. Keyboard shortcuts
19. Glossary
20. FAQ and troubleshooting
21. Integrations marketplace and connector packs
22. Executions, logs, monitoring
23. Shared workflows, comments, collaboration
24. Environments and promotion
25. Settings, identity, administration
26. Chat and form public surfaces
27. Release notes, limitations, support

---

## 4. Administrator-guide coverage

The administrator guide covers:

- deployment topologies, prerequisites, ports, and exposure;
- first boot, required secrets, and production validation;
- configuration reference and links to `.env.example`;
- migrations, schema parity, retention, backups, restore, and DR;
- roles, tenancy, MFA, passkeys, SAML/OIDC/LDAP/SCIM, API keys, sessions;
- credential vault, provider OAuth, key rotation, incidents;
- connector populations, OpenAPI import, connector packs, signing;
- workspaces, environments, promotion;
- approvals, schedules, retries, cancellation, error workflows;
- health, readiness, metrics, logs, Prometheus/Grafana, outbox relay;
- upgrades, rollback, security hardening, troubleshooting, escalation.

It is an operator guide, not an exhaustive dictionary of every environment
variable. The authoritative variable list is `backend/.env.example` and
`docs/DEPLOYMENT.md`.

---

## 5. Project-status coverage

`docs/PROJECT_STATUS_2026-11-17.md` covers:

- direct answers on documentation and remaining work;
- changes since the 2026-10-28 status;
- system metrics and delivered capabilities by domain;
- verification evidence, including what passed and what did not;
- the Salesforce acceptance root cause and current credential blocker;
- HubSpot scope blocker;
- documentation completeness and remaining evidence;
- 69-gate launch summary and critical path;
- risk register;
- demo readiness;
- decisions and inputs needed;
- bottom line and appendices.

It is evidence-backed, but it is not a line-by-line audit of every module. That
distinction is stated in the report.

---

## 6. Claims that are not fully verified

These are deliberately excluded from the "fully verified" claim:

| Claim area | Why it is not fully verified | What closes it |
|---|---|---|
| Live Salesforce write path | Sandbox access/refresh token is expired | Fresh Salesforce sandbox token + 10-test acceptance |
| Live HubSpot custom objects | Token lacks custom-schema scope | Grant scope + rerun read-only acceptance |
| Staging/production deployment | Local stack is `APP_ENV=development` | Rebuild staging/prod profile, health/readiness, rollback |
| Full backend suite | Current harness truncates the live dev DB | Dedicated test DB + clean full run |
| Frontend browser E2E | Suite exists but not run against current image in this cycle | Playwright run + evidence |
| Accessibility | No WCAG 2.2 AA audit | Axe-core, keyboard, contrast, screen-reader pass |
| Screenshots/video | Not captured | Curated demo tenant + capture pass |
| In-app Help | Links to surfaces, does not render the manual | Docs drawer or documentation URL |
| Multi-host failover | Single-host benchmark only | Multi-host load/failover test |
| Connector live certification | Contract/mocked tests only for most connectors | Vendor evidence per connector |

---

## 7. Documentation gaps still open

1. **Screenshots and walkthrough clips** - text-first manual; visual capture pending.
2. **Live vendor evidence appendices** - blocked on credentials/scopes.
3. **Staging-specific runbook values** - environment access required.
4. **In-app Help integration** - `HelpPage.jsx` is a short reference, not the manual.
5. **Historical-document clean-up** - banners added to key audits; some older
   files still contain superseded counts. The hub marks them historical.
6. **Localisation** - English only.
7. **Accessibility review** - not completed.
8. **GSD-STYLE link** - one unrelated broken link remains.

---

## 8. Verification commands

Reproduce the key checks from the repository root:

```powershell
# Documentation links, anchors, inventory, and package file references
.\.venv\Scripts\python.exe scripts\check_docs.py
# API reference freshness
.\.venv\Scripts\python.exe scripts\generate_api_reference.py
# Connector counts
.\.venv\Scripts\python.exe backend\scripts\connector_status.py
# Template counts
.\.venv\Scripts\python.exe -c "import sys;sys.path.insert(0,'backend');from app.api.environments import DEFAULT_TEMPLATES;from app.templates.library import CONNECTOR_TEMPLATES;print(len(DEFAULT_TEMPLATES),len(CONNECTOR_TEMPLATES))"
# Schema parity
.\.venv\Scripts\python.exe backend\scripts\check_schema_parity.py
# Frontend
cd frontend; npx vitest run; npm run lint; npm run build
# Backend lint and architecture
.\.venv\Scripts\python.exe -m ruff check backend\app
.\.venv\Scripts\python.exe scripts\check_architecture.py
# SQLite queue regression
.\.venv\Scripts\python.exe -m pytest backend\tests\test_queue\test_db_queue_sqlite.py -q
```

---

## 9. Sign-off statement

**Documentation:** verified end-to-end for coverage, internal links, API surface,
counts, and referenced files. Ready for client review.

**Product:** not fully verified for production. Live vendor acceptance,
staging/production deployment, the clean full-suite run, and several security
hardening items remain open. See
[`LAUNCH_READINESS_CHECKLIST.md`](LAUNCH_READINESS_CHECKLIST.md) and
[`PROJECT_STATUS_2026-11-17.md`](PROJECT_STATUS_2026-11-17.md).

**Recommended wording to the client:**

> The documentation package is complete and verified for coverage: every current
> user-facing route and API operation is documented, and the counts and links are
> reproducible. The product itself is not yet fully certified: live Salesforce
> and HubSpot acceptance are blocked on credentials/scopes, and staging plus the
> clean full-suite run are still open. Those are the remaining launch gates.
