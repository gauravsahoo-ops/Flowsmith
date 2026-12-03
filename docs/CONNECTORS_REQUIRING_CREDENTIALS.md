# Connectors and credential requirements

**Last verified:** 2026-12-02

The visible marketplace has **303 native connectors**. **285** declare at least
one credential type; **18** use no credential (public APIs and local utility
nodes). The node editor shows the Authentication block at the top with
`Connected` or `Missing` and the exact credential type for the selected
connector.

The complete per-connector list is in
[`connectors_credential_requirements.csv`](connectors_credential_requirements.csv)
(columns: connector key, display name, category, needs credential, credential
types).

## No credential required (18)

| Connector | Key |
|---|---|
| CSV Parser | `csv` |
| DummyJSON | `dummy_json` |
| Frankfurter FX | `frankfurter` |
| httpbin | `httpbin` |
| JSONPlaceholder | `json_placeholder` |
| Open Notify | `open_notify` |
| Open-Meteo | `open_meteo` |
| Open-Meteo Air Quality | `open_meteo_air` |
| Open-Meteo Climate | `open_meteo_climate` |
| Open-Meteo Elevation | `open_meteo_elevation` |
| Open-Meteo Ensemble | `open_meteo_ensemble` |
| Open-Meteo Flood | `open_meteo_flood` |
| Open-Meteo Historical Weather | `open_meteo_historical_weather` |
| Open-Meteo Marine | `open_meteo_marine` |
| Open-Meteo Seasonal | `open_meteo_seasonal` |
| PokéAPI | `poke_api` |
| Schedule Connector | `schedule` |
| Webhook Connector | `webhook` |

Every other visible connector needs a credential. The Authentication block is
rendered once, at the top of Parameters, for connector nodes; the Settings
sidebar no longer repeats the same credential picker.
