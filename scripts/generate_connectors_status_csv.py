"""Regenerate CONNECTORS_STATUS.csv from the connector manifest.

The manifest is the source of truth for certification tiers. This script
preserves the existing names, descriptions, and development statuses, then
adds a unique connector key plus category, availability, live-verification
date, and notes.

Run after ``scripts/generate_connector_manifest.py``:

    .venv\\Scripts\\python.exe scripts\\generate_connectors_status_csv.py
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "CONNECTORS_STATUS.csv"
MANIFEST_PATH = ROOT / "docs" / "audit" / "flowsmith_connector_manifest.json"

sys.path.insert(0, str(ROOT / "backend"))

from app.connectors import get_registry, register_builtin_connectors
from app.connectors.naming import DEPRECATED_CONNECTOR_KEYS
from app.connectors.parity_connectors import ParityConnector

SUMMARY_LABELS = {
    "SUMMARY",
    "Development Status",
    "Stable native",
    "Beta native",
    "Native alias",
    "Generated beta",
    "Catalog only",
    "Deprecated",
    "Testing Status",
    "Production certified",
    "Mock validated",
    "Contract validated",
    "Live API validated",
    "Total connectors",
}

TIER_STATUS = {
    "PRODUCTION_CERTIFIED": "Production certified",
    "LIVE_API_VALIDATED": "Live API validated",
    "CONTRACT_VALIDATED": "Contract validated",
    "MOCK_VALIDATED": "Mock validated",
}

NOTES = {
    "hubspot": "Live API CRUD, search, and associations PASS.",
    "dynamics_crm": "Live Dataverse CRUD, search, pagination, FetchXML, metadata, upsert and cleanup PASS.",
    "postgres": "Live local PostgreSQL evidence.",
    "redis": "Live local Redis evidence.",
    "sqlite": "Live local SQLite evidence.",
    "s3": "Live MinIO/S3 evidence.",
    "rabbitmq": "Live local RabbitMQ declare/publish/consume PASS.",
    "mqtt": "Live local Mosquitto publish/consume PASS.",
    "http": "Live HTTP evidence.",
    "mysql": "Live local MySQL 8.4 CRUD/describe/list PASS.",
    "mongodb": "Live local MongoDB 7 CRUD/aggregate/count PASS.",
    "mssql": "Live local SQL Server 2022 CRUD/describe PASS.",
    "kafka": "Live local Apache Kafka 3.9 produce/consume/list PASS.",
    "oracle": "Live local Oracle Database Free 23ai CRUD/table_list PASS.",
    "salesforce": (
        "Live auth and reads PASS on 2026-11-19; writes blocked by org storage "
        "0/5 MB (STORAGE_LIMIT_EXCEEDED); remains Contract validated."
    ),
    "csv": "Contract validated with local CSV/TSV fixtures.",
    "netsuite": "Contract validated; no public free sandbox.",
    "aws_s3": (
        "Legacy AWS S3 entry; live evidence is recorded on "
        "AWS S3 / Object Storage (s3)."
    ),
    "rabbit_m_q": "Hidden alias of rabbitmq; live evidence is recorded on rabbitmq.",
    "hubspot_trigger": "Trigger remains mock-only; HubSpot action connector is live.",
    "postgres_trigger": "Trigger remains mock-only; PostgreSQL action connector is live.",
    "redis_trigger": "Trigger remains mock-only; Redis action connector is live.",
    "mqtt_trigger": "Trigger remains mock-only; MQTT action connector is live.",
    "rabbit_m_q_trigger": "Trigger remains mock-only; RabbitMQ action connector is live.",
}


def main() -> None:
    if not CSV_PATH.exists():
        raise SystemExit(f"Missing {CSV_PATH}; restore the base status CSV first.")
    if not MANIFEST_PATH.exists():
        raise SystemExit(
            f"Missing {MANIFEST_PATH}; run scripts/generate_connector_manifest.py first."
        )

    with CSV_PATH.open(encoding="utf-8-sig", newline="") as handle:
        existing = list(csv.DictReader(handle))

    connector_rows = [
        row
        for row in existing
        if row.get("Connector Key")
        and row["Connector Key"] not in SUMMARY_LABELS
        and row.get("Connector Name")
        and row["Connector Name"] not in SUMMARY_LABELS
    ]
    existing_by_key = {row["Connector Key"]: row for row in connector_rows}
    manifest = sorted(
        json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["connectors"],
        key=lambda c: (c["display_name"].casefold(), c["connector_key"]),
    )
    if len(existing_by_key) != len(manifest):
        raise SystemExit(
            f"row count mismatch: csv={len(existing_by_key)} manifest={len(manifest)}"
        )

    register_builtin_connectors()
    registry = get_registry()

    def _kind(connector_key: str) -> str:
        connector = registry.get(connector_key)
        if isinstance(connector, ParityConnector):
            if connector_key in DEPRECATED_CONNECTOR_KEYS:
                return "deprecated"
            return "catalog_only"
        if getattr(connector, "implementation_kind", "") in (
            "native_alias",
            "native_trigger",
        ):
            return "native_alias"
        if type(connector).__module__.startswith("app.connectors.generated."):
            return "generated"
        return "native"

    output: list[list[str]] = []
    for connector in manifest:
        key = connector["connector_key"]
        row = existing_by_key.get(key, {})
        name = connector["display_name"]
        kind = _kind(key)
        old_status = row.get("Development Status", "")
        if kind == "native_alias":
            development_status = "Native alias"
        elif kind == "deprecated":
            development_status = "Deprecated"
        elif kind == "catalog_only":
            development_status = "Catalog only"
        elif kind == "generated":
            development_status = "Generated beta"
        else:
            development_status = (
                "Stable native" if old_status == "Stable native" else "Beta native"
            )

        expected = TIER_STATUS.get(
            connector["certification_tier"], connector["certification_tier"]
        )
        live_verified = ""
        evidence = connector.get("evidence") or {}
        if connector["certification_tier"] == "LIVE_API_VALIDATED":
            timestamp = evidence.get("timestamp")
            live_verified = timestamp[:10] if timestamp else ""
        elif key == "salesforce":
            live_verified = "2026-11-19 (reads only)"

        description = row.get("Description", "")
        if not description or "catalog-level" in description.lower():
            definition = registry.get_definition(key)
            if definition is not None:
                description = definition.description

        note = NOTES.get(key, "")
        if kind == "native_alias":
            native = registry.get(key)
            target = str(getattr(native, "native_target", "") or "")
            note = note or (
                f"Native alias of {target}." if target else "Native compatibility alias."
            )

        output.append(
            [
                str(key or ""),
                str(name or ""),
                str(connector.get("category", "") or ""),
                str(description or ""),
                str(development_status or ""),
                str(expected or ""),
                str(connector.get("availability_status", "") or ""),
                str(live_verified or ""),
                str(note or ""),
            ]
        )

    development_counts = Counter(row[4] for row in output)
    testing_counts = Counter(row[5] for row in output)

    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Connector Key",
                "Connector Name",
                "Category",
                "Description",
                "Development Status",
                "Testing Status",
                "Availability",
                "Live Verified",
                "Notes",
            ]
        )
        writer.writerows(output)
        writer.writerow([""] * 9)
        writer.writerow(["", "SUMMARY", "", "", "", "", "", "", ""])
        writer.writerow(["", "Development Status", "Count", "", "", "", "", "", ""])
        for label in ["Stable native", "Beta native", "Native alias", "Generated beta", "Catalog only", "Deprecated"]:
            writer.writerow(["", label, development_counts.get(label, 0), "", "", "", "", "", ""])
        writer.writerow(["", "Testing Status", "Count", "", "", "", "", "", ""])
        for label in ["Production certified", "Mock validated", "Contract validated", "Live API validated"]:
            writer.writerow(["", label, testing_counts.get(label, 0), "", "", "", "", "", ""])
        writer.writerow(["", "Total connectors", len(output), "", "", "", "", "", ""])

    print(f"rows: {len(output)}")
    print(f"development: {dict(development_counts)}")
    print(f"testing: {dict(testing_counts)}")
    print(f"live verified dates: {sum(1 for row in output if row[7])}")


if __name__ == "__main__":
    main()
