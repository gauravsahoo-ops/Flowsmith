"""Native protocol connectors for catalog conversion batch 29.

Batch 29 converts five protocol-heavy catalog entries that the shared
``VendorRESTConnector`` could not honestly implement:

* Mindee: multipart document prediction.
* FileMaker: Data API session login followed by bearer-token record calls.
* Nextcloud: WebDAV file/folder methods plus OCS share/user API calls.
* Odoo: JSON-2 model methods with a bearer API key and database header.
* Unleashed Software: HMAC-SHA256 signatures over the query string.

All five protocols are implemented in :mod:`app.connectors.protocol_rest`, so
:data:`UNSUPPORTED_BATCH29_KEYS` is intentionally empty.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1
from app.connectors.protocol_rest import (
    FileMakerConnector,
    MindeeConnector,
    NextcloudConnector,
    OdooConnector,
    ProtocolConnector,
    ProtocolOperation,
    ProtocolSpec,
    UnleashedConnector,
    build_definition,
)


BATCH29_CATALOG_KEYS = frozenset({
    "mindee",
    "file_maker",
    "next_cloud",
    "odoo",
    "unleashed_software",
})


VENDOR_SPECS: dict[str, ProtocolSpec] = {
    "mindee": ProtocolSpec(
        key="mindee",
        display_name="Mindee",
        description=(
            "Mindee document parsing for invoices and expense receipts. Documents "
            "are uploaded as multipart/form-data to Mindee's fixed v1 API host; "
            "send file_base64, file_name, and optionally mime_type."
        ),
        category="ai",
        base_url="https://api.mindee.net",
        credential_fields=("api_key",),
        operations={
            "parse_invoice": ProtocolOperation(
                "parse_invoice", "Parse Invoice", "POST",
                "/v1/products/mindee/invoices/v4/predict",
                ("file_base64", "file_name"),
                retryable=False,
                idempotency="non_idempotent",
                description=(
                    "Upload an invoice document and return Mindee's invoice v4 "
                    "prediction. Requires file_base64 and file_name."
                ),
            ),
            "parse_receipt": ProtocolOperation(
                "parse_receipt", "Parse Receipt", "POST",
                "/v1/products/mindee/expense_receipts/v4/predict",
                ("file_base64", "file_name"),
                retryable=False,
                idempotency="non_idempotent",
                description=(
                    "Upload an expense receipt and return Mindee's expense receipt "
                    "v4 prediction. Requires file_base64 and file_name."
                ),
            ),
        },
        input_properties={
            "file_base64": {"type": "string", "description": "Base64 document bytes."},
            "file_name": {
                "type": "string",
                "description": "Filename sent in the multipart upload.",
            },
            "mime_type": {
                "type": "string",
                "description": "Document MIME type, such as application/pdf.",
            },
        },
        metadata={"upload": "multipart/form-data", "auth": "token"},
    ),
    "file_maker": ProtocolSpec(
        key="file_maker",
        display_name="FileMaker",
        description=(
            "FileMaker Data API v1 records on a hosted database. The connector "
            "logs in with HTTP Basic credentials at "
            "POST /fmi/data/v1/databases/{database}/sessions, then uses the "
            "returned bearer session token for record calls and logs out."
        ),
        category="developer",
        base_url="https://{host}/fmi/data/v1/databases/{database}",
        credential_fields=("username", "password"),
        extra_required=("host", "database"),
        operations={
            "list_records": ProtocolOperation(
                "list_records", "List Records", "GET",
                "/layouts/{layout}/records",
                ("layout",),
                description=(
                    "List records from a layout. Pass FileMaker query options such "
                    "as _offset, _limit, _sort, and portal in query."
                ),
            ),
            "get_record": ProtocolOperation(
                "get_record", "Get Record", "GET",
                "/layouts/{layout}/records/{record_id}",
                ("layout", "record_id"),
                description="Get one record by record ID from a layout.",
            ),
            "create_record": ProtocolOperation(
                "create_record", "Create Record", "POST",
                "/layouts/{layout}/records",
                ("layout",),
                retryable=False,
                idempotency="non_idempotent",
                description=(
                    "Create a record. The body must contain a FileMaker fieldData "
                    "object (and may contain portalData or options)."
                ),
            ),
            "update_record": ProtocolOperation(
                "update_record", "Update Record", "PATCH",
                "/layouts/{layout}/records/{record_id}",
                ("layout", "record_id"),
                description=(
                    "Edit a record. The body must contain a FileMaker fieldData "
                    "object (and may contain portalData or options)."
                ),
            ),
            "delete_record": ProtocolOperation(
                "delete_record", "Delete Record", "DELETE",
                "/layouts/{layout}/records/{record_id}",
                ("layout", "record_id"),
                description="Delete one record by record ID from a layout.",
            ),
        },
        metadata={"auth": "basic_login_bearer_session", "api_version": "v1"},
    ),
    "next_cloud": ProtocolSpec(
        key="next_cloud",
        display_name="Nextcloud",
        description=(
            "Nextcloud files and folders over WebDAV, plus OCS share and user "
            "operations. Authenticate with the Nextcloud username and password or "
            "app password; WebDAV uses PROPFIND, MKCOL, MOVE, COPY, and DELETE, "
            "while OCS calls send OCS-APIRequest and form-encoded bodies."
        ),
        category="database",
        base_url="https://{host}/remote.php/dav/files/{username}",
        credential_fields=("username", "password"),
        extra_required=("host",),
        operations={
            "list_folder": ProtocolOperation(
                "list_folder", "List Folder", "PROPFIND",
                transport="webdav",
                description=(
                    "List a WebDAV folder with Depth: 1. Pass path; an empty path "
                    "lists the user's root folder."
                ),
            ),
            "get_file_info": ProtocolOperation(
                "get_file_info", "Get File Info", "PROPFIND",
                "path",
                ("path",),
                transport="webdav",
                description="Read WebDAV properties for one path with Depth: 0.",
            ),
            "create_folder": ProtocolOperation(
                "create_folder", "Create Folder", "MKCOL",
                "path",
                ("path",),
                retryable=False,
                idempotency="non_idempotent",
                transport="webdav",
                body_format="none",
                description="Create a folder with MKCOL at path.",
            ),
            "move": ProtocolOperation(
                "move", "Move", "MOVE",
                "path",
                ("path", "to_path"),
                transport="webdav",
                body_format="none",
                description=(
                    "Move a file or folder to to_path. The connector sets the "
                    "full WebDAV Destination URL and Overwrite: T."
                ),
            ),
            "copy": ProtocolOperation(
                "copy", "Copy", "COPY",
                "path",
                ("path", "to_path"),
                retryable=False,
                idempotency="non_idempotent",
                transport="webdav",
                body_format="none",
                description=(
                    "Copy a file or folder to to_path. The connector sets the "
                    "full WebDAV Destination URL and Overwrite: T."
                ),
            ),
            "delete": ProtocolOperation(
                "delete", "Delete", "DELETE",
                "path",
                ("path",),
                transport="webdav",
                body_format="none",
                description="Delete a file or folder at path.",
            ),
            "list_shares": ProtocolOperation(
                "list_shares", "List Shares", "GET",
                "/apps/files_sharing/api/v1/shares",
                transport="ocs",
                description=(
                    "List OCS shares. Pass path, reshares, or subfiles in query."
                ),
            ),
            "create_share": ProtocolOperation(
                "create_share", "Create Share", "POST",
                "/apps/files_sharing/api/v1/shares",
                ("path", "shareType"),
                transport="ocs",
                body_format="form",
                retryable=False,
                idempotency="non_idempotent",
                description=(
                    "Create an OCS share. The form body must contain path and "
                    "shareType; shareWith is required for user, group, email, "
                    "circle, and Talk share types."
                ),
            ),
            "delete_share": ProtocolOperation(
                "delete_share", "Delete Share", "DELETE",
                "/apps/files_sharing/api/v1/shares/{share_id}",
                ("share_id",),
                transport="ocs",
                body_format="none",
                description="Delete an OCS share by share ID.",
            ),
            "list_users": ProtocolOperation(
                "list_users", "List Users", "GET",
                "/cloud/users",
                transport="ocs",
                description="List Nextcloud users. Pass search, limit, or offset in query.",
            ),
            "get_user": ProtocolOperation(
                "get_user", "Get User", "GET",
                "/cloud/users/{user_id}",
                ("user_id",),
                transport="ocs",
                description="Get one Nextcloud user by user ID.",
            ),
            "create_user": ProtocolOperation(
                "create_user", "Create User", "POST",
                "/cloud/users",
                ("userid", "password"),
                transport="ocs",
                body_format="form",
                retryable=False,
                idempotency="non_idempotent",
                description=(
                    "Create a Nextcloud user. The form body must contain userid and "
                    "password, and may contain displayName, email, groups, and quota."
                ),
            ),
            "delete_user": ProtocolOperation(
                "delete_user", "Delete User", "DELETE",
                "/cloud/users/{user_id}",
                ("user_id",),
                transport="ocs",
                body_format="none",
                description="Delete a Nextcloud user by user ID.",
            ),
        },
        metadata={"transports": ["webdav", "ocs"], "auth": "basic"},
    ),
    "odoo": ProtocolSpec(
        key="odoo",
        display_name="Odoo",
        description=(
            "Odoo 19+ External JSON-2 API model methods. Authenticate with a "
            "bearer API key, send X-Odoo-Database, and address the technical "
            "model and method in the fixed /json/2 path."
        ),
        category="erp",
        base_url="https://{host}/json/2",
        credential_fields=("api_key",),
        extra_required=("host", "database"),
        operations={
            "search_read": ProtocolOperation(
                "search_read", "Search and Read", "POST",
                "/{model}/search_read",
                ("model",),
                description=(
                    "Search and read a model. The body accepts domain, fields, "
                    "limit, offset, order, and context."
                ),
            ),
            "read": ProtocolOperation(
                "read", "Read", "POST",
                "/{model}/read",
                ("model",),
                description="Read records by ids. The body requires ids and may contain fields.",
            ),
            "create": ProtocolOperation(
                "create", "Create", "POST",
                "/{model}/create",
                ("model",),
                retryable=False,
                idempotency="non_idempotent",
                description=(
                    "Create records. The body requires a non-empty vals_list array "
                    "of field dictionaries."
                ),
            ),
            "update": ProtocolOperation(
                "update", "Update", "POST",
                "/{model}/write",
                ("model",),
                description=(
                    "Update records. The body requires ids and a non-empty vals "
                    "object."
                ),
            ),
            "delete": ProtocolOperation(
                "delete", "Delete", "POST",
                "/{model}/unlink",
                ("model",),
                description="Delete records. The body requires a non-empty ids array.",
            ),
        },
        metadata={"api": "json-2", "auth": "bearer"},
    ),
    "unleashed_software": ProtocolSpec(
        key="unleashed_software",
        display_name="Unleashed Software",
        description=(
            "Unleashed Software customers, products, and sales orders. Every "
            "request is signed with HMAC-SHA256 over the query string using the "
            "API key and sends api-auth-id and api-auth-signature headers."
        ),
        category="crm",
        base_url="https://api.unleashedsoftware.com",
        credential_fields=("api_id", "api_key"),
        operations={
            "list_customers": ProtocolOperation(
                "list_customers", "List Customers", "GET", "/Customers",
                description=(
                    "List customers. Pass Unleashed filters such as customerCode, "
                    "customerName, pageSize, and pageNumber as query or params."
                ),
            ),
            "list_products": ProtocolOperation(
                "list_products", "List Products", "GET", "/Products",
                description=(
                    "List products. Pass Unleashed filters such as productCode, "
                    "productDescription, pageSize, and pageNumber."
                ),
            ),
            "list_sales_orders": ProtocolOperation(
                "list_sales_orders", "List Sales Orders", "GET", "/SalesOrders",
                description=(
                    "List sales orders. Pass Unleashed filters such as customerCode, "
                    "orderNumber, pageSize, and pageNumber."
                ),
            ),
        },
        metadata={"auth": "hmac_sha256_query_string"},
    ),
}


# Every batch 29 catalog key has a genuine native implementation above.
# Keeping the symbol makes the catalog-gap contract explicit (and lets the
# orchestrator assert that no key was silently skipped).
UNSUPPORTED_BATCH29_KEYS: dict[str, str] = {}


_CONNECTOR_TYPES: dict[str, type[ProtocolConnector]] = {
    "mindee": MindeeConnector,
    "file_maker": FileMakerConnector,
    "next_cloud": NextcloudConnector,
    "odoo": OdooConnector,
    "unleashed_software": UnleashedConnector,
}


def build_batch29_connectors() -> list[tuple[ProtocolConnector, ConnectorDefinitionV1]]:
    """Build batch 29 connector instances and their registration definitions."""
    out: list[tuple[ProtocolConnector, ConnectorDefinitionV1]] = []
    for key, spec in VENDOR_SPECS.items():
        connector_type = _CONNECTOR_TYPES[key]
        out.append((connector_type(spec), build_definition(spec)))
    return out
