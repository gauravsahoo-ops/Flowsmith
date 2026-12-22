"""Domain exceptions for connector lifecycle operations."""

from __future__ import annotations


class ConnectorLifecycleError(Exception):
    """A lifecycle request was rejected with a stable machine-readable code."""

    status_code: int = 400
    default_code: str = "CONNECTOR_LIFECYCLE_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        detail: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        if status_code is not None:
            self.status_code = status_code
        self.detail = detail or {}


class ConnectorNotFoundError(ConnectorLifecycleError):
    status_code = 404
    default_code = "CONNECTOR_NOT_FOUND"


class ConnectorReleaseNotFoundError(ConnectorLifecycleError):
    status_code = 404
    default_code = "CONNECTOR_RELEASE_NOT_FOUND"


class ConnectorInstallationNotFoundError(ConnectorLifecycleError):
    status_code = 404
    default_code = "CONNECTOR_INSTALLATION_NOT_FOUND"


class ConnectorUpgradeNotFoundError(ConnectorLifecycleError):
    status_code = 404
    default_code = "CONNECTOR_UPGRADE_NOT_FOUND"


class ConnectorPermissionError(ConnectorLifecycleError):
    status_code = 403
    default_code = "CONNECTOR_PERMISSION_DENIED"


class ConnectorConflictError(ConnectorLifecycleError):
    status_code = 409
    default_code = "CONNECTOR_CONFLICT"


class ConnectorValidationError(ConnectorLifecycleError):
    status_code = 422
    default_code = "CONNECTOR_VALIDATION_FAILED"


class ConnectorUpgradeInProgressError(ConnectorConflictError):
    default_code = "CONNECTOR_UPGRADE_IN_PROGRESS"


class ConnectorBreakingChangeError(ConnectorConflictError):
    default_code = "CONNECTOR_BREAKING_CHANGE_REVIEW_REQUIRED"
