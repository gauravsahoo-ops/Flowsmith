# Cloud Storage Configuration - IT Handoff

**Release:** Flowsmith 1.6.0, image `sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce`
**Date:** 2026-11-27
**Audience:** Cloud/platform IT, SRE, security

## 1. Decision

Use **cloud block storage for the running application and PostgreSQL**, and
**S3-compatible object storage for backups and archives**. Do **not** mount
object storage as the PostgreSQL data directory and do not use it as a
replacement for the app's local data volume.

> **Current limitation:** Flowsmith's internal object-store abstraction supports
> only the `local` backend. `OBJECT_STORE_BACKEND=s3` is not implemented in this
> release and will fail with `Unknown object store backend 's3' (expected local)`.
> Cloud object storage is therefore used for:
> - PostgreSQL backups and restore artifacts;
> - encrypted account-export archives;
> - workflow-level S3 operations via the S3 connector.
>
> S3-native application file storage requires a code change (an `S3ObjectStore`
> implementation, `boto3` dependency, factory wiring, and tests). It is not a
> configuration-only change.

## 2. Target architecture

```text
Internet
  -> TLS reverse proxy / load balancer (443)
  -> Flowsmith app (private subnet)
       -> PostgreSQL 16 + pgvector   (private, encrypted block volume)
       -> Redis 7                    (private, TLS, auth)
       -> /app/backend/data          (encrypted block volume)
            -> objects/              (app uploads, local backend)
            -> backups/users/        (encrypted account exports)
            -> backups/              (pg_dump output)

Backup job (host/runner)
  -> pg_dump / scripts/backup_db.py
  -> S3 bucket: postgres/, exports/, drills/
       -> SSE-KMS, versioning, lifecycle, Block Public Access
```

## 3. Required cloud resources

| Resource | Recommended setting |
|---|---|
| Compute | 4 vCPU / 16 GB minimum; 8 vCPU / 32 GB for growth. Private subnet. |
| PostgreSQL | PostgreSQL 16 + pgvector. Managed service preferred (RDS/Azure Flexible/Cloud SQL) or self-hosted on encrypted SSD. Multi-AZ, TLS required, automated backups + PITR. |
| PostgreSQL volume | Encrypted SSD, 250 GB start, 3,000+ IOPS; grow with data. Do not use NFS/S3 for the data directory. |
| Redis | Redis 7, private, TLS, password/auth, AOF `everysec`, `maxmemory-policy noeviction`. |
| App data volume | Encrypted SSD, 100 GB start, mounted at `/app/backend/data`. Holds local objects, exports, and backups. |
| Backup bucket | S3-compatible, dedicated to this environment. Versioning, SSE-KMS CMK, Block Public Access, TLS-only policy, access logging. |
| Workflow-files bucket (optional) | Separate bucket or prefix for user S3 connector operations. Per-tenant prefixes, least-privilege principals. |
| Secrets | KMS/Secrets Manager/Vault. Store `CREDENTIALS_ENCRYPTION_KEY`, `DATABASE_URL`, `REDIS_URL`, and S3 keys outside the repo and outside DB backups. |
| Network | Private subnets; S3 gateway endpoint; no public DB/Redis/S3; egress restricted to required providers. |

## 4. Environment configuration

Use these values for this release:

```ini
APP_ENV=production

# PostgreSQL and Redis: prefer mounted *_FILE secrets.
DATABASE_URL_FILE=/run/secrets/database_url
REDIS_URL_FILE=/run/secrets/redis_url

# Internal file store: local backend only in this release.
OBJECT_STORE_BACKEND=local
OBJECT_STORE_LOCAL_PATH=/app/backend/data/objects
# Optional local subdirectory name; leave empty to store directly under objects/.
OBJECT_STORE_BUCKET=

# Keep exports and pg_dump artifacts on the persistent data volume.
MAT_BACKUP_DIR=/app/backend/data/backups

# Encryption keyring: keep outside the database and outside backups.
CREDENTIALS_ENCRYPTION_KEY_FILE=/run/secrets/credentials_encryption_key
```

Do **not** set `OBJECT_STORE_BACKEND=s3` until the S3 backend is implemented.
The env vars below are reserved for that future work:

```ini
# NOT ACTIVE IN THIS RELEASE
OBJECT_STORE_BACKEND=s3
OBJECT_STORE_BUCKET=flowsmith-prod-objects
OBJECT_STORE_ENDPOINT=https://s3.eu-central-1.amazonaws.com
OBJECT_STORE_REGION=eu-central-1
OBJECT_STORE_ACCESS_KEY=...
OBJECT_STORE_SECRET_KEY=...
OBJECT_STORE_FORCE_PATH_STYLE=false
```

### Important volume setting

The Compose stack mounts `mat-app-data` at `/app/backend/data`. Without
`MAT_BACKUP_DIR`, account exports and default backups land in
`/app/backend/backups`, which is **not** on that volume and can be lost when a
container is recreated. Set `MAT_BACKUP_DIR=/app/backend/data/backups` for the
app and worker, or add an explicit persistent mount for `/app/backend/backups`.

## 5. S3 backup bucket

Proposed naming:

```text
s3://<org>-flowsmith-<env>-backups-<region>/
  postgres/YYYY/MM/DD/backup_YYYYMMDD_HHMMSS.sql.gz
  exports/<user_id>/account_export_*.json.enc
  drills/YYYY-MM-DD/...
```

Required bucket settings:

- Block Public Access: all four options on.
- Versioning: enabled.
- Default encryption: SSE-KMS with a customer-managed key; enable bucket key.
- Bucket policy: deny any request where `aws:SecureTransport` is false.
- Access logging: enabled to a separate log bucket.
- Object Lock: optional; use compliance mode only if retention is legally
  required. Object Lock must be enabled at bucket creation.
- Lifecycle:
  - `postgres/`: Standard 30 days -> Standard-IA 30 days -> Glacier Instant
    Retrieval 90 days -> Deep Archive 365 days; expire per policy (e.g. 7 years
    for financial records).
  - `exports/`: Standard 30 days -> expire after the approved retention period
    (the app also prunes to 30 days / 10 files by default).
  - `drills/`: expire after 90 days.

### IAM policy for the backup job

Use an instance role / workload identity, not root keys. Scope writes to the
backup prefixes only:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListBackupPrefixes",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::<org>-flowsmith-<env>-backups-<region>",
      "Condition": {
        "StringLike": {"s3:prefix": ["postgres/*", "exports/*", "drills/*"]}
      }
    },
    {
      "Sid": "WriteBackupObjects",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:AbortMultipartUpload"
      ],
      "Resource": [
        "arn:aws:s3:::<org>-flowsmith-<env>-backups-<region>/postgres/*",
        "arn:aws:s3:::<org>-flowsmith-<env>-backups-<region>/exports/*",
        "arn:aws:s3:::<org>-flowsmith-<env>-backups-<region>/drills/*"
      ]
    },
    {
      "Sid": "UseBackupKey",
      "Effect": "Allow",
      "Action": ["kms:Decrypt", "kms:GenerateDataKey"],
      "Resource": "arn:aws:kms:<region>:<account>:key/<backup-cmk>"
    }
  ]
}
```

For MinIO/on-prem S3, create a dedicated service account with the same
prefix-scoped policy. Enable TLS and server-side encryption.

## 6. Backup and restore procedure

Daily on the host/runner:

```bash
# 1. Create a compressed logical dump on the persistent data volume.
python scripts/backup_db.py backup \
  --out /app/backend/data/backups \
  --keep 14

# 2. Upload with KMS encryption and a checksum manifest.
aws s3 cp /app/backend/data/backups/<file>.sql.gz \
  s3://<bucket>/postgres/$(date +%F)/ \
  --sse aws:kms --sse-kms-key-id <backup-cmk>
sha256sum /app/backend/data/backups/<file>.sql.gz \
  | aws s3 cp - s3://<bucket>/postgres/$(date +%F)/<file>.sql.gz.sha256
```

- Keep at least 14 daily backups and 12 monthly backups.
- Run a restore drill monthly into a **scratch database**; never restore over
  production without an approved change.
- The backup contains encrypted credential ciphertext, not plaintext secrets,
  but it still requires access control and encryption.
- `CREDENTIALS_ENCRYPTION_KEY` must be backed up separately. A database backup
  without the key cannot decrypt credentials.
- The app's `pg_dump` is a logical backup. If the business requires **RPO under
  24 hours**, enable managed PostgreSQL PITR/WAL archiving (or pgBackRest/WAL-G
  to S3). The app does not provide WAL-based PITR.

## 7. Workflow S3 connector (optional)

If workflows need to read/write S3, create a Flowsmith credential of type
`s3` or `aws_s3` with these fields:

```text
access_key_id
secret_access_key
bucket_name        (optional default)
region
endpoint_url       (optional; MinIO/R2/Wasabi)
```

Then use the S3 node operations `upload_file`, `download_file`, `head_object`,
`list_objects`, and `delete_object`.

Security rules:

- One IAM principal per tenant or per integration; never share root keys.
- Scope the principal to `arn:aws:s3:::<bucket>/tenant/<user_id>/*`.
- Prefer a dedicated bucket for workflows, separate from backups.
- Store keys only in Flowsmith credentials (encrypted with the keyring), not in
  workflow JSON or environment files.
- Rotate keys on a schedule; the connector uses SigV4 and supports custom
  endpoints with path-style addressing.

## 8. Sizing and growth

Current live dataset for reference: **2.8 GB compressed dump**, 8.2 GB database.
Plan:

| Item | Initial | Growth/retention |
|---|---:|---|
| PostgreSQL volume | 250 GB | Grow with executions/data tables; monitor free space |
| App data volume | 100 GB | Objects + exports; snapshot daily |
| Backup bucket | No provision | 30 daily + 12 monthly + policy retention |
| Redis | 5-10 GB | Queue metadata only; executions table is authoritative |
| S3 workflow bucket | Per workload | Lifecycle by object class; versioning as required |

## 9. IT acceptance checklist

- [ ] PostgreSQL is private, TLS-only, encrypted, backed up, and PITR-enabled
      if RPO < 24 h.
- [ ] Redis is private, TLS/auth enabled, AOF on, `noeviction`.
- [ ] App data volume is encrypted, snapshotted, and mounted at
      `/app/backend/data`.
- [ ] `MAT_BACKUP_DIR=/app/backend/data/backups` is set for app and worker.
- [ ] Backup bucket has Block Public Access, versioning, SSE-KMS, TLS-only
      policy, access logging, and lifecycle.
- [ ] Backup IAM role is prefix-scoped; no root/static admin keys.
- [ ] `CREDENTIALS_ENCRYPTION_KEY` is in KMS/Vault, backed up separately, and
      not in the database backup.
- [ ] Daily backup job + checksum manifest + failure alert are configured.
- [ ] Monthly restore drill into a scratch database is scheduled.
- [ ] No one sets `OBJECT_STORE_BACKEND=s3` until the S3 backend is implemented.
- [ ] Workflow S3 credentials are per-tenant and prefix-scoped.

## 10. What not to do

- Do not put PostgreSQL on S3/NFS or a mounted object-store filesystem.
- Do not set `OBJECT_STORE_BACKEND=s3` in this release.
- Do not use MinIO `latest` or the dev Compose profile in production.
- Do not store long-lived AWS root keys in `.env`, workflow JSON, or Git.
- Do not rely on container-local `/app/backend/backups` without a persistent
  mount or `MAT_BACKUP_DIR`.
- Do not treat a successful `pg_dump` as a restore test; run the drill.
