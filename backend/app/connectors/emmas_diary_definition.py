"""Emma's Diary connector definition.

Scaffold for the Emma's Diary integration. Real workflow operations will be
added here once the partner API surface is confirmed.
"""

from __future__ import annotations

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorLifecycle,
    ConnectorOperationV1,
    CredentialTypeV1,
)

EMMAS_DIARY_CONNECTOR_KEY = "emmas_diary"
EMMAS_DIARY_CONNECTOR_VERSION = "1.0.0"
EMMAS_DIARY_OPERATION_VERSION = "1.0.0"


def build_emmas_diary_definition() -> ConnectorDefinitionV1:
    """Build the version 1.0.0 Emma's Diary connector definition."""
    return ConnectorDefinitionV1(
        connector_key=EMMAS_DIARY_CONNECTOR_KEY,
        display_name="Emma's Diary",
        description=(
            "Connect Flowsmith workflows with Emma's Diary. "
            "Operations will be defined as the integration is built out."
        ),
        category="marketing",
        connector_version=EMMAS_DIARY_CONNECTOR_VERSION,
        lifecycle_status=ConnectorLifecycle.DRAFT.value,
        operations={
            "execute": ConnectorOperationV1(
                connector_key=EMMAS_DIARY_CONNECTOR_KEY,
                connector_version=EMMAS_DIARY_CONNECTOR_VERSION,
                operation_key="execute",
                operation_version=EMMAS_DIARY_OPERATION_VERSION,
                display_name="Execute",
                description=(
                    "Scaffold operation for the Emma's Diary connector. "
                    "Define real operations before executing it."
                ),
                input_schema={"type": "object", "properties": {}},
                output_schema={"type": "object", "properties": {}},
                credential_require="emmas_diary",
                retryable=False,
                idempotency="non_idempotent",
                node_types=["emmas_diary"],
            )
        },
        triggers={},
        credential_types={
            "emmas_diary": CredentialTypeV1(
                type_key="emmas_diary",
                display_name="Emma's Diary API Credentials",
                description=(
                    "Emma's Diary partner API credentials. The AuthKey is sent "
                    "in the AuthKey request header."
                ),
                secret_fields=["api_key"],
                validation_schema={
                    "type": "object",
                    "required": ["api_key"],
                    "properties": {
                        "api_key": {
                            "type": "string",
                            "title": "AuthKey",
                            "format": "password",
                            "description": "Emma's Diary partner API AuthKey.",
                        },
                        "base_url": {
                            "type": "string",
                            "title": "API Base URL (optional)",
                            "description": (
                                "Override the Emma's Diary API base URL for "
                                "staging or production."
                            ),
                        },
                    },
                },
                encryption_required=True,
            )
        },
        metadata={
            "scaffold": True,
            "auth": "API key (AuthKey header)",
            "operations_pending": True,
        },
        icon="emmas_diary",
    )
