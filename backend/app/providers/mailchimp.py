"""Mailchimp provider client.

Mailchimp Marketing API v3 with HTTP Basic auth (any username + API key).
The API key suffix selects the datacenter (e.g. key ending -us21).
Ops: list/get audiences, add/get/update members. 429/5xx retryable.
"""

from __future__ import annotations

import base64
from typing import Any

from app.connectors import ConnectorErrorCode, make_connector_error
from app.security.safe_http_client import get_safe_http_client


def _auth(creds: dict) -> tuple[str, str]:
    api_key = str((creds or {}).get("api_key") or "").strip()
    datacenter = str((creds or {}).get("datacenter") or "").strip()
    if not api_key:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Mailchimp connector needs a 'mailchimp' credential with api_key.",
            retryable=False,
        )
    if not datacenter and "-" in api_key:
        datacenter = api_key.rsplit("-", 1)[1].strip()
    if not datacenter:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Mailchimp datacenter unknown: use an API key ending in -usXX or set datacenter explicitly.",
            retryable=False,
        )
    basic = base64.b64encode(f"anystring:{api_key}".encode()).decode()
    return basic, f"https://{datacenter}.api.mailchimp.com/3.0"


def _raise(status: int, body: str, what: str, payload: Any = None) -> None:
    detail = ""
    if isinstance(payload, dict):
        err = payload.get("detail") or payload.get("title")
        if err:
            detail = f": {str(err)[:200]}"
    if status < 400:
        return
    if status == 401:
        raise make_connector_error(ConnectorErrorCode.AUTH_FAILED, f"Mailchimp auth failed during {what}{detail}.", retryable=False)
    if status == 403:
        raise make_connector_error(ConnectorErrorCode.FORBIDDEN, f"Mailchimp forbade {what}{detail}.", retryable=False)
    if status == 404:
        raise make_connector_error(ConnectorErrorCode.NOT_FOUND, f"Mailchimp resource missing during {what}{detail}.", retryable=False)
    if status == 429:
        raise make_connector_error(ConnectorErrorCode.RATE_LIMITED, f"Mailchimp rate limited during {what}{detail}.", retryable=True)
    if status >= 500:
        raise make_connector_error(ConnectorErrorCode.UNAVAILABLE, f"Mailchimp unavailable during {what}{detail}.", retryable=True)
    raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, f"Mailchimp rejected {what}{detail or ': ' + body[:200]}.", retryable=False)


def _clean_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, dict):
        nested: dict[str, Any] = {}
        for raw_key, raw_item in value.items():
            key = str(raw_key or "").strip()
            if not key:
                continue
            cleaned_item = _clean_value(raw_item)
            if cleaned_item is not None:
                nested[key] = cleaned_item
        return nested or None
    if isinstance(value, (list, tuple)):
        items = [cleaned for cleaned in (_clean_value(v) for v in value) if cleaned is not None]
        return items or None
    return value


def _clean_merge_fields(merge_fields: Any) -> dict[str, Any]:
    """Drop blank merge field values so add_member only sends populated fields."""
    if not isinstance(merge_fields, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for raw_key, raw_value in merge_fields.items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        value = _clean_value(raw_value)
        if value is not None:
            cleaned[key] = value
    return cleaned


class MailchimpProviderClient:
    async def test_connection(self, creds: dict) -> dict:
        """Cheap live probe for the credential Test button (account root)."""
        data = await self._get(creds, "/", "test connection")
        account = data.get("account_id", "") if isinstance(data, dict) else ""
        return {"ok": True, "message": f"Connected (account {account})." if account else "Connected."}

    async def _request(
        self, creds: dict, method: str, path: str, what: str,
        params: dict[str, Any] | None = None, body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict:
        basic, base = _auth(creds)
        try:
            async with get_safe_http_client() as client:
                response = await client.request(
                    method, f"{base}{path}",
                    headers={"Authorization": f"Basic {basic}", "Content-Type": "application/json"},
                    params=params or {}, json=body, timeout=timeout,
                )
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE, f"Mailchimp unreachable during {what}: {exc}", retryable=True,
            ) from exc
        try:
            payload = response.json()
        except Exception:
            payload = {}
        _raise(response.status_code, response.text, what, payload)
        return payload if isinstance(payload, dict) else {}

    async def _get(self, creds: dict, path: str, what: str, params: dict | None = None, timeout: float = 30.0) -> dict:
        return await self._request(creds, "GET", path, what, params=params, timeout=timeout)

    async def list_campaigns(
        self, creds: dict, limit: int = 25, status: str = "", timeout: float = 30.0,
        offset: int = 0,
    ) -> dict:
        params: dict[str, Any] = {
            "count": max(1, min(int(limit or 25), 1000)),
            "offset": max(0, int(offset or 0)),
        }
        if status:
            params["status"] = status
        return await self._get(creds, "/campaigns", "list campaigns", params=params, timeout=timeout)

    async def create_campaign(
        self, creds: dict, list_id: str, subject_line: str, title: str,
        from_name: str, reply_to: str, preview_text: str = "", timeout: float = 30.0,
    ) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "create_campaign needs a list_id.", retryable=False)
        if not str(subject_line or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "create_campaign needs a subject_line.", retryable=False)
        if not str(from_name or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "create_campaign needs a from_name.", retryable=False)
        if not str(reply_to or "").strip() or "@" not in str(reply_to):
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "create_campaign needs a valid reply_to email.", retryable=False)
        settings: dict[str, Any] = {
            "subject_line": str(subject_line).strip(),
            "title": str(title or subject_line).strip(),
            "from_name": str(from_name).strip(),
            "reply_to": str(reply_to).strip(),
        }
        if str(preview_text or "").strip():
            settings["preview_text"] = str(preview_text).strip()
        return await self._request(
            creds, "POST", "/campaigns", "create_campaign",
            body={
                "type": "regular",
                "recipients": {"list_id": str(list_id).strip()},
                "settings": settings,
            },
            timeout=timeout,
        )

    async def get_campaign(self, creds: dict, campaign_id: str, timeout: float = 30.0) -> dict:
        if not str(campaign_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "get_campaign needs a campaign_id.", retryable=False)
        return await self._get(creds, f"/campaigns/{campaign_id}", "get_campaign", timeout=timeout)

    async def delete_campaign(self, creds: dict, campaign_id: str, timeout: float = 30.0) -> dict:
        if not str(campaign_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "delete_campaign needs a campaign_id.", retryable=False)
        await self._request(creds, "DELETE", f"/campaigns/{campaign_id}", "delete_campaign", timeout=timeout)
        return {"campaign_id": campaign_id, "deleted": True, "success": True}

    async def replicate_campaign(self, creds: dict, campaign_id: str, timeout: float = 30.0) -> dict:
        if not str(campaign_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "replicate_campaign needs a campaign_id.", retryable=False)
        return await self._request(
            creds, "POST", f"/campaigns/{campaign_id}/actions/replicate",
            "replicate_campaign", timeout=timeout,
        )

    async def resend_campaign(self, creds: dict, campaign_id: str, timeout: float = 30.0) -> dict:
        if not str(campaign_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "resend_campaign needs a campaign_id.", retryable=False)
        return await self._request(
            creds, "POST", f"/campaigns/{campaign_id}/actions/create-resend",
            "resend_campaign", timeout=timeout,
        )

    async def send_campaign(self, creds: dict, campaign_id: str, timeout: float = 30.0) -> dict:
        if not str(campaign_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "send_campaign needs a campaign_id.", retryable=False)
        await self._request(
            creds, "POST", f"/campaigns/{campaign_id}/actions/send",
            "send_campaign", timeout=timeout,
        )
        return {"campaign_id": campaign_id, "sent": True, "success": True}

    async def list_lists(self, creds: dict, limit: int = 25, timeout: float = 30.0) -> dict:
        return await self._get(creds, "/lists", "list_lists",
                               params={"count": max(1, min(int(limit or 25), 1000))}, timeout=timeout)

    async def get_list(self, creds: dict, list_id: str, timeout: float = 30.0) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "get_list needs a list_id.", retryable=False)
        return await self._get(creds, f"/lists/{list_id}", "get_list", timeout=timeout)

    async def list_merge_fields(
        self, creds: dict, list_id: str, limit: int = 1000, timeout: float = 30.0,
    ) -> dict:
        """List the audience's merge fields (including custom merge tags)."""
        list_id_text = str(list_id or "").strip()
        if not list_id_text:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "list_merge_fields needs a list_id.",
                retryable=False,
            )
        return await self._get(
            creds,
            f"/lists/{list_id_text}/merge-fields",
            "list_merge_fields",
            params={"count": max(1, min(int(limit or 1000), 1000))},
            timeout=timeout,
        )

    @staticmethod
    def _subscriber_hash(email: str) -> str:
        import hashlib

        return hashlib.md5(email.strip().lower().encode(), usedforsecurity=False).hexdigest()

    async def add_member(
        self, creds: dict, list_id: str, email: str, status: str = "subscribed",
        timeout: float = 30.0, merge_fields: dict[str, Any] | None = None,
    ) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "add_member needs a list_id.", retryable=False)
        if not str(email or "").strip() or "@" not in email:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "add_member needs a valid email.", retryable=False)
        if status not in ("subscribed", "pending", "unsubscribed", "cleaned"):
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "add_member status must be subscribed/pending/unsubscribed/cleaned.", retryable=False)
        body: dict[str, Any] = {"email_address": email, "status": status}
        cleaned_fields = _clean_merge_fields(merge_fields)
        if cleaned_fields:
            body["merge_fields"] = cleaned_fields
        return await self._request(creds, "POST", f"/lists/{list_id}/members", "add_member",
                                   body=body, timeout=timeout)

    async def list_members(self, creds: dict, list_id: str, limit: int = 25,
                           status: str = "", timeout: float = 30.0, offset: int = 0) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "list_members needs a list_id.", retryable=False)
        params: dict[str, Any] = {
            "count": max(1, min(int(limit or 25), 1000)),
            "offset": max(0, int(offset or 0)),
        }
        if str(status or "").strip():
            params["status"] = str(status).strip()
        return await self._get(
            creds, f"/lists/{list_id}/members", "list_members",
            params=params, timeout=timeout,
        )

    async def delete_member(self, creds: dict, list_id: str, email: str,
                            timeout: float = 30.0) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "delete_member needs a list_id.", retryable=False)
        if not str(email or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "delete_member needs an email.", retryable=False)
        await self._request(
            creds, "DELETE",
            f"/lists/{list_id}/members/{self._subscriber_hash(email)}",
            "delete_member", timeout=timeout,
        )
        return {"list_id": list_id, "email": email, "deleted": True, "success": True}

    async def get_member(self, creds: dict, list_id: str, email: str, timeout: float = 30.0) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "get_member needs a list_id.", retryable=False)
        if not str(email or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "get_member needs an email.", retryable=False)
        return await self._get(creds, f"/lists/{list_id}/members/{self._subscriber_hash(email)}", "get_member", timeout=timeout)

    async def update_member(self, creds: dict, list_id: str, email: str, fields: dict[str, Any], timeout: float = 30.0) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "update_member needs a list_id.", retryable=False)
        if not str(email or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "update_member needs an email.", retryable=False)
        if not fields:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "update_member needs fields to update.", retryable=False)
        return await self._request(creds, "PATCH", f"/lists/{list_id}/members/{self._subscriber_hash(email)}",
                                   "update_member", body=fields, timeout=timeout)

    async def list_interest_categories(
        self, creds: dict, list_id: str, limit: int = 25, offset: int = 0,
        timeout: float = 30.0,
    ) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "list_interest_categories needs a list_id.", retryable=False)
        return await self._get(
            creds, f"/lists/{list_id}/interest-categories", "list_interest_categories",
            params={
                "count": max(1, min(int(limit or 25), 1000)),
                "offset": max(0, int(offset or 0)),
            },
            timeout=timeout,
        )

    async def list_groups(
        self, creds: dict, list_id: str, category_id: str, limit: int = 25,
        offset: int = 0, timeout: float = 30.0,
    ) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "list_groups needs a list_id.", retryable=False)
        if not str(category_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "list_groups needs a category_id.", retryable=False)
        return await self._get(
            creds, f"/lists/{list_id}/interest-categories/{category_id}/interests",
            "list_groups",
            params={
                "count": max(1, min(int(limit or 25), 1000)),
                "offset": max(0, int(offset or 0)),
            },
            timeout=timeout,
        )

    async def _update_member_tags(
        self, creds: dict, list_id: str, email: str, tags: list[str],
        status: str, is_syncing: bool, timeout: float = 30.0,
    ) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "member tag operation needs a list_id.", retryable=False)
        email_text = str(email or "").strip()
        if not email_text or "@" not in email_text:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "member tag operation needs a valid email.", retryable=False)
        if isinstance(tags, str):
            raw_tags = tags.split(",")
        elif isinstance(tags, (list, tuple, set)):
            raw_tags = list(tags)
        else:
            raw_tags = []
        clean_tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
        if not clean_tags:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "member tag operation needs at least one tag.", retryable=False)
        body: dict[str, Any] = {
            "tags": [{"name": tag, "status": status} for tag in clean_tags],
        }
        if is_syncing:
            body["is_syncing"] = True
        await self._request(
            creds, "POST",
            f"/lists/{list_id}/members/{self._subscriber_hash(email)}/tags",
            "update_member_tags", body=body, timeout=timeout,
        )
        return {
            "list_id": list_id,
            "tags": clean_tags,
            "tag_status": status,
            "success": True,
        }

    async def add_member_tag(
        self, creds: dict, list_id: str, email: str, tags: list[str],
        is_syncing: bool = False, timeout: float = 30.0,
    ) -> dict:
        return await self._update_member_tags(
            creds, list_id, email, tags, "active", is_syncing, timeout=timeout,
        )

    async def remove_member_tag(
        self, creds: dict, list_id: str, email: str, tags: list[str],
        is_syncing: bool = False, timeout: float = 30.0,
    ) -> dict:
        return await self._update_member_tags(
            creds, list_id, email, tags, "inactive", is_syncing, timeout=timeout,
        )
