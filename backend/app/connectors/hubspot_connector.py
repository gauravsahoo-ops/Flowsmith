"""HubSpot connector implementing the ConnectorSDK interface.

The Operation layer: maps connector operations (search, get, create,
update) onto the HubSpotProviderClient (Phase 33), which owns all
HubSpot HTTP concerns — OAuth refresh handling, request construction,
response parsing and error translation.

Layering:

    HubSpot Operation (this connector, op_execute)
        -> HubSpotProviderClient (app.providers.hubspot)
            -> SafeHTTPClient (SSRF-protected, redacted logging)
                -> HubSpot CRM v3 API

The engine routes 'hubspot' node types to this connector; credentials
arrive via the CredentialResolver in context["credentials"]["hubspot"].
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.connectors import (
    ConnectorSDK,
    ConnectorError,
    ConnectorCategory,
    ConnectorStatus,
    ConnectorErrorCode,
    make_connector_error,
)
from app.connectors.operations import ConnectorOperations
from app.providers.hubspot import STANDARD_OBJECTS, HubSpotProviderClient
from app.connectors.time_filters import parse_updated_since, utc_iso, epoch_ms

logger = logging.getLogger(__name__)


class HubSpotConnectorParams(BaseModel):
    """Parameters for a HubSpot connector operation."""

    operation: str = Field(
        default="search",
        description=(
            "Operation to run: search, list, get, create, update, upsert, delete, "
            "get_properties, list_object_types, associate_records, get_owner, "
            "list_pipelines."
        ),
    )
    object_type: str = Field(default="contacts", description="Standard or custom CRM object API name (e.g. contacts, 2-12345678).")
    owner_id: str = Field(default="", description="HubSpot owner id (operation=get_owner).")
    record_id: str = Field(default="", description="Record id (operation=get/update/delete).")
    unique_field: str = Field(default="email", description="Property used to match an existing record (operation=upsert).")
    unique_value: str = Field(default="", description="Value to match against unique_field (operation=upsert).")
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="Property map for the record (operation=create/update).",
    )
    search_field: str = Field(default="email", description="Property to search on (operation=search).")
    search_value: str = Field(default="", description="Value to search for (operation=search).")
    operator: str = Field(default="EQ", description="Filter operator for the single search filter (EQ, NEQ, CONTAINS_TOKEN, ...).")
    filter_groups: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Search filter groups: [{filters: [{property_name, operator, value}]}]. Groups are ORed, filters inside a group are ANDed.",
    )
    filters: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Optional single-group filters [{property_name, operator, value}].",
    )
    sort_by: str = Field(default="", description="Property to sort search results by (e.g. createdate, lastmodifieddate).")
    sort_direction: str = Field(default="DESCENDING", description="Sort direction: ASCENDING or DESCENDING.")
    result_properties: list[str] = Field(
        default_factory=list,
        description="Properties to include on each result (empty = HubSpot default properties).",
    )
    change_type: str = Field(default="any", description="recent: created, updated, or any.")
    since: Any = Field(default="", description="recent: ISO timestamp, epoch ms, or epoch seconds; default last 24 hours.")
    list_id: str = Field(default="", description="HubSpot static contact list id (operations add_to_list/remove_from_list).")
    email: str = Field(default="", description="Contact email (operations add_to_list/remove_from_list).")
    engagement_type: str = Field(
        default="note",
        description="Engagement type: note, task, call, email, or meeting.",
    )
    title: str = Field(default="", description="Engagement title/subject.")
    body: str = Field(default="", description="Engagement body/notes.")
    engagement_status: str = Field(default="", description="Engagement status (task/call/meeting), e.g. NOT_STARTED or COMPLETED.")
    timestamp: Any = Field(default="", description="Engagement timestamp: ISO string or epoch ms/seconds; default now.")
    duration_ms: int = Field(default=0, ge=0, description="Duration in milliseconds for call/meeting engagements.")
    associations: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Engagement associations: [{object_type, record_id}] (e.g. contacts, companies, deals, tickets).",
    )

    # Associations (operation=associate_records)
    from_object_type: str = Field(default="contacts", description="Source object type.")
    from_record_id: str = Field(default="", description="Source record id.")
    to_object_type: str = Field(default="companies", description="Target object type.")
    to_record_id: str = Field(default="", description="Target record id.")
    association_type_id: str = Field(default="1", description="Association type id / label.")

    @field_validator("properties", mode="before")
    @classmethod
    def _properties_must_be_object(cls, value: Any) -> Any:
        """Turn an unresolved expression into an actionable error.

        When a child workflow is run on its own, ``{{ ... }}`` templates have
        no upstream value and arrive as literal strings. Pydantic's default
        dict_type error does not tell the operator why.
        """
        if isinstance(value, str) and "{{" in value:
            raise ValueError(
                "properties must be an object, but the expression was not resolved. "
                "Run this workflow from its parent (which supplies company_properties/"
                "contact_properties/deal_properties), or provide a literal property object."
            )
        return value

    @field_validator(
        "owner_id",
        "record_id",
        "from_record_id",
        "to_record_id",
        "association_type_id",
        mode="before",
    )
    @classmethod
    def _coerce_hubspot_ids(cls, value: Any) -> str:
        """HubSpot returns numeric ids in several v3 responses.

        Node expressions can therefore resolve ``record_id`` /
        ``from_record_id`` / ``to_record_id`` as ints. Pydantic v2 does not
        coerce int to str for these fields by default, so normalize before
        validation instead of failing a live write with a 400 payload error.
        """
        if value is None:
            return ""
        return str(value)

    # Forms (marketing forms + submissions)
    form_id: str = Field(default="", description="HubSpot form GUID (operations get_form_fields/submit_form).")
    form_fields: Any = Field(
        default_factory=dict,
        description=(
            "Form fields to submit: an object mapping field name -> value, or a list "
            "of {name, value, objectTypeId?} objects (operation=submit_form)."
        ),
    )
    portal_id: str = Field(
        default="",
        description="HubSpot portal id for submit_form; falls back to the credential hub_id.",
    )
    form_context: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional HubSpot submission context (hutk, pageUri, pageName, ipAddress, ...).",
    )
    legal_consent_options: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional HubSpot legalConsentOptions object.",
    )
    submitted_at: str = Field(
        default="",
        description="Optional submittedAt timestamp for submit_form (ISO-8601 or epoch ms).",
    )
    skip_validation: bool = Field(
        default=False,
        description="Legacy HubSpot skipValidation flag for submit_form.",
    )
    archived: bool | None = Field(
        default=None,
        description="Optional archived filter for get_form_fields.",
    )

    @field_validator("form_fields", mode="before")
    @classmethod
    def _form_fields_must_be_resolved(cls, value: Any) -> Any:
        if isinstance(value, str) and "{{" in value:
            raise ValueError(
                "form_fields must be an object map or list of {name, value} objects; "
                "the expression was not resolved."
            )
        return value

    # Pagination (operations=search/list)
    limit: int = Field(default=100, ge=1, le=250, description="Records per page.")
    after: str = Field(default="", description="Cursor returned by the previous page (next_cursor / next_offset).")
    return_all: bool = Field(default=False, description="Follow cursors until every record is retrieved.")
    max_pages: int = Field(default=10, ge=1, le=100, description="Upper bound on pages fetched when return_all is on.")
    property_names: list[str] = Field(
        default_factory=list,
        description="Properties to return (operation=list). Empty = the object's defaults.",
    )
    include_archived: bool = Field(default=False, description="Include archived records (operation=list).")
    updated_since: Any = Field(
        default="",
        description=(
            "operation=list: only return records with lastmodifieddate at/after this time. "
            "Accepts ISO-8601, Unix epoch, or relative period like 10m/2h/1d. "
            "Empty/null uses 1970-01-01T00:00:00Z (all records from day 1)."
        ),
    )

    timeout_seconds: float = Field(default=30.0, ge=1, le=300)



class HubSpotConnector(ConnectorSDK, ConnectorOperations):
    """HubSpot connector - first-class integration for the HubSpot CRM v3 API."""

    connector_id = "hubspot"
    display_name = "HubSpot"
    description = "Search and manage standard and custom objects in HubSpot CRM."
    category = ConnectorCategory.API
    version = "1.1.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self._provider = HubSpotProviderClient()

    @property
    def node_types(self) -> list[str]:
        return ["hubspot"]

    # ------------------------------------------------------------------
    # ConnectorSDK interface
    # ------------------------------------------------------------------

    async def connect(self, config: dict[str, Any]) -> bool:
        if not ("private_token" in config or "refresh_token" in config or config.get("oauth")):
            return False
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.status = ConnectorStatus.DISCONNECTED
        self._provider.reset()
        self._metadata.clear()

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        """Verify HubSpot connection by testing credentials against CRM v3."""
        import time
        start_t = time.perf_counter()
        try:
            resp = await self._provider.request(creds, "GET", "/crm/v3/objects/contacts", params={"limit": 1}, timeout=15.0)
            elapsed_ms = round((time.perf_counter() - start_t) * 1000, 2)
            if resp.status_code in (200, 204):
                return {"ok": True, "message": "Successfully connected to HubSpot CRM.", "latency_ms": elapsed_ms}
            return {"ok": False, "message": f"HubSpot returned status {resp.status_code}: {resp.text[:200]}", "latency_ms": elapsed_ms}
        except Exception as exc:
            return {"ok": False, "message": f"HubSpot connection test failed: {exc}"}

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            params = HubSpotConnectorParams.model_validate(payload)
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid HubSpot payload: {exc}",
                retryable=False,
            ) from exc

        creds = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get("hubspot") or {}

        op = (operation or "").lower()
        if op in ("", "execute"):
            op = params.operation.lower()
        try:
            if op == "search":
                return await self._op_search(creds, params, payload)
            if op == "recent":
                return await self._op_recent(creds, params, payload)
            if op == "list":
                return await self._op_list(creds, params, payload)
            if op == "get":
                return await self._op_get(creds, params, payload)
            if op == "create":
                return await self._op_create(creds, params, payload)
            if op == "update":
                return await self._op_update(creds, params, payload)
            if op == "upsert":
                return await self._op_upsert(creds, params, payload)
            if op == "delete":
                return await self._op_delete(creds, params, payload)
            if op == "get_properties":
                return await self._op_get_properties(creds, params, payload)
            if op == "list_object_types":
                return await self._provider.list_object_types(
                    creds, timeout=params.timeout_seconds,
                )
            if op == "associate_records":
                return await self._op_associate_records(creds, params, payload)
            if op == "get_owner":
                owner_id = self._require(self._raw(payload, "owner_id") or params.owner_id, "operation=get_owner requires owner_id.")
                return await self._provider.get_owner(creds, owner_id, timeout=params.timeout_seconds)
            if op == "list_owners":
                limit = int(self._raw(payload, "limit") or 100)
                return await self._provider.list_owners(creds, limit=limit, timeout=params.timeout_seconds)
            if op == "list_pipelines":
                object_type = str(self._raw(payload, "object_type") or params.object_type)
                return await self._provider.list_pipelines(creds, object_type, timeout=params.timeout_seconds)
            if op == "add_to_list":
                return await self._op_add_to_list(creds, params, payload)
            if op == "remove_from_list":
                return await self._op_remove_from_list(creds, params, payload)
            if op == "list_contact_lists":
                raw = payload or {}
                raw_limit = raw.get("limit")
                try:
                    limit = 250 if raw_limit in (None, "") else int(raw_limit)
                except (TypeError, ValueError):
                    limit = 250
                return await self._provider.list_contact_lists(
                    creds, timeout=params.timeout_seconds, limit=limit
                )
            if op == "create_engagement":
                return await self._op_create_engagement(creds, params, payload)
            if op == "get_engagement":
                return await self._op_get_engagement(creds, params, payload)
            if op == "list_engagements":
                return await self._op_list_engagements(creds, params, payload)
            if op == "delete_engagement":
                return await self._op_delete_engagement(creds, params, payload)
            if op == "get_form_fields":
                raw = payload or {}
                return await self._provider.get_form_fields(
                    creds,
                    raw.get("form_id") or params.form_id,
                    archived=raw.get("archived", params.archived),
                    timeout=params.timeout_seconds,
                )
            if op == "submit_form":
                raw = payload or {}
                return await self._provider.submit_form(
                    creds,
                    raw.get("form_id") or params.form_id,
                    raw.get("portal_id") or params.portal_id,
                    raw.get("form_fields") or raw.get("fields") or params.form_fields,
                    context=raw.get("form_context") or raw.get("context") or params.form_context or None,
                    legal_consent_options=(
                        raw.get("legal_consent_options")
                        or params.legal_consent_options
                        or None
                    ),
                    submitted_at=raw.get("submitted_at") or params.submitted_at or None,
                    skip_validation=bool(raw.get("skip_validation", params.skip_validation)),
                    timeout=params.timeout_seconds,
                )
        except ConnectorError:

            raise

        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"Unsupported HubSpot operation '{operation}'.",
            retryable=False,
        )

    @staticmethod
    def _raw(payload: dict[str, Any], key: str) -> Any:
        return (payload or {}).get(key)

    @staticmethod
    def _paging(payload: dict[str, Any], params: HubSpotConnectorParams) -> dict[str, Any]:
        """Resolve pagination controls, preferring the raw payload (expressions)
        over the validated defaults so `{{ $json.next_cursor }}` works."""
        raw = payload or {}

        def _int(key: str, fallback: int, lo: int, hi: int) -> int:
            value = raw.get(key, fallback)
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                parsed = fallback
            return max(lo, min(hi, parsed))

        def _bool(key: str, fallback: bool) -> bool:
            value = raw.get(key, fallback)
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)

        return {
            "limit": _int("limit", params.limit, 1, 250),
            "after": str(raw.get("after", params.after) or "").strip() or None,
            "return_all": _bool("return_all", params.return_all),
            "max_pages": _int("max_pages", params.max_pages, 1, 100),
        }

    def _require(self, raw_value: Any, message: str) -> str:
        value = str(raw_value or "").strip()
        if not value:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, message, retryable=False)
        return value

    async def _op_search(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        ot = str(raw.get("object_type") or params.object_type)
        filter_groups = raw.get("filter_groups", params.filter_groups)
        filters = raw.get("filters", params.filters)
        search_field = str(raw.get("search_field") or params.search_field or "")
        search_value = raw.get("search_value", params.search_value)
        if not filter_groups and not filters:
            if search_value is None or str(search_value) == "":
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "operation=search requires a non-empty search value or filter_groups.",
                    retryable=False,
                )
        page = self._paging(raw, params)
        operator = str(raw.get("operator") or params.operator or "EQ").strip().upper()
        sort_by = str(raw.get("sort_by") or params.sort_by or "").strip()
        sort_direction = str(raw.get("sort_direction") or params.sort_direction or "DESCENDING").strip().upper()
        sorts = raw.get("sorts")
        if not isinstance(sorts, list):
            sorts = [{"propertyName": sort_by, "direction": sort_direction}] if sort_by else None
        result_props = raw.get("result_properties", params.result_properties)
        if not result_props and isinstance(raw.get("properties"), list):
            result_props = raw.get("properties")
        return await self._provider.search_records(
            creds, ot, search_field, search_value,
            timeout=params.timeout_seconds,
            limit=min(page["limit"], 100),
            after=page["after"],
            return_all=page["return_all"],
            max_pages=page["max_pages"],
            filter_groups=filter_groups or None,
            filters=filters or None,
            operator=operator,
            sorts=sorts,
            properties=result_props or None,
        )

    @staticmethod
    def _timestamp_ms(value: Any, *, default_ms: int | None = None) -> int:
        from datetime import UTC, datetime

        if value is None or str(value).strip() == "":
            if default_ms is not None:
                return default_ms
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "A timestamp value is required.",
                retryable=False,
            )
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = int(value)
            return number * 1000 if number < 100_000_000_000 else number
        raw = str(value).strip()
        if raw.isdigit():
            number = int(raw)
            return number * 1000 if number < 100_000_000_000 else number
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return int(parsed.timestamp() * 1000)
        except ValueError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid timestamp '{raw}'. Use an ISO-8601 string or epoch milliseconds.",
                retryable=False,
            ) from exc

    @staticmethod
    def _last_modified_property(object_type: str) -> str:
        """Searchable last-modified clock for the HubSpot CRM Search API.

        Contacts expose ``lastmodifieddate`` as their searchable clock while
        companies, deals, and custom/other objects require
        ``hs_lastmodifieddate``; using the wrong one returns HTTP 400 on
        company/deal searches.
        """
        return (
            "lastmodifieddate"
            if str(object_type or "").strip().lower() == "contacts"
            else "hs_lastmodifieddate"
        )

    @staticmethod
    def _timestamp_iso(value: Any) -> str:
        from datetime import UTC, datetime

        ms = HubSpotConnector._timestamp_ms(
            value if value not in (None, "") else int(datetime.now(UTC).timestamp() * 1000)
        )
        return datetime.fromtimestamp(ms / 1000, tz=UTC).isoformat().replace("+00:00", "Z")

    async def _op_recent(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        import time as _time

        raw = payload or {}
        ot = str(raw.get("object_type") or params.object_type)
        change_type = str(raw.get("change_type") or params.change_type or "any").strip().lower()
        if change_type not in ("created", "updated", "any"):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "operation=recent change_type must be created, updated, or any.",
                retryable=False,
            )
        now_ms = int(_time.time() * 1000)
        raw_since = raw.get("since", params.since)
        since_ms = (
            self._timestamp_ms(raw_since)
            if raw_since not in (None, "")
            else now_ms - 24 * 60 * 60 * 1000
        )
        field = "createdate" if change_type == "created" else self._last_modified_property(ot)
        page = self._paging(raw, params)
        result_props = raw.get("result_properties", params.result_properties)
        if not result_props and isinstance(raw.get("properties"), list):
            result_props = raw.get("properties")
        result = await self._provider.search_records(
            creds, ot,
            timeout=params.timeout_seconds,
            limit=min(page["limit"], 100),
            after=page["after"],
            return_all=page["return_all"],
            max_pages=page["max_pages"],
            filter_groups=[{
                "filters": [{
                    "propertyName": field,
                    "operator": "GTE",
                    "value": str(since_ms),
                }]
            }],
            sorts=[{"propertyName": field, "direction": "DESCENDING"}],
            properties=result_props or None,
        )
        result["change_type"] = change_type
        result["since_ms"] = since_ms
        result["timestamp_field"] = field
        result["objects"] = result.get("records", [])
        result["count"] = len(result.get("records", []))
        result["success"] = True
        return result

    async def _op_add_to_list(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        list_id = self._require(
            raw.get("list_id") or params.list_id,
            "operation=add_to_list requires list_id.",
        )
        result = await self._provider.add_contact_to_list(
            creds, list_id,
            email=str(raw.get("email") or params.email or ""),
            record_id=raw.get("record_id") or params.record_id or "",
            timeout=params.timeout_seconds,
        )
        return {**result, "operation": "add_to_list"}

    async def _op_remove_from_list(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        list_id = self._require(
            raw.get("list_id") or params.list_id,
            "operation=remove_from_list requires list_id.",
        )
        result = await self._provider.remove_contact_from_list(
            creds, list_id,
            record_id=raw.get("record_id") or params.record_id or "",
            email=str(raw.get("email") or params.email or ""),
            timeout=params.timeout_seconds,
        )
        return {**result, "operation": "remove_from_list"}

    async def _op_create_engagement(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        etype = str(raw.get("engagement_type") or params.engagement_type or "note").strip().lower()
        title = str(raw.get("title") or params.title or "").strip()
        body = str(raw.get("body") or params.body or "")
        status = str(raw.get("status") or raw.get("engagement_status") or params.engagement_status or "").strip()
        timestamp = raw.get("timestamp", params.timestamp)
        ts_iso = self._timestamp_iso(timestamp)
        duration_ms = int(raw.get("duration_ms") or params.duration_ms or 0)
        props: dict[str, Any] = {"hs_timestamp": ts_iso}
        if etype in ("note", "notes"):
            props["hs_note_body"] = body or title
            normalized = "note"
        elif etype in ("task", "tasks"):
            props["hs_task_subject"] = title or "Task"
            props["hs_task_body"] = body
            props["hs_task_status"] = status or "NOT_STARTED"
            normalized = "task"
        elif etype in ("call", "calls"):
            props["hs_call_title"] = title or "Call"
            props["hs_call_body"] = body
            if duration_ms:
                props["hs_call_duration"] = str(duration_ms)
            if status:
                props["hs_call_status"] = status
            normalized = "call"
        elif etype in ("email", "emails"):
            props["hs_email_subject"] = title or "Email"
            props["hs_email_text"] = body
            if status:
                props["hs_email_status"] = status
            normalized = "email"
        elif etype in ("meeting", "meetings"):
            props["hs_meeting_title"] = title or "Meeting"
            props["hs_meeting_body"] = body
            if status:
                props["hs_meeting_outcome"] = status
            normalized = "meeting"
        else:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Unsupported engagement_type '{etype}'. Use note, task, call, email, or meeting.",
                retryable=False,
            )

        associations = list(raw.get("associations") or params.associations or [])
        to_object_type = str(raw.get("to_object_type") or params.to_object_type or "").strip()
        to_record_id = str(raw.get("to_record_id") or params.to_record_id or "").strip()
        if to_object_type and to_record_id:
            associations.append({"object_type": to_object_type, "record_id": to_record_id})
        result = await self._provider.create_engagement(
            creds, normalized, props,
            associations=associations,
            timeout=params.timeout_seconds,
        )
        result["operation"] = "create_engagement"
        return result

    @staticmethod
    def _engagement_object_type(raw: dict[str, Any], params: HubSpotConnectorParams) -> tuple[str, str]:
        from app.providers.hubspot import ENGAGEMENT_OBJECT_TYPES

        etype = str(raw.get("engagement_type") or params.engagement_type or "note").strip().lower()
        object_type = ENGAGEMENT_OBJECT_TYPES.get(etype)
        if not object_type:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Unsupported engagement_type '{etype}'. Use note, task, call, email, or meeting.",
                retryable=False,
            )
        return etype, object_type

    async def _op_get_engagement(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        etype, object_type = self._engagement_object_type(raw, params)
        rid = self._require(
            raw.get("record_id") or params.record_id,
            "operation=get_engagement requires record_id.",
        )
        result = await self._provider.get_record(creds, object_type, rid, timeout=params.timeout_seconds)
        return {
            **result,
            "id": rid,
            "engagement_type": etype,
            "object_type": object_type,
            "success": True,
        }

    async def _op_list_engagements(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        etype, object_type = self._engagement_object_type(raw, params)
        page = self._paging(raw, params)
        props = raw.get("result_properties", raw.get("property_names", params.result_properties or params.property_names))
        result = await self._provider.list_records(
            creds, object_type,
            timeout=params.timeout_seconds,
            limit=page["limit"],
            after=page["after"],
            properties=props or None,
            archived=False,
            return_all=page["return_all"],
            max_pages=page["max_pages"],
        )
        result["engagement_type"] = etype
        result["success"] = True
        return result

    async def _op_delete_engagement(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload or {}
        etype, object_type = self._engagement_object_type(raw, params)
        rid = self._require(
            raw.get("record_id") or params.record_id,
            "operation=delete_engagement requires record_id.",
        )
        result = await self._provider.delete_record(creds, object_type, rid, timeout=params.timeout_seconds)
        return {
            **result,
            "engagement_type": etype,
            "object_type": object_type,
            "success": True,
        }

    async def _op_list(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        ot = str(self._raw(payload, "object_type") or params.object_type)
        raw = payload or {}
        page = self._paging(raw, params)
        raw_props = self._raw(payload, "property_names")
        if raw_props is None:
            raw_props = params.property_names
        props = [str(p) for p in raw_props] if isinstance(raw_props, (list, tuple)) else []
        raw_archived = self._raw(payload, "include_archived")
        include_archived = params.include_archived if raw_archived is None else bool(raw_archived)
        has_updated_filter = "updated_since" in raw or (
            params.updated_since is not None and str(params.updated_since).strip() != ""
        )
        if has_updated_filter:
            raw_updated = raw.get("updated_since") if "updated_since" in raw else params.updated_since
            try:
                cutoff = parse_updated_since(raw_updated)
            except ValueError as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"operation=list {exc}",
                    retryable=False,
                ) from exc
            updated_iso = utc_iso(cutoff)
            cutoff_ms = epoch_ms(cutoff)
            modified_field = self._last_modified_property(ot)
            result = await self._provider.search_records(
                creds,
                ot,
                timeout=params.timeout_seconds,
                limit=min(page["limit"], 100),
                after=page["after"],
                return_all=page["return_all"],
                max_pages=page["max_pages"],
                filter_groups=[{
                    "filters": [{
                        "propertyName": modified_field,
                        "operator": "GTE",
                        "value": str(cutoff_ms),
                    }]
                }],
                sorts=[{"propertyName": modified_field, "direction": "DESCENDING"}],
                properties=props or None,
            )
            return {
                "object_type": result.get("object_type", ot),
                "records": result.get("records", []),
                "count": len(result.get("records", [])),
                "pages_fetched": result.get("pages_fetched", 0),
                "has_more": bool(result.get("has_more")),
                "next_cursor": result.get("next_offset"),
                "updated_since": updated_iso,
                "updated_since_ms": cutoff_ms,
                "success": True,
            }
        return await self._provider.list_records(
            creds, ot,
            timeout=params.timeout_seconds,
            limit=page["limit"],
            after=page["after"],
            properties=props,
            archived=include_archived,
            return_all=page["return_all"],
            max_pages=page["max_pages"],
        )

    async def _op_upsert(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        props = self._raw(payload, "properties") or params.properties
        if not isinstance(props, dict) or not props:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST, "operation=upsert requires a properties map.", retryable=False,
            )
        ot = str(self._raw(payload, "object_type") or params.object_type)
        unique_field = str(self._raw(payload, "unique_field") or params.unique_field or "email").strip() or "email"
        unique_value = self._require(
            self._raw(payload, "unique_value") or params.unique_value,
            "operation=upsert requires unique_value.",
        )
        existing = await self._provider.search_records(
            creds, ot, unique_field, unique_value,
            timeout=params.timeout_seconds, limit=1,
        )
        match = existing.get("record") if existing.get("found") else None
        if isinstance(match, dict) and str(match.get("id") or "").strip():
            rid = str(match.get("id"))
            updated = await self._provider.update_record(
                creds, ot, rid, props, timeout=params.timeout_seconds,
            )
            return {
                "id": str(updated.get("id") or rid),
                "record": updated.get("record"),
                "object_type": ot,
                "unique_field": unique_field,
                "unique_value": unique_value,
                "created": False,
                "updated": True,
                "success": True,
            }
        create_props = dict(props)
        create_props.setdefault(unique_field, unique_value)
        created = await self._provider.create_record(
            creds, ot, create_props, timeout=params.timeout_seconds,
        )
        return {
            "id": str(created.get("id") or ""),
            "record": created.get("record"),
            "object_type": ot,
            "unique_field": unique_field,
            "unique_value": unique_value,
            "created": True,
            "updated": False,
            "success": True,
        }

    async def _op_delete(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        ot = str(self._raw(payload, "object_type") or params.object_type)
        rid = self._require(self._raw(payload, "record_id"), "operation=delete requires record_id.")
        return await self._provider.delete_record(creds, ot, rid, timeout=params.timeout_seconds)

    async def _op_get(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        ot = str(self._raw(payload, "object_type") or params.object_type)
        rid = self._require(self._raw(payload, "record_id"), "operation=get requires record_id.")
        return await self._provider.get_record(creds, ot, rid, timeout=params.timeout_seconds)

    async def _op_create(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        props = self._raw(payload, "properties") or params.properties
        if not isinstance(props, dict) or not props:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST, "operation=create requires a properties map.", retryable=False,
            )
        ot = str(self._raw(payload, "object_type") or params.object_type)
        return await self._provider.create_record(creds, ot, props, timeout=params.timeout_seconds)

    async def _op_update(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        props = self._raw(payload, "properties") or params.properties
        if not isinstance(props, dict) or not props:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST, "operation=update requires a properties map.", retryable=False,
            )
        ot = str(self._raw(payload, "object_type") or params.object_type)
        rid = self._require(self._raw(payload, "record_id"), "operation=update requires record_id.")
        return await self._provider.update_record(creds, ot, rid, props, timeout=params.timeout_seconds)

    async def _op_get_properties(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        ot = str(self._raw(payload, "object_type") or params.object_type)
        return await self._provider.get_properties(creds, ot, timeout=params.timeout_seconds)

    async def _op_associate_records(self, creds: dict[str, Any], params: HubSpotConnectorParams, payload: dict[str, Any]) -> dict[str, Any]:
        from_ot = str(self._raw(payload, "from_object_type") or params.from_object_type)
        to_ot = str(self._raw(payload, "to_object_type") or params.to_object_type)
        from_id = self._require(self._raw(payload, "from_record_id") or params.from_record_id, "operation=associate_records requires from_record_id.")
        to_id = self._require(self._raw(payload, "to_record_id") or params.to_record_id, "operation=associate_records requires to_record_id.")
        assoc_id = str(self._raw(payload, "association_type_id") or params.association_type_id or "1")
        return await self._provider.associate_records(
            creds, from_ot, from_id, to_ot, to_id,
            association_type_id=assoc_id,
            timeout=params.timeout_seconds,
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


# Re-exported for definition/discovery parity checks.
HUBSPOT_OBJECTS = STANDARD_OBJECTS
