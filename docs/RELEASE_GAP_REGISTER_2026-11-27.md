# Release Gap Register - 2026-11-27

This register separates what the engineering environment has completed from
what requires an external party, production infrastructure, or a dedicated
architecture phase. It is the honest close-out list for the current release.

## 1. Completed internal gaps

| Gap | Status | Evidence |
|---|---|---|
| Per-user tenant isolation for account surfaces | Done | `SECURITY_HARDENING_2026-11-26.md`; 21/21 live cross-tenant abuse matrix in `RELEASE_EVIDENCE_2026-11-23.md` |
| Credential-only AI (no zero-LLM fallback) | Done | Builtin provider deleted; live no-credential `422`; legacy builtin credential ignored |
| Semantic Knowledge | Done | `all-MiniLM-L6-v2` baked in; offline preload; 0.629 similarity; 0.20 s ingest / 0.10 s query |
| Full key-rotation coverage | Done | 7/7 encrypted stores verified with the new key alone; `scripts/rotate_encryption_key.py` refuses single-key apply |
| DR drill | Done | Seeded drill 4.92 s; 2.8 GB production-size dump in 416 s, restore 586 s (9.8 min), 16.8 min total |
| Sustained load | Done (bounded) | 100-run load test 0 errors, p95 2.0 s; 10-minute two-account soak 598 runs, 0 failures, p95 1.22 s |
| Automated WCAG AA | Done | Playwright + axe: 5/5, login + nine authenticated surfaces + focus/tab/modal |
| Compliance data map | Draft done | `COMPLIANCE_DATA_MAP.md` |
| Operator MFA recovery | Runbook done | `ADMINISTRATOR_GUIDE.md` 7.5 |
| Built-image route fix | Done | `/approvals` no longer caught by `/app` source probe; regression test added |
| Image vulnerability scan | Done | Final 2026-11-30 Docker Scout rescan: 0 critical / 0 high |

## 2. Internal items requiring a dedicated phase

| Gap | Why it is not closed | Required work |
|---|---|---|
| Database-level tenant enforcement (RLS) | The app uses one DB role and relies on per-user filters. RLS needs per-request session context, worker bypass, share/workspace policies, migration of all tenant tables, and a full regression cycle. Bolting it onto this release would risk outages. | Dedicated schema phase: RLS policies + `SET LOCAL` request context + worker/system bypass + share-aware policies + migration/rollback tests |
| Self-service account erasure | No verified erasure workflow exists; deactivation preserves data. GDPR/CCPA launch needs a controlled purge with grace period and audit. | Deletion-request state, legal hold/grace period, transactional purge across dependent tables, export-before-delete, audit event |
| Multi-hour / high-volume soak | Only a 10-minute paced soak is proven on the single-host dev topology. | Run several hours or 24 h on production-sized data with 2 API + 5 workers; monitor queue lag, memory, DB growth |
| Off-host backup and production RPO | Full restore is measured locally; backup storage and RPO are deployment choices. | Configure off-host object storage, schedule backups, measure RPO, test restore in a separate host |
| Production Vault HA/TLS/workload identity | Only the Vault Agent file-injection demo exists. | Deploy Vault with HA, TLS, audit devices, workload identity, and fail-closed secret injection |
| Data residency options | Self-hosted deployment lets the customer choose the region, but no multi-region product feature is implemented. | Deployment topology + replication/retention design per customer region |

## 3. External / not self-certifiable

| Item | Requires |
|---|---|
| Independent penetration test | Accredited third party and remediation window |
| SOC 2 / ISO 27001 readiness | Auditor, control evidence period, management assertion |
| DPA, privacy policy, subprocessor terms | Legal counsel and customer negotiation |
| Manual WCAG 2.2 AA screen-reader review | Accessibility specialist using NVDA/JAWS/VoiceOver |
| Commercial acceptance and SLA | Customer/product sign-off |

Re-scan the runtime image on every rebuild; this image is clean at critical/high,
but new advisories can appear.

## 4. Residual risks after this pass

- A missed application-level `WHERE user_id` remains possible until RLS or an
  equivalent repository layer exists.
- Shared workflow/workspace access is intentionally broader than the owner and
  must keep its own regression coverage.
- Production-size restore consistency was measured while one accessibility
  test account was created during the dump; the seeded drill proves exact
  consistency, but a quiesced production restore drill is still advisable.
