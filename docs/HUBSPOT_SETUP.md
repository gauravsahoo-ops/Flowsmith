# HubSpot Setup Guide

**Last verified:** 2026-12-01 against HubSpot's official OAuth, scopes, app, and
service-key documentation.

Flowsmith supports two HubSpot authentication methods. OAuth 2.0 is recommended
for production and multi-portal use. A service key (HubSpot's current name for a
private app access token) is appropriate for a single portal or a quick test.

## Option A — OAuth 2.0 (recommended)

1. Sign in to your HubSpot developer account at
   [developers.hubspot.com](https://developers.hubspot.com), then create an app
   or a project containing an app. Open the app's **Auth** tab.
2. Add this exact callback URL under **Redirect URLs**:
   `https://<your-flowsmith-host>/api/auth/hubspot/callback`
   HubSpot requires an exact match. Production callbacks must use `https`; plain
   `http` is allowed only for `localhost`, and IP addresses are not supported.
3. Add the required scopes:
   - `oauth`
   - `crm.objects.contacts.read`
   - `crm.objects.contacts.write`
   - `crm.objects.companies.read`
   - `crm.objects.companies.write`
   - `crm.objects.deals.read`
   - `crm.objects.deals.write`
   - `crm.objects.tickets.read`
   - `crm.objects.tickets.write`
   - `crm.objects.products.read`
   - `crm.objects.products.write`
   - `crm.objects.owners.read`
   - `crm.schemas.contacts.read`
   - `crm.schemas.companies.read`
   - `crm.schemas.deals.read`
4. Optional scopes:
   - Custom objects (Enterprise only): `crm.objects.custom.read`,
     `crm.objects.custom.write`, `crm.schemas.custom.read`
   - Quotes: `crm.objects.quotes.read`, `crm.objects.quotes.write`,
     `crm.schemas.quotes.read`
   Add optional scopes to both the HubSpot app and `HUBSPOT_SCOPES`. A required
   custom-object scope will make installation fail on a non-Enterprise portal.
5. Copy the **Client ID** and **Client Secret** from the Auth tab into
   Flowsmith's HubSpot OAuth tab, then click **Connect with HubSpot**.
6. After consent, Flowsmith stores the refresh token encrypted and refreshes
   access tokens automatically. Reconnect after adding scopes.

The default `HUBSPOT_SCOPES` in `backend/app/config.py` matches the required
scopes above. If you override `HUBSPOT_SCOPES`, keep the list in sync with the
app's required scopes.

## Option B — Service key / private app token

1. In HubSpot, open **Development > Keys > Service keys**.
2. Click **Create service key**, enter a name, and click **Add new scope**.
3. Select the same scopes listed above. Service keys can call REST APIs only;
   they cannot authenticate webhooks, UI extensions, or other developer-platform
   features.
4. Click **Create**, open the key, click **Show**, then **Copy**.
5. In Flowsmith, open the HubSpot credential, choose the **Service Key** tab,
   paste the key, and save. Tokens normally start with `pat-na1-` (North
   America) or `pat-eu1-` (Europe).
6. Rotate the key every 3–6 months (automatic rotation is available in HubSpot)
   and update the Flowsmith credential immediately after rotation. An account
   can have at most 100 combined project apps, service keys, and MCP connectors.

Service keys require Super Admin or the Developer tools access permission.

## Troubleshooting

- **Redirect URI mismatch:** the value in the HubSpot app must exactly match the
  Flowsmith callback URL.
- **403 / missing permissions:** add the scope in HubSpot, save the app, and
  reconnect the credential.
- **401 / revoked token:** copy the current service key again or rotate it.
- **Custom objects fail:** custom-object scopes require an Enterprise portal.
- **Changed scopes:** reconnect OAuth credentials so HubSpot issues a token with
  the new permissions.

## Official sources

- [Working with OAuth](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/oauth/working-with-oauth)
- [Scope reference](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/scopes)
- [Create an app](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/create-an-app)
- [Make API requests using a service key](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/account-service-keys)
- [Manage apps in HubSpot](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/manage-apps-in-hubspot)
