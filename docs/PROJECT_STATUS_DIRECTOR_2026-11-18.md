# Flowsmith Project Status Report

**Document type:** Project status report  
**Prepared for:** Director / Executive Sponsor  
**Prepared by:** Flowsmith Engineering  
**Document date:** 18 November 2026  
**Product version:** 1.6.0  
**Document status:** Issued for review  
**Classification:** Client documentation — no credentials or customer data included

---

## 1. Executive Summary

Flowsmith is a working automation platform. The core product is implemented and available for demonstration: users can build workflows visually, connect business applications, run automations, review results, use AI assistance, and manage access and security.

The project is currently in the final preparation stage. The remaining work is primarily validation, deployment, security improvement, and supporting evidence. No major product feature is missing from the agreed scope.

The platform is **not yet certified for production release**. Several external checks remain open, including live testing with customer vendor accounts, validation of the production deployment, completion of the full system test, and final security improvements. These items are described in Section 4.

---

## 2. Project Overview

Flowsmith is a self-hosted automation and integration platform. It provides a visual workflow canvas, an execution engine, a connector catalogue, AI-assisted workflow creation, knowledge retrieval, human approval gates, and enterprise administration controls.

The implemented platform includes:

- a visual workflow builder for creating, connecting, testing, and running automations;
- an automation engine supporting branching, retries, approvals, scheduled execution, and long-running processes;
- a connector catalogue containing native integrations, generated integrations, and generic HTTP connections;
- AI-assisted workflow generation, an in-canvas assistant, knowledge search, and controlled AI agents;
- user roles, workspaces, single sign-on, multi-factor authentication, encrypted credentials, audit history, and access keys;
- execution history, monitoring, alerts, health checks, backup and restore procedures, and deployment assets;
- a user manual, an administrator guide, a technical reference, and a generated interface reference.

---

## 3. Current Status

### 3.1 Completed Capabilities

The core product is built and has been demonstrated in the current environment. The principal completed areas are:

| Area | Status |
|---|---|
| Workflow builder and execution engine | Complete for the agreed scope |
| Business application connectors | Complete for the agreed scope |
| AI assistance and knowledge retrieval | Complete for the agreed scope |
| Human approval workflows | Complete for the agreed scope |
| User, workspace, and credential administration | Complete for the agreed scope |
| Execution monitoring and operational controls | Complete for the agreed scope |
| User and technical documentation | Complete for review |

### 3.2 Verification Status

The documentation and the main application checks have been completed. The screen tests, code-quality checks, and key server checks pass. The documentation has been verified for internal consistency, document structure, interface coverage, connector and template counts, and referenced files.

The following verification activities remain outstanding:

- live validation with the Salesforce test account;
- custom-record validation with the HubSpot test account;
- validation of the staging and production-style deployment;
- completion of the full system test in a clean environment;
- supporting documentation evidence, including screenshots and walkthrough recordings.

---

## 4. Outstanding Work

### 4.1 Live Vendor Validation

The Salesforce integration is implemented and works in controlled tests. The final live test could not complete because the Salesforce test account login has expired. Fresh test-account access is required to complete the end-to-end validation.

The HubSpot contact integration is operational. Access to custom record types requires an additional permission on the HubSpot account. Until this permission is granted, standard records can be demonstrated, but custom records cannot.

These are external access dependencies, not product defects.

### 4.2 Production Deployment Validation

The product has been validated in the development environment. The same checks have not yet been completed in a staging or production-style environment. The remaining validation covers startup, configuration, health checks, and rollback.

### 4.3 Full System Test

The screen tests, code-quality checks, and key server checks pass. The complete system test still requires a clean, isolated test environment. The current test setup interacts with the live development database, which produces false failures. This is a test-process issue rather than a product defect.

### 4.4 Security Improvements

Several security improvements remain scheduled:

- safer single sign-on handling;
- stricter checks for outbound connections;
- stronger default security settings for SSH and email;
- secret-scanning safeguards.

These items are known, documented, and planned. They do not require a change to the product architecture.

### 4.5 Documentation Evidence

The documentation package is complete and verified for coverage. The remaining documentation work is supporting evidence: product screenshots, short walkthrough recordings, live vendor certification records, and environment-specific operational values.

---

## 5. Effort and Schedule

The remaining work is primarily validation, deployment, security, and documentation evidence. It does not require new product features.

| Workstream | Remaining work | Estimated effort |
|---|---|---|
| Live vendor validation | Fresh Salesforce test access, HubSpot permission, and completion of the live checks | 3–5 working days, subject to vendor access |
| Production deployment | Staging build, production-style startup, health checks, and rollback test | 2–3 working days |
| Security improvements | Single sign-on, outbound connections, SSH and email settings, and secret scanning | 3–5 working days |
| System testing | Clean full system test in an isolated environment | 1–2 working days |
| Documentation evidence | Screenshots, walkthrough recordings, and certification records | 2–3 working days |
| Final review and approval | Client acceptance of scope and known limitations | 1 working day |

The current plan is:

- release candidate in the week of 30 November 2026;
- limited production launch in the week of 7 December 2026.

This schedule assumes that vendor access and the staging environment are available on time. It is an estimate and not a fixed commitment.

---

## 6. Dependencies and Required Actions

The following inputs are required from the client:

1. **Salesforce test access** — a current login for the Salesforce test account.
2. **HubSpot permission** — approval to enable custom-record access on the HubSpot test account.
3. **Staging environment** — access for the production-style deployment and rollback test.
4. **Launch scope confirmation** — agreement that the first release is a limited, self-hosted production deployment rather than a hosted multi-region service.

The related validation activities cannot be completed until these inputs are available.

---

## 7. Risk Assessment

The principal project risks are:

| Risk | Impact | Mitigation |
|---|---|---|
| Delay in vendor access | Live validation and launch schedule slip | Request access now; continue staging and security work in parallel |
| Staging environment unavailable | Production deployment cannot be validated | Reserve the environment and schedule the deployment window |
| Remaining security improvements | Launch cannot be approved | Complete and verify the scheduled items before release |
| Full system test not clean | Release confidence is reduced | Provide an isolated test environment and rerun the full suite |

The main security controls already implemented include encrypted credential storage, key rotation, single sign-on, multi-factor authentication, audit logging, role-based access, file-access controls, and outbound connection protections.

During this review, a developer access key was found in a local configuration file. It was removed immediately and is being replaced. No customer credential records were exposed.

---

## 8. Documentation Status

The documentation package contains three documents:

1. **User Manual** — end-to-end guidance for business users, workflow builders, and administrators.
2. **Full Documentation** — the technical reference covering architecture, interface, security, deployment, connectors, AI, identity, and operations.
3. **Project Status Report** — this document.

The documentation has been checked for internal links, document structure, interface coverage, connector and template counts, and referenced files. The remaining work is supporting evidence and presentation, not missing content.

---

## 9. Demonstration Plan

A follow-up demonstration can be held during the week of 18 November 2026. Proposed times are:

- Wednesday, 18 November — 10:00–11:00;
- Thursday, 19 November — 15:00–16:00;
- Friday, 20 November — 10:00–11:00.

The demonstration will use a prepared customer relationship management example rather than a live customer write. This approach is necessary because the Salesforce test login has expired and HubSpot custom-record access is pending. It allows the product to be demonstrated reliably while the external validation is completed.

---

## 10. Release Recommendation

The recommended next steps are:

1. hold the demonstration and confirm the launch scope;
2. obtain the required vendor access and staging environment;
3. complete the outstanding validation and security work;
4. obtain client approval for the limited production release.

The product should not be described as production-certified until the open validation and security items are complete.

---

## Appendix A. Document Control

| Item | Detail |
|---|---|
| Document title | Flowsmith Project Status Report |
| Document version | 1.0 |
| Product version | Flowsmith 1.6.0 |
| Document date | 18 November 2026 |
| Prepared by | Flowsmith Engineering |
| Prepared for | Director / Executive Sponsor |
| Status | Issued for review |
| Classification | Client documentation |

---

*End of report.*
