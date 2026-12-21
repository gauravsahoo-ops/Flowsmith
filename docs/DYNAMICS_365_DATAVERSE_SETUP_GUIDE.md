# Microsoft Dynamics 365 / Dataverse — Manual Production Setup Guide (New User)

**Audience:** A teammate or administrator who is new to FlowSmith and has no prior context about earlier trial setup. Follow each section in order.

**Goal:** Add a production-ready **Microsoft Dynamics 365 (Dataverse)** credential in FlowSmith using a Microsoft Entra application user (server-to-server / client credentials).

**What you will end up with:**

- A Power Platform **Production** environment with Dataverse
- An Entra ID App Registration with `Dynamics CRM → user_impersonation` application permission and admin consent
- A Dataverse **Application User** with an assigned security role
- A FlowSmith credential called **Microsoft Dynamics 365 Production**
- A successful **Test Connection** and smoke-test results

> **No tenant admin rights are needed for the FlowSmith user.** If you do not have Microsoft 365 / Entra / Power Platform admin permissions, ask the relevant admin to complete Sections 2–4 and send you the values listed in Section 8 through a secure channel.

---

## 0. New-User Quick Start Checklist

Before starting, make sure you know who will perform each part:

| Part | Who performs it | What they need |
|---|---|---|
| 1. FlowSmith account and login | Teammate + FlowSmith admin | FlowSmith login with access to **Credentials** |
| 2. Production Power Platform environment | Power Platform / Dynamics admin | Power Platform Administrator or equivalent |
| 3. Entra App Registration + API permission + secret | Microsoft 365 / Entra admin | Application Administrator / Cloud Application Administrator / Global Administrator |
| 4. Dataverse Application User + security role | Power Platform / Dynamics admin | Power Platform Administrator or Dataverse System Administrator |
| 5. Create and test FlowSmith credential | Teammate | Client ID, client secret, Tenant ID, Environment URL |

### Important FlowSmith role note for new users

On FlowSmith, the **Staff** role can only access Overview, Workflows, and Integrations — it **cannot open the Credentials page**.

Ask your FlowSmith administrator for an **admin/member account with credential-management access** (not a Staff account), or have an existing administrator add the credential for you.

---

## 1. FlowSmith Access for a New User

### 1.1 Obtain your account

If you are a brand-new FlowSmith user:

1. Ask your FlowSmith administrator to create/invite your user account.
2. Confirm your account role is **not** `staff` — the account must be able to open **Credentials** (admin or member account with credential permission).
3. Ask for the FlowSmith URL. In the local development environment this is:
   - **URL:** `http://localhost:5173`

### 1.2 Sign in and find Credentials

1. Open `http://localhost:5173` in your browser.
2. Sign in with your FlowSmith email and password.
3. You land on **Overview**.
4. In the left sidebar under **WORKSPACE**, click **Credentials**.
5. Confirm the page heading **Credentials** is visible.
   - If you do not see the Credentials menu item, your account may have the `staff` role. Ask your FlowSmith admin to upgrade your account role / give credential access.

### 1.3 Understand the Credentials page

- **Existing credentials:** cards listed on the page (yours and any shared with you).
- **+ New Credential** button (top right): opens the new-credential panel.
- For this guide, create a **new** credential for production; do not modify someone else's trial credential.

---

## 2. Create / Confirm the Production Environment with Dataverse

Performed by a Power Platform / Dynamics 365 administrator.

### 2.1 Open Power Platform Admin Center

1. Go to <https://admin.powerplatform.microsoft.com>.
2. Sign in with an administrator account.
3. In the left navigation, open **Manage → Environments**.

### 2.2 Create the environment

1. Click **+ New** (or confirm with the team which existing production environment should be used).
2. Configure:
   - **Type:** **Production** (use **Sandbox** only if the team wants an isolated non-production test environment)
   - **Region:** organization-approved region (e.g. India)
   - **Name:** e.g. `FlowSmith-Production` or `FlowSmith-Dataverse-Prod`
   - **Add a Dataverse data store?:** **Yes**
   - **Language:** English (United States) or organization standard
   - **Currency:** INR (₹) or organization standard
   - **Security group:** `None` for open access, or the organization's approved security group
3. If asked for an environment URL, accept the generated unique domain or enter an approved custom prefix.
4. Click **Save / Next → Save** and wait until:
   - State = **Ready**
   - Dataverse = **Yes**

> **Licensing/capacity:** Production Dataverse environments require available Power Platform/Dataverse capacity or an assigned license. If creation is blocked, the admin must allocate capacity or a license.

### 2.3 Record the environment details

Open the environment's **Details** page and record:

| Item | Your value |
|---|---|
| Environment name | `<ENVIRONMENT_NAME>` |
| Environment URL | `https://<PROD_ORG>.crm.dynamics.com` |
| Environment ID | `<ENVIRONMENT_ID>` |
| Dataverse Organization ID | `<ORGANIZATION_ID>` |
| Region | `<REGION>` |
| Business Unit | `<BUSINESS_UNIT>` |
| Security group | `None` or `<SECURITY_GROUP>` |

---

## 3. Create the Microsoft Entra ID App Registration

Performed by a Microsoft 365 / Entra ID administrator.

### 3.1 Register the application

1. Go to <https://entra.microsoft.com> → **Applications → App registrations** (or Azure Portal → **Microsoft Entra ID → App registrations**).
2. Click **New registration**.
3. Enter:
   - **Name:** `FlowSmith Dynamics 365 Connector`
   - **Supported account types:** **Accounts in this organizational directory only (single tenant)**
   - **Redirect URI:** optional for server-to-server. If delegated OAuth may also be used, add **Web** redirect URIs:
     - `http://localhost:8000/api/auth/dynamics_crm/callback`
     - `http://localhost:5173/api/auth/dynamics_crm/callback`
4. Click **Register**.
5. From the App Registration **Overview** page, copy:
   - **Application (client) ID:** `<CLIENT_ID>`
   - **Directory (tenant) ID:** `34c55657-792c-453d-b235-60d4a2e08e2b`

### 3.2 Add Dynamics CRM / Dataverse permission

For server-to-server (client credentials / application user):

1. Open the app → **API permissions** → **Add a permission**.
2. Choose **APIs my organization uses**.
3. Search for **Dynamics CRM** (Dataverse / Common Data Service, application ID `00000007-0000-0000-c000-000000000000`).
4. Choose **Application permissions**.
5. Select **`user_impersonation`**.
6. Click **Add permissions**.
7. Click **Grant admin consent for <organization>** → **Yes**.

Expected result: `Dynamics CRM → user_impersonation → Application → Granted for <organization>`.

> No Microsoft Graph permissions are required. FlowSmith calls the Dataverse Web API at `https://<PROD_ORG>.crm.dynamics.com/api/data/v9.2` using scope `https://<PROD_ORG>.crm.dynamics.com/.default`.

**Optional delegated OAuth:** Add **Dynamics CRM → Delegated permissions → `user_impersonation`**, grant admin consent, and keep the redirect URIs from Section 3.1.

### 3.3 Create a client secret

1. Open the app → **Certificates & secrets** → **New client secret**.
2. Add a description, e.g. `FlowSmith Dataverse Production`.
3. Choose an expiry (recommended: 12 months or per policy).
4. Click **Add**.
5. Immediately copy the **Value** column (not the Secret ID):
   - **Client secret value:** `<CLIENT_SECRET>`
   - **Expiry date:** `<SECRET_EXPIRY>`

> Store the secret in an approved secret manager. Never send secrets in email, chat, tickets, or screenshots.

### 3.4 If the environment uses a security group

If Section 2 selected a **Security Group**, add the App Registration's **Enterprise Application** / service principal to that group:

1. Go to **Enterprise applications**.
2. Find `FlowSmith Dynamics 365 Connector`.
3. Add it to the environment's security group.

---

## 4. Create the Dataverse Application User and Assign a Security Role

Performed by a Power Platform / Dynamics administrator.

### 4.1 Create the application user

1. Open **Power Platform Admin Center → Manage → Environments**.
2. Open the production environment.
3. Go to **S2S apps** / **Application users** (depending on UI; legacy path: Dynamics 365 → **Settings → Security → Users → Application Users → New**).
4. Click **New application user**.
5. Fill in:
   - **Application ID:** `<CLIENT_ID>`
   - **Full Name / Name:** `FlowSmith Dynamics 365 Connector`
   - **Primary Email:** optional, e.g. `dynamics-connector@<org-domain>`
   - **Business Unit:** root/default business unit or target business unit
6. Save.
7. Confirm status is **Enabled** and the Application ID exactly matches the Entra **Application (client) ID**.

### 4.2 Assign a security role

#### Option A — Initial validation (simplest)

Assign **System Administrator** to the application user:

1. Open the application user record.
2. Click **Manage Roles / Assign roles**.
3. Select **System Administrator** → Save.

Use this for the initial end-to-end test, then move to Option B if least privilege is required.

#### Option B — Least-privilege custom role

Create a custom security role named **`FlowSmith Dynamics Connector`**:

**Core Records tab** — set **Organization** level for **Create, Read, Write, Delete, Append, Append To** on:

- Account
- Contact
- Lead
- Opportunity
- Case / Incident
- Activities / Tasks / Notes (if activity tests are required)
- Any custom tables to be tested

**Customization tab** — set **Organization → Read** on:

- Entity
- Field
- Relationship
- Option Set

**Business Management tab** — set **Organization → Read** on:

- Organization
- System User
- Business Unit

Save the role, then assign it to the application user via **Manage Roles**.

> **Why metadata read is needed:** FlowSmith `list_tables` and `describe_entity` operations query Dataverse metadata (`EntityDefinitions`, `Attributes`).

### 4.3 Verify the application user

Confirm in the environment:

- Application user exists and is **Enabled**
- Application ID = `<CLIENT_ID>`
- Security role assigned
- Business unit is correct
- Enterprise App is in the environment security group (if one is configured)

---

## 5. Add the Credential in FlowSmith

Performed by the teammate/new user.

### 5.1 Open the new-credential panel

1. Sign in to FlowSmith at `http://localhost:5173`.
2. Open **Credentials** from the left sidebar.
3. Click **+ New Credential**.
4. In the **New credential** panel, find **Select Service / Type** and search/select:
   - **Microsoft Dynamics 365** (type `dynamics_crm`)

### 5.2 Open the Dynamics configuration modal

1. In the **Microsoft Dynamics 365 (Dataverse)** section, click:
   - **Configure Dynamics 365 / Connect**
2. The **Connect Microsoft Dynamics 365** modal opens with three tabs:
   - **OAuth2 (1-Click)**
   - **Service Principal (S2S)**
   - **Azure App Setup**

### 5.3 Recommended: Service Principal (S2S)

1. Select the **Service Principal (S2S)** tab.
2. Fill in:

| Field | Value |
|---|---|
| Credential Label | `Microsoft Dynamics 365 Production` |
| Organization URL | `https://<PROD_ORG>.crm.dynamics.com` |
| Azure AD Tenant ID | `34c55657-792c-453d-b235-60d4a2e08e2b` |
| Application (Client) ID | `<CLIENT_ID>` |
| Client Secret | `<CLIENT_SECRET>` |

3. Click **Save Service Principal**.
4. Confirm the credential appears in the Credentials list with a name like **Microsoft Dynamics 365 Production**.
5. Confirm the card shows **Connected** / **Verified** after testing.

FlowSmith will store an encrypted credential using:

- Auth type: `client_credentials`
- Instance URL: `https://<PROD_ORG>.crm.dynamics.com`
- Tenant ID: `34c55657-792c-453d-b235-60d4a2e08e2b`
- Client ID / Client Secret: from the App Registration
- Token scope: `https://<PROD_ORG>.crm.dynamics.com/.default`

### 5.4 Optional: OAuth2 (1-Click)

Use only if delegated OAuth was configured in Entra ID:

1. Choose **OAuth2 (1-Click)**.
2. Enter **Credential Label**, **Dynamics 365 Organization URL**, and **Directory (Tenant) ID**.
3. If app credentials are not preconfigured on the FlowSmith server, expand **Specify Custom Azure App (Client ID & Secret)** and enter `<CLIENT_ID>` and `<CLIENT_SECRET>`.
4. Click **Sign in with Microsoft 365** and approve the sign-in/consent.

---

## 6. Test Connection

### 6.1 Credential Test Connection

1. Go to **Credentials**.
2. On the `Microsoft Dynamics 365 Production` card, click **Test Connection**.
3. Expected result:

```text
Connected to Dynamics 365 (Org: <ORGANIZATION_ID>, User: <USER_ID>)
```

4. Confirm state:
   - **Connected**
   - **Verified**

### 6.2 Connector smoke tests

Create a temporary test workflow or use the Dynamics node in FlowSmith to run:

1. **whoami** — should return `user_id`, `business_unit_id`, `organization_id`.
2. **list_tables** — should return Dataverse tables.
3. **describe_entity** on `contact` — should return field metadata.
4. **query** on `accounts` with `top = 2` — should return up to two records.
5. **Create → Get → Update → Delete** a disposable contact:
   - `firstname = FlowSmith`
   - `lastname = TEST_<date>`
   - `email = flowsmith.test.<date>@example.com`

Delete the test contact after validation. Never run destructive tests on real production data.

### 6.3 Optional direct API check (PowerShell)

```powershell
$tenantId = "34c55657-792c-453d-b235-60d4a2e08e2b"
$clientId = "<CLIENT_ID>"
$clientSecret = "<CLIENT_SECRET>"
$orgUrl = "https://<PROD_ORG>.crm.dynamics.com"

$token = (Invoke-RestMethod -Method Post `
  -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" `
  -Body @{
    client_id     = $clientId
    client_secret = $clientSecret
    scope         = "$orgUrl/.default"
    grant_type    = "client_credentials"
  }).access_token

Invoke-RestMethod -Uri "$orgUrl/api/data/v9.2/WhoAmI" `
  -Headers @{ Authorization = "Bearer $token"; Accept = "application/json" }
```

---

## 7. Store and Manage the Credential Safely

- Use the credential only in workflows that need Dataverse access.
- Do not save the client secret in notes, chat, or source control.
- Set a calendar reminder before the **client secret expiry date**.
- To rotate the secret:
  1. Create a new secret in Entra ID.
  2. Edit the FlowSmith Dynamics credential and update the Client Secret.
  3. Click **Test Connection**.
  4. Delete the old secret in Entra ID after confirming the new one works.
- Use **Share Credential** in FlowSmith only when a workspace/other user needs to use the same credential; they do not need the raw secret.
- Start with **System Administrator** only for validation; move to the least-privilege custom role for production use.

---

## 8. Handoff Checklist — Values to Collect

The teammate/admin should collect these values and share them through an approved secure channel:

| Item | Value |
|---|---|
| Tenant ID | `34c55657-792c-453d-b235-60d4a2e08e2b` |
| Entra Application (Client) ID | `<CLIENT_ID>` |
| Client Secret Value | `<secure transfer only>` |
| Client Secret expiry | `<date>` |
| Production Environment URL | `https://<PROD_ORG>.crm.dynamics.com` |
| Environment Name | `<ENVIRONMENT_NAME>` |
| Environment ID | `<ENVIRONMENT_ID>` |
| Dataverse Organization ID | `<ORGANIZATION_ID>` |
| Region | `<REGION>` |
| Business Unit | `<BUSINESS_UNIT>` |
| Security Role assigned | `System Administrator` or `FlowSmith Dynamics Connector` |
| Environment Security Group | `None` or `<SECURITY_GROUP>` |
| Admin consent granted | `Yes` |
| Application user created | `Yes` |

---

## 9. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| FlowSmith shows no **Credentials** menu | Account has `staff` role | Ask FlowSmith admin for an admin/member account with credential access |
| `AADSTS50194` / single-tenant error | Tenant ID set to `common` | Use tenant GUID `34c55657-792c-453d-b235-60d4a2e08e2b` |
| `invalid_client` / `AADSTS7000215` | Wrong/expired client secret | Create a new secret and update the FlowSmith credential |
| `Authorization_RequestDenied` / insufficient privileges | Admin consent missing or wrong permission type | Add Dynamics CRM `user_impersonation` as **Application** permission and grant admin consent |
| `401 Unauthorized` from Dataverse | Application user missing, disabled, or different Client ID | Create/enable application user with exact `<CLIENT_ID>` |
| `403 Forbidden` on queries/CRUD | Security role lacks table privileges | Assign System Administrator or add Organization-level Core Records privileges |
| `list_tables` / `describe_entity` fails | Missing metadata read privileges | Grant Read on Entity, Field, Relationship, Option Set |
| `404` from Dataverse | Wrong Organization URL | Copy **Environment URL** from Power Platform Admin Center → environment Details |
| `AADSTS65001` / consent required | Permission added but not consented | Click **Grant admin consent** |
| App user cannot access environment | Security group restriction | Add app's Enterprise Application/service principal to the allowed group |

---

## Appendix A — Existing Trial Environment (Reference Only)

A trial environment exists from an earlier test. **Do not use it for production.** It expires automatically and its token/configuration is only for reference.

| Item | Value |
|---|---|
| Environment name | `trial-ind-f43ebe20` |
| Environment URL | `https://orgf17eb2b7.crm8.dynamics.com` |
| Environment ID | `22b00dd3-448a-e305-9bc9-22a0683c7fd7` |
| Organization ID | `6240d875-dafa-f111-b008-6045bd7205db` |
| Region | India |
| Type | Trial |

For production, create a new production environment and use its own URL/Environment ID/Organization ID.

---

## Appendix B — Exact Security Role Privileges Summary (for the Admin)

**Role name:** `FlowSmith Dynamics Connector`

| Tab | Entity/Privilege | Level |
|---|---|---|
| Core Records | Account, Contact, Lead, Opportunity, Case/Incident, Activity/Task/Note, custom tables — Create/Read/Write/Delete/Append/Append To | Organization |
| Customization | Entity, Field, Relationship, Option Set — Read | Organization |
| Business Management | Organization, System User, Business Unit — Read | Organization |

Assign the role to the application user in the target business unit. For the first live validation only, **System Administrator** is the fastest path.
