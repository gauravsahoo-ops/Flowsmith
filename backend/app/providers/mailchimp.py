"""Mailchimp provider client.

Mailchimp Marketing API v3 with an API key (HTTP Basic, any username + key) or
OAuth2 access token (Bearer; token does not expire). For OAuth connections the
datacenter is read from the credential or discovered via the Mailchimp OAuth
metadata endpoint. Ops: list/get audiences, add/get/update members. 429/5xx retryable.
"""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Any

import httpx

from app.connectors import ConnectorErrorCode, make_connector_error
from app.security.safe_http_client import get_safe_http_client

_MAILCHIMP_DC_RE = re.compile(r"^[a-z]{2}\d{1,3}$")
MAILCHIMP_OAUTH_METADATA_URL = "https://login.mailchimp.com/oauth2/metadata"


def _api_key_auth(creds: dict) -> tuple[str, str]:
    api_key = str((creds or {}).get("api_key") or "").strip()
    datacenter = str((creds or {}).get("datacenter") or "").strip().lower()
    if not api_key:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Mailchimp connector needs a 'mailchimp' credential with api_key or OAuth2 access_token.",
            retryable=False,
        )
    if not datacenter and "-" in api_key:
        datacenter = api_key.rsplit("-", 1)[1].strip().lower()
    if not datacenter:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "Mailchimp datacenter unknown: use an API key ending in -usXX or set datacenter explicitly.",
            retryable=False,
        )
    basic = base64.b64encode(f"anystring:{api_key}".encode()).decode()
    return f"Basic {basic}", f"https://{datacenter}.api.mailchimp.com/3.0"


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


class MailchimpProviderClient:
    def __init__(self) -> None:
        self._oauth_dc_cache: dict[str, str] = {}

    async def _oauth_datacenter(
        self, creds: dict, timeout: float = 30.0
    ) -> str:
        dc = str((creds or {}).get("datacenter") or (creds or {}).get("dc") or "").strip().lower()
        if dc:
            if not _MAILCHIMP_DC_RE.fullmatch(dc):
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    "Mailchimp datacenter must look like us22.",
                    retryable=False,
                )
            return dc
        access_token = str((creds or {}).get("access_token") or "").strip()
        if not access_token:
            raise make_connector_error(
                ConnectorErrorCode.NOT_CONFIGURED,
                "Mailchimp OAuth credential needs an access_token.",
                retryable=False,
            )
        cache_key = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
        cached = self._oauth_dc_cache.get(cache_key)
        if cached:
            return cached
        try:
            async with get_safe_http_client() as client:
                response = await client.request(
                    "GET",
                    MAILCHIMP_OAUTH_METADATA_URL,
                    headers={
                        "Authorization": f"OAuth {access_token}",
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                    },
                    timeout=min(float(timeout or 30.0), 30.0),
                )
        except httpx.TimeoutException as exc:
            raise make_connector_error(
                ConnectorErrorCode.TIMEOUT,
                "Mailchimp OAuth metadata request timed out.",
                retryable=True,
            ) from exc
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.UNAVAILABLE,
                f"Mailchimp OAuth metadata endpoint unreachable: {exc}",
                retryable=True,
            ) from exc
        try:
            payload = response.json()
        except Exception:
            payload = {}
        # The metadata endpoint returns HTTP 200 even for invalid tokens; the
        # real answer is the presence of a valid dc prefix and absence of error.
        dc_value = str(payload.get("dc") or "").strip().lower() if isinstance(payload, dict) else ""
        if response.status_code >= 400 or not isinstance(payload, dict) or payload.get("error") or not _MAILCHIMP_DC_RE.fullmatch(dc_value):
            raise make_connector_error(
                ConnectorErrorCode.AUTH_FAILED,
                "Mailchimp OAuth metadata did not return a valid datacenter; reconnect or set datacenter explicitly.",
                retryable=False,
            )
        self._oauth_dc_cache[cache_key] = dc_value
        return dc_value

    async def _auth(
        self, creds: dict, timeout: float = 30.0
    ) -> tuple[dict[str, str], str]:
        creds = creds or {}
        api_key = str(creds.get("api_key") or "").strip()
        access_token = str(creds.get("access_token") or "").strip()
        use_oauth = bool(access_token) and (bool(creds.get("oauth")) or not api_key)
        if use_oauth:
            dc = await self._oauth_datacenter(creds, timeout)
            return {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            }, f"https://{dc}.api.mailchimp.com/3.0"
        auth_value, base = _api_key_auth(creds)
        return {
            "Authorization": auth_value,
            "Content-Type": "application/json",
        }, base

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
        headers, base = await self._auth(creds, timeout)
        try:
            async with get_safe_http_client() as client:
                response = await client.request(
                    method, f"{base}{path}",
                    headers=headers,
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

    @staticmethod
    def _subscriber_hash(email: str) -> str:
        import hashlib

        return hashlib.md5(email.strip().lower().encode(), usedforsecurity=False).hexdigest()

    async def add_member(self, creds: dict, list_id: str, email: str, status: str = "subscribed", timeout: float = 30.0) -> dict:
        if not str(list_id or "").strip():
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "add_member needs a list_id.", retryable=False)
        if not str(email or "").strip() or "@" not in email:
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "add_member needs a valid email.", retryable=False)
        if status not in ("subscribed", "pending", "unsubscribed", "cleaned"):
            raise make_connector_error(ConnectorErrorCode.BAD_REQUEST, "add_member status must be subscribed/pending/unsubscribed/cleaned.", retryable=False)
        return await self._request(creds, "POST", f"/lists/{list_id}/members", "add_member",
                                   body={"email_address": email, "status": status}, timeout=timeout)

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
