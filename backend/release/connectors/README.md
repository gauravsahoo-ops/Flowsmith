# Connector Release Metadata

Every new connector version published through the release pipeline requires a
manifest in this directory:

```
backend/release/connectors/<connector_key>/<MAJOR.MINOR.PATCH>.json
```

Example:

```json
{
  "connector_key": "hubspot",
  "version": "1.1.0",
  "summary": "Cursor pagination and richer search filters.",
  "changelog": "Adds cursor pagination to list/search, new owner filters and fixes retry handling.",
  "features": ["Cursor pagination", "Owner filter"],
  "bug_fixes": ["Retry after 429 now honours Retry-After"],
  "security_fixes": [],
  "breaking_changes": [],
  "compatibility": {
    "backward_compatible": true,
    "minimum_platform_version": "1.6.0",
    "notes": "Existing workflows pinned to older versions are unaffected."
  },
  "migrations": [
    {
      "id": "rename_limit_to_page_size",
      "description": "Rename the list limit parameter to page_size.",
      "reversible": true,
      "external_side_effects": false,
      "rules": [
        {"type": "rename_parameter", "from": "limit", "to": "page_size", "operation": "list"}
      ]
    }
  ],
  "deprecation": {},
  "release_date": "2026-12-22T00:00:00+00:00"
}
```

Requirements enforced by `python -m app.scripts.validate_connector_releases`
(CI) and `python -m app.scripts.publish_releases` (deploy pipeline):

- `connector_key` and `version` must match the directory/file name.
- `summary` and `changelog` are required.
- `breaking_changes` entries require explicit user acknowledgement at upgrade.
- Migration descriptors must have a stable `id` and only use generic rule
  types (`rename_operation`, `rename_parameter`, `set_parameter_default`,
  `remove_parameter`, `rename_credential_type`, `rename_field_mapping`).
  Declare `reversible: false` and/or `external_side_effects: true` when a
  migration cannot be undone safely; rollback history surfaces these flags.
- Changing connector code without bumping its `connector_*_VERSION` constant
  fails publication with an immutability error (existing pinned versions must
  never change behaviour silently).

`backend/release/connector_baseline_versions.json` records the shipped
baseline versions that predate the metadata requirement. New versions or new
connectors must ship a manifest.
