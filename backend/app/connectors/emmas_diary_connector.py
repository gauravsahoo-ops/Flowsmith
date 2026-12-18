"""Emma's Diary connector implementing ConnectorSDK.

Identity/scaffold only: no vendor operations are implemented yet. Execution
fails loudly with a typed error instead of returning a fabricated success.
"""

from __future__ import annotations

from typing import Any, Dict, List

from app.connectors import (
    ConnectorCategory,
    ConnectorErrorCode,
    ConnectorHealthCheck,
    ConnectorSDK,
    make_connector_error,
)

EMMAS_DIARY_CREDENTIAL_TYPE = "emmas_diary"


class EmmasDiaryConnector(ConnectorSDK):
    """Connector scaffold for Emma's Diary workflows."""

    connector_id = "emmas_diary"
    display_name = "Emma's Diary"
    description = "Connect Flowsmith workflows with Emma's Diary."
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self.credentials: Dict[str, Any] = {}

    @property
    def node_types(self) -> List[str]:
        return ["emmas_diary"]

    async def connect(self, config: Dict[str, Any]) -> bool:
        self.credentials = dict(config or {})
        return True

    async def disconnect(self) -> None:
        self.credentials = {}
        self.status = "disconnected"

    async def test_connection(self, creds: Dict[str, Any]) -> Dict[str, Any]:
        """Report credential presence without fabricating a live probe."""
        key = str((creds or {}).get("api_key") or "").strip()
        if not key:
            return {"ok": False, "message": "Missing Emma's Diary AuthKey."}
        return {
            "ok": False,
            "message": (
                "Emma's Diary operations are not defined yet; "
                "live connection testing is unavailable."
            ),
        }

    async def op_health_check(self) -> ConnectorHealthCheck:
        if not str(self.credentials.get("api_key") or "").strip():
            return ConnectorHealthCheck(
                healthy=False,
                message="Missing Emma's Diary AuthKey.",
            )
        return ConnectorHealthCheck(
            healthy=False,
            message=(
                "Emma's Diary operations are not defined yet; "
                "no live health probe is available."
            ),
        )

    async def op_execute(
        self,
        operation: str,
        payload: Dict[str, Any],
        context: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        creds = (
            ((context or {}).get("credentials") or {}).get(EMMAS_DIARY_CREDENTIAL_TYPE)
            or self.credentials
            or {}
        )
        if not str(creds.get("api_key") or "").strip():
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Emma's Diary AuthKey is required.",
                retryable=False,
            )

        op = (operation or "execute").strip().lower()
        if op != "execute":
            raise make_connector_error(
                ConnectorErrorCode.INVALID_OPERATION,
                f"Unsupported Emma's Diary operation: {operation}",
                retryable=False,
            )

        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            (
                "Emma's Diary operations are not configured yet. "
                "Define real operations before executing this connector."
            ),
            retryable=False,
        )
