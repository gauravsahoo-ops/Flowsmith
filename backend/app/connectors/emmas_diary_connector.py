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


class EmmasDiaryConnector(ConnectorSDK):
    """Connector scaffold for Emma's Diary workflows."""

    connector_id = "emmas_diary"
    display_name = "Emma's Diary"
    description = "Connect Flowsmith workflows with Emma's Diary."
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)

    @property
    def node_types(self) -> List[str]:
        return ["emmas_diary"]

    async def connect(self, config: Dict[str, Any]) -> bool:
        return True

    async def disconnect(self) -> None:
        self.status = "disconnected"
        self._metadata.clear()

    async def test_connection(self, creds: Dict[str, Any]) -> Dict[str, Any]:
        """Do not fabricate a live probe while operations are undefined."""
        return {
            "ok": False,
            "message": (
                "Emma's Diary operations are not defined yet; "
                "live connection testing is unavailable."
            ),
        }

    async def op_health_check(self) -> ConnectorHealthCheck:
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
