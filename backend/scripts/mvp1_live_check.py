"""MVP1 live readiness probe.

Runs one safe, read-only operation per MVP1 connector using only credentials
already stored for the local superadmin. Missing credentials are recorded as
LIVE_TEST_UNAVAILABLE, never as a pass. No secret is written to the report.

Usage:
    python -m scripts.mvp1_live_check
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.connectors.dynamics_crm_connector import DynamicsCrmConnector
from app.connectors.google_sheets_connector import GoogleSheetsConnector
from app.connectors.hubspot_connector import HubSpotConnector
from app.connectors.mailchimp_connector import MailchimpConnector
from app.connectors.salesforce_connector import SalesforceConnector
from app.connectors.vendor_rest_batch22 import build_batch22_connectors
from app.connectors.vendor_rest_batch32 import build_batch32_connectors
from app.connectors.vendor_rest_batch34 import build_batch34_connectors
from app.credentials.service import resolve_credentials
from app.db import get_session
from app.engine.redact import redact_sensitive
from app.models.credential import Credential

USER_ID = 2904
REPORT = Path(__file__).resolve().parents[2] / "docs" / "integration-platform" / "MVP1_LIVE_EVIDENCE.json"


def _by_key(specs) -> dict[str, Any]:
    return {connector.spec.key: connector for connector, _definition in specs}


def _unavailable(connector: str, operation: str, reason: str) -> dict[str, Any]:
    return {
        "connector": connector,
        "operation": operation,
        "status": "LIVE_TEST_UNAVAILABLE",
        "checked_at": datetime.now(UTC).isoformat(),
        "duration_ms": 0.0,
        "reason": reason,
    }


async def _run(
    connector: str,
    operation: str,
    fn: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        result = await fn()
        duration_ms = (time.monotonic() - started) * 1000
        ok = bool(result.get("ok", result.get("success", True)))
        return {
            "connector": connector,
            "operation": operation,
            "status": "LIVE_SUCCESS" if ok else "LIVE_FAILED",
            "checked_at": datetime.now(UTC).isoformat(),
            "duration_ms": round(duration_ms, 1),
            "result_keys": sorted(result.keys())[:20],
        }
    except Exception as exc:
        duration_ms = (time.monotonic() - started) * 1000
        return {
            "connector": connector,
            "operation": operation,
            "status": "LIVE_FAILED",
            "checked_at": datetime.now(UTC).isoformat(),
            "duration_ms": round(duration_ms, 1),
            "error_class": type(exc).__name__,
            "message": str(redact_sensitive(str(exc)))[:500],
        }


async def main() -> None:
    with get_session() as db:
        rows = db.query(Credential).filter(Credential.user_id == USER_ID).all()
        by_type = {row.type: row.id for row in rows}
        resolved = resolve_credentials(db, USER_ID, by_type) if by_type else {}
    print("credential_types", sorted(resolved.keys()))

    results: list[dict[str, Any]] = []
    batch34 = _by_key(build_batch34_connectors())
    batch32 = _by_key(build_batch32_connectors())
    batch22 = _by_key(build_batch22_connectors())

    # HubSpot
    if "hubspot" not in resolved:
        results.append(_unavailable("hubspot", "test_connection", "no hubspot credential"))
    else:
        creds = resolved
        results.append(await _run("hubspot", "test_connection", lambda: HubSpotConnector().test_connection(creds["hubspot"])))

    # Salesforce
    if "salesforce" not in resolved:
        results.append(_unavailable("salesforce", "query", "no salesforce credential"))
    else:
        creds = resolved
        results.append(
            await _run(
                "salesforce",
                "query",
                lambda: SalesforceConnector().op_execute(
                    "query",
                    {"query": "SELECT Id, Name FROM Account ORDER BY LastModifiedDate DESC LIMIT 1"},
                    {"credentials": creds},
                ),
            )
        )

    # Google Sheets
    sheet_id = os.getenv("MVP1_GOOGLE_SHEETS_ID", "").strip()
    if "google_sheets" not in resolved:
        results.append(_unavailable("google_sheets", "get_info", "no google_sheets credential"))
    elif not sheet_id:
        results.append(_unavailable("google_sheets", "get_info", "credential present; set MVP1_GOOGLE_SHEETS_ID"))
    else:
        creds = resolved
        results.append(
            await _run(
                "google_sheets",
                "get_info",
                lambda: GoogleSheetsConnector().op_execute(
                    "get_info", {"spreadsheet_id": sheet_id}, {"credentials": creds}
                ),
            )
        )

    # WordPress
    wp_host = os.getenv("MVP1_WORDPRESS_HOST", "").strip()
    if "wordpress" not in resolved:
        results.append(_unavailable("wordpress", "list_posts", "no wordpress credential"))
    elif not wp_host:
        results.append(_unavailable("wordpress", "list_posts", "credential present; set MVP1_WORDPRESS_HOST"))
    else:
        creds = resolved
        wordpress = batch22["wordpress"]
        results.append(
            await _run(
                "wordpress",
                "list_posts",
                lambda: wordpress.op_execute(
                    "list_posts",
                    {"host": wp_host, "params": {"per_page": 1}},
                    {"credentials": creds},
                ),
            )
        )

    # Mailchimp
    if "mailchimp" not in resolved:
        results.append(_unavailable("mailchimp", "list_lists", "no mailchimp credential"))
    else:
        creds = resolved
        results.append(
            await _run(
                "mailchimp",
                "list_lists",
                lambda: MailchimpConnector().op_execute(
                    "list_lists", {"limit": 1}, {"credentials": creds}
                ),
            )
        )

    # Meta Lead Ads
    if "meta_ads" not in resolved:
        results.append(_unavailable("meta_ads", "list_pages", "no meta_ads credential"))
    else:
        creds = resolved
        meta = batch34["meta_ads"]
        results.append(
            await _run(
                "meta_ads",
                "list_pages",
                lambda: meta.op_execute(
                    "list_pages", {"params": {"limit": 1}}, {"credentials": creds}
                ),
            )
        )

    # Google Ads
    if "google_ads" not in resolved:
        results.append(_unavailable("google_ads", "list_accessible_customers", "no google_ads credential"))
    else:
        creds = resolved
        ads = batch32["google_ads"]
        results.append(
            await _run(
                "google_ads",
                "list_accessible_customers",
                lambda: ads.op_execute(
                    "list_accessible_customers", {}, {"credentials": creds}
                ),
            )
        )

    # Dynamics 365
    if "dynamics_crm" not in resolved:
        results.append(_unavailable("dynamics_crm", "whoami", "no dynamics_crm credential"))
    else:
        creds = resolved
        results.append(
            await _run(
                "dynamics_crm",
                "whoami",
                lambda: DynamicsCrmConnector().op_execute("whoami", {}, {"credentials": creds}),
            )
        )

    # LinkedIn Ads
    if "linkedin_ads" not in resolved:
        results.append(_unavailable("linkedin_ads", "list_ad_accounts", "no linkedin_ads credential"))
    else:
        creds = resolved
        linkedin = batch34["linkedin_ads"]
        results.append(
            await _run(
                "linkedin_ads",
                "list_ad_accounts",
                lambda: linkedin.op_execute(
                    "list_ad_accounts",
                    {"params": {"q": "search", "pageSize": 1}},
                    {"credentials": creds},
                ),
            )
        )

    # GA4
    property_id = os.getenv("MVP1_GA4_PROPERTY_ID", "").strip()
    if "google_analytics" not in resolved:
        results.append(_unavailable("google_analytics", "get_metadata", "no google_analytics credential"))
    elif not property_id:
        results.append(_unavailable("google_analytics", "get_metadata", "credential present; set MVP1_GA4_PROPERTY_ID"))
    else:
        creds = resolved
        ga = batch32["google_analytics"]
        results.append(
            await _run(
                "google_analytics",
                "get_metadata",
                lambda: ga.op_execute(
                    "get_metadata", {"params": {"property_id": property_id}}, {"credentials": creds}
                ),
            )
        )

    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "user_id": USER_ID,
        "credential_types_present": sorted(resolved.keys()),
        "summary": {
            "total": len(results),
            "live_success": sum(1 for r in results if r["status"] == "LIVE_SUCCESS"),
            "live_failed": sum(1 for r in results if r["status"] == "LIVE_FAILED"),
            "unavailable": sum(1 for r in results if r["status"] == "LIVE_TEST_UNAVAILABLE"),
        },
        "results": results,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
