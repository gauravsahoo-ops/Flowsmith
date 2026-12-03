# Support Model and Response Targets

**Status:** Proposed for client approval (gate G3). These targets apply to the
limited self-hosted production launch. They are not an SLA until the client
accepts them in writing.

## 1. Channels

| Channel | Use |
|---|---|
| `support@flowsmith.example` | Primary support mailbox; replace with the contracted address before launch |
| In-app Help → User Manual | Self-service documentation |
| Client-nominated incident contact | P1/P2 escalation and status updates |
| Security contact | Credential exposure, suspected compromise, vulnerability reports |

Do not send secrets, credentials, or production data exports through email.
Use the credential vault or a mutually agreed secure transfer channel.

## 2. Severity levels

| Severity | Definition | First response | Status update | Target restore |
|---|---|---|---:|---:|---:|
| **P1 — Critical** | Production unavailable, data loss/corruption, confirmed security incident, or all executions failing | 1 business hour | Every 2 hours | 8 business hours |
| **P2 — High** | Major feature unavailable, queue not draining, or a large subset of executions failing; workaround unavailable | 4 business hours | Daily | 2 business days |
| **P3 — Normal** | Degraded behavior or a single connector/workflow failing with a workaround | 1 business day | Every 2 business days | 5 business days |
| **P4 — Low** | Documentation, cosmetic, enhancement, or question | 2 business days | As scheduled | Next maintenance window |

Business hours are Monday–Friday, 09:00–18:00 IST, excluding client holidays.
P1 security incidents are handled immediately, including outside business hours,
subject to the on-call arrangement agreed at launch.

## 3. Escalation

1. Support engineer acknowledges and classifies.
2. Technical lead joins P1/P2.
3. Delivery lead informs the client contact.
4. If the issue is caused by a vendor, cloud provider, or client environment,
   Flowsmith coordinates diagnosis but cannot guarantee the vendor's restore
   time.

## 4. Out of scope

- Custom feature development, connector certification, and data migration.
- Client-managed infrastructure, network, TLS certificates, database backups,
  and secret-manager configuration.
- Vendor-side outages, API policy changes, or credential revocation.
- Support for modified images, forked code, or unsupported deployment models.

## 5. Launch prerequisites

- Replace the placeholder support address with the contracted mailbox.
- Name the client incident contact and the Flowsmith on-call owner.
- Agree the severity matrix and restore targets in writing.
- Record the support window, holiday calendar, and maintenance window.
