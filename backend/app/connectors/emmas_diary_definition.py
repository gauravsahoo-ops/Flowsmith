"""Emma's Diary connector definition.

Exposes the partner ``pushproducts`` endpoint as an upsert-product operation
for the staging and production environments. Authentication is supplied per
node as an API key (sent as the ``AuthKey`` header), so no stored credential
type is required.
"""

from __future__ import annotations

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorOperationV1,
    ConnectorLifecycle,
)

EMMAS_DIARY_CONNECTOR_KEY = "emmas_diary"
EMMAS_DIARY_CONNECTOR_VERSION = "1.0.0"
EMMAS_DIARY_OPERATION_VERSION = "1.0.0"
EMMAS_DIARY_OPERATION_KEY = "upsert_product"

EMMAS_DIARY_STAGING_URL = (
    "https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts"
)
EMMAS_DIARY_PRODUCTION_URL = (
    "https://eapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts"
)

EMMAS_DIARY_ENVIRONMENT_URLS: dict[str, str] = {
    "staging": EMMAS_DIARY_STAGING_URL,
    "production": EMMAS_DIARY_PRODUCTION_URL,
}


def emmas_diary_url_for_environment(environment: str) -> str:
    """Return the pushproducts URL for an environment ('' if unknown)."""
    return EMMAS_DIARY_ENVIRONMENT_URLS.get(
        str(environment or "").strip().lower(), ""
    )


def build_emmas_diary_definition() -> ConnectorDefinitionV1:
    """Build the version 1.0.0 Emma's Diary connector definition."""
    return ConnectorDefinitionV1(
        connector_key=EMMAS_DIARY_CONNECTOR_KEY,
        display_name="Emma's Diary",
        description=(
            "Upsert products into Emma's Diary through the staging or "
            "production partner API."
        ),
        category="marketing",
        connector_version=EMMAS_DIARY_CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations={
            EMMAS_DIARY_OPERATION_KEY: ConnectorOperationV1(
                connector_key=EMMAS_DIARY_CONNECTOR_KEY,
                connector_version=EMMAS_DIARY_CONNECTOR_VERSION,
                operation_key=EMMAS_DIARY_OPERATION_KEY,
                operation_version=EMMAS_DIARY_OPERATION_VERSION,
                display_name="Upsert Product",
                description=(
                    "Upsert a product through Emma's Diary pushproducts in "
                    "the selected environment."
                ),
                input_schema={
                    "type": "object",
                    "required": [
                        "environment",
                        "operation",
                        "api_key",
                        "fields",
                    ],
                    "properties": {
                        "environment": {
                            "type": "string",
                            "title": "Environment",
                            "enum": ["staging", "production"],
                            "options": {
                                "staging": "Staging",
                                "production": "Production",
                            },
                            "default": "staging",
                            "description": (
                                "Emma's Diary environment. The URL is "
                                "auto-filled from this selection."
                            ),
                        },
                        "operation": {
                            "type": "string",
                            "title": "Method",
                            "enum": [EMMAS_DIARY_OPERATION_KEY],
                            "options": {
                                EMMAS_DIARY_OPERATION_KEY: "Upsert Product",
                            },
                            "default": EMMAS_DIARY_OPERATION_KEY,
                            "description": "Emma's Diary API method.",
                        },
                        "url": {
                            "type": "string",
                            "title": "URL",
                            "default": EMMAS_DIARY_STAGING_URL,
                            "description": (
                                "Auto-filled from the selected environment."
                            ),
                        },
                        "api_key": {
                            "type": "string",
                            "title": "API Key",
                            "format": "password",
                            "description": (
                                "Emma's Diary AuthKey sent in the AuthKey "
                                "header. Prefer an expression such as "
                                "{{ $env.EMMAS_DIARY_API_KEY }}."
                            ),
                        },
                        "fields": {
                            "type": "object",
                            "title": "Fields",
                            "default": {},
                            "description": (
                                "Product fields to send to pushproducts "
                                "(for example ProductMerchantID, Title, "
                                "SalePrice). Values may be expressions."
                            ),
                        },
                    },
                },
                output_schema={
                    "type": "object",
                    "properties": {
                        "status_code": {"type": "integer"},
                        "environment": {"type": "string"},
                        "url": {"type": "string"},
                        "data": {"type": "array", "items": {"type": "object"}},
                    },
                },
                credential_require=None,
                retryable=True,
                idempotency="idempotent",
                node_types=["emmas_diary"],
            )
        },
        triggers={},
        credential_types={},
        metadata={
            "auth": "API key (AuthKey header)",
            "environments": ["staging", "production"],
            "operation": EMMAS_DIARY_OPERATION_KEY,
        },
        icon="emmas_diary",
    )
