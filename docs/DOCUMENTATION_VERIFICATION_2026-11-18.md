# Documentation Verification — 2026-11-18

This note records how the repository documentation package is verified.

## Automated Gate

Run the documentation check from the repository root:

```bash
.venv/Scripts/python.exe scripts/check_docs.py
```

The gate verifies:

- relative Markdown links and local/cross-file anchors resolve;
- backticked repository references in the package documents exist;
- package documents listed by the script are present.

A passing run reports `Broken links/anchors: 0` and
`Missing package file references: 0`.

## Manual Review Checklist

- [ ] Commands and paths match the current repository layout.
- [ ] Configuration variables referenced in the administrator and deployment
      guides exist in `backend/app/config.py`.
- [ ] API references match `docs/API_GUIDE.md` and the generated contract in
      `docs/openapi.json`.
- [ ] Historical audit/status documents are clearly dated or marked
      superseded rather than presented as current certification.
- [ ] No secrets, credentials, or customer data are committed in examples.

## Related Documents

- [Documentation hub](README.md)
- [Project status](PROJECT_STATUS_2026-11-17.md)
- [User manual](../USER_MANUAL.md)
