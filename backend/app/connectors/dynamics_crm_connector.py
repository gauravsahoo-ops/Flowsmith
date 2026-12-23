"""Microsoft Dynamics 365 CRM connector implementing ConnectorSDK.

Maps connector operations (query, search, get, create, update, upsert,
delete, execute_action) onto the DynamicsCrmProviderClient.
"""

from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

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

# Fields searched for each standard Dataverse table. Only real columns are
# listed; using a column the table does not have makes Dataverse reject the
# whole OData query with HTTP 400.
_SEARCH_FIELDS_BY_ENTITY: dict[str, tuple[str, ...]] = {
    "contacts": ("fullname", "emailaddress1", "telephone1"),
    "accounts": ("name", "emailaddress1", "telephone1"),
    "leads": ("fullname", "companyname", "emailaddress1"),
    "opportunities": ("name", "description"),
    "incidents": ("title", "ticketnumber", "description"),
    "tasks": ("subject", "description"),
    "phonecalls": ("subject", "description"),
    "emails": ("subject", "description"),
    "systemusers": ("fullname", "internalemailaddress", "domainname"),
}

_EXTRACT_RESERVED_KEYS = frozenset(
    {
        "operation",
        "resource",
        "credentials",
        "params",
        "body",
        "timeout",
        "record",
        "properties",
        "fields",
        "attributes",
        "fetchXml",
        "fetch_xml",
        "query",
        "search_term",
        "term",
        "input_items",
        "next_link",
    }
)


def _odata_string(value: Any) -> str:
    """Escape a value for an OData single-quoted string literal."""
    return str(value).replace("'", "''")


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
    query: str = Field(
        default="",
        description="Search term (for search). Aliases: search_term, term.",
    )
    search_term: str = Field(default="", description="Alias of query for search.")
    term: str = Field(default="", description="Alias of query for search.")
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
        ge=0,
        le=5000,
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
        ge=0,
        le=5000,
        description="Records requested per HTTP call ($top per page). 0 = let Dataverse decide.",
    )
    return_all: bool = Field(
        default=True,
        description="Follow @odata.nextLink until the budget runs out. Off = fetch one page.",
    )
    max_pages: int = Field(
        default=10,
        ge=1,
        le=100,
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
    # Legacy schema spelling accepted for existing workflows/callers.
    timeout: float | None = Field(default=None, ge=1, le=300)

    @field_validator("data", "payload", mode="before")
    @classmethod
    def _coerce_object(cls, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {}
            try:
                parsed = json.loads(text)
            except Exception as exc:
                raise ValueError(
                    "must be a JSON object (or an expression resolving to one)."
                ) from exc
            if parsed is None:
                return {}
            if not isinstance(parsed, dict):
                raise ValueError("must be a JSON object.")
            return parsed
        return value

    @model_validator(mode="after")
    def _sync_timeout(self) -> "DynamicsCrmConnectorParams":
        if self.timeout is not None and "timeout_seconds" not in self.model_fields_set:
            self.timeout_seconds = self.timeout
        return self


class DynamicsCrmConnector(ConnectorSDK, ConnectorOperations):
    """Microsoft Dynamics 365 connector (Dataverse Web API v9.2)."""

    connector_id = "dynamics_crm"
    display_name = "Microsoft Dynamics 365"
    description = "Query, search, create, update, and manage records in Microsoft Dynamics 365 CRM."
    category = ConnectorCategory.API
    version = "1.0.1"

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

    @staticmethod
    def _validation_message(exc: ValidationError) -> str:
        parts = []
        for error in exc.errors(include_url=False, include_input=False):
            loc = ".".join(str(part) for part in error.get("loc", ()))
            msg = str(error.get("msg") or "Invalid value.")
            parts.append(f"{loc}: {msg}" if loc else msg)
        return "; ".join(parts) or "Invalid values."

    @staticmethod
    def _extract_data(
        p: DynamicsCrmConnectorParams, raw: dict[str, Any]
    ) -> dict[str, Any]:
        if p.data and isinstance(p.data, dict):
            return p.data
        for key in ("properties", "fields", "attributes", "record"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                try:
                    parsed = json.loads(val)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict) and parsed:
                    return parsed
            if isinstance(val, dict) and val:
                return val
        # Backwards-compatible fallback for flat record columns supplied at
        # the top level. Framework/node fields must never be mistaken for
        # Dataverse columns (e.g. the node editor's `resource` selector).
        exclude = set(DynamicsCrmConnectorParams.model_fields.keys()) | _EXTRACT_RESERVED_KEYS
        extra = {
            k: v
            for k, v in raw.items()
            if k not in exclude and not str(k).startswith("_")
        }
        return extra

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> Any:
        """Dispatch operation to DynamicsCrmProviderClient with resolved credentials."""
        context = context or {}
        credentials = context.get("credentials") or {}
        creds = credentials.get("dynamics_crm") or credentials or {}
        if not isinstance(creds, dict) or not creds:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Dynamics 365 node requires credentials. Connect via Credentials page.",
                retryable=False,
            )

        payload = payload if isinstance(payload, dict) else {}
        # Resolve real operation: Flowsmith engine calls connector.op_execute("execute", payload, context),
        # so prefer payload["operation"] whenever operation is "execute" or blank.
        raw_op = (operation or "").lower().strip()
        payload_op = str(payload.get("operation") or "").lower().strip()
        effective_op = payload_op if (raw_op in ("", "execute") and payload_op) else (raw_op or payload_op or "query")

        try:
            parsed_params = DynamicsCrmConnectorParams.model_validate(
                {**payload, "operation": effective_op}
            )
        except ValidationError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid Dynamics 365 payload: {self._validation_message(exc)}",
                retryable=False,
            ) from exc

        op = effective_op
        entity = normalize_entity_set(parsed_params.entity)

        if op in ("query", "search"):
            raw = payload
            filter_expr = parsed_params.filter
            if op == "search" and not filter_expr.strip():
                term = str(
                    raw.get("query")
                    or raw.get("search_term")
                    or raw.get("term")
                    or ""
                ).strip()
                if not term:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        "Dynamics 365 search requires a non-empty 'query' (or a raw 'filter').",
                        retryable=False,
                    )
                fields = _SEARCH_FIELDS_BY_ENTITY.get(entity, ("name",))
                escaped = _odata_string(term)
                filter_expr = " or ".join(
                    f"contains({field}, '{escaped}')" for field in fields
                )

            fetch_xml = ""
            if op == "query":
                for key in ("fetch_xml", "fetchXml"):
                    candidate = payload.get(key)
                    if isinstance(candidate, str) and candidate.strip():
                        fetch_xml = candidate.strip()
                        break
                if not fetch_xml:
                    fetch_xml = str(parsed_params.fetch_xml or "").strip()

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
                timeout=parsed_params.timeout_seconds,
            )
            output = {**result, "entity": result.get("entity") or entity}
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
                timeout=parsed_params.timeout_seconds,
            )
            return record

        if op == "create":
            data = self._extract_data(parsed_params, payload)
            result = await self._provider.create_record(
                creds, entity, data, timeout=parsed_params.timeout_seconds
            )
            return result

        if op == "update":
            data = self._extract_data(parsed_params, payload)
            result = await self._provider.update_record(
                creds,
                entity,
                parsed_params.record_id,
                data,
                timeout=parsed_params.timeout_seconds,
            )
            return result

        if op == "upsert":
            data = self._extract_data(parsed_params, payload)
            result = await self._provider.upsert_record(
                creds,
                entity,
                parsed_params.key_field,
                parsed_params.key_value,
                data,
                record_id=parsed_params.record_id,
                timeout=parsed_params.timeout_seconds,
            )
            return result

        if op == "delete":
            result = await self._provider.delete_record(
                creds,
                entity,
                parsed_params.record_id,
                timeout=parsed_params.timeout_seconds,
            )
            return result

        if op == "whoami":
            data = await self._provider.who_am_i(
                creds, timeout=parsed_params.timeout_seconds
            )
            return {
                "user_id": data.get("UserId"),
                "business_unit_id": data.get("BusinessUnitId"),
                "organization_id": data.get("OrganizationId"),
            }

        if op == "list_tables":
            return await self._provider.list_tables(
                creds, timeout=parsed_params.timeout_seconds
            )

        if op == "describe_entity":
            entity_name = str(parsed_params.entity or "").strip()
            return await self._provider.describe_entity(
                creds, entity_name, timeout=parsed_params.timeout_seconds
            )

        if op == "execute_action":
            action_payload = parsed_params.payload or parsed_params.data or {}
            result = await self._provider.execute_action(
                creds,
                parsed_params.action_name,
                action_payload,
                timeout=parsed_params.timeout_seconds,
            )
            return result

        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            f"Unsupported Dynamics 365 operation '{op}'. Supported: query, search, get, create, update, upsert, delete, execute_action, whoami, list_tables, describe_entity.",
            retryable=False,
        )
