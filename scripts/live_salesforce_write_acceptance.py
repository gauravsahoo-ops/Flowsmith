"""Live Salesforce write certification through the app's stored credential.

This is a focused, disposable write round-trip against a real Salesforce org.
It uses the credential already stored by the running app (the same encrypted
row the UI uses), not a separate acceptance copy, so it certifies the exact
connection a user would run workflows with.

What it does:
    1. Authenticate with the stored credential (no forced token refresh).
    2. Create a uniquely named Lead.
    3. Update the Lead and re-read it through SOQL.
    4. Delete the Lead and verify it is gone.

The test record is removed in a ``finally`` block even if a step fails. Only
the record id and field values created by this script are printed; tokens,
client secrets, and instance URLs are never printed.

Run from the repo root with the project venv:

    .venv\\Scripts\\python.exe scripts\\live_salesforce_write_acceptance.py \\
        --credential-id cred_xxxxxxxxxxxx

Exit codes:
    0  every write check passed and the test record was removed
    1  a check failed (details printed; cleanup still attempted)
    2  the credential is missing or cannot authenticate; reconnect it in the UI
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.db import SessionLocal
from app.models.credential import Credential
from app.providers.salesforce import SalesforceProviderClient
from app.security.crypto import decrypt_text

DEFAULT_OBJECT = "Lead"


def _record_payload(marker: str, object_name: str) -> dict[str, Any]:
    """Minimal writable payload for the supported test objects."""
    if object_name == "Lead":
        return {
            "LastName": marker,
            "Company": "Flowsmith Write Certification",
            "Email": f"flowsmith.write.{int(time.time())}@example.invalid",
            "Description": "Automated connector write certification; safe to delete.",
        }
    if object_name == "Account":
        return {
            "Name": marker,
            "Description": "Automated connector write certification; safe to delete.",
        }
    if object_name == "Contact":
        return {
            "LastName": marker,
            "Description": "Automated connector write certification; safe to delete.",
        }
    if object_name == "Task":
        return {
            "Subject": marker,
            "Status": "Not Started",
            "Priority": "Normal",
            "Description": "Automated connector write certification; safe to delete.",
        }
    raise SystemExit(f"Unsupported --object {object_name!r}; use Lead, Account, Contact, or Task.")


def _update_payload(object_name: str, marker: str) -> dict[str, Any]:
    if object_name == "Account":
        return {"Description": f"{marker} updated"}
    if object_name == "Task":
        return {"Description": f"{marker} updated"}
    return {
        "Company" if object_name == "Lead" else "Description": f"{marker} updated",
    }


def _field_to_verify(object_name: str) -> str:
    return "Company" if object_name == "Lead" else "Description"


async def _purge_record(creds: dict[str, Any], record_id: str) -> tuple[bool, str]:
    """Permanently remove a test record from the Recycle Bin via anonymous Apex.

    Soft-deleted records still consume Salesforce data storage, so a write
    certification that leaves them behind can fill a small developer org.
    Returns (ok, detail); failure is reported, not raised.
    """
    instance = (creds.get("instance_url") or "").rstrip("/")
    token = creds.get("access_token") or ""
    version = creds.get("api_version") or "v63.0"
    if not instance or not token:
        return False, "no instance URL or access token available for purge"
    apex = f"Database.emptyRecycleBin(new List<Id>{{'{record_id}'}});"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                f"{instance}/services/data/{version}/tooling/executeAnonymous/",
                params={"anonymousBody": apex},
                headers={"Authorization": f"Bearer {token}"},
            )
        data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        if response.status_code == 200 and data.get("success"):
            return True, "removed from Recycle Bin"
        return False, f"HTTP {response.status_code}: {str(data)[:160]}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:160]}"


async def certify(credential_id: str, object_name: str, keep: bool) -> int:
    db = SessionLocal()
    rec = db.get(Credential, credential_id)
    if rec is None or rec.type != "salesforce":
        print(json.dumps({"ok": False, "error": f"Salesforce credential {credential_id!r} not found"}))
        return 2

    creds = json.loads(decrypt_text(rec.data))
    # Persist rotated tokens if Salesforce rotates them during this run.
    creds["_credential_id"] = rec.id
    client = SalesforceProviderClient()
    marker = f"Flowsmith Write Cert {int(time.time())}"
    field = _field_to_verify(object_name)
    checks: list[dict[str, Any]] = []
    record_id: str | None = None

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    try:
        try:
            await client.authenticate(creds, force=False)
            # Authenticate() can reuse a stored token without validating it;
            # probe the org so an expired session is reported as reconnect,
            # not as a confusing create failure.
            await client.query(creds, f"SELECT Id FROM {object_name} LIMIT 1")
            add("authenticate + read probe (no forced refresh)", True, "ok")
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}".rstrip(".")
            add(
                "authenticate + read probe (no forced refresh)",
                False,
                f"{detail}. Reconnect this credential in the UI.",
            )
            return _finish(checks, 2)

        try:
            created = await client.create_record(
                creds, object_name, _record_payload(marker, object_name)
            )
            record_id = created.get("id")
            add(
                f"create {object_name}",
                bool(record_id),
                f"id={record_id} success={created.get('success')}",
            )
            if not record_id:
                raise RuntimeError(f"create returned no record id: {created}")
        except Exception as exc:
            add(f"create {object_name}", False, f"{type(exc).__name__}: {exc}")
            return _finish(checks, 1)

        try:
            await client.update_record(
                creds, object_name, record_id, _update_payload(object_name, marker)
            )
            add(f"update {object_name}", True, f"{field} patched")
        except Exception as exc:
            add(f"update {object_name}", False, f"{type(exc).__name__}: {exc}")

        try:
            query = await client.query(
                creds,
                f"SELECT Id, {field} FROM {object_name} WHERE Id = '{record_id}'",
            )
            rows = query.get("records", [])
            expected = f"{marker} updated"
            actual = rows[0].get(field) if rows else None
            add(
                f"re-read updated {object_name}",
                bool(rows) and actual == expected,
                f"rows={len(rows)} {field}={actual!r}",
            )
        except Exception as exc:
            add(f"re-read updated {object_name}", False, f"{type(exc).__name__}: {exc}")

        if keep:
            add("delete test record", False, f"skipped by --keep; delete {record_id} manually")
            return _finish(checks, 1)

        deleted_id = record_id
        try:
            await client.delete_record(creds, object_name, record_id)
            add(f"delete {object_name}", True, "deleted")
            record_id = None
        except Exception as exc:
            add(f"delete {object_name}", False, f"{type(exc).__name__}: {exc}")

        try:
            gone = await client.query(
                creds,
                f"SELECT Id FROM {object_name} WHERE Id = '{deleted_id}'",
            )
            rows = gone.get("records", [])
            add("verify deletion", not rows, f"rows={len(rows)}")
        except Exception as exc:
            add("verify deletion", False, f"{type(exc).__name__}: {exc}")

        if record_id is None:
            purged, detail = await _purge_record(creds, deleted_id)
            add("purge test record", purged, detail)

        failed = any(not c["ok"] for c in checks)
        return _finish(checks, 1 if failed else 0)
    finally:
        if record_id and not keep:
            try:
                await client.delete_record(creds, object_name, record_id)
                add("cleanup after failure", True, "deleted test record")
                purged, detail = await _purge_record(creds, record_id)
                add("cleanup purge", purged, detail)
            except Exception as exc:
                add(
                    "cleanup after failure",
                    False,
                    f"{type(exc).__name__}: {exc}; delete {record_id} manually",
                )


def _finish(checks: list[dict[str, Any]], code: int) -> int:
    print(json.dumps({"ok": code == 0, "checks": checks}, indent=2))
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credential-id", required=True, help="Salesforce credential id")
    parser.add_argument("--object", default=DEFAULT_OBJECT, help="Lead, Account, Contact, or Task")
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Leave the test record in place for inspection (reported as a failure).",
    )
    args = parser.parse_args()
    return asyncio.run(certify(args.credential_id, args.object, args.keep))


if __name__ == "__main__":
    raise SystemExit(main())
