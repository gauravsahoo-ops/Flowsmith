# Client Reply - 2026-11-17

**Subject:** Flowsmith documentation package, current status, and follow-up demo this week

---

Hi [Client name],

Thank you for the note, and thank you for being direct. You are right to hold me
to the documentation commitment, and I apologize for missing the date I gave you.
I should have sent an interim update rather than letting the deadline pass
silently. I have now completed the consolidated package and I want to give you a
clear, honest status rather than a polished version of it.

## 1. Documentation: where it stands

The core documentation package is complete for your review as of today. It is no
longer a collection of fragments. The package contains:

- **Master documentation hub** - the entry point, source-of-truth map, and
  role-based reading paths.
- **User manual** - 27 chapters covering the current product, from the first
  workflow through connectors, AI, approvals, monitoring, sharing, environments,
  settings, identity, forms/chat, and known limitations.
- **Administrator guide** - deployment, secrets, migrations, SSO/LDAP/SCIM, MFA,
  credentials, connector packs, environments, monitoring, backup/restore,
  upgrades, hardening, and troubleshooting.
- **Complete API reference** - generated directly from the application: 247
  paths, 304 operations, and 96 schemas, plus a machine-readable OpenAPI file.
- **Orchestration runtime guide** - the new execution architecture, durable
  approvals, transactional outbox, MCP sandbox, and failure/recovery behavior.
- **Launch readiness checklist** - 69 gates with current status, evidence,
  owner, and effort.
- **Status report** - the detailed evidence behind this email.
- **Demo plan** - the agenda and fallback for the session this week.

What is **not** finished is evidence and presentation, not functional coverage:

- product screenshots and short walkthrough clips;
- live vendor certification appendices (Salesforce and HubSpot);
- staging-specific runbook values;
- in-app Help rendering the full manual;
- final clean-up of older audit documents that still contain superseded counts.

I am not going to call the package "100% complete" when those items are open. The
accurate statement is: **the documentation now covers every current product area
and is ready for review; the remaining work is evidence and polish, estimated at
2-3 days plus vendor-dependent certification.**

## 2. Current work status

Since the last demo, the platform has moved forward in five areas:

1. **Execution architecture** - a dedicated run coordinator, state machine,
   checkpoint/replay, durable cancellation, retry, scheduler, and finalizer.
2. **Durable approvals** - first-class approval records with quorum, separation
   of duties, expiry, and single-use decisions.
3. **Transactional outbox** - at-least-once event recording and an optional relay
   to the event bus.
4. **MCP runtime** - server registry, tool discovery, policy gateway, stdio
   transport, Docker sandbox backend, and orphan reaper.
5. **HubSpot and observability** - live object discovery for standard/custom
   objects (scope-dependent), per-record execution logs, and clearer third-party
   401 handling.

The current build is version **1.6.0** plus this post-release work. On the
current environment:

- frontend: **536 tests across 61 files passed**, lint passed, production build
  passed;
- backend: Ruff passed, architecture-boundary check passed, schema parity passed
  at **57 tables**;
- runtime: app and worker healthy; `/api/health` and `/api/readyz` return 200
  with PostgreSQL, schema, and Redis checks OK.

I also need to be direct about what is **not** green:

- the last full backend regression (3,880 passed / 21 skipped) was on the
  October tree; the current tree has 4,339 tests collected, and the clean
  full-suite run is still open because the test harness currently conflicts with
  the live development database;
- the latest live Salesforce acceptance run timed out on its first execution.
  We root-caused that to a SQLite-only queue compatibility bug in the acceptance
  path, fixed it, and added regression tests. The rerun now reaches Salesforce,
  but the sandbox token is expired (HTTP 400: expired access/refresh token), so
  we need a fresh Salesforce sandbox token to finish the 10-test acceptance;
- live HubSpot custom-object discovery returns a 403 because the current token
  lacks the custom-schema scope; standard objects and contact reads work;
- staging and production-mode deployment validation is still pending.

We also found a developer-local HubSpot token that should not have been in
version control. It has been removed from the tracked configuration file and we
are rotating it now. No customer credential-vault records are involved, and I am
treating the token as exposed and replacing it.

## 3. How much is left

The launch checklist has **69 gates**: 28 done, 19 in progress, 16 open, 3
blocked, and 3 deferred. There is no missing core feature. The remaining work is
concentrated in:

| Workstream | What remains | Estimate |
|---|---|---|
| Live acceptance | Obtain a fresh Salesforce sandbox token; complete the 10-test rerun; grant HubSpot schema scope and rerun | 3-5 days, vendor-dependent |
| Test isolation | Dedicated test database and a clean full backend run | 1-2 days |
| Staging/production | Rebuild staging Compose, production-mode boot, rollback drill | 2-3 days |
| Security hardening | SSO token exchange, DNS pinning, SSH/TLS policy, secret scanning | 3-5 days |
| Documentation evidence | Screenshots, certification appendices, in-app Help | 2-3 days |
| Sign-off | Client acceptance of scope and known limitations | 1 day |

My realistic planning estimate is a **release candidate in the week of November
30** and **limited production sign-off in the week of December 7**, assuming we
get the vendor scopes/credentials and a staging window. I am not presenting that
as a fixed commitment until those two dependencies are confirmed.

## 4. Follow-up demo this week

Yes - I will set this up. I propose a 60-minute session (40 minutes demo, 20
minutes Q&A). Please pick one of these and I will send the invite and pre-read
today:

- **Wednesday, November 18 - 10:00-11:00** (your time)
- **Thursday, November 19 - 15:00-16:00** (your time)
- **Friday, November 20 - 10:00-11:00** (your time)

If none work, send me two windows and I will make one fit.

### Proposed agenda

1. **5 min** - status, scope, and what is / is not certified.
2. **10 min** - overview, workflow list, templates, and the canvas.
3. **10 min** - open a CRM sync workflow, configure a node, run it with
   pre-seeded data, inspect the per-record trace.
4. **8 min** - approvals: pause, review, approve, resume.
5. **8 min** - AI Studio, in-canvas copilot, RAG knowledge, MCP tool policy.
6. **8 min** - credentials, integrations, connector packs, environments.
7. **6 min** - monitoring, health, audit, security posture.
8. **5 min** - roadmap and next steps.

### What I will show honestly

I will use a **pre-seeded CRM sync workflow** for the live execution rather than
a live write to a customer CRM. The reason is simple: the Salesforce acceptance
rerun is currently blocked by an expired sandbox token, and the HubSpot token
lacks the custom-schema scope. I will show the actual acceptance report and
explain exactly what is open. I would rather show you a truthful platform demo
with a clear evidence slide than a live integration that might fail on the call.

The pre-read will include the documentation hub, the status report, the launch
checklist, and the demo agenda. I will also send the user manual and API reference
as PDFs if that is easier for your team.

## 5. What I need from you

1. Pick a demo slot (or send two alternatives).
2. Confirm the launch scope is **limited self-hosted production**, not hosted
   SaaS or multi-region.
3. Provide fresh Salesforce sandbox credentials (the current token is expired)
   and the HubSpot custom-schema scope for acceptance.
4. Confirm a staging window for the production-mode build and rollback drill.
5. Confirm the support model and response targets for launch.

Thank you for pushing on this. The product is real and the team has done
substantial work; the gap has been consolidation and evidence, and I am closing
that now. I will send the invite as soon as you pick a slot.

Best regards,  
[Your name]  
[Title]  
Flowsmith Engineering

---

*Attachments / links to send with this email:*

- `docs/README.md` (Documentation Hub)
- `docs/PROJECT_STATUS_2026-11-17.md` (full status)
- `docs/LAUNCH_READINESS_CHECKLIST.md` (gate register)
- `USER_MANUAL.md` (user manual)
- `docs/ADMINISTRATOR_GUIDE.md` (admin guide)
- `docs/API_REFERENCE.md` (API reference)
- `docs/DEMO_PLAN_2026-11-17.md` (demo agenda)
