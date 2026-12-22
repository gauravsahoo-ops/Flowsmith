"""Salesforce connector implementing the ConnectorSDK interface.

The Salesforce Operation layer: maps connector operations (search,
query, get, create, update, upsert, delete, describe, list, bulk) onto
the SalesforceProviderClient (Phase 7/9), which owns all Salesforce
HTTP concerns: OAuth2 auth (refresh-token or password grant), instance
URL, API version, request construction, response parsing, error
translation (incl. Retry-After on 429) and pagination.

Layering:

    Salesforce Operation (this connector, op_execute)
        -> SalesforceProviderClient (app.providers.salesforce)
            -> SafeHTTPClient (SSRF-protected, redacted logging)
                -> Salesforce REST API

The engine never touches Salesforce HTTP code directly; it routes
'salesforce' node types to this connector, and credentials arrive via
the CredentialResolver in context["credentials"]["salesforce"].

Known limitation: duplicate-rule alert recovery after create re-queries
by Email only — objects without an Email field fall back to reporting
duplicate_alert without a resolved id.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.connectors import (
    ConnectorSDK,
    ConnectorError,
    ConnectorHealthCheck,
    ConnectorCategory,
    ConnectorStatus,
    ConnectorErrorCode,
    make_connector_error,
)
from app.connectors.operations import ConnectorOperations
from app.connectors.time_filters import parse_updated_since, utc_iso
from app.providers.salesforce import SalesforceProviderClient

logger = logging.getLogger(__name__)

def _coerce_record_id(value) -> str:
    """Normalise a record_id that may arrive as a string, dict, or list.

    Expressions like {{ $(Node).item.json.records }} resolve to
    the raw SOQL records array (list of dicts with an Id key). We auto-extract
    the first element and log a warning so existing workflows keep working.
    """
    if isinstance(value, str):
        return value.strip().strip("'\"")
    if isinstance(value, list):
        if not value:
            return ""
        first = value[0]
        if isinstance(first, dict):
            extracted = first.get("Id") or first.get("id") or ""
            logger.warning(
                "record_id received a list - auto-extracted Id %r. "
                "Use records[0].Id in your expression to silence this warning.",
                extracted,
            )
            return str(extracted).strip().strip("'\"")
        logger.warning("record_id received a list of scalars - using first element %r.", first)
        return str(first).strip().strip("'\"")
    if isinstance(value, dict):
        extracted = value.get("Id") or value.get("id") or ""
        logger.warning("record_id received a dict - auto-extracted Id %r.", extracted)
        return str(extracted).strip().strip("'\"")
    return str(value).strip().strip("'\"") if value is not None else ""


_US_STATE_NAMES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "DC": "District of Columbia",
}


def _normalize_salesforce_record(rec: dict[str, Any]) -> dict[str, Any]:
    """Strip internal metadata keys and normalize address picklist values.

    Salesforce orgs with 'State and Country/Territory Picklists' enabled reject
    2-letter state abbreviations in MailingState with FIELD_INTEGRITY_EXCEPTION.
    We automatically normalize standard US state codes to full names and ensure
    MailingCountry is set to 'United States' when applicable.
    """
    cleaned = {k: v for k, v in rec.items() if not k.startswith("_")}
    state_val = cleaned.get("MailingState")
    if isinstance(state_val, str) and state_val.strip().upper() in _US_STATE_NAMES:
        cleaned["MailingState"] = _US_STATE_NAMES[state_val.strip().upper()]
        country = cleaned.get("MailingCountry")
        if not country or country.strip().upper() in ("US", "USA"):
            cleaned["MailingCountry"] = "United States"
    other_state = cleaned.get("OtherState")
    if isinstance(other_state, str) and other_state.strip().upper() in _US_STATE_NAMES:
        cleaned["OtherState"] = _US_STATE_NAMES[other_state.strip().upper()]
        country = cleaned.get("OtherCountry")
        if not country or country.strip().upper() in ("US", "USA"):
            cleaned["OtherCountry"] = "United States"
    return cleaned


class SalesforceConnectorParams(BaseModel):
    """Parameters for a Salesforce connector operation. Single source for 13 resources."""

    operation: str = Field(
        default="",
        description="Operation to run: search, query, get, create, update, upsert, delete, describe, list, org_limits, bulk, custom_api_call, flow_invoke.",
    )
    resource: str = Field(default="", description="Salesforce resource, e.g. Account, Contact, CustomObject, Flow, CustomApiCall.")
    soql: str = Field(
        default="SELECT Id, Name, Type, LastModifiedDate FROM Account",
        description="SOQL query (operation=query). Unlimited by default — paginated via max_pages.",
    )
    updated_since: Any = Field(
        default="",
        description=(
            "operation=query: only return records with LastModifiedDate at/after this time. "
            "Accepts ISO-8601, Unix epoch, or relative period like 10m/2h/1d. "
            "Empty/null uses 1970-01-01T00:00:00Z (all records from day 1)."
        ),
    )
    object_name: str = Field(
        default="Account",
        description="Salesforce object API name, e.g. Account, Contact, Lead, or a custom object like My_Object__c.",
    )
    record_id: str = Field(default="", description="Record Id (operation=get/update/delete). Accepts a string, dict with Id key, or list of such dicts.")

    @field_validator("record_id", mode="before")
    @classmethod
    def _normalise_record_id(cls, v) -> str:
        """Coerce list/dict record_id to plain string before model validation."""
        return _coerce_record_id(v)
    record: dict[str, Any] = Field(
        default_factory=dict,
        description="Field map for the record (operation=create/update/upsert).",
    )
    records: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Record batch for Bulk API 2.0 (operation=bulk).",
    )

    @field_validator("records", mode="before")
    @classmethod
    def _normalise_records(cls, v) -> list[dict[str, Any]]:
        """Coerce stringified JSON or Python list representation to list[dict]."""
        if isinstance(v, list):
            return v
        if isinstance(v, str):
            s = v.strip()
            if not s:
                return []
            if s.startswith("[") and s.endswith("]"):
                # Try standard JSON parse
                try:
                    parsed = json.loads(s)
                    if isinstance(parsed, list):
                        return parsed
                except Exception:
                    pass
                # Try ast.literal_eval for Python repr string (e.g. "[{'Email': ...}]")
                try:
                    import ast
                    parsed = ast.literal_eval(s)
                    if isinstance(parsed, list):
                        return parsed
                except Exception:
                    pass
            if s.startswith("{{") and s.endswith("}}"):
                raise ValueError(
                    f"Expression '{s}' was not resolved to a valid record batch. Ensure the referenced node has executed and produced records."
                )
            raise ValueError("records must be a JSON array of objects.")
        if isinstance(v, dict):
            return [v]
        return []
    external_id_field: str = Field(
        default="",
        description="External-id field API name (operation=upsert; bulk_operation=upsert).",
    )
    external_id: str = Field(
        default="",
        description="External-id value of the record to upsert (operation=upsert).",
    )
    bulk_operation: str = Field(
        default="insert",
        description="Bulk ingest type: insert, update, upsert or delete (operation=bulk).",
    )
    max_pages: int = Field(
        default=100,
        ge=1,
        le=100,
        description="Maximum nextRecordsUrl pages followed for query results (operation=query). 100 ≈ unlimited (≈20k records).",
    )
    poll_interval_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=30,
        description="Delay between bulk job state polls (operation=bulk).",
    )
    max_polls: int = Field(
        default=60,
        ge=1,
        le=600,
        description="Maximum bulk job state polls before timing out (operation=bulk).",
    )
    search_field: str = Field(default="Email", description="Field to search on (operation=search).")
    search_value: str = Field(default="", description="Value to search for (operation=search).")
    timeout_seconds: float = Field(default=30.0, ge=1, le=300)
    custom_api_url: str = Field(default="", description="Custom API path (operation=custom_api_call).")
    custom_api_method: str = Field(default="GET", description="HTTP method for custom_api_call.")
    custom_api_body: dict[str, Any] | None = Field(default=None, description="Body for custom_api_call.")
    flow_api_name: str = Field(default="", description="Flow API name (operation=flow_invoke).")
    flow_inputs: dict[str, Any] | None = Field(default=None, description="Flow inputs (operation=flow_invoke).")
    # Convenience activity operations
    parent_id: str = Field(default="", description="Parent record ID for add_note/add_comment/upload_document.")
    title: str = Field(default="", description="Title for add_note/upload_document.")
    body: str = Field(default="", description="Body for add_note.")
    comment_body: str = Field(default="", description="Comment body for add_comment.")
    is_published: bool = Field(default=True, description="Published flag for add_comment.")
    campaign_id: str = Field(default="", description="Campaign ID for add_to_campaign.")
    status: str = Field(default="", description="Campaign member status for add_to_campaign.")
    member_type: str = Field(default="", description="Contact or Lead for add_to_campaign.")
    filename: str = Field(default="", description="File name for upload_document.")
    content_base64: str = Field(default="", description="Base64 encoded content for upload_document.")
    description: str = Field(default="", description="Description for upload_document.")
    # Visual condition query builder
    query_mode: str = Field(default="soql", description="soql or conditions.")
    fields: str = Field(default="", description="Comma-separated fields for query_mode=conditions.")
    conditions: list[dict[str, Any]] = Field(default_factory=list, description="Visual query conditions.")
    filter_logic: str = Field(default="AND", description="AND or OR between visual conditions.")
    order_by: str = Field(default="", description="ORDER BY expression for query_mode=conditions.")
    limit: int = Field(default=0, ge=0, le=50000, description="LIMIT for query_mode=conditions (0 = none).")

    @field_validator("conditions", mode="before")
    @classmethod
    def _normalise_conditions(cls, v) -> list[dict[str, Any]]:
        if v is None or v == "":
            return []
        if isinstance(v, list):
            return v
        if isinstance(v, str):
            s = v.strip()
            if not s:
                return []
            try:
                parsed = json.loads(s)
            except Exception as exc:
                raise ValueError("conditions must be a JSON array of objects.") from exc
            if isinstance(parsed, list):
                return parsed
        if isinstance(v, dict):
            return [v]
        return []


class SalesforceConnector(ConnectorSDK, ConnectorOperations):
    """Salesforce connector - first-class integration for the Salesforce REST API."""

    connector_id = "salesforce"
    display_name = "Salesforce"
    description = "Query and manage records in a Salesforce org."
    category = ConnectorCategory.API
    version = "1.2.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self._provider = SalesforceProviderClient()

    @property
    def node_types(self) -> list[str]:
        return ["salesforce"]

    # ------------------------------------------------------------------
    # ConnectorSDK interface
    # ------------------------------------------------------------------

    async def connect(self, config: dict[str, Any]) -> bool:
        """Validate and store the Salesforce config (credential reference)."""
        if "instance_url" not in config:
            return False
        self._metadata["instance_url"] = config["instance_url"]
        self._metadata["api_version"] = config.get("api_version", "v63.0")
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.status = ConnectorStatus.DISCONNECTED
        self._provider.reset()
        self._metadata.clear()

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        """Verify Salesforce connection by authenticating and testing the REST API."""
        from app.security.safe_http_client import get_safe_http_client

        try:
            token = await self._provider.authenticate(creds, force=False)
            if not token:
                return {"ok": False, "message": "Failed to obtain Salesforce access token."}
            inst = self._provider._instance_url or creds.get("instance_url") or "https://login.salesforce.com"
            async with get_safe_http_client() as client:
                res = await client.request(
                    "GET",
                    f"{inst.rstrip('/')}/services/data/{self._provider.api_version}/",
                    headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
                    timeout=15.0,
                )
                if res.status_code in (200, 204):
                    return {"ok": True, "message": "Successfully connected to Salesforce."}
                return {"ok": False, "message": f"Salesforce returned status {res.status_code}: {res.text[:200]}"}
        except Exception as exc:
            return {"ok": False, "message": f"Salesforce connection test failed: {exc}"}

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a Salesforce operation.

        The payload is the node's resolved parameters; credentials arrive
        via context["credentials"]["salesforce"].
        """
        try:
            params = SalesforceConnectorParams.model_validate(payload)
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid Salesforce payload: {exc}",
                retryable=False,
            ) from exc

        creds = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get("salesforce") or {}
        # A usable credential needs an auth method. Manual grants need app
        # identity to refresh; an OAuth connection carries `oauth`; a cached
        # access token is enough on its own until it expires.
        has_app_identity = bool(creds.get("client_id")) or bool(creds.get("oauth")) or bool(creds.get("access_token"))
        has_auth_method = bool(creds.get("refresh_token")) or bool(
            creds.get("username") and creds.get("password")
        ) or bool(creds.get("access_token"))
        if not has_app_identity or not has_auth_method:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Salesforce connector needs a 'salesforce' credential - connect it from the UI "
                "or provide client_id/client_secret and either username/password, a refresh_token, "
                "or an unexpired access_token.",
                retryable=False,
            )

        # --- No "execute" as Salesforce operation (engine generic) ---
        # Engine always calls op_execute("execute", payload) — real op is in payload["operation"] / payload["resource"]
        # Fix root cause: never treat first arg "execute" as Salesforce op; use payload's operation.
        # Curated UI aliases (Add Note → create, Get Many → query, etc.)
        from app.connectors.salesforce_definition import SALESFORCE_OPERATION_ALIASES

        raw_engine_op = (operation or "").lower().strip()
        raw_payload_op = (payload.get("operation") or params.operation or "").lower().strip()
        # Engine generic "execute" → use payload op
        if raw_engine_op == "execute":
            if not raw_payload_op:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Salesforce operation is required. Select a Resource and Operation before running. (got 'execute' as engine command, no Salesforce operation in payload)",
                    retryable=False,
                )
            raw_op = raw_payload_op
        else:
            raw_op = raw_engine_op or raw_payload_op
        if not raw_op:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Salesforce operation is required. Select a Resource and Operation.",
                retryable=False,
            )
        # Curated alias → backend id (e.g. add_note → create)
        norm_op = SALESFORCE_OPERATION_ALIASES.get(raw_op, raw_op)
        # Keep params in sync for downstream helpers
        params.operation = SALESFORCE_OPERATION_ALIASES.get((params.operation or "").lower().strip(), (params.operation or "").lower().strip()) or norm_op
        if not params.operation:
            params.operation = norm_op
        # Special case is now handled, ensure not still "execute"
        if norm_op == "execute":
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Unsupported Salesforce operation 'execute'. 'Execute Step' is the workflow command — the Salesforce Operation must be one of: Create, Create or Update, Delete, Get, Get Many, Get Summary, Update, Custom API Call, Search etc. Re-select the Operation in the node and Save.",
                retryable=False,
            )
        op = norm_op
        # --- Resource → Operation validation (single source) ---
        try:
            from app.connectors.salesforce_definition import RESOURCE_OPERATION_MATRIX  # local to avoid cycle
        except ImportError:
            RESOURCE_OPERATION_MATRIX = {}
        resource = (params.resource or payload.get("resource") or "").strip()
        # Normalize legacy 'Record' placeholder to Account
        if resource.lower() == "record":
            resource = "Account"
            params.resource = "Account"
        if (params.object_name or "").lower() == "record":
            params.object_name = "Account"
        # Default resource inference from object_name if not set (legacy nodes)
        if not resource:
            # Infer: if object_name is flow-like, treat as Flow; if custom_api_url set, CustomApiCall; else Account/CustomObject
            if params.flow_api_name:
                resource = "Flow"
            elif params.custom_api_url:
                resource = "CustomApiCall"
            elif (params.object_name or "").lower() in ("account","contact","lead","opportunity","case","task","attachment","document","user","note"):
                resource = params.object_name
            else:
                resource = "Account"
            params.resource = resource
        # Auto-correct: search/list/org_limits are global ops; if the
        # inferred resource doesn't support them, fall back to "Search".
        if op in ("search", "list", "org_limits") and resource.lower() not in ("search", "customapicall", "flow"):
            _allowed_for = RESOURCE_OPERATION_MATRIX.get(resource, [])
            if op not in _allowed_for:
                resource = "Search"
                params.resource = resource
        # Validate (allow curated aliases: get_many already normalized to query etc.)
        allowed = RESOURCE_OPERATION_MATRIX.get(resource, RESOURCE_OPERATION_MATRIX.get(resource.capitalize(), None))
        # also try case-insensitive
        if allowed is None:
            for k, v in RESOURCE_OPERATION_MATRIX.items():
                if k.lower() == resource.lower():
                    allowed = v
                    break
        if allowed is not None and op not in allowed:
            # Global operations that work regardless of the selected resource.
            if op not in ("bulk", "add_note", "upload_document"):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"Salesforce operation '{op}' is not supported for resource '{resource}'. Supported for {resource}: {', '.join(allowed)}. Change the Operation or Resource and Save.",
                    retryable=False,
                )
        if resource and resource not in RESOURCE_OPERATION_MATRIX and resource.lower() not in [k.lower() for k in RESOURCE_OPERATION_MATRIX]:
            # Unknown resource — not in matrix, but still allow generic sObject if it's createable object_name
            if op in ("custom_api_call","flow_invoke","search","list","bulk","query","describe"):
                pass  # generic ops allowed for any resource
            else:
                logger.warning("Unknown Salesforce resource '%s' — proceeding with generic handler for op '%s'", resource, op)
        try:
            if op == "search":
                return await self._op_search(creds, params, payload)
            if op == "query":
                return await self._op_query(creds, params, payload)
            if op == "get":
                return await self._op_get(creds, params)
            if op == "create":
                return await self._op_create(creds, params, payload)
            if op == "update":
                return await self._op_update(creds, params)
            if op == "upsert":
                return await self._op_upsert(creds, params)
            if op == "delete":
                return await self._op_delete(creds, params)
            if op == "describe":
                return await self._op_describe(creds, params)
            if op == "list":
                return await self._op_list(creds, params)
            if op == "org_limits":
                limits = await self._provider.org_limits(
                    creds, timeout=params.timeout_seconds
                )
                return {
                    "output": {
                        "limits": limits.get("limits", {}),
                        "success": True,
                    },
                    "success": True,
                    "operation": "org_limits",
                }
            if op == "bulk":
                return await self._op_bulk(creds, params)
            if op == "custom_api_call":
                return await self._op_custom_api_call(creds, params)
            if op == "flow_invoke":
                return await self._op_flow_invoke(creds, params)
            if op == "add_note":
                return await self._op_add_note(creds, params, payload)
            if op == "add_comment":
                return await self._op_add_comment(creds, params, payload)
            if op == "add_to_campaign":
                return await self._op_add_to_campaign(creds, params, payload)
            if op == "upload_document":
                return await self._op_upload_document(creds, params, payload)
        except ConnectorError:
            raise

        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"Unsupported Salesforce operation '{raw_op}' (normalized '{op}'). Supported: search, get, create, update, upsert, delete, query, describe, list, bulk, custom_api_call, flow_invoke, add_note, add_comment, add_to_campaign, upload_document.",
            retryable=False,
        )

    async def _op_search(self, creds: dict[str, Any], params: SalesforceConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        """Search/Get Record: find a record by field value (e.g. Lead by Email).

        Input validation uses the raw payload because the shared params
        model provides defaults (object_name, search_field) that must not
        mask missing inputs for search.
        """
        raw = payload or {}
        object_name = raw.get("object_name")
        search_field = raw.get("search_field")
        search_value = raw.get("search_value")
        if not object_name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(object_name)):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=search requires a valid object name (e.g. Lead).",
                retryable=False,
            )
        if not search_field or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(search_field)):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=search requires a valid search field (e.g. Email).",
                retryable=False,
            )
        if not search_value:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=search requires a non-empty search value.",
                retryable=False,
            )
        result = await self._provider.search_records(
            creds,
            object_name,
            search_field,
            search_value,
            timeout=params.timeout_seconds,
        )
        return {
            "output": {
                "found": result["found"],
                "record": result["record"],
                "object_name": params.object_name,
                "search_field": params.search_field,
            },
            "success": True,
            "operation": "search",
        }

    @staticmethod
    def _validate_query_field(value: str, label: str) -> str:
        raw = str(value or "").strip()
        if not raw or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", raw):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation=query requires a valid {label} (got '{raw}').",
                retryable=False,
            )
        return raw

    @staticmethod
    def _default_query_fields(object_name: str) -> str:
        obj = str(object_name or "").lower()
        if obj == "task":
            return "Id, Subject, Status, Priority, LastModifiedDate"
        if obj == "case":
            return "Id, CaseNumber, Subject, Status, LastModifiedDate"
        if obj == "user":
            return "Id, Name, Email, IsActive"
        if obj in ("opportunity",):
            return "Id, Name, StageName, Amount, LastModifiedDate"
        return "Id, Name, LastModifiedDate"

    @staticmethod
    def _build_soql_from_conditions(
        *, object_name: str, fields: str, conditions: list[dict[str, Any]],
        filter_logic: str, order_by: str, limit: int,
    ) -> str:
        obj = SalesforceConnector._validate_query_field(object_name, "object_name")
        raw_fields = str(fields or "").strip()
        if raw_fields:
            field_list = [part.strip() for part in raw_fields.split(",") if part.strip()]
            if not field_list:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "operation=query fields must contain at least one field name.",
                    retryable=False,
                )
            validated = [SalesforceConnector._validate_query_field(f, "field in fields") for f in field_list]
            select_fields = ", ".join(validated)
        else:
            select_fields = SalesforceConnector._default_query_fields(obj)
        soql = f"SELECT {select_fields} FROM {obj}"

        clauses: list[str] = []
        for idx, cond in enumerate(conditions or []):
            if not isinstance(cond, dict):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation=query conditions[{idx}] must be an object.",
                    retryable=False,
                )
            field_name = cond.get("field", cond.get("field_name", cond.get("name")))
            field_name = SalesforceConnector._validate_query_field(str(field_name or ""), f"conditions[{idx}].field")
            operator = str(cond.get("operator") or "=").strip().upper()
            operator = {"==": "=", "<>": "!=", "CONTAINS": "CONTAINS"}.get(operator, operator)
            if operator not in ("=", "!=", "<", "<=", ">", ">=", "LIKE", "NOT LIKE", "CONTAINS", "IN", "NOT IN"):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation=query conditions[{idx}] has unsupported operator '{operator}'.",
                    retryable=False,
                )
            value = cond.get("value")
            if operator in ("IN", "NOT IN"):
                values = value
                if isinstance(value, str):
                    values = [part.strip() for part in value.split(",") if part.strip()]
                if not isinstance(values, (list, tuple)) or not values:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation=query conditions[{idx}] operator {operator} requires a comma-separated list or array.",
                        retryable=False,
                    )
                rendered = ", ".join(
                    f"'{SalesforceProviderClient.escape_soql_string(str(v))}'" for v in values
                )
                clauses.append(f"{field_name} {operator} ({rendered})")
            elif operator in ("LIKE", "NOT LIKE", "CONTAINS"):
                if value is None:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation=query conditions[{idx}] operator {operator} requires a value.",
                        retryable=False,
                    )
                escaped = SalesforceProviderClient.escape_soql_string(str(value))
                if operator == "CONTAINS":
                    clauses.append(f"{field_name} LIKE '%{escaped}%'")
                else:
                    clauses.append(f"{field_name} {operator} '{escaped}'")
            else:
                if value is None:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation=query conditions[{idx}] requires a value.",
                        retryable=False,
                    )
                if isinstance(value, bool):
                    rendered_value = "true" if value else "false"
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    rendered_value = str(value)
                else:
                    rendered_value = f"'{SalesforceProviderClient.escape_soql_string(str(value))}'"
                clauses.append(f"{field_name} {operator} {rendered_value}")
        if clauses:
            logic = "OR" if str(filter_logic or "").strip().upper() == "OR" else "AND"
            soql += " WHERE " + f" {logic} ".join(clauses)
        order = str(order_by or "").strip()
        if order:
            if not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_.]*(?:\s+(?:ASC|DESC))?(?:\s+NULLS\s+(?:FIRST|LAST))?(?:\s*,\s*[A-Za-z_][A-Za-z0-9_.]*(?:\s+(?:ASC|DESC))?(?:\s+NULLS\s+(?:FIRST|LAST))?)*",
                order,
                re.IGNORECASE,
            ):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "operation=query order_by must be a valid ORDER BY expression (e.g. 'Name ASC').",
                    retryable=False,
                )
            soql += f" ORDER BY {order}"
        if int(limit or 0) > 0:
            soql += f" LIMIT {int(limit)}"
        return soql

    @staticmethod
    def _find_top_level_soql(pattern: re.Pattern[str], text: str) -> re.Match[str] | None:
        depth = 0
        quote = False
        escape = False
        for idx, ch in enumerate(text):
            if quote:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == "'":
                    quote = False
                continue
            if ch == "'":
                quote = True
                continue
            if ch == "(":
                depth += 1
                continue
            if ch == ")":
                depth = max(0, depth - 1)
                continue
            if depth == 0:
                match = pattern.match(text, idx)
                if match:
                    return match
        return None

    @classmethod
    def _apply_soql_updated_filter(cls, soql: str, cutoff_iso: str) -> str:
        """Constrain a SOQL query to records modified at/after cutoff_iso."""
        text = soql.strip().rstrip(";").strip()
        clause = f"LastModifiedDate >= {cutoff_iso}"
        tail_re = re.compile(
            r"\b(?:GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|OFFSET|"
            r"FOR\s+(?:VIEW|REFERENCE|UPDATE)|"
            r"WITH\s+(?:SECURITY_ENFORCED|USER_MODE|SYSTEM_MODE|DATA_CATEGORY|METADATA)|"
            r"UPDATE\s+TRACKING)\b",
            re.IGNORECASE,
        )
        where_re = re.compile(r"\bWHERE\b", re.IGNORECASE)
        where_match = cls._find_top_level_soql(where_re, text)
        if where_match:
            prefix = text[: where_match.start()].rstrip()
            remainder = text[where_match.end() :].strip()
            tail_match = cls._find_top_level_soql(tail_re, remainder)
            if tail_match:
                condition = remainder[: tail_match.start()].rstrip()
                tail = remainder[tail_match.start() :].strip()
            else:
                condition = remainder
                tail = ""
            if condition:
                head = f"{prefix} WHERE ({condition}) AND {clause}"
            else:
                head = f"{prefix} WHERE {clause}"
        else:
            tail_match = cls._find_top_level_soql(tail_re, text)
            if tail_match:
                head = text[: tail_match.start()].rstrip()
                tail = text[tail_match.start() :].strip()
            else:
                head = text
                tail = ""
            head = f"{head} WHERE {clause}"
        return f"{head} {tail}".strip() if tail else head

    async def _op_query(
        self,
        creds: dict[str, Any],
        params: SalesforceConnectorParams,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw = payload or {}
        mode = str(raw.get("query_mode") or params.query_mode or "soql").strip().lower()
        soql = str(raw.get("soql") if "soql" in raw else (params.soql or "")).strip()
        conditions = raw.get("conditions", params.conditions)
        if mode == "conditions" or (
            raw.get("conditions") and not raw.get("soql") and not raw.get("query_mode")
        ):
            raw_limit = raw.get("limit") if "limit" in raw else params.limit
            limit_value = 0
            if raw_limit is not None:
                try:
                    limit_value = int(raw_limit)
                except (TypeError, ValueError):
                    limit_value = int(params.limit or 0)
            soql = self._build_soql_from_conditions(
                object_name=str(raw.get("object_name") or params.object_name),
                fields=str(raw.get("fields") if "fields" in raw else (params.fields or "")),
                conditions=conditions if isinstance(conditions, list) else params.conditions,
                filter_logic=str(raw.get("filter_logic") or params.filter_logic or "AND"),
                order_by=str(raw.get("order_by") if "order_by" in raw else (params.order_by or "")),
                limit=limit_value,
            )
        if not soql:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=query requires soql (or query_mode=conditions with conditions).",
                retryable=False,
            )
        has_updated_filter = "updated_since" in raw or (
            params.updated_since is not None and str(params.updated_since).strip() != ""
        )
        updated_iso: str | None = None
        if has_updated_filter:
            raw_updated = raw.get("updated_since") if "updated_since" in raw else params.updated_since
            try:
                cutoff = parse_updated_since(raw_updated)
            except ValueError as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation=query {exc}",
                    retryable=False,
                ) from exc
            updated_iso = utc_iso(cutoff)
            soql = self._apply_soql_updated_filter(soql, updated_iso)
        body = await self._provider.query(
            creds, soql, timeout=params.timeout_seconds,
            max_pages=params.max_pages,
        )
        output = {
            "records": body.get("records", []),
            "totalSize": body.get("totalSize", 0),
            "done": body.get("done", True),
            "nextRecordsUrl": body.get("nextRecordsUrl"),
        }
        if updated_iso:
            output["updated_since"] = updated_iso
        return {
            "output": output,
            "success": True,
            "operation": "query",
        }

    async def _op_get(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        if not params.record_id:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=get requires record_id.",
                retryable=False,
            )
        record = await self._provider.get_record(
            creds, params.object_name, params.record_id, timeout=params.timeout_seconds
        )
        return {
            "output": {"record": record},
            "success": True,
            "operation": "get",
        }

    async def _op_create(self, creds: dict[str, Any], params: SalesforceConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        """Create Record.

        Create is non-idempotent: retrying an ambiguous failure (rate
        limit, timeout, 5xx) can silently duplicate the record, so every
        provider error is re-raised as non-retryable and the engine never
        auto-retries it (Phase 9).

        Input validation uses the raw payload because the shared params
        model provides a default object_name that must not mask a missing
        input for a write operation.
        """
        object_name = (payload or {}).get("object_name")
        if object_name == "Record":
            object_name = "Account"
        if not object_name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(object_name)):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=create requires a valid object name (e.g. Lead).",
                retryable=False,
            )
        self._validate_record_fields(params.record, op="create")
        # Salesforce rejects create if 'Id' is in the body, and normalize address picklists
        safe_record = _normalize_salesforce_record({k: v for k, v in params.record.items() if k.lower() != "id"})
        try:
            body = await self._provider.create_record(
                creds, object_name, safe_record, timeout=params.timeout_seconds
            )
        except ConnectorError as exc:
            try:
                code = ConnectorErrorCode(exc.code)
            except ValueError:
                code = ConnectorErrorCode.BAD_REQUEST
            raise make_connector_error(
                code,
                str(exc),
                retryable=False,
            ) from exc
        output: dict[str, Any] = {"id": body.get("id"), "success": body.get("success", True)}
        if body.get("duplicate_alert"):
            output["duplicate_alert"] = True
            if body.get("matched_records"):
                output["matched_records"] = body["matched_records"]
        return {
            "output": output,
            "success": True,
            "operation": "create",
        }

    async def _op_update(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        """Update Record.

        Update is idempotent (re-applying the same fields is safe), so
        provider errors keep their retryable classification and the
        engine may retry (unlike create, Phase 9).
        """
        record_id = _coerce_record_id(params.record_id)
        if (not record_id or not re.fullmatch(r"[A-Za-z0-9]{15}([A-Za-z0-9]{3})?", record_id)) and isinstance(params.record, dict):
            fallback_id = _coerce_record_id(params.record.get("Id") or params.record.get("id"))
            if fallback_id and re.fullmatch(r"[A-Za-z0-9]{15}([A-Za-z0-9]{3})?", fallback_id):
                record_id = fallback_id

        if not re.fullmatch(r"[A-Za-z0-9]{15}([A-Za-z0-9]{3})?", record_id):
            detail = f" (received: '{record_id}')" if record_id else " (received none/empty)"
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation=update requires a valid 15- or 18-character Salesforce record id{detail}. Provide a valid Record ID or map it from an upstream node (e.g. {{{{ $json.Id }}}}).",
                retryable=False,
            )
        self._validate_record_fields(params.record, op="update")
        # Salesforce rejects update if 'Id' is in the sobject data, and normalize address picklists
        safe_record = _normalize_salesforce_record({k: v for k, v in params.record.items() if k.lower() != "id"})
        await self._provider.update_record(
            creds, params.object_name, record_id, safe_record, timeout=params.timeout_seconds
        )
        return {"output": {"id": record_id, "success": True}, "success": True, "operation": "update"}

    async def _op_upsert(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        """Upsert Record by external id (Phase 9).

        Upsert is idempotent-safe: re-running the same upsert patches the
        same record instead of duplicating it, so provider errors keep
        their retryable classification and the engine may retry.
        """
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", params.external_id_field):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=upsert requires a valid external_id_field API name.",
                retryable=False,
            )
        if not params.external_id:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=upsert requires external_id.",
                retryable=False,
            )
        self._validate_record_fields(params.record, op="upsert")
        # Strip Id from record body — external id is in the URL, not the body, and normalize address picklists
        safe_record = _normalize_salesforce_record({k: v for k, v in params.record.items() if k.lower() != "id"})
        result = await self._provider.upsert_record(
            creds, params.object_name, params.external_id_field,
            params.external_id, safe_record, timeout=params.timeout_seconds,
        )
        return {
            "output": {
                "id": result.get("id"),
                "created": result.get("created", False),
                "success": True,
            },
            "success": True,
            "operation": "upsert",
        }

    @staticmethod
    def _validate_record_fields(record: dict[str, Any], *, op: str) -> None:
        """Shared field-name/scalar validation for write operations."""
        if not isinstance(record, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation={op} record must be a valid dict.",
                retryable=False,
            )
        if not record:
            # Keep the operation-specific phrasing users already see.
            if op == "update":
                detail = 'fields object (e.g. {"Company": "Updated Company"})'
            elif op == "create":
                detail = 'record object (e.g. {"FirstName": "Automation"})'
            else:
                detail = "record object"
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation={op} requires a non-empty {detail}.",
                retryable=False,
            )
        for field, value in record.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", field):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation={op} has an invalid field name '{field}'.",
                    retryable=False,
                )
            if value is not None and not isinstance(value, (str, int, float, bool)):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation={op} field '{field}' must be a scalar value, got {type(value).__name__}.",
                    retryable=False,
                )

    async def _op_bulk(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        """Bulk load records via REST Bulk API 2.0 (Phase 9).

        insert is non-idempotent (a retried job would duplicate rows), so
        like single-record create the definition marks it non-retryable;
        update/upsert/delete are safe to retry.
        """
        object_name = params.object_name
        if not object_name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", object_name):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=bulk requires a valid object name (e.g. Lead).",
                retryable=False,
            )
        if params.bulk_operation not in ("insert", "update", "upsert", "delete"):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=bulk requires bulk_operation in insert/update/upsert/delete.",
                retryable=False,
            )
        if not isinstance(params.records, list) or not params.records:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=bulk requires a non-empty records array.",
                retryable=False,
            )
        if len(params.records) > 10_000:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"operation=bulk supports at most 10000 records per job, got {len(params.records)}.",
                retryable=False,
            )
        for i, rec in enumerate(params.records):
            if not isinstance(rec, dict) or not rec:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation=bulk records[{i}] must be a non-empty object.",
                    retryable=False,
                )
        if params.bulk_operation == "delete":
            for i, rec in enumerate(params.records):
                if not rec.get("Id"):
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"operation=bulk delete requires records[{i}].Id.",
                        retryable=False,
                    )
        # Strip internal metadata keys (e.g. _row_number) and normalize address picklists
        clean_records = [
            _normalize_salesforce_record(rec)
            for rec in params.records
        ]
        ext_field = (params.external_id_field or "").strip()
        if not ext_field and params.bulk_operation == "upsert" and clean_records:
            sample = clean_records[0]
            if "Id" in sample or "id" in sample:
                ext_field = "Id"
            elif object_name.lower() in ("contact", "lead") and any(k.lower() == "email" for k in sample.keys()):
                ext_field = next((k for k in sample.keys() if k.lower() == "email"), "Email")

        try:
            result = await self._provider.bulk_ingest(
                creds,
                object_name,
                params.bulk_operation,
                clean_records,
                external_id_field=ext_field,
                timeout=params.timeout_seconds,
                poll_interval=params.poll_interval_seconds,
                max_polls=params.max_polls,
            )
        except ConnectorError as exc:
            if params.bulk_operation != "insert":
                raise
            # Bulk insert mirrors single-record create semantics: a
            # retried job would duplicate every row, so any error is
            # surfaced as final (non-retryable).
            try:
                code = ConnectorErrorCode(exc.code)
            except ValueError:
                code = ConnectorErrorCode.BAD_REQUEST
            raise make_connector_error(code, str(exc), retryable=False) from exc
        output: dict[str, Any] = {
            "job_id": result.get("job_id"),
            "state": result.get("state"),
            "records_processed": result.get("records_processed", 0),
            "records_failed": result.get("records_failed", 0),
            # Stable contract: both lists are always present (empty on
            # success), matching the operation's output schema.
            "failed_records": result.get("failed_records") or [],
            "successful_records": result.get("successful_records") or [],
            "success": result.get("state") == "JobComplete",
        }
        if result.get("error_message"):
            output["error_message"] = result["error_message"]
        return {"output": output, "success": output["success"], "operation": "bulk"}

    async def _op_delete(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        if not params.record_id:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=delete requires record_id.",
                retryable=False,
            )
        await self._provider.delete_record(
            creds, params.object_name, params.record_id, timeout=params.timeout_seconds
        )
        return {"output": {"id": params.record_id, "success": True}, "success": True, "operation": "delete"}

    async def _op_describe(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        """Field discovery (Phase 9): rich per-field metadata so the UI
        can render dynamic object/field configuration — picklists,
        required flags, reference targets and write-ability."""
        body = await self._provider.describe_object(
            creds, params.object_name, timeout=params.timeout_seconds
        )
        fields = []
        for f in body.get("fields", []):
            createable = bool(f.get("createable", False))
            fields.append({
                "name": f.get("name"),
                "label": f.get("label"),
                "type": f.get("type"),
                "createable": createable,
                "updateable": bool(f.get("updateable", False)),
                # Standard Salesforce "required on create": must be
                # createable, non-nillable, and not auto-defaulted.
                "required": (
                    createable
                    and not bool(f.get("nillable", True))
                    and not bool(f.get("defaultedOnCreate", False))
                ),
                "picklist_values": [
                    pv.get("value") for pv in (f.get("picklistValues") or [])
                    if isinstance(pv, dict) and pv.get("value") is not None
                ],
                "reference_to": f.get("referenceTo") or [],
            })
        return {
            "output": {
                "name": body.get("name"),
                "label": body.get("label"),
                "createable": bool(body.get("createable", False)),
                "updateable": bool(body.get("updateable", False)),
                "fields": fields,
            },
            "success": True,
            "operation": "describe",
        }

    async def _op_list(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        body = await self._provider.list_objects(
            creds, timeout=params.timeout_seconds
        )
        return {
            "output": {
                "sobjects": [
                    {"name": s.get("name"), "label": s.get("label"), "createable": s.get("createable")}
                    for s in body.get("sobjects", [])
                ]
            },
            "success": True,
            "operation": "list",
        }

    async def _op_custom_api_call(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        if not params.custom_api_url:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Custom API Call requires 'custom_api_url' (e.g. /services/data/v63.0/sobjects/Account).",
                retryable=False,
            )
        method = (params.custom_api_method or "GET").upper()
        body = params.custom_api_body
        result = await self._provider.custom_api_call(
            creds, method, params.custom_api_url, body=body, timeout=params.timeout_seconds
        )
        return {"output": result, "success": True, "operation": "custom_api_call"}

    async def _op_flow_invoke(self, creds: dict[str, Any], params: SalesforceConnectorParams) -> dict[str, Any]:
        if not params.flow_api_name:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Flow invoke requires 'flow_api_name' (e.g. My_Flow).",
                retryable=False,
            )
        result = await self._provider.invoke_flow(
            creds, params.flow_api_name, params.flow_inputs, timeout=params.timeout_seconds
        )
        return {"output": result.get("output", result), "success": True, "operation": "flow_invoke"}

    @staticmethod
    def _valid_record_id(value: Any, label: str) -> str:
        rid = _coerce_record_id(value)
        if not re.fullmatch(r"[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?", rid):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"{label} must be a valid 15- or 18-character Salesforce record id (got '{rid}').",
                retryable=False,
            )
        return rid

    async def _op_add_note(self, creds: dict[str, Any], params: SalesforceConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        raw_record = raw.get("record")
        record: dict[str, Any] = raw_record if isinstance(raw_record, dict) else (params.record or {})
        parent_id = self._valid_record_id(
            raw.get("parent_id") or params.parent_id or record.get("ParentId") or record.get("parent_id"),
            "add_note parent_id",
        )
        title = str(raw.get("title") or params.title or record.get("Title") or record.get("title") or "").strip()
        if not title:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=add_note requires a non-empty title.",
                retryable=False,
            )
        note_body = raw.get("body") if "body" in raw else (params.body or record.get("Body") or record.get("body") or "")
        if note_body is None:
            note_body = ""
        created = await self._provider.create_record(
            creds, "Note",
            {"ParentId": parent_id, "Title": title, "Body": str(note_body)},
            timeout=params.timeout_seconds,
        )
        return {
            "output": {
                "id": created.get("id"),
                "object_type": "Note",
                "success": created.get("success", True),
            },
            "success": True,
            "operation": "add_note",
        }

    async def _op_add_comment(self, creds: dict[str, Any], params: SalesforceConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        parent_id = self._valid_record_id(
            raw.get("parent_id") or params.parent_id or raw.get("record_id"),
            "add_comment parent_id",
        )
        comment = str(
            raw.get("comment_body") if "comment_body" in raw else (params.comment_body or "")
        ).strip()
        if not comment:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=add_comment requires a non-empty comment_body.",
                retryable=False,
            )
        published = raw.get("is_published", params.is_published)
        if isinstance(published, str):
            published = published.strip().lower() in ("1", "true", "yes", "on")
        created = await self._provider.create_record(
            creds, "CaseComment",
            {"ParentId": parent_id, "CommentBody": comment, "IsPublished": bool(published)},
            timeout=params.timeout_seconds,
        )
        return {
            "output": {
                "id": created.get("id"),
                "object_type": "CaseComment",
                "success": created.get("success", True),
            },
            "success": True,
            "operation": "add_comment",
        }

    async def _op_add_to_campaign(self, creds: dict[str, Any], params: SalesforceConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        campaign_id = self._valid_record_id(
            raw.get("campaign_id") or params.campaign_id,
            "add_to_campaign campaign_id",
        )
        record_id = self._valid_record_id(
            raw.get("record_id") or params.record_id,
            "add_to_campaign record_id",
        )
        member_type = str(raw.get("member_type") or params.member_type or "").strip().lower()
        resource = str(params.resource or "").strip().lower()
        if member_type == "lead" or resource == "lead" or record_id.startswith("00Q"):
            id_field = "LeadId"
        else:
            id_field = "ContactId"
        body: dict[str, Any] = {"CampaignId": campaign_id, id_field: record_id}
        status = str(raw.get("status") if "status" in raw else (params.status or "")).strip()
        if status:
            body["Status"] = status
        created = await self._provider.create_record(
            creds, "CampaignMember", body, timeout=params.timeout_seconds
        )
        return {
            "output": {
                "id": created.get("id"),
                "object_type": "CampaignMember",
                "member_field": id_field,
                "success": created.get("success", True),
            },
            "success": True,
            "operation": "add_to_campaign",
        }

    async def _op_upload_document(self, creds: dict[str, Any], params: SalesforceConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        title = str(raw.get("title") or params.title or "").strip()
        filename = str(
            raw.get("filename") or raw.get("path_on_client") or params.filename or ""
        ).strip()
        content = raw.get("content_base64") if "content_base64" in raw else params.content_base64
        content = str(content or "").strip()
        if not title:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=upload_document requires a title.",
                retryable=False,
            )
        if not filename:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=upload_document requires a filename (PathOnClient).",
                retryable=False,
            )
        if not content:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=upload_document requires content_base64.",
                retryable=False,
            )
        try:
            base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=upload_document content_base64 is not valid base64.",
                retryable=False,
            ) from exc
        body: dict[str, Any] = {
            "Title": title,
            "PathOnClient": filename,
            "VersionData": content,
        }
        parent_id = raw.get("parent_id") or params.parent_id
        if parent_id:
            body["FirstPublishLocationId"] = self._valid_record_id(parent_id, "upload_document parent_id")
        description = raw.get("description") if "description" in raw else params.description
        if description:
            body["Description"] = str(description)
        created = await self._provider.create_record(
            creds, "ContentVersion", body, timeout=params.timeout_seconds
        )
        return {
            "output": {
                "id": created.get("id"),
                "object_type": "ContentVersion",
                "success": created.get("success", True),
            },
            "success": True,
            "operation": "upload_document",
        }

    async def op_health_check(self) -> ConnectorHealthCheck:
        """Report the connector as operational when configured; a live
        check would need a credential, which only exists at run time."""
        if self.status == ConnectorStatus.CONNECTED and self._provider.has_token:
            return ConnectorHealthCheck(healthy=True, message="Salesforce connector is connected.")
        return ConnectorHealthCheck(
            healthy=False,
            message="Salesforce connector is not configured (needs a salesforce credential).",
        )

    async def op_list(self, payload: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "output": {
                "connector_id": self.connector_id,
                "name": self.name,
                "status": self.status,
                "metadata": self._metadata,
            },
            "success": True,
        }

    async def op_describe(self, payload: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"output": self.to_dict(), "success": True}
