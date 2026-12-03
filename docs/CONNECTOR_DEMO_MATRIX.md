# Connector Demo & Sandbox Matrix — 2026-11-19

Two ways to test live:

1. **No account needed** — I can start a real local service in Docker.
2. **Free developer sandbox/trial** — you create the account, then send me the
   API key/token and tenant URL.

I cannot create SaaS accounts autonomously because most require email/phone
verification, CAPTCHA, and accepting vendor terms.

## 1. No account needed — I can start these now

| Connector | Local service | Status |
|---|---|---|
| PostgreSQL | existing `mat-postgres` | **Live certified** |
| Redis | existing `mat-redis` | **Live certified** |
| SQLite | local file | **Live certified** |
| S3 / Object Storage | MinIO container | **Live certified** |
| RabbitMQ | `rabbitmq:3-alpine` | **Live certified** |
| MQTT | `eclipse-mosquitto:2` | **Live certified** |
| MySQL | `mysql:8.4` container | **Live certified** |
| MongoDB | `mongo:7` container | **Live certified** |
| Microsoft SQL Server | `mssql/server:2022` container | **Live certified** |
| Apache Kafka | `apache/kafka:3.9.0` KRaft container | **Live certified** |
| Oracle Database | `gvenzl/oracle-free:23-slim` container | **Live certified** |
| LDAP | `osixia/openldap` image already present | Can start (auth only, not a connector) |
| CSV Parser | local CSV/TSV files | Already contract-tested |

## 2. Free developer sandbox — recommended

| Connector | Demo facility | Where | What to send me |
|---|---|---|---|
| **Stripe** | Test mode, no real money | dashboard.stripe.com/register | Test secret key (`sk_test_...`) |
| **GitHub** | Free account + PAT | github.com/signup → Settings → Developer settings → PAT | PAT with repo scope |
| **Jira** | Free Atlassian Cloud site | atlassian.com/software/jira/free | Site URL + email + API token |
| **Notion** | Free personal + integration | notion.so/my-integrations | Integration token + page/database ID |
| **Airtable** | Free plan + PAT | airtable.com/signup → Developer hub | PAT + base ID |
| **Slack** | Free workspace + app | api.slack.com/apps | Bot token (`xoxb-...`) |
| **Google Gmail / Drive / Sheets / Calendar / Docs** | Google Cloud free quotas | console.cloud.google.com | OAuth client + refresh token or service account JSON |
| **Google BigQuery** | Sandbox, no card | console.cloud.google.com/bigquery | Service account JSON + project ID |
| **Microsoft Outlook / Teams** | Microsoft 365 Developer Program | developer.microsoft.com/microsoft-365/dev-program | Tenant ID + client ID/secret |
| **Microsoft Dynamics 365** | 30-day trial | dynamics.microsoft.com/trial | Instance URL + OAuth app credentials |
| **Twilio** | Trial credit | twilio.com/try-twilio | Account SID + auth token |
| **Twilio SendGrid** | Free tier | signup.sendgrid.com | API key + verified sender |
| **Zendesk** | Free trial | zendesk.com/register | Subdomain + email + API token |
| **Freshdesk** | Free plan/trial | freshworks.com/freshdesk/free | Domain + API key |
| **Freshsales** | Free trial | freshworks.com/freshsales | Domain + API key |
| **Intercom** | Free trial | intercom.com/try-intercom | Access token |
| **Monday.com** | Free plan | monday.com | API token |
| **Asana** | Free plan | asana.com/create-account | PAT |
| **Trello** | Free plan | trello.com/signup | API key + token |
| **ClickUp** | Free plan | clickup.com/signup | PAT |
| **Calendly** | Free plan | calendly.com/signup | Personal access token |
| **Zoom** | Free account + Server-to-Server OAuth app | marketplace.zoom.us | Account ID + client ID/secret |
| **Box** | Free developer account | developer.box.com | Client ID/secret or developer token |
| **Dropbox** | Free developer app | dropbox.com/developers/apps | App key/secret + refresh token |
| **DocuSign** | Free developer sandbox | developers.docusign.com | Integration key + account ID + access token |
| **QuickBooks** | Free developer sandbox | developer.intuit.com | Client ID/secret + company/realm ID + refresh token |
| **Xero** | Free developer demo company | developer.xero.com | Client ID/secret + tenant ID + refresh token |
| **Zoho CRM** | Free trial | zoho.com/crm | API domain + client ID/secret + refresh token |
| **Pipedrive** | 14-day trial | pipedrive.com | Company domain + API token |
| **ActiveCampaign** | Free trial | activecampaign.com/trial | API URL + API key |
| **Brevo** | Free tier | brevo.com | API key |
| **Mailchimp** | Free tier | mailchimp.com | API key + server prefix |
| **Coda** | Free plan | coda.io | API token + doc ID |
| **Linear** | Free plan | linear.app | API key |
| **GitLab** | Free account | gitlab.com | PAT |
| **Bitbucket** | Free account | bitbucket.org | App password |
| **PagerDuty** | Free trial | pagerduty.com/free-trial | API token |
| **ServiceNow** | Free developer instance | developer.servicenow.com | Instance URL + username/password |
| **Shopify** | Free Partner development store | shopify.com/partners | Store domain + admin API token |
| **Supabase** | Free project | supabase.com | Project URL + service role key |
| **Pinecone** | Free tier | pinecone.io | API key + index name |
| **Sentry** | Free tier | sentry.io | Auth token + org/project slug |
| **Resend** | Free tier | resend.com | API key |
| **Snowflake** | 30-day trial | signup.snowflake.com | Account URL + user/password |
| **MongoDB Atlas** | Free M0 | mongodb.com/cloud/atlas/register | Connection URI |
| **WhatsApp** | Meta developer test number | developers.facebook.com | Phone number ID + access token |
| **Typeform** | Free plan | typeform.com | Personal access token |
| **Todoist** | Free plan | todoist.com | API token |

## 3. Paid / no free public sandbox

| Connector | Situation |
|---|---|
| **Salesforce** | Developer org exists, but `DataStorageMB` is 0/5; writes fail. Needs scratch/sandbox/paid org with storage. |
| **SAP S/4HANA** | Partner/tenant only |
| **Workday** | Tenant only |
| **Oracle NetSuite ERP** | Partner/tenant only |
| **OpenAI / Anthropic / Gemini** | API keys are paid (free credits sometimes) |

Oracle Database and Apache Kafka are no longer in this group: both were
live-certified on 2026-11-20 against local containers.

## 4. Additional free/trial candidates among mock-only native connectors

These are not Contract-certified yet, but they have a public free tier, trial,
developer sandbox, or self-hosted option. Confirm vendor terms before testing.

| Connector | Free option | Notes |
|---|---|---|
| Agile CRM | Trial | CRM |
| Copper | Trial | CRM |
| Keap | Trial | CRM |
| Salesmate | Trial | CRM |
| Affinity | Trial | CRM |
| Clearbit | Free tier | Limited credits |
| Hunter | Free tier | Limited searches |
| Uplead | Trial | Lead data |
| Dropcontact | Trial | Enrichment |
| Lemlist | Trial | Outreach |
| HighLevel | Trial | CRM/marketing |
| Freshworks CRM | Trial | CRM |
| Monica CRM | Self-hosted | Open source |
| Odoo | Self-hosted | ERP/CRM |
| ERPNext | Self-hosted | ERP |
| ConvertKit | Free tier | Email marketing |
| GetResponse | Free tier | Email marketing |
| MailerLite | Free tier | Email marketing |
| Mailgun | Trial | Transactional email |
| Mailjet | Free tier | Email |
| Customer.io | Trial | Automation |
| Iterable | Trial | Marketing |
| Mautic | Self-hosted | Marketing automation |
| Vero | Trial | Messaging |
| Tapfiliate | Trial | Affiliate |
| Brandfetch | Free tier | Brand data |
| APITemplate.io | Trial | Image/PDF generation |
| Bannerbear | Trial | Image generation |
| E-goi | Free tier | Marketing |
| Emelia | Trial | Outreach |
| PhantomBuster | Trial | Automation |
| BambooHR | Trial | HR |
| Clockify | Free tier | Time tracking |
| Harvest | Trial | Time tracking |
| Confluence | Free plan | Docs |
| Figma | Free plan | Design |
| KoBoToolbox | Free/self-hosted | Forms |
| SurveyMonkey | Trial | Surveys |
| Jotform | Free tier | Forms |
| Formstack | Trial | Forms |
| Wufoo | Trial | Forms |
| Webflow | Free plan | CMS |
| Bubble | Free plan | No-code apps |
| Adalo | Free plan | No-code apps |
| Stackby | Free plan | Spreadsheet DB |
| Baserow | Free/self-hosted | Database |
| NocoDB | Self-hosted | Database |
| SeaTable | Free/self-hosted | Database |
| Grist | Self-hosted | Database |
| Nextcloud | Self-hosted | Files |
| Wekan | Self-hosted | Kanban |
| Taiga | Self-hosted | Project management |
| Twake | Self-hosted | Collaboration |
| Mattermost | Self-hosted | Chat |
| RocketChat | Self-hosted | Chat |
| Zulip | Self-hosted | Chat |
| Matrix | Self-hosted | Chat |
| Home Assistant | Self-hosted | Automation |
| Telegram | Free | Bot API |
| Line | Free | Messaging API |
| Vonage | Trial | SMS/voice |
| Plivo | Trial | SMS/voice |
| MessageBird | Trial | SMS |
| Mocean | Trial | SMS |
| seven (SMS77) | Trial | SMS |
| Pushover | Trial | Notifications |
| Pushbullet | Free tier | Notifications |
| Pushcut | Trial | Notifications |
| SIGNL4 | Trial | Alerts |
| Gotify | Self-hosted | Notifications |
| Help Scout | Trial | Support |
| Drift | Trial | Chat |
| Gong | Trial | Revenue intelligence |
| HaloPSA | Trial | PSA |
| SyncroMSP | Trial | MSP |
| Chargebee | Trial | Billing |
| Paddle | Sandbox | Billing |
| PayPal | Sandbox | Payments |
| Wise | Sandbox | Payments |
| Invoice Ninja | Self-hosted | Invoicing |
| Marketstack | Free tier | Market data |
| CircleCI | Free tier | CI |
| Jenkins | Self-hosted | CI |
| Netlify | Free tier | Hosting |
| Cloudflare | Free tier | DNS/security |
| Databricks | Trial | Data platform |
| Okta | Developer free | Identity |
| MISP | Self-hosted | Threat intel |
| TheHive | Self-hosted | Security |
| Venafi | Trial | TLS |
| SecurityScorecard | Free rating | Security |
| urlscan.io | Free tier | URL scanning |
| UptimeRobot | Free tier | Monitoring |
| Splunk | Free trial | Observability |
| Grafana | Self-hosted | Observability |
| Metabase | Self-hosted | BI |
| PostHog | Free tier | Analytics |
| Segment | Free tier | CDP |
| Mistral AI | Free tier | AI |
| Jina AI | Free tier | AI |
| Perplexity | Paid API | AI |

## 5. What remains

The rest of the native entries are utility nodes/triggers or enterprise
connectors with no public free sandbox (SAP, Workday, NetSuite, Oracle,
ServiceNow production, etc.).



## Fastest next wins

1. **Stripe** - test key, no money, very fast.
2. **GitHub** — PAT, read-only tests.
3. **Jira** — free site + API token.
4. **Notion** — integration token.
5. **Airtable** — PAT + base.
6. **Slack** — bot token.

MySQL, MongoDB, SQL Server, Kafka, and Oracle are already live-certified with
local containers; no account is needed for those.
