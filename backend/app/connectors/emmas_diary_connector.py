"""Emma's Diary connector implementing ConnectorSDK.

Posts product fields to the partner ``pushproducts`` endpoint selected by the
node's environment. The API key is a node parameter sent in the ``AuthKey``
header; no stored credential is required.
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.connectors import (
    ConnectorCategory,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorSDK,
    make_connector_error,
)
from app.connectors.emmas_diary_definition import (
    EMMAS_DIARY_ENVIRONMENT_URLS,
    EMMAS_DIARY_OPERATION_KEY,
)

MAX_PAYLOAD_BYTES = 950_000
MAX_RESPONSE_BYTES = 1_048_576


class EmmasDiaryParams(BaseModel):
    """Validated node parameters for the Emma's Diary connector."""

    model_config = ConfigDict(extra="ignore")

    environment: str = "staging"
    operation: str = EMMAS_DIARY_OPERATION_KEY
    method: str = ""
    url: str = ""
    api_key: str = ""
    fields: Dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=60.0, ge=1.0, le=300.0)


class EmmasDiaryConnector(ConnectorSDK):
    """Upsert products through the Emma's Diary partner API."""

    connector_id = "emmas_diary"
    display_name = "Emma's Diary"
    description = (
        "Upsert products into Emma's Diary through the staging or production "
        "partner API."
    )
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)

    @property
    def node_types(self) -> List[str]:
        return ["emmas_diary"]

    async def connect(self, config: Dict[str, Any]) -> bool:
        self.status = "connected"
        return True

    async def disconnect(self) -> None:
        self.status = "disconnected"
        self._metadata.clear()

    async def test_connection(self, creds: Dict[str, Any]) -> Dict[str, Any]:
        """Verify the API key against the partner endpoint without writing data."""
        creds = creds or {}
        api_key = str(creds.get("api_key") or "").strip()
        if not api_key:
            return {"ok": False, "message": "Missing Emma's Diary API Key."}
        environment = str(creds.get("environment") or "staging").strip().lower()
        url = EMMAS_DIARY_ENVIRONMENT_URLS.get(environment)
        if not url:
            return {
                "ok": False,
                "message": "environment must be 'staging' or 'production'.",
            }
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "AuthKey": api_key,
        }
        from app.security.safe_http_client import get_safe_http_client

        try:
            response = await get_safe_http_client().request(
                "POST",
                url,
                headers=headers,
                json={},
                timeout=15.0,
                max_response_bytes=MAX_RESPONSE_BYTES,
            )
        except ConnectorError as exc:
            return {"ok": False, "message": f"Emma's Diary connection test failed: {exc.code}."}
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Emma's Diary connection test failed: {type(exc).__name__}.",
            }

        status_code = int(getattr(response, "status_code", 0))
        if status_code in (200, 201, 202, 422):
            return {
                "ok": True,
                "message": "Emma's Diary API reachable and API Key accepted.",
            }
        if status_code in (401, 403):
            return {"ok": False, "message": "Emma's Diary rejected the API Key."}
        return {
            "ok": False,
            "message": f"Emma's Diary returned HTTP {status_code}.",
        }

    @staticmethod
    def _validation_error_message(exc: ValidationError) -> str:
        parts: list[str] = []
        for error in exc.errors(include_url=False, include_input=False):
            location = ".".join(str(part) for part in error.get("loc", ()))
            message = str(error.get("msg") or "Invalid value.")
            parts.append(f"{location}: {message}" if location else message)
        return "; ".join(parts) or "Invalid payload."

    @staticmethod
    def _retry_after_seconds(response: Any) -> float | None:
        try:
            raw = response.headers.get("Retry-After") or response.headers.get("retry-after")
        except Exception:
            raw = None
        if raw in (None, ""):
            return None
        try:
            parsed = float(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(parsed) or parsed < 0:
            return None
        return min(parsed, 300.0)

    @staticmethod
    def _response_text(response: Any) -> str:
        try:
            return str(response.text or "")[:200]
        except Exception:
            return ""

    async def op_execute(
        self,
        operation: str,
        payload: Dict[str, Any],
        context: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        raw_payload = dict(payload or {})
        fields_value = raw_payload.get("fields")
        if isinstance(fields_value, str):
            try:
                fields_value = json.loads(fields_value)
            except ValueError as exc:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Invalid Emma's Diary payload: fields must be a JSON object.",
                    retryable=False,
                ) from exc
            raw_payload["fields"] = fields_value

        try:
            params = EmmasDiaryParams.model_validate(raw_payload)
        except ValidationError as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid Emma's Diary payload: {self._validation_error_message(exc)}",
                retryable=False,
            ) from exc

        requested_operation = str(operation or "").strip().lower()
        if requested_operation in ("", "execute"):
            requested_operation = str(
                params.method or params.operation or EMMAS_DIARY_OPERATION_KEY
            ).strip().lower()
        requested_operation = requested_operation.replace("-", "_").replace(" ", "_")
        if requested_operation != EMMAS_DIARY_OPERATION_KEY:
            raise make_connector_error(
                ConnectorErrorCode.INVALID_OPERATION,
                f"Unsupported Emma's Diary method: {operation}",
                retryable=False,
            )

        environment = str(params.environment or "").strip().lower()
        url = EMMAS_DIARY_ENVIRONMENT_URLS.get(environment)
        if not url:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "environment must be 'staging' or 'production'.",
                retryable=False,
            )

        provided_url = str(params.url or "").strip()
        if provided_url and provided_url.rstrip("/") != url.rstrip("/"):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "URL must match the selected environment.",
                retryable=False,
            )

        api_key = str(params.api_key or "").strip()
        if not api_key:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Emma's Diary API Key is required.",
                retryable=False,
            )

        fields = params.fields if isinstance(params.fields, dict) else {}
        if not fields or not any(str(key).strip() for key in fields):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "At least one product field is required in fields.",
                retryable=False,
            )

        body = {"products": {"product": [fields]}}
        try:
            payload_bytes = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "Product fields must be JSON-serializable.",
                retryable=False,
            ) from exc
        if payload_bytes > MAX_PAYLOAD_BYTES:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Product payload exceeds the {MAX_PAYLOAD_BYTES} byte limit.",
                retryable=False,
            )

        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "AuthKey": api_key,
        }

        from app.security.safe_http_client import get_safe_http_client

        client = get_safe_http_client()
        try:
            response = await client.request(
                "POST",
                url,
                headers=headers,
                json=body,
                timeout=params.timeout_seconds,
                max_response_bytes=MAX_RESPONSE_BYTES,
            )
        except ConnectorError:
            raise
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                "Emma's Diary request timed out.",
                retryable=True,
            ) from exc
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Emma's Diary request failed: {type(exc).__name__}",
                retryable=True,
            ) from exc

        status_code = int(getattr(response, "status_code", 0))
        if status_code >= 400:
            if status_code in (401, 403):
                code = ConnectorErrorCode.AUTH_FAILED
            elif status_code == 404:
                code = ConnectorErrorCode.NOT_FOUND
            elif status_code == 429:
                code = ConnectorErrorCode.RATE_LIMITED
            elif status_code >= 500:
                code = ConnectorErrorCode.UNAVAILABLE
            else:
                code = ConnectorErrorCode.BAD_REQUEST
            detail = self._response_text(response)
            raise make_connector_error(
                code,
                f"Emma's Diary returned HTTP {status_code}: {detail}",
                retryable=status_code in (429, 500, 502, 503, 504),
                retry_after=self._retry_after_seconds(response) if status_code == 429 else None,
            )
        if status_code < 200 or status_code >= 300:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Emma's Diary returned unexpected HTTP {status_code}.",
                retryable=False,
            )

        try:
            data = response.json()
        except Exception:
            data = {"text": self._response_text(response)}

        output = {
            "status_code": status_code,
            "environment": environment,
            "url": url,
            "data": data,
        }
        return {
            "success": True,
            "connector": self.connector_id,
            "operation": EMMAS_DIARY_OPERATION_KEY,
            "environment": environment,
            "url": url,
            "status_code": status_code,
            "data": data,
            "output": output,
        }
