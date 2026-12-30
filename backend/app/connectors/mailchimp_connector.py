"""Mailchimp connector implementing the ConnectorSDK interface."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.connectors import (
    ConnectorCategory,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorSDK,
    ConnectorStatus,
    make_connector_error,
)
from app.providers.mailchimp import MailchimpProviderClient


class MailchimpConnectorParams(BaseModel):
    operation: str = Field(default="list_lists")
    list_id: str = ""
    email: str = ""
    status: str = "subscribed"
    member_status: str = ""
    limit: int = Field(default=25, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)
    merge_fields: dict[str, Any] = Field(default_factory=dict)
    campaign_id: str = ""
    category_id: str = ""
    tags: list[str] = Field(default_factory=list)
    is_syncing: bool = False
    subject_line: str = ""
    title: str = ""
    from_name: str = ""
    reply_to: str = ""
    preview_text: str = ""
    timeout_seconds: float = Field(default=30.0, ge=1, le=300)

    @field_validator("tags", mode="before")
    @classmethod
    def _coerce_tags(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(value, list):
            return [str(part).strip() for part in value if str(part).strip()]
        return []

    @field_validator("merge_fields", mode="before")
    @classmethod
    def _coerce_merge_fields(cls, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {}
            if text.startswith("{"):
                try:
                    parsed = json.loads(text)
                except Exception:
                    return {}
                return parsed if isinstance(parsed, dict) else {}
        return {}


class MailchimpConnector(ConnectorSDK):
    connector_id = "mailchimp"
    display_name = "Mailchimp"
    description = "Manage Mailchimp audiences and contacts."
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self._provider = MailchimpProviderClient()

    @property
    def node_types(self) -> list[str]:
        return ["mailchimp"]

    async def connect(self, config: dict[str, Any]) -> bool:
        return bool(str(config.get("api_key") or "").strip())

    async def disconnect(self) -> None:
        self.status = ConnectorStatus.DISCONNECTED
        self._metadata.clear()

    async def op_execute(
        self, operation: str, payload: dict[str, Any], context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            params = MailchimpConnectorParams.model_validate(payload or {})
        except Exception as exc:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, f"Invalid Mailchimp payload: {exc}", retryable=False) from exc
        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get("mailchimp") or {}
        raw = payload or {}
        op = (operation or "").lower()
        if op in ("", "execute"):
            op = params.operation.lower()
        timeout = params.timeout_seconds
        try:
            if op == "list_campaigns":
                return await self._provider.list_campaigns(
                    creds,
                    int(raw.get("limit") or params.limit),
                    str(raw.get("campaign_status") or ""),
                    timeout=timeout,
                    offset=int(
                        raw["offset"] if raw.get("offset") is not None else params.offset
                    ),
                )
            if op == "create_campaign":
                return await self._provider.create_campaign(
                    creds,
                    str(raw.get("list_id") or params.list_id),
                    str(raw.get("subject_line") or params.subject_line),
                    str(raw.get("title") or params.title),
                    str(raw.get("from_name") or params.from_name),
                    str(raw.get("reply_to") or params.reply_to),
                    str(raw.get("preview_text") or params.preview_text),
                    timeout=timeout,
                )
            if op == "get_campaign":
                return await self._provider.get_campaign(
                    creds, str(raw.get("campaign_id") or params.campaign_id), timeout=timeout
                )
            if op == "delete_campaign":
                return await self._provider.delete_campaign(
                    creds, str(raw.get("campaign_id") or params.campaign_id), timeout=timeout
                )
            if op == "replicate_campaign":
                return await self._provider.replicate_campaign(
                    creds, str(raw.get("campaign_id") or params.campaign_id), timeout=timeout
                )
            if op == "resend_campaign":
                return await self._provider.resend_campaign(
                    creds, str(raw.get("campaign_id") or params.campaign_id), timeout=timeout
                )
            if op == "send_campaign":
                return await self._provider.send_campaign(
                    creds, str(raw.get("campaign_id") or params.campaign_id), timeout=timeout
                )
            if op == "list_lists":
                return await self._provider.list_lists(
                    creds, int(raw.get("limit") or params.limit), timeout=timeout)
            if op == "get_list":
                return await self._provider.get_list(creds, str(raw.get("list_id") or params.list_id), timeout=timeout)
            if op == "list_members":
                return await self._provider.list_members(
                    creds, str(raw.get("list_id") or params.list_id),
                    int(raw.get("limit") or params.limit),
                    status=str(raw.get("member_status") or params.member_status),
                    offset=int(raw.get("offset") or params.offset),
                    timeout=timeout,
                )
            if op == "delete_member":
                return await self._provider.delete_member(
                    creds, str(raw.get("list_id") or params.list_id),
                    str(raw.get("email") or params.email), timeout=timeout,
                )
            if op == "add_member":
                merge = raw.get("merge_fields") if "merge_fields" in raw else params.merge_fields
                if not isinstance(merge, dict):
                    merge = params.merge_fields if isinstance(params.merge_fields, dict) else {}
                return await self._provider.add_member(
                    creds, str(raw.get("list_id") or params.list_id),
                    str(raw.get("email") or params.email),
                    str(raw.get("status") or params.status), timeout=timeout,
                    merge_fields=merge)
            if op == "get_member":
                return await self._provider.get_member(
                    creds, str(raw.get("list_id") or params.list_id),
                    str(raw.get("email") or params.email), timeout=timeout)
            if op == "update_member":
                fields: dict[str, Any] = {}
                if "status" in raw and str(raw.get("status") or "").strip():
                    fields["status"] = str(raw["status"])
                elif "status" in getattr(params, "model_fields_set", set()) and str(params.status or "").strip():
                    fields["status"] = str(params.status)
                merge = raw.get("merge_fields") if "merge_fields" in raw else params.merge_fields
                if isinstance(merge, dict) and merge:
                    fields["merge_fields"] = merge
                return await self._provider.update_member(
                    creds, str(raw.get("list_id") or params.list_id),
                    str(raw.get("email") or params.email), fields, timeout=timeout)
            if op == "list_interest_categories":
                return await self._provider.list_interest_categories(
                    creds,
                    str(raw.get("list_id") or params.list_id),
                    limit=int(raw.get("limit") or params.limit),
                    offset=int(
                        raw["offset"] if raw.get("offset") is not None else params.offset
                    ),
                    timeout=timeout,
                )
            if op == "list_groups":
                return await self._provider.list_groups(
                    creds,
                    str(raw.get("list_id") or params.list_id),
                    str(raw.get("category_id") or params.category_id),
                    limit=int(raw.get("limit") or params.limit),
                    offset=int(
                        raw["offset"] if raw.get("offset") is not None else params.offset
                    ),
                    timeout=timeout,
                )
            if op in ("add_member_tag", "remove_member_tag"):
                raw_tags = raw.get("tags") if "tags" in raw else params.tags
                if isinstance(raw_tags, str):
                    tags = [part.strip() for part in raw_tags.split(",") if part.strip()]
                elif isinstance(raw_tags, list):
                    tags = [str(part).strip() for part in raw_tags if str(part).strip()]
                else:
                    tags = []
                is_syncing = (
                    bool(raw.get("is_syncing"))
                    if "is_syncing" in raw
                    else params.is_syncing
                )
                args = (
                    creds,
                    str(raw.get("list_id") or params.list_id),
                    str(raw.get("email") or params.email),
                    tags,
                )
                if op == "add_member_tag":
                    return await self._provider.add_member_tag(
                        *args, is_syncing=is_syncing, timeout=timeout
                    )
                return await self._provider.remove_member_tag(
                    *args, is_syncing=is_syncing, timeout=timeout
                )
        except ConnectorError:
            raise
        raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, f"Unsupported Mailchimp operation '{operation}'.", retryable=False)

    async def list_merge_fields(
        self, list_id: str, context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Audience merge-field discovery used by the node field editor.

        Kept off the public operation list so certified operation counts stay
        stable; the provider call is single-sourced here.
        """
        list_id_text = str(list_id or "").strip()
        if not list_id_text:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "list_merge_fields needs a list_id.",
                retryable=False,
            )
        creds: dict[str, Any] = {}
        if context and context.get("credentials"):
            creds = context["credentials"].get("mailchimp") or {}
        return await self._provider.list_merge_fields(creds, list_id_text)

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        """Live credential probe (account root); secret-safe failure messages."""
        from app.connectors import ConnectorError

        try:
            return await self._provider.test_connection(creds)
        except ConnectorError as exc:
            return {"ok": False, "message": f"Connection failed ({exc.code})."}
        except Exception:
            return {"ok": False, "message": "Connection failed."}

    async def op_list(self, payload: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"output": {"connector_id": self.connector_id, "operations": [
            "list_campaigns", "create_campaign", "get_campaign", "delete_campaign",
            "replicate_campaign", "resend_campaign", "send_campaign",
            "list_lists", "get_list", "list_interest_categories", "list_groups",
            "list_members", "delete_member", "add_member", "get_member",
            "update_member", "add_member_tag", "remove_member_tag",
        ]}}
