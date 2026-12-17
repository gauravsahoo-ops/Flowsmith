import React from 'react'

const PROVIDER_DOCS = {
  airtable: 'https://airtable.com/create/tokens',
  anthropic: 'https://console.anthropic.com/settings/keys',
  aws_s3: 'https://console.aws.amazon.com/iam/home#/security_credentials',
  discord: 'https://discord.com/developers/applications',
  dynamics_crm: 'https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app',
  github: 'https://github.com/settings/tokens',
  gitlab: 'https://gitlab.com/-/user_settings/personal_access_tokens',
  gmail: 'https://console.cloud.google.com/apis/credentials',
  google_ads: 'https://console.cloud.google.com/apis/credentials',
  google_analytics: 'https://console.cloud.google.com/apis/credentials',
  google_books: 'https://developers.google.com/books/docs/v1/using',
  google_business_profile: 'https://developers.google.com/my-business/content/prereqs',
  google_calendar: 'https://console.cloud.google.com/apis/credentials',
  google_chat: 'https://console.cloud.google.com/apis/credentials',
  google_cloud_natural_language: 'https://cloud.google.com/natural-language/docs/setup',
  google_cloud_storage: 'https://console.cloud.google.com/apis/credentials',
  google_contacts: 'https://developers.google.com/people/quickstart/python',
  google_docs: 'https://console.cloud.google.com/apis/credentials',
  google_drive: 'https://console.cloud.google.com/apis/credentials',
  google_firebase_cloud_firestore: 'https://firebase.google.com/docs/firestore/quickstart',
  google_firebase_realtime_database: 'https://firebase.google.com/docs/database/rest/start',
  google_perspective: 'https://developers.perspectiveapi.com/s/docs-get-started',
  google_sheets: 'https://console.cloud.google.com/apis/credentials',
  google_slides: 'https://developers.google.com/slides/quickstart/python',
  google_tasks: 'https://developers.google.com/tasks/quickstart/python',
  google_translate: 'https://cloud.google.com/translate/docs/setup',
  hubspot: 'https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/oauth/working-with-oauth',
  jira: 'https://id.atlassian.com/manage-profile/security/api-tokens',
  linkedin_ads: 'https://learn.microsoft.com/en-us/linkedin/marketing/',
  linked_in: 'https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2',
  mailchimp: 'https://us1.admin.mailchimp.com/account/api/',
  meta_ads: 'https://developers.facebook.com/docs/marketing-api/guides/lead-ads/',
  facebook_graph_api: 'https://developers.facebook.com/docs/graph-api/',
  mongodb: 'https://www.mongodb.com/docs/manual/reference/connection-string/',
  mysql: 'https://dev.mysql.com/doc/refman/8.0/en/connecting.html',
  notion: 'https://www.notion.so/my-integrations',
  openai: 'https://platform.openai.com/api-keys',
  postgres: 'https://www.postgresql.org/docs/current/libpq-connect.html',
  redis: 'https://redis.io/docs/latest/operate/oss_and_stack/management/security/acl/',
  salesforce: 'https://help.salesforce.com/s/articleView?id=sf.connected_app_create.htm',
  sendgrid: 'https://app.sendgrid.com/settings/api_keys',
  shopify: 'https://shopify.dev/docs/apps/auth',
  slack: 'https://api.slack.com/apps',
  stripe: 'https://dashboard.stripe.com/apikeys',
  telegram: 'https://core.telegram.org/bots#how-do-i-create-a-bot',
  twilio: 'https://console.twilio.com',
  whatsapp: 'https://developers.facebook.com/apps/',
  wordpress: 'https://developer.wordpress.org/rest-api/using-the-rest-api/authentication/',
  zendesk: 'https://support.zendesk.com/hc/en-us/articles/4408889192858',
}

const PROVIDER_STEPS = {
  hubspot: [
    'Use Connect HubSpot for OAuth, or create a private app in the test portal.',
    'Grant CRM contact/company/deal read and write scopes plus schema read.',
    'For a private app, copy the access token into private_token and set oauth=false.',
  ],
  salesforce: [
    'Use a fresh Developer Edition or Scratch Org; the current dev org may be out of storage.',
    'Create a Connected App with callback https://<PUBLIC_URL>/api/auth/salesforce/callback and scopes api, refresh_token, offline_access.',
    'Use Connect Salesforce, or paste instance_url, client_id, client_secret, and refresh_token manually.',
    'Run Test Connection, then a small SOQL query before any write test.',
  ],
  google_sheets: [
    'Enable the Google Sheets API and Google Drive API in a Google Cloud project.',
    'Option A (OAuth): create an OAuth web client, authorize with a Google account, and paste its refresh token.',
    'Option B (Service account): create a service account and JSON key, paste the full JSON into "Service Account JSON", and share target spreadsheets with the service-account email. On personal Google Drive, paste the spreadsheet ID directly instead of using the picker.',
    'Use spreadsheets + drive.file scopes (or grant Sheet access to the account), then Test Connection before running workflows.',
    'If the OAuth app is in Testing mode, refresh tokens can expire after 7 days.',
  ],
  wordpress: [
    'Use a self-hosted WordPress staging site over HTTPS with the REST API enabled.',
    'Create a dedicated user and an Application Password (Users > Profile > Application Passwords).',
    'Enter username and the application password here; set host (without https://) in the WordPress node.',
    'Use Editor for posts/pages; Administrator only if user operations are required.',
  ],
  mailchimp: [
    'Mailchimp > Account > Extras > API keys > Create A Key.',
    'The key ends with -usXX; the datacenter is inferred but can be overridden.',
    'Use a dedicated test audience and copy its list ID for workflow tests.',
  ],
  meta_ads: [
    'Create a Meta app for the test Page and request leads_retrieval, pages_show_list, and pages_read_engagement.',
    'Obtain a Page access token from GET /me/accounts and use it as access_token.',
    'Set static_token=true and a future epoch in expires_at so the Page token is used directly.',
    'For real-time leads, add the Facebook Lead Ads Trigger and subscribe the Page webhook to leadgen.',
    'Use the Lead Ads Testing Tool to submit a test lead before production review.',
  ],
  facebook_graph_api: [
    'Create a Meta app and obtain a user access token with the Page permissions you need.',
    'For Page operations, use the Page access token from GET /me/accounts.',
    'Use static_token=true and a future expires_at for a long-lived Page token.',
  ],
  google_ads: [
    'Apply for a Google Ads developer token in the Google Ads API Center.',
    'Create a Google Cloud OAuth client with the adwords scope and obtain a refresh token.',
    'Enter client_id, client_secret, refresh_token, developer_token, and the customer ID.',
    'Start read-only: list_accessible_customers and a small GAQL SELECT.',
  ],
  dynamics_crm: [
    'Create a Dynamics 365 trial and an Azure Entra app registration.',
    'Grant Dynamics CRM user_impersonation (delegated) or application permission with admin consent.',
    'Assign an application user and a least-privilege security role in Dataverse.',
    'Use auth_type=client_credentials with tenant_id, client_id, client_secret, and instance_url.',
  ],
  linkedin_ads: [
    'Marketing Developer Platform access is required; Lead Sync is a separate approval.',
    'Request scopes r_ads, rw_ads for ads, and r_marketing_leadgen_automation for lead responses.',
    'Complete the OAuth flow and paste the access token, plus client_id/client_secret/refresh_token where available.',
    'The connector sends LinkedIn-Version and X-Restli-Protocol-Version automatically.',
    'Start read-only: list_ad_accounts, list_campaigns, then list_lead_form_responses.',
  ],
  linked_in: [
    'Create a LinkedIn app and request the openid and profile scopes.',
    'Complete the OAuth flow outside Flowsmith and paste the access token.',
    'This connector is read-only OIDC userinfo; LinkedIn Ads is a separate connector and requires partner approval.',
  ],
  google_analytics: [
    'Enable the Google Analytics Data API and create an OAuth web client.',
    'Use the analytics.readonly scope and authorize with an account that can read the GA4 property.',
    'Paste the refresh token and set the numeric GA4 property ID (not the G- measurement ID).',
    'Start with get_metadata, then run a small report.',
  ],
}

function requiredFieldNames(schema) {
  if (!schema) return []
  const required = schema.required || []
  const props = schema.properties || {}
  if (required.length) return required.filter((name) => props[name])
  return Object.keys(props).filter((name) => {
    const prop = props[name]
    return !prop?.default || prop.required
  })
}

function fieldLabel(schema, name) {
  const prop = schema?.properties?.[name] || {}
  const title = prop.title || name.replace(/_/g, ' ')
  const description = prop.description ? ` — ${prop.description}` : ''
  return `${title}${description}`
}

function serviceAccountSteps(providerName, docsUrl) {
  const consoleStep = docsUrl
    ? `Open the provider console or documentation: ${docsUrl}`
    : `Open ${providerName}'s developer/API settings and locate the service-account section.`
  return [
    consoleStep,
    'Create a service account for Flowsmith and grant only the roles needed for this integration.',
    'Create a JSON key for the service account, then copy project_id, client_email, private_key, and token_uri.',
    'Enable the required API for the project (for example Firestore or Realtime Database).',
    'Save the credential and run Test Connection before using it in production.',
  ]
}

function genericSteps(authMethod, providerName, docsUrl) {
  const auth = String(authMethod || '').toLowerCase()
  const consoleStep = docsUrl
    ? `Open the provider console or documentation: ${docsUrl}`
    : `Open ${providerName}'s developer/API settings and locate the credential or app section.`
  if (auth.includes('oauth')) {
    return [
      consoleStep,
      'Create an OAuth app (or use the provider’s existing app) and add the redirect URL shown by Flowsmith if the provider requires one.',
      'Grant only the scopes needed for your workflow; read-only is enough for read steps.',
      'Copy the client ID and client secret (or start the provider’s consent flow when Flowsmith offers it).',
      'Save the credential, run Test Connection, then reconnect after adding or changing scopes.',
    ]
  }
  if (auth.includes('basic') || auth.includes('username')) {
    return [
      consoleStep,
      'Use the account username and password, or create an app-specific password if the provider requires one.',
      'Confirm the account has API access and the minimum role needed for your workflow.',
      'Save the credential and run Test Connection before using it in production.',
    ]
  }
  if (auth.includes('database') || auth.includes('dsn') || auth.includes('connection')) {
    return [
      consoleStep,
      'Create a least-privilege database user for Flowsmith; avoid the database owner account.',
      'Copy the connection string or host, port, database, username, and password.',
      'Allow the Flowsmith host/IP in the database firewall if required.',
      'Save the credential and run Test Connection.',
    ]
  }
  return [
    consoleStep,
    'Create an API key or access token with the minimum permissions required.',
    'Copy the token/secret immediately; providers often show it only once.',
    'Paste it into the required field, save, and run Test Connection.',
    'Rotate the token on your normal schedule and update the credential when it changes.',
  ]
}

export default function CredentialSetupGuide({ credentialType }) {
  if (!credentialType) return null
  const type = credentialType.type || ''
  const name = credentialType.name || type.replace(/_/g, ' ')
  const schema = credentialType.parameters_schema
  const ui = credentialType.ui || {}
  const docsUrl = ui.docs_url || PROVIDER_DOCS[type] || ''
  const fields = requiredFieldNames(schema)
  const isServiceAccount = fields.includes('client_email') && fields.includes('private_key')
  const steps = PROVIDER_STEPS[type] || (isServiceAccount
    ? serviceAccountSteps(name, docsUrl)
    : genericSteps(credentialType.auth_method, name, docsUrl))

  return (
    <section
      className="card"
      style={{ padding: '16px 18px', marginTop: 4, gridColumn: '1 / -1', width: '100%', boxSizing: 'border-box', background: 'var(--panel-2)', border: '1px solid var(--border-strong)' }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap', marginBottom: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1-2.5-2.5Z" />
            <path d="M6 6h10" />
            <path d="M6 10h10" />
          </svg>
          <strong style={{ fontSize: 13 }}>Setup guide: {name}</strong>
        </div>
        <span className="badge" style={{ fontSize: 10 }}>
          {ui.flow_label || 'Setup checklist'}
        </span>
      </div>

      <p className="hint" style={{ fontSize: 12, margin: '0 0 10px' }}>
        Authentication method: <strong>{credentialType.auth_method || 'API credentials'}</strong>.
        {' '}Secrets are encrypted at rest; they are never returned by the API or written to logs.
      </p>

      <ol style={{ margin: '0 0 10px 18px', padding: 0, fontSize: 12, lineHeight: 1.65, color: 'var(--text-secondary)' }}>
        {steps.map((step, index) => (
          <li key={index}>{step}</li>
        ))}
      </ol>

      {fields.length > 0 && (
        <div style={{ fontSize: 12, marginBottom: 8 }}>
          <strong>Required fields</strong>
          <ul style={{ margin: '4px 0 0 18px', padding: 0, lineHeight: 1.6, color: 'var(--text-secondary)' }}>
            {fields.map((field) => (
              <li key={field}>{fieldLabel(schema, field)}</li>
            ))}
          </ul>
        </div>
      )}

      {Array.isArray(ui.scopes) && ui.scopes.length > 0 && (
        <div style={{ fontSize: 12, marginBottom: 8 }}>
          <strong>Required scopes / permissions</strong>
          <ul style={{ margin: '4px 0 0 18px', padding: 0, lineHeight: 1.6, color: 'var(--text-secondary)' }}>
            {ui.scopes.map((scope) => (
              <li key={scope}><code>{scope}</code></li>
            ))}
          </ul>
        </div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', fontSize: 12 }}>
        {docsUrl && (
          <a href={docsUrl} target="_blank" rel="noopener noreferrer" className="linklike">
            Provider documentation
          </a>
        )}
        <span className="hint">After saving, use Test Connection before running a production workflow.</span>
      </div>
    </section>
  )
}
