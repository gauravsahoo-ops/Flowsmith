"""Provider-backed option sources for node parameter pickers.

The connector declares which fields can be populated live. Handlers call the
connector's own operation (single source of API truth) and return a small,
secret-free ``[{label, value}]`` list.
"""

from __future__ import annotations

from typing import Any

# connector key -> field -> frontend metadata
OPTION_SOURCES: dict[str, dict[str, dict[str, Any]]] = {
    "google_analytics": {
        "property_id": {
            "depends_on": [],
            "placeholder": "Search GA4 properties or paste a property ID",
            "searchable": True,
            "allow_custom": True,
            "empty_message": "No GA4 properties found. Paste a numeric property ID to continue.",
        },
        "metrics": {
            "depends_on": ["property_id"],
            "placeholder": "Search GA4 metrics",
            "searchable": True,
            "allow_custom": True,
        },
        "dimensions": {
            "depends_on": ["property_id"],
            "placeholder": "Search GA4 dimensions",
            "searchable": True,
            "allow_custom": True,
        },
    },
    "google_sheets": {
        "spreadsheet_id": {
            "depends_on": [],
            "placeholder": "Search Google Sheets or paste a spreadsheet ID",
            "searchable": True,
            "allow_custom": True,
            "empty_message": "No spreadsheets found. Paste a spreadsheet ID to use a shared sheet.",
        },
        "range": {
            "depends_on": ["spreadsheet_id"],
            "placeholder": "Select a sheet or enter a range",
            "searchable": True,
        },
        "match_column": {
            "depends_on": ["spreadsheet_id", "range"],
            "placeholder": "Select a header column",
            "searchable": True,
        },
    },
    "mailchimp": {
        "list_id": {
            "depends_on": [],
            "placeholder": "Search audiences",
            "searchable": True,
        },
        "campaign_id": {
            "depends_on": [],
            "placeholder": "Search campaigns",
            "searchable": True,
        },
        "category_id": {
            "depends_on": ["list_id"],
            "placeholder": "Search interest categories",
            "searchable": True,
        },
    },
    "meta_ads": {
        "page_id": {
            "depends_on": [],
            "placeholder": "Search Meta Pages",
            "searchable": True,
        },
        "form_id": {
            "depends_on": ["page_id"],
            "placeholder": "Search lead forms",
            "searchable": True,
        },
        "leadgen_form_id": {
            "depends_on": ["page_id"],
            "placeholder": "Search lead forms",
            "searchable": True,
        },
    },
    "dynamics_crm": {
        "entity": {
            "depends_on": [],
            "placeholder": "Search tables",
            "searchable": True,
        },
    },
    "salesforce": {
        "object_name": {
            "depends_on": [],
            "placeholder": "Search Salesforce objects",
            "searchable": True,
        },
        "search_field": {
            "depends_on": ["object_name"],
            "placeholder": "Search fields",
            "searchable": True,
        },
    },
    "hubspot": {
        "object_type": {
            "depends_on": [],
            "placeholder": "Search HubSpot objects",
            "searchable": True,
        },
        "from_object_type": {
            "depends_on": [],
            "placeholder": "Search HubSpot objects",
            "searchable": True,
        },
        "to_object_type": {
            "depends_on": [],
            "placeholder": "Search HubSpot objects",
            "searchable": True,
        },
        "search_field": {
            "depends_on": ["object_type"],
            "placeholder": "Search HubSpot properties",
            "searchable": True,
        },
        "property_names": {
            "depends_on": ["object_type"],
            "placeholder": "Search HubSpot properties",
            "searchable": True,
        },
        "unique_field": {
            "depends_on": ["object_type"],
            "placeholder": "Search HubSpot properties",
            "searchable": True,
        },
        "sort_by": {
            "depends_on": ["object_type"],
            "placeholder": "Search HubSpot properties",
            "searchable": True,
        },
        "result_properties": {
            "depends_on": ["object_type"],
            "placeholder": "Search HubSpot properties",
            "searchable": True,
        },
        "list_id": {
            "depends_on": [],
            "placeholder": "Search HubSpot lists",
            "searchable": True,
        },
    },
}


def source_for(connector_key: str, field: str) -> dict[str, Any] | None:
    return (OPTION_SOURCES.get(connector_key) or {}).get(field)


def _items(payload: Any, *keys: str) -> list[dict[str, Any]]:
    """Find the first list under any of ``keys``, tolerating nested data."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    for container in ("data", "output", "result"):
        nested = payload.get(container)
        found = _items(nested, *keys)
        if found:
            return found
    return []


def _option(label: Any, value: Any) -> dict[str, str] | None:
    if value is None or str(value).strip() == "":
        return None
    return {"label": str(label or value), "value": str(value)}


async def load_options(
    *,
    connector_key: str,
    field: str,
    connector: Any,
    credentials: dict[str, Any],
    depends: dict[str, Any],
) -> list[dict[str, str]]:
    """Return provider-backed options for one field."""
    from app.connectors.option_sources import _items, _option  # self-import keeps patching easy

    async def run(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await connector.op_execute(
            operation, payload, {"credentials": {connector_key: credentials}}
        )

    if connector_key == "google_analytics" and field == "property_id":
        lister = getattr(connector, "list_properties", None)
        if not callable(lister):
            return []
        lister_any: Any = lister
        properties = await lister_any(credentials)
        options: list[dict[str, str]] = []
        for prop in properties or []:
            if not isinstance(prop, dict):
                continue
            property_id = str(prop.get("property_id") or "").strip()
            if not property_id:
                continue
            display_name = str(prop.get("display_name") or property_id).strip()
            option: dict[str, str] = {
                "label": f"{display_name} ({property_id})",
                "value": property_id,
            }
            account_name = str(prop.get("account_display_name") or "").strip()
            if account_name:
                option["description"] = f"GA4 account: {account_name}"
            options.append(option)
        return options

    if connector_key == "google_analytics" and field in ("metrics", "dimensions"):
        property_id = str(depends.get("property_id") or "").strip()
        if not property_id:
            return []
        result = await run("get_metadata", {"params": {"property_id": property_id}})
        payload = result.get("data") if isinstance(result, dict) else None
        if not isinstance(payload, dict):
            payload = result if isinstance(result, dict) else {}
        raw_items = payload.get(field)
        if not isinstance(raw_items, list):
            return []
        options = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            value = str(item.get("apiName") or item.get("name") or "").strip()
            if not value:
                continue
            label = str(item.get("uiName") or value).strip()
            option = {"label": label, "value": value}
            description = str(item.get("description") or "").strip()
            if description:
                option["description"] = description
            options.append(option)
        options.sort(key=lambda option: option["label"].lower())
        return options

    if connector_key == "google_sheets" and field == "spreadsheet_id":
        provider = getattr(connector, "_provider", None)
        if provider is None or not hasattr(provider, "authorized_request"):
            return []
        options: list[dict[str, str]] = []
        page_token = ""
        # Follow Drive pagination so every accessible spreadsheet is listed.
        for _ in range(50):
            params = {
                "q": "mimeType='application/vnd.google-apps.spreadsheet' and trashed=false",
                "fields": "nextPageToken, files(id,name)",
                "pageSize": 100,
                "orderBy": "modifiedTime desc",
                "includeItemsFromAllDrives": "true",
                "supportsAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            response = await provider.authorized_request(
                creds=credentials,
                method="GET",
                url="https://www.googleapis.com/drive/v3/files",
                params=params,
                timeout=30.0,
                what="list spreadsheets",
            )
            data = response.json()
            for opt in (
                _option(item.get("name"), item.get("id"))
                for item in data.get("files", [])
            ):
                if opt:
                    options.append(opt)
            page_token = str(data.get("nextPageToken") or "").strip()
            if not page_token:
                break
        return options

    if connector_key == "google_sheets" and field == "range":
        spreadsheet_id = str(depends.get("spreadsheet_id") or "").strip()
        if not spreadsheet_id:
            return []
        result = await run("get_info", {"spreadsheet_id": spreadsheet_id})
        sheets = _items(result, "sheets")
        out = []
        for sheet in sheets:
            if not isinstance(sheet, dict):
                continue
            # get_info returns normalized {sheet_id, title, index}; raw Google
            # metadata uses {properties: {title}}. Accept both shapes.
            raw_props = sheet.get("properties")
            props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
            title = props.get("title") or sheet.get("title")
            if title:
                out.append({"label": str(title), "value": str(title)})
        return out

    if connector_key == "google_sheets" and field == "match_column":
        spreadsheet_id = str(depends.get("spreadsheet_id") or "").strip()
        if not spreadsheet_id:
            return []
        range_ = str(depends.get("range") or "Sheet1!A1:Z100").strip() or "Sheet1!A1:Z100"
        result = await run("read", {"spreadsheet_id": spreadsheet_id, "range": range_})
        rows = _items(result, "rows")
        headers = []
        if rows and isinstance(rows[0], dict):
            values = rows[0].get("values")
            if isinstance(values, list):
                headers = values
        out = []
        seen = set()
        for header in headers:
            label = str(header).strip() if header is not None else ""
            if not label or label.lower() in seen:
                continue
            seen.add(label.lower())
            out.append({"label": label, "value": label})
        return out

    if connector_key == "mailchimp":
        if field == "campaign_id":
            result = await run("list_campaigns", {"limit": 100})
            options = []
            for item in _items(result, "campaigns"):
                raw_settings = item.get("settings")
                settings: dict[str, Any] = raw_settings if isinstance(raw_settings, dict) else {}
                label = (
                    settings.get("title")
                    or settings.get("subject_line")
                    or item.get("id")
                )
                opt = _option(label, item.get("id"))
                if opt:
                    options.append(opt)
            return options
        if field == "category_id":
            list_id = str(depends.get("list_id") or "").strip()
            if not list_id:
                return []
            result = await run(
                "list_interest_categories", {"list_id": list_id, "limit": 100}
            )
            return [
                opt
                for opt in (
                    _option(item.get("title") or item.get("id"), item.get("id"))
                    for item in _items(result, "categories")
                )
                if opt
            ]
        result = await run("list_lists", {"limit": 100})
        return [
            opt
            for opt in (_option(item.get("name"), item.get("id")) for item in _items(result, "lists"))
            if opt
        ]

    if connector_key == "meta_ads":
        if field == "page_id":
            result = await run("list_pages", {})
            return [
                opt
                for opt in (_option(item.get("name"), item.get("id")) for item in _items(result, "data"))
                if opt
            ]
        if field in ("form_id", "leadgen_form_id"):
            page_id = str(depends.get("page_id") or "").strip()
            if not page_id:
                return []
            result = await run("list_leadgen_forms", {"page_id": page_id})
            return [
                opt
                for opt in (_option(item.get("name"), item.get("id")) for item in _items(result, "data"))
                if opt
            ]

    if connector_key == "dynamics_crm" and field == "entity":
        result = await run("list_tables", {})
        return [
            opt
            for opt in (
                _option(
                    (item.get("display_name") or {}).get("user_localized_label", {}).get("label")
                    if isinstance(item.get("display_name"), dict)
                    else item.get("display_name"),
                    item.get("logical_name") or item.get("entity_set"),
                )
                for item in _items(result, "tables")
            )
            if opt
        ]

    if connector_key == "salesforce":
        if field == "object_name":
            result = await run("list", {"resource": "Search"})
            return [
                opt
                for opt in (
                    _option(item.get("label") or item.get("name"), item.get("name"))
                    for item in _items(result, "sobjects")
                )
                if opt
            ]
        if field == "search_field":
            object_name = str(depends.get("object_name") or "").strip()
            if not object_name:
                return []
            result = await run("describe", {"object_name": object_name})
            return [
                opt
                for opt in (
                    _option(item.get("label") or item.get("name"), item.get("name"))
                    for item in _items(result, "fields")
                )
                if opt
            ]

    if connector_key == "hubspot":
        if field in ("object_type", "from_object_type", "to_object_type"):
            result = await run("list_object_types", {})
            return [
                opt
                for opt in (
                    _option(item.get("label") or item.get("name"), item.get("key") or item.get("name"))
                    for item in _items(result, "objects")
                )
                if opt
            ]
        if field == "list_id":
            result = await run("list_contact_lists", {})
            return [
                opt
                for opt in (
                    _option(item.get("name"), item.get("id"))
                    for item in _items(result, "lists")
                )
                if opt
            ]
        if field in ("search_field", "property_names", "unique_field", "sort_by", "result_properties"):
            object_type = str(depends.get("object_type") or "").strip()
            if not object_type:
                return []
            result = await run("get_properties", {"object_type": object_type})
            return [
                opt
                for opt in (
                    _option(item.get("label") or item.get("name"), item.get("name"))
                    for item in _items(result, "properties")
                )
                if opt
            ]

    return []
