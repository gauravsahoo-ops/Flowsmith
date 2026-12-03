# Live Connector Certification

- **Generated:** 2026-12-02T08:04:30.908205+00:00
- **Harness:** `1.0.0`
- **Mode:** live network probes only
- **Per-probe timeout:** 30.0s
- **Report schema:** `1.0.0`

> **Contract and mock test suites are not live certification.** A PASS below requires a real request to the provider and a validated response shape. Missing credentials are SKIPPED, never PASS. Network and provider failures are FAIL (or SKIPPED when the connector reports missing configuration/dependencies) with a sanitized reason.

## Summary

| PASS | FAIL | SKIPPED | TOTAL |
|---:|---:|---:|---:|
| 15 | 0 | 1 | 16 |

### Skips

- **coin_gecko**: no credential configuration provided for 'coin_gecko'; connector requires one of: api_key (use --config; the probe was not run)

## Results by implementation kind

### native (16)

PASS: 15 | FAIL: 0 | SKIPPED: 1

| Connector | Operation | Target host | Auth requirement | Status | Latency | HTTP | Response shape | Error class | Reason |
|---|---|---|---|---|---:|---:|---|---|---|
| `coin_gecko` | `ping_server` | `api.coingecko.com` | api_key (x-cg-demo-api-key header per native connector spec) | **SKIPPED** | - |  | `` | `SKIPPED` | no credential configuration provided for 'coin_gecko'; connector requires one of: api_key (use --config; the probe was not run) |
| `dummy_json` | `listproducts` | `dummyjson.com` | none | **PASS** | 970 ms | 200 | `{"data":{"keys":["limit","products","skip","total"],"type":"object"},"keys":["connector","data","operation","status_c...` | `NONE` |  |
| `frankfurter` | `get_latest` | `api.frankfurter.dev` | none | **PASS** | 571 ms | 200 | `{"data":{"keys":["amount","base","date","rates"],"type":"object"},"keys":["connector","data","operation","status_code...` | `NONE` |  |
| `httpbin` | `get_json` | `httpbin.org` | none | **PASS** | 1869 ms | 200 | `{"data":{"keys":["slideshow"],"type":"object"},"keys":["connector","data","operation","status_code","success"],"type"...` | `NONE` |  |
| `json_placeholder` | `getpost` | `jsonplaceholder.typicode.com` | none | **PASS** | 681 ms | 200 | `{"data":{"keys":["body","id","title","userId"],"type":"object"},"keys":["connector","data","operation","status_code",...` | `NONE` |  |
| `open_meteo` | `get_v1_forecast` | `api.open-meteo.com` | none | **PASS** | 748 ms | 200 | `{"data":{"keys":["current","current_units","elevation","generationtime_ms","latitude","longitude","timezone","timezon...` | `NONE` |  |
| `open_meteo_air` | `get_v1_air_quality` | `air-quality-api.open-meteo.com` | none | **PASS** | 851 ms | 200 | `{"data":{"keys":["current","current_units","elevation","generationtime_ms","latitude","longitude","timezone","timezon...` | `NONE` |  |
| `open_meteo_climate` | `get_v1_climate` | `climate-api.open-meteo.com` | none | **PASS** | 862 ms | 200 | `{"data":{"keys":["daily","daily_units","elevation","generationtime_ms","latitude","longitude","timezone","timezone_ab...` | `NONE` |  |
| `open_meteo_elevation` | `get_v1_elevation` | `api.open-meteo.com` | none | **PASS** | 228 ms | 200 | `{"data":{"keys":["elevation"],"type":"object"},"keys":["connector","data","operation","status_code","success"],"type"...` | `NONE` |  |
| `open_meteo_ensemble` | `get_v1_ensemble` | `ensemble-api.open-meteo.com` | none | **PASS** | 677 ms | 200 | `{"data":{"keys":["elevation","generationtime_ms","hourly","hourly_units","latitude","longitude","timezone","timezone_...` | `NONE` |  |
| `open_meteo_flood` | `get_v1_flood` | `flood-api.open-meteo.com` | none | **PASS** | 862 ms | 200 | `{"data":{"keys":["daily","daily_units","elevation","generationtime_ms","latitude","longitude","timezone","timezone_ab...` | `NONE` |  |
| `open_meteo_historical_weather` | `get_v1_archive` | `archive-api.open-meteo.com` | none | **PASS** | 1017 ms | 200 | `{"data":{"keys":["daily","daily_units","elevation","generationtime_ms","latitude","longitude","timezone","timezone_ab...` | `NONE` |  |
| `open_meteo_marine` | `get_v1_marine` | `marine-api.open-meteo.com` | none | **PASS** | 871 ms | 200 | `{"data":{"keys":["elevation","generationtime_ms","hourly","hourly_units","latitude","longitude","timezone","timezone_...` | `NONE` |  |
| `open_meteo_seasonal` | `get_v1_seasonal` | `seasonal-api.open-meteo.com` | none | **PASS** | 1279 ms | 200 | `{"data":{"keys":["daily","daily_units","elevation","generationtime_ms","latitude","longitude","timezone","timezone_ab...` | `NONE` |  |
| `open_notify` | `astros` | `api.open-notify.org` | none | **PASS** | 644 ms | 200 | `{"data":{"keys":["message","number","people"],"type":"object"},"keys":["connector","data","operation","status_code","...` | `NONE` |  |
| `poke_api` | `pokemon_list` | `pokeapi.co` | none | **PASS** | 454 ms | 200 | `{"data":{"keys":["count","next","previous","results"],"type":"object"},"keys":["connector","data","operation","status...` | `NONE` |  |

## Run

From the repository root:

```powershell
.venv\Scripts\python.exe backend\scripts\live_connector_certification.py --all-public
.venv\Scripts\python.exe backend\scripts\live_connector_certification.py --connector github --config cert.json
.venv\Scripts\python.exe backend\scripts\live_connector_certification.py --all-public --dry-run
```

Options: `--connector KEY` (repeatable), `--all-public`, `--config PATH` (JSON/YAML), `--report PATH`, `--markdown PATH`, `--timeout SECONDS`, `--dry-run`.

Credentials file (values may use `${ENV_VAR}` placeholders):

```json
{
  "connectors": {
    "github": {"credentials": {"access_token": "${GITHUB_TOKEN}"}}
  }
}
```

## Scope

- Public probes use the connectors' fixed read-only operations against their documented public endpoints.
- Enterprise probes are config-driven and read-only: connector `test_connection` calls, AWS IAM `list_users`, or S3 `ListBuckets`.
- Enterprise keys: `salesforce`, `hubspot`, `aws_iam`, `s3`, `postgres`, `mysql`, `mongodb`, `redis`, `slack`, `jira`, `github`, `stripe`, `dynamics_crm`, `airtable`, `notion`, `openai`, `twilio`, `zendesk`, `servicenow`, `pagerduty`, `clickup`, `linear`.
- No credential value, Authorization header, cookie, password, or URL with a query string is written to this report.
- A SKIPPED result means the probe did not run; it is not evidence of provider behavior.

