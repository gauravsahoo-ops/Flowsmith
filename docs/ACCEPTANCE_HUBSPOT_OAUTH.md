# Live HubSpot OAuth Acceptance Report

- **Date (UTC):** 2026-11-25
- **Environment:** HubSpot portal 248020517, OAuth app `cfg_15a0151a48b0`
- **Credential:** `cred_46acda1082c1` ("HubSpot account"), bound to
  `wf_salesforce_hubspot_contact_upsert`
- **Redirect URLs:** `http://localhost:5173/api/auth/hubspot/callback` and
  `https://flowsmith.dev.idslogic.net/api/auth/hubspot/callback`
- **Secret storage:** OAuth client ID/secret and refresh token are Fernet
  ciphertext in the credential vault; no plaintext in the database.

## Live checks

| Check | Result |
|---|---|
| OAuth authorize/callback | PASS; connection created |
| Refresh / access-token acquisition | PASS; configured server app credentials used |
| Contacts read | PASS (200) |
| Contact create | PASS (201) |
| Contact update | PASS (200; lastname/company verified) |
| Contact delete | PASS (204); test contact removed |
| Workflow binding | PASS; OAuth credential bound to the HubSpot Contact Upsert workflow |

## Scope note

The full **10/10** HubSpot connector acceptance was executed with the private
app token/PAK and covers custom-object/schema operations. This OAuth report
covers the production contact-sync path (read/create/update/delete). Custom
object/schema scopes were not granted to the OAuth app and are not claimed here.

## Related evidence

- Salesforce OAuth: `ACCEPTANCE_LIVE_SALESFORCE.md` — 10/10 PASS via OAuth.
- HubSpot connector: `ACCEPTANCE_LIVE_HUBSPOT.md` — 10/10 PASS via private token.
