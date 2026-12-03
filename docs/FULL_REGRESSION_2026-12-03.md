# Full Backend Regression - 2026-12-03

**Result: 5,654 passed, 8 skipped, 0 failed** in **1:21:59**.

Final image: `sha256:fc6ec9a4448b3d015e7bb6d0c86a25b5a6614422356bc8409669e4b6e17c32ce`.
Docker Scout critical/high: **0 / 0**.

```powershell
pytest -q -n 4 -m "not timing and not live and not docker" `
  --timeout=180 --timeout-method=thread --tb=short
```

Environment: Windows host, project venv, isolated PostgreSQL test databases
(`automate_test_gw0..3`), dedicated Redis logical DBs, app/worker stopped so no
external process shared the test queue or ports.

## Coverage

- Full fast suite: **5,654 passed / 8 skipped / 0 failed**
- Timing suite: **251 passed / 0 failed**
- Targeted connector/credential suite: **93 passed**
- AI tool suite: **22 passed**
- HubSpot/Dynamics/HTTP pagination regression: **35 passed**
- Connector/catalog regression: **47 passed**
- DR/deployment drills (marked `docker`): **6 passed individually**

## Fixes made during the regression

- AI tool results: raised the formatter cap and made oversized results return
  valid JSON instead of a truncated string (`platform_list_connectors`).
- Template catalog: removed 10 starter templates pointing at removed connector
  operations; corrected stale template-count expectations.
- Catalog/naming tests: updated removed Twitter and renamed trigger/operation
  expectations.
- `docker-compose.yml`: bound PostgreSQL and Redis host ports to `127.0.0.1`.
- Disaster-recovery drills marked `docker` so they cannot stop PostgreSQL
  underneath parallel test workers.
- Added `pytest-timeout` to prevent a hung test from blocking the suite.

## Note

The fast suite excludes `timing`, `live`, and `docker` by design. The timing
suite and the DR/docker drills were run separately and passed. No merge or
commit was performed as part of this run.
