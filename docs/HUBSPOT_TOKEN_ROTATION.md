# HubSpot Token Rotation Runbook

**Status:** Required security action. The historical token was removed from the
tracked file and a pre-commit scanner was added, but an issued credential stays
valid until it is revoked at the provider. This runbook must be completed in the
HubSpot portal.

## 1. Create the replacement credential

1. Open HubSpot **Development > Keys > Service keys**.
2. Create a new service key (or rotate the existing key's token).
3. Grant only the scopes required for the launch:
   - `crm.objects.contacts.read`
   - `crm.objects.companies.read` (if company sync is enabled)
   - `crm.schemas.custom.read` (custom-object discovery)
   - `crm.objects.custom.read` (custom-object record reads)
   - `crm.schemas.custom.write` and `crm.objects.custom.write` only if the app
     must create custom objects/records (the acceptance harness uses these for
     its disposable test object)
   - any other write scopes explicitly approved for the launch tenant.
4. Copy the new key directly into the operator secret store or
   `backend/.env.hubspot-live-acceptance`; never into a tracked file.

## 2. Verify before revoking the old credential

```powershell
.venv\Scripts\python.exe scripts\live_hubspot_acceptance.py
```

Expected: credential read **PASS**, schema discovery **PASS**, custom-object read
**PASS** when `HUBSPOT_ACCEPTANCE_OBJECT` names a real object. A missing custom
object is reported as SKIPPED, not PASS.

**Custom-object status:** the certification key now has
`crm.schemas.custom.write` and `crm.objects.custom.write`; the full-stack
acceptance passed **10/10** and its test contact, custom records, and disposable
schema were removed. Rotate/deactivate the certification key after the run. The
historical token revocation in step 3 remains required.

Then run one application workflow that reads/writes a test contact through the
credential vault.

## 3. Revoke the old credential

1. In the old service key page, **delete/rotate the old key**.
2. Confirm the old token no longer authenticates (the new acceptance run uses
   only the replacement).
3. If the old token was committed to Git history, treat it as compromised even
   after revocation; do not rewrite history without a coordinated repository
   decision.

## 4. Record evidence

- Date/time of rotation.
- HubSpot service key name and scopes (not the key).
- Acceptance result and workflow execution ID.
- Person who performed the revocation.

## 5. Local cleanup completed 2026-11-25

- Removed the shared token from `backend/.env.hubspot-live-acceptance` and all
  local backup/temp copies.
- Deleted the unused shared-token app credential and renamed the
  workflow-bound credential to **HubSpot account (reconnect required)**; its
  private/refresh tokens were replaced with an invalid placeholder.
- Removed the disposable custom object and all test records from the portal.

**App reconnect check (2026-11-25):** the workflow-bound credential
`cred_f18248de99fc` ("HubSpot account") reads contacts and schemas successfully,
but its token hash matches the shared certification key (`f4e0134d950f`). This
is the old shared token, not a replacement, and it still authenticates. Create a
genuinely new PAK/private-app token, update the credential, then revoke the old
key. B5 remains in progress until the new token is verified and the old key is
deactivated.

## 6. Portal action still required

The local cleanup cannot revoke a token at HubSpot. Complete this in the
HubSpot UI:

1. Open **Settings → > Keys → Service keys** and rotate/delete the
   private-app token used for the acceptance run.
2. Deactivate the shared **Personal Access Key** used for the certification.
3. Revoke the historical token from step 3 above.
4. Create the replacement credential with the launch scopes (see section 1),
   store it outside the repository, then reconnect **HubSpot account
   (reconnect required)** in the app and run one read/write smoke workflow.
5. Record the date, app/key ID, scopes, acceptance result, and the person who
   performed the revocation.

Until steps 1–3 are recorded, gate B5 remains in progress.
