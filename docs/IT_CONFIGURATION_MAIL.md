# Flowsmith Production Configuration — IT Handoff Mail

**Subject:** Flowsmith production configuration — global deployment, storage, AI gateway, and capacity

**To:** Cloud Platform Team; Database Team; Security Team; AI/ML Platform Team  
**Cc:** Release Manager; Product Owner  
**Priority:** High

---

Team,

Please configure the Flowsmith production environment as follows.

**Target:** 10,000 registered accounts, up to a few hundred concurrent users, one primary region, multi-AZ, global CDN/WAF.

**Release image:**

```text
flowsmith-app@sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce
```

**Reference files:**

- `deploy/helm/flowsmith/values-production-global.yaml`
- `docs/GLOBAL_DEPLOYMENT.md`
- `docs/CLOUD_STORAGE_CONFIGURATION.md`

## 1. Architecture

```text
Global users
  -> CDN / WAF / global load balancer (443)
  -> Kubernetes ingress
  -> Flowsmith app (3 replicas, multi-AZ)
       -> PostgreSQL 16 + pgvector (managed, Multi-AZ)
       -> Redis 7 (managed, TLS)
       -> RWX volume /app/backend/data
       -> internal LLM gateway -> providers or self-hosted models
  -> Backup runner -> S3 backup bucket
```

Single primary region, multi-AZ. **10,000 simultaneous users is not supported by this topology** and requires a separate multi-region design.

## 2. Kubernetes and compute

| Item | Configuration |
|---|---|
| Kubernetes | 1.28+, 3+ nodes, multi-AZ |
| Node pool | 8 vCPU / 32 GB minimum; 16 vCPU / 64 GB recommended |
| App replicas | 3 |
| Worker replicas | 8 |
| App resources | requests 500m / 1 Gi; limits 2 CPU / 4 Gi |
| Worker resources | requests 500m / 1 Gi; limits 2 CPU / 4 Gi |
| App HPA | 3–12 replicas at 65% CPU |
| PDB | minimum 2 app replicas |
| Anti-affinity | preferred, spread app and worker pods across nodes |

## 3. PostgreSQL

| Item | Configuration |
|---|---|
| Engine | PostgreSQL 16 + pgvector |
| Deployment | Managed, Multi-AZ, private subnet |
| Memory | 8–16 GB |
| Storage | 250 GB encrypted SSD minimum, 3,000+ IOPS |
| Backups | Automated daily + PITR |
| TLS | Required |
| Pooling | PgBouncer in front of the app |

## 4. Redis

| Item | Configuration |
|---|---|
| Engine | Redis 7, managed |
| Memory | 2–4 GB |
| Network | Private, TLS, authentication |
| Persistence | AOF everysec |
| Eviction | `maxmemory-policy noeviction` |

## 5. Application data volume

| Item | Configuration |
|---|---|
| Type | RWX block/file storage (EFS, Filestore, Azure Files) |
| Size | 200 GB minimum |
| Mount | `/app/backend/data` |
| Access mode | `ReadWriteMany` |
| Encryption | At rest, customer-managed key |
| Snapshots | Daily |

Do not use a ReadWriteOnce volume for multiple app/worker replicas.

## 6. S3 backup bucket

```text
s3://<org>-flowsmith-prod-backups-<region>/
  postgres/
  exports/
  drills/
```

Required:

- Block Public Access: all options on
- Versioning: enabled
- Encryption: SSE-KMS with customer-managed key
- Bucket policy: deny non-TLS requests
- Access logging: enabled
- Lifecycle: Standard 30d → IA 30d → Glacier IR 90d → Deep Archive 365d
- Object Lock: only if legally required

IAM for the backup job:

```text
s3:ListBucket, s3:GetObject, s3:PutObject,
s3:DeleteObject, s3:AbortMultipartUpload
Scope: postgres/*, exports/*, drills/*
kms:Decrypt, kms:GenerateDataKey on the backup CMK
```

No root keys. Use an instance role or workload identity.

## 7. AI gateway

Do not distribute provider keys to 10,000 users. Deploy an internal OpenAI-compatible gateway:

```text
https://llm-gateway.<internal-domain>/v1
```

Recommended: LiteLLM Proxy, Azure API Management AI Gateway, or provider-native gateway.

| Item | Configuration |
|---|---|
| Replicas | 2 minimum |
| Resources | 2 CPU / 4 GB each |
| TLS | Internal certificate |
| Auth | Per-tenant virtual keys |
| Default models | GPT-4o-mini, Claude Haiku, Gemini Flash |
| Premium models | GPT-4o, Claude Sonnet, on demand |
| Per-tenant rate limit | 10–30 requests/min |
| Per-tenant budget | e.g. $50/month default |
| Per-execution cap | Flowsmith default $2 |
| Provider keys | Secret manager |
| Logging | Metadata only; redact prompts; 30-day retention |
| Data residency | Choose provider region or self-host models |

Each Flowsmith account gets one `llm` credential:

```text
provider: openai-compatible
base_url: https://llm-gateway.<internal-domain>/v1
api_key:  per-tenant gateway key
model:    gpt-4o-mini
```

There is no global AI key in Flowsmith. Without a credential, AI returns `422`.

AI capacity notes:

- Each app/worker pod preloads the local embedding model, about 500 MB per pod.
- 3 app + 8 workers = ~5.5 GB of embedding model memory.
- For heavy Knowledge usage, add dedicated RAG workers or an embedding service.
- 10,000 simultaneous AI requests requires a separate inference platform.

## 8. Flowsmith environment configuration

Use the external Secret `flowsmith-production-secrets` containing:

```text
DATABASE_URL
REDIS_URL
JWT_SECRET
CREDENTIALS_ENCRYPTION_KEY
REGISTRATION_BOOTSTRAP_TOKEN
```

Application config:

```ini
APP_ENV=production
PUBLIC_URL=https://flowsmith.example.com
CORS_ORIGINS=https://flowsmith.example.com
REGISTRATION_MODE=closed

OBJECT_STORE_BACKEND=local
OBJECT_STORE_LOCAL_PATH=/app/backend/data/objects
OBJECT_STORE_BUCKET=

MAT_BACKUP_DIR=/app/backend/data/backups
EXECUTION_RETENTION_DAYS=30
RATE_LIMIT_PER_MINUTE=300
```

**Do not set `OBJECT_STORE_BACKEND=s3`.** The current release supports only the local backend. The RWX volume provides shared storage. S3 is the backup target.

## 9. Identity and access

- `REGISTRATION_MODE=closed`
- SAML/OIDC SSO for users
- SCIM for provisioning/deprovisioning
- MFA required for platform operators
- Per-account AI credentials provisioned through onboarding automation or the credentials API

Per-account limits:

- 20 connector packs
- 50 generated connectors
- 10 exports
- 500 templates
- 300 API requests/min
- $2 per AI agent execution

## 10. Network and TLS

- Only 443 exposed publicly.
- PostgreSQL, Redis, and LLM gateway private.
- S3 gateway/private endpoint.
- TLS 1.2+, HSTS, WAF managed rules.
- CDN caches `/assets/*`; never caches `/api/*`.
- Restrict origin to the CDN/ingress.
- Do not expose Docker container ports or database ports.

## 11. Monitoring

Alert on:

- `/api/readyz` failure
- App 5xx rate and p95 latency
- PostgreSQL connections, IOPS, disk >70%
- Redis memory and evictions
- Queue depth and stalled workers
- AI gateway 429s, token spend, provider errors
- Backup job failure and missing daily backup
- S3 upload failure and restore-drill failure

## 12. Deployment command

```bash
helm upgrade --install flowsmith deploy/helm/flowsmith \
  --namespace flowsmith \
  --values deploy/helm/flowsmith/values-production-global.yaml
```

## 13. Validation before handoff

- [ ] 3 app and 8 worker pods healthy across AZs
- [ ] Migration job complete; `/api/readyz` returns 200
- [ ] Login, workflow create/run, Data Tables work
- [ ] AI without credential returns 422
- [ ] AI through gateway credential works; usage appears in gateway logs
- [ ] Knowledge ingest/query returns semantic hits
- [ ] 21/21 cross-tenant abuse checks pass
- [ ] Load test at agreed concurrency passes
- [ ] S3 backup + checksum uploaded
- [ ] Restore drill into scratch database passes
- [ ] WAF/CDN origin lock verified
- [ ] Alerts configured

## 14. Please reply with

- PostgreSQL and Redis endpoints
- Kubernetes cluster/namespace
- RWX storage class
- S3 bucket name, region, KMS key ARN, IAM role ARN
- LLM gateway URL and tenant-key provisioning method
- DNS name and TLS certificate status
- Any deviations from this configuration

Do not send secret values by email; use the secret manager.

Thanks,  
**Flowsmith Platform Engineering**
