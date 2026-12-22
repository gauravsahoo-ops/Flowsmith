"""Microsoft Dynamics 365 CRM connector implementing ConnectorSDK.

Maps connector operations (query, search, get, create, update, upsert,
delete, execute_action) onto the DynamicsCrmProviderClient.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.connectors import (
    ConnectorSDK,
    ConnectorCategory,
    ConnectorStatus,
    ConnectorErrorCode,
    make_connector_error,
)
from app.connectors.operations import ConnectorOperations
from app.connectors.time_filters import parse_updated_since, utc_iso
from app.providers.dynamics_crm import DynamicsCrmProviderClient, normalize_entity_set

logger = logging.getLogger(__name__)


class DynamicsCrmConnectorParams(BaseModel):
    """Parameters for a Microsoft Dynamics 365 connector operation."""

    # `fetchXml` is how the published operation schema names the field, while
    # the Python attribute is snake_case; accept both spellings.
    model_config = ConfigDict(populate_by_name=True)

    operation: str = Field(
        default="query",
        description="Operation: query, search, get, create, update, upsert, delete, execute_action, whoami, list_tables.",
    )
    entity: str = Field(
        default="contacts",
        description="Target table or entity set (e.g. contacts, accounts, leads, incidents).",
    )
    record_id: str = Field(
        default="",
        description="Primary key GUID of the record (for get, update, delete).",
    )
    data: dict[str, Any] = Field(
        default_factory=dict,
        description="Record attributes and field values (for create, update, upsert).",
    )
    filter: str = Field(
        default="",
        description="OData filter query string ($filter).",
    )
    select: str | list[str] = Field(
        default="",
        description="Comma-separated or list of attributes to return ($select).",
    )
    expand: str = Field(
        default="",
        description="Navigation properties to expand ($expand).",
    )
    orderby: str = Field(
        default="",
        description="Sort order expression ($orderby).",
    )
    top: int = Field(
        default=50,
        description="Maximum records to return ($top).",
    )
    fetch_xml: str = Field(
        default="",
        validation_alias=AliasChoices("fetch_xml", "fetchXml"),
        description="Raw FetchXML query (overrides OData parameters if specified).",
    )
    updated_since: Any = Field(
        default="",
        description=(
            "Only return records with modifiedon at/after this time. Accepts "
            "ISO-8601, Unix epoch, or a relative period like 10m/2h/1d. "
            "Empty/null uses 1970-01-01T00:00:00Z (all records from day 1)."
        ),
    )
    page_size: int = Field(
        default=0,
        description="Records requested per HTTP call ($top per page). 0 = let Dataverse decide.",
    )
    return_all: bool = Field(
        default=True,
        description="Follow @odata.nextLink until the budget runs out. Off = fetch one page.",
    )
    max_pages: int = Field(
        default=10,
        description="Upper bound on pages a single run may fetch.",
    )
    after: str = Field(
        default="",
        description="@odata.nextLink returned by a previous run; resumes exactly there.",
    )
    key_field: str = Field(
        default="",
        description="Alternate key column name (for upsert).",
    )
    key_value: str = Field(
        default="",
        description="Alternate key value (for upsert).",
    )
    action_name: str = Field(
        default="",
        description="Name of custom or unbound Dataverse action (for execute_action).",
    )
    payload: dict[str, Any] = Field(
        default_factory=dict,
        description="JSON payload for the Dataverse action (for execute_action).",
    )
    timeout_seconds: float = Field(default=30.0, ge=1, le=300)


class DynamicsCrmConnector(ConnectorSDK, ConnectorOperations):
    """Microsoft Dynamics 365 connector (Dataverse Web API v9.2)."""

    connector_id = "dynamics_crm"
    display_name = "Microsoft Dynamics 365"
    description = "Query, search, create, update, and manage records in Microsoft Dynamics 365 CRM."
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self._provider = DynamicsCrmProviderClient()

    @property
    def node_types(self) -> list[str]:
        return ["dynamics_crm"]

    # ------------------------------------------------------------------
    # ConnectorSDK Lifecycle
    # ------------------------------------------------------------------

    async def connect(self, config: dict[str, Any]) -> bool:
        if not config.get("instance_url"):
            self.status = ConnectorStatus.ERROR
            return False
        try:
            await self._provider.who_am_i(config)
            self.status = ConnectorStatus.CONNECTED
            return True
        except Exception as exc:
            logger.warning("Dynamics 365 connect check failed: %s", exc)
            self.status = ConnectorStatus.ERROR
            return False

    async def disconnect(self) -> None:
        self._provider.reset()
        self.status = ConnectorStatus.DISCONNECTED

    async def test_connection(self, config: dict[str, Any]) -> dict[str, Any]:
        """Test connection by calling WhoAmI on the Dataverse instance."""
        try:
            res = await self._provider.who_am_i(config)
            org_id = res.get("OrganizationId", "")
            user_id = res.get("UserId", "")
            return {"ok": True, "message": f"Connected to Dynamics 365 (Org: {org_id}, User: {user_id})"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    # ------------------------------------------------------------------
    # Operation Execution
    # ------------------------------------------------------------------

    @staticmethod
    def _inject_fetchxml_modified_filter(fetch_xml: str, cutoff_iso: str) -> str:
        """Add a ``modifiedon ge <cutoff>`` condition to a FetchXML query."""
        text = str(fetch_xml or "").strip()
        if not text:
            return fetch_xml
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return fetch_xml
        entity = root.find("entity") if root.tag.lower() == "fetch" else None
        if entity is None:
            entity = root.find(".//entity")
        if entity is None:
            return fetch_xml
        condition = ET.Element(
            "condition",
            {"attribute": "modifiedon", "operator": "ge", "value": cutoff_iso},
        )
        existing_filter = entity.find("filter")
        if existing_filter is None:
            new_filter = ET.Element("filter")
            new_filter.append(condition)
            insert_at = 0
            for idx, child in enumerate(list(entity)):
                if child.tag.lower() in ("attribute", "all-attributes"):
                    insert_at = idx + 1
            entity.insert(insert_at, new_filter)
        elif (
            str(existing_filter.get("type", "")).strip().lower() == "or"
            or existing_filter.find("filter") is not None
        ):
            outer = ET.Element("filter")
            outer.append(condition)
            idx = list(entity).index(existing_filter)
            entity.remove(existing_filter)
            outer.append(existing_filter)
            entity.insert(idx, outer)
        else:
            existing_filter.append(condition)
        return ET.tostring(root, encoding="unicode")

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> Any:
        """Dispatch operation to DynamicsCrmProviderClient with resolved credentials."""
        context = context or {}
        creds = (
            context.get("credentials", {}).get("dynamics_crm")
            or context.get("credentials", {})
            or {}
        )
        if not creds:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Dynamics 365 node requires credentials. Connect via Credentials page.",
                retryable=False,
            )

        # Resolve real operation: Flowsmith engine calls connector.op_execute("execute", payload, context),
        # so prefer payload["operation"] whenever operation is "execute" or blank.
        raw_op = (operation or "").lower().strip()
        payload_op = str(payload.get("operation") or "").lower().strip()
        effective_op = payload_op if (raw_op in ("", "execute") and payload_op) else (raw_op or payload_op or "query")

        # Merge top-level params
        parsed_params = DynamicsCrmConnectorParams(**{**payload, "operation": effective_op})
        op = effective_op
        entity = normalize_entity_set(parsed_params.entity)

        if op in ("query", "search"):
            raw = payload or {}
            filter_expr = parsed_params.filter
            if op == "search" and not filter_expr:
                term = str(payload.get("query") or payload.get("search_term") or payload.get("term") or "").strip()
                if term:
                    if entity in ("contacts", "systemusers"):
                        filter_expr = f"contains(fullname, '{term}') or contains(emailaddress1, '{term}')"
                    elif entity == "leads":
                        filter_expr = f"contains(fullname, '{term}') or contains(companyname, '{term}')"
                    elif entity == "incidents":
                        filter_expr = f"contains(title, '{term}') or contains(ticketnumber, '{term}')"
                    else:
                        filter_expr = f"contains(name, '{term}')"

            fetch_xml = parsed_params.fetch_xml
            has_updated_filter = "updated_since" in raw or (
                parsed_params.updated_since is not None
                and str(parsed_params.updated_since).strip() != ""
            )
            updated_iso: str | None = None
            if has_updated_filter:
                raw_updated = raw.get("updated_since") if "updated_since" in raw else parsed_params.updated_since
                try:
                    cutoff = parse_updated_since(raw_updated)
                except ValueError as exc:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation={op} {exc}",
                        retryable=False,
                    ) from exc
                updated_iso = utc_iso(cutoff)
                modified_clause = f"modifiedon ge {updated_iso}"
                if fetch_xml and fetch_xml.strip():
                    fetch_xml = self._inject_fetchxml_modified_filter(fetch_xml, updated_iso)
                elif filter_expr.strip():
                    filter_expr = f"({filter_expr.strip()}) and {modified_clause}"
                else:
                    filter_expr = modified_clause

            result = await self._provider.query_paged(
                creds,
                entity,
                filter_expr=filter_expr,
                select=parsed_params.select,
                expand=parsed_params.expand,
                orderby=parsed_params.orderby,
                top=parsed_params.top,
                fetch_xml=fetch_xml,
                page_size=parsed_params.page_size,
                return_all=parsed_params.return_all,
                max_pages=parsed_params.max_pages,
                after=parsed_params.after,
            )
            output = {**result, "entity": entity}
            if updated_iso:
                output["updated_since"] = updated_iso
            return output

        if op == "get":
            record = await self._provider.get_record(
                creds,
                entity,
                parsed_params.record_id,
                select=parsed_params.select,
                expand=parsed_params.expand,
            )
            return record

        # Helper to extract data from various payload conventions
        def _extract_data(p: DynamicsCrmConnectorParams, raw: dict[str, Any]) -> dict[str, Any]:
            if p.data and isinstance(p.data, dict) and p.data:
                return p.data
            for key in ("properties", "fields", "attributes", "record"):
                val = raw.get(key)
                if isinstance(val, dict) and val:
                    return val
            # Fallback: any unknown fields outside DynamicsCrmConnectorParams schema
            exclude = set(DynamicsCrmConnectorParams.model_fields.keys()) | {"operation", "credentials"}
            extra = {k: v for k, v in raw.items() if k not in exclude}
            return extra or {}

        if op == "create":
            data = _extract_data(parsed_params, payload)
            result = await self._provider.create_record(creds, entity, data)
            return result

        if op == "update":
            data = _extract_data(parsed_params, payload)
            result = await self._provider.update_record(
                creds, entity, parsed_params.record_id, data
            )
            return result

        if op == "upsert":
            data = _extract_data(parsed_params, payload)
            result = await self._provider.upsert_record(
                creds,
                entity,
                parsed_params.key_field,
                parsed_params.key_value,
                data,
                record_id=parsed_params.record_id,
            )
            return result

        if op == "delete":
            result = await self._provider.delete_record(creds, entity, parsed_params.record_id)
            return result

        if op == "whoami":
            data = await self._provider.who_am_i(creds)
            return {
                "user_id": data.get("UserId"),
                "business_unit_id": data.get("BusinessUnitId"),
                "organization_id": data.get("OrganizationId"),
            }

        if op == "list_tables":
            return await self._provider.list_tables(creds, timeout=parsed_params.timeout_seconds)

        if op == "describe_entity":
            entity = str(parsed_params.entity or "").strip()
            return await self._provider.describe_entity(
                creds, entity, timeout=parsed_params.timeout_seconds
            )

        if op == "execute_action":
            action_payload = parsed_params.payload or parsed_params.data or {}
            result = await self._provider.execute_action(
                creds, parsed_params.action_name, action_payload
            )
            return result

        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            f"Unsupported Dynamics 365 operation '{op}'. Supported: query, search, get, create, update, upsert, delete, execute_action, whoami, list_tables, describe_entity.",
            retryable=False,
        )
