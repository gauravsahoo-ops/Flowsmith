# Global Production Deployment

**Decision:** one primary region, multi-AZ Kubernetes, 3 API replicas, 8
workers, managed PostgreSQL/Redis, shared RWX data volume, S3 backups, and a
global CDN/WAF in front. This is the best supported topology for up to roughly
10,000 registered accounts and a few hundred concurrent users.

For 10,000 **simultaneous** users, use a multi-region/active-active design with
database sharding or regional cells; that is a separate architecture.

## 1. Prerequisites

- Kubernetes 1.28+ in one primary region, at least 3 nodes (8 vCPU / 32 GB
  total minimum; 16 vCPU / 64 GB recommended).
- Managed PostgreSQL 16 + pgvector: Multi-AZ, TLS, PITR, 8–16 GB RAM.
- Managed Redis 7: TLS/auth, AOF, `noeviction`, 2–4 GB.
- RWX storage class for `/app/backend/data` (AWS EFS, GCP Filestore, Azure
  Files). **Do not use RWO**; all app and worker pods mount the same data.
- External Secret `flowsmith-production-secrets` containing:
  `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET`, `CREDENTIALS_ENCRYPTION_KEY`,
  `REGISTRATION_BOOTSTRAP_TOKEN`.
- TLS certificate (cert-manager or cloud load balancer).
- S3 backup bucket and backup runner per `CLOUD_STORAGE_CONFIGURATION.md`.
- DNS + CDN/WAF (CloudFront/Cloudflare/Akamai) in front of the ingress.

## 2. Install

```bash
kubectl create namespace flowsmith

# Create the secret through your secret manager / External Secrets.
# Example only; do not commit real values:
kubectl -n flowsmith create secret generic flowsmith-production-secrets \
  --from-literal=DATABASE_URL='postgresql://...' \
  --from-literal=REDIS_URL='rediss://...' \
  --from-literal=JWT_SECRET='...' \
  --from-literal=CREDENTIALS_ENCRYPTION_KEY='...' \
  --from-literal=REGISTRATION_BOOTSTRAP_TOKEN='...'

# Push the release image to your registry and update image.repository/tag.
helm upgrade --install flowsmith deploy/helm/flowsmith \
  --namespace flowsmith \
  --values deploy/helm/flowsmith/values-production-global.yaml
```

The migration Job runs before app rollout. Verify:

```bash
kubectl -n flowsmith get pods
kubectl -n flowsmith rollout status deploy/flowsmith
kubectl -n flowsmith logs job/flowsmith-migrate
```

Expected: 3 app pods Ready, 8 worker pods Ready, migration Job Complete,
`/api/readyz` returns 200.

## 3. CDN / WAF

- Put CloudFront/Cloudflare in front of the ingress; proxy WebSocket `/ws/`.
- Cache `/assets/*` and static files aggressively; never cache `/api/*`.
- Enable WAF managed rules, bot protection, and a global rate limit.
- Keep the per-user 300 req/min limit; add a gateway limit for aggregate abuse.
- Enforce TLS 1.2+, HSTS, and HTTP→HTTPS redirect.
- Restrict origin access to the CDN/ingress only.

## 4. Scaling

- **API:** HPA 3→12 on 65% CPU.
- **Workers:** start at 8. Add KEDA/HPA on queue depth before launch; CPU is a
  poor proxy for queue backlog.
- **PostgreSQL:** use PgBouncer; monitor connections, IOPS, and disk.
- **Redis:** monitor memory and queue depth.
- Scale in this order: workers → API → PostgreSQL.
- Keep 30-day execution retention and monitor table growth.

## 5. Security

- `REGISTRATION_MODE=closed`; use SAML/OIDC and SCIM for user lifecycle.
- Require MFA for platform operators.
- Store all secrets in the external secret manager; no keys in values or Git.
- Keep `CREDENTIALS_ENCRYPTION_KEY` outside database backups.
- Keep `OBJECT_STORE_BACKEND=local` in this release. The RWX volume is the
  shared object/export store; S3 is the backup target.
- Do not expose PostgreSQL, Redis, or the app container ports publicly.

## 6. Validation before go-live

1. 3 app + 8 worker pods healthy across AZs.
2. Migration Job complete; `/api/readyz` 200.
3. Login, workflow create/run, Data Tables, AI/Knowledge smoke tests.
4. 21/21 cross-tenant abuse checks.
5. Load test at the agreed concurrency (start 200–300; scale as needed).
6. Backup + checksum uploaded to S3; restore drill into a scratch database.
7. WAF/CDN origin lock verified; no direct public origin access.
8. Alerts for readiness, 5xx, queue depth, DB connections, disk, backup failure.

## 7. Multi-region note

This topology is **single primary region, multi-AZ**. For global latency,
terminate TLS at the CDN edge and keep the API in the primary region. For data
residency, deploy a separate Flowsmith cell per region with its own database and
S3 bucket. Active-active multi-region is not supported by the current
single-primary PostgreSQL design.
