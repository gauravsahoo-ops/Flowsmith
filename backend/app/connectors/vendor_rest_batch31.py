"""Catalog conversion batch 31: the remaining Azure catalog-only vendors.

Batch 7 listed ``azure_cosmos_db`` as unsupported because the shared
:class:`~app.connectors.vendor_rest.VendorRESTConnector` has no shared-key
signing auth kind. Batch 8 listed ``azure_storage`` for the same reason plus
binary blob bodies. Both are now implemented natively in
:mod:`app.connectors.azure_native`:

* ``azure_cosmos_db`` - fixed ``https://{account}.documents.azure.com``
  endpoint, master-key HMAC-SHA256 signing over
  ``verb/resource_type/resource_link/date``, and document create/read/update/
  delete/query operations.
* ``azure_storage`` - fixed ``https://{account}.blob.{endpoint_suffix}``
  endpoint (closed set of Azure cloud suffixes), Shared Key HMAC-SHA256
  signing over canonicalized headers/resource, and container create/list plus
  block-blob upload/download/delete/list operations.

There is no ``endpoint_url`` input and no unsigned fallback in either
connector. Operations or protocols that are not implemented honestly are
listed with reasons in the ``*_UNSUPPORTED_*`` dictionaries exported here.
"""

from __future__ import annotations

from app.connectors import ConnectorDefinitionV1, ConnectorSDK
from app.connectors.azure_native import (
    AZURE_COSMOS_DB_KEY,
    AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS,
    AZURE_STORAGE_KEY,
    AZURE_STORAGE_UNSUPPORTED_OPERATIONS,
    AZURE_STORAGE_UNSUPPORTED_PROTOCOLS,
    AzureStorageConnector,
    CosmosDbConnector,
    build_azure_storage_definition,
    build_cosmos_db_definition,
)

BATCH31_CATALOG_KEYS = frozenset({AZURE_COSMOS_DB_KEY, AZURE_STORAGE_KEY})
# Alias kept for callers that use the older BATCH<N>_KEYS spelling.
BATCH31_KEYS = BATCH31_CATALOG_KEYS

# Both catalog-only keys are now served by native connectors. A key belongs in
# this dict only if it still cannot run; an empty dict means the batch is
# fully converted.
UNSUPPORTED_BATCH31_KEYS: dict[str, str] = {}

# Re-exported so registration/audit tooling can report gap reasons from the
# batch module without importing the implementation module.
UNSUPPORTED_BATCH31_OPERATIONS: dict[str, dict[str, str]] = {
    AZURE_COSMOS_DB_KEY: dict(AZURE_COSMOS_DB_UNSUPPORTED_OPERATIONS),
    AZURE_STORAGE_KEY: dict(AZURE_STORAGE_UNSUPPORTED_OPERATIONS),
}
UNSUPPORTED_BATCH31_PROTOCOLS: dict[str, str] = dict(
    AZURE_STORAGE_UNSUPPORTED_PROTOCOLS
)


def build_batch31_connectors() -> list[tuple[ConnectorSDK, ConnectorDefinitionV1]]:
    """Return the native Azure connector/definition pairs for this batch.

    Order is stable (Cosmos DB, then Storage) so registry registration and
    tests see a deterministic list.
    """
    return [
        (CosmosDbConnector(), build_cosmos_db_definition()),
        (AzureStorageConnector(), build_azure_storage_definition()),
    ]


__all__ = [
    "BATCH31_CATALOG_KEYS",
    "BATCH31_KEYS",
    "UNSUPPORTED_BATCH31_KEYS",
    "UNSUPPORTED_BATCH31_OPERATIONS",
    "UNSUPPORTED_BATCH31_PROTOCOLS",
    "build_batch31_connectors",
]
