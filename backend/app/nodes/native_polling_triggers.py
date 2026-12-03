"""Native provider polling trigger nodes (Phase 42, W20).

These nodes are passive trigger shapes, exactly like
:class:`app.nodes.http_poll_trigger.HttpPollTriggerNode`: the polling daemon
builds the provider request and starts the workflow with the new items; the
node only passes those items through if it ever runs in the engine.

Registration is explicit so :mod:`app.nodes.registry` does not need a direct
import for every provider: the orchestrator calls
:func:`register_native_polling_nodes` once from its built-in loader.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.nodes.http_poll_trigger import HttpPollTriggerNode
from app.nodes.registry import register
from app.triggers.native_pollers import NATIVE_POLLER_NODE_TYPES


class NativePollingTriggerParams(BaseModel):
    """Common daemon interval shared by every native polling trigger."""

    interval_seconds: int = Field(
        default=60,
        ge=30,
        le=86400,
        description="How often the polling daemon checks the provider.",
    )


class GmailTriggerParams(NativePollingTriggerParams):
    query: str = Field(
        default="",
        max_length=1024,
        description="Optional Gmail search query added to messages.list.",
    )
    label_ids: list[str] = Field(
        default_factory=list,
        description="Restrict history polling to the first label id.",
    )
    max_results: int = Field(default=50, ge=1, le=100)
    include_spam_trash: bool = False
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class GoogleCalendarTriggerParams(NativePollingTriggerParams):
    calendar_id: str = Field(default="primary", min_length=1, max_length=255)
    lookback_days: int = Field(
        default=7,
        ge=1,
        le=365,
        description="Initial full-sync window; later polls use the sync token.",
    )
    max_results: int = Field(default=250, ge=1, le=2500)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class MicrosoftOutlookTriggerParams(NativePollingTriggerParams):
    folder: str = Field(default="Inbox", min_length=1, max_length=255)
    mailbox: str = Field(
        default="",
        max_length=255,
        description=(
            "Mailbox user principal name or id for app-only Graph credentials; "
            "leave empty for delegated OAuth (/me)."
        ),
    )
    max_results: int = Field(default=50, ge=1, le=200)
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class EmailReadImapTriggerParams(NativePollingTriggerParams):
    folder: str = Field(default="INBOX", min_length=1, max_length=255)
    unseen_only: bool = True
    limit: int = Field(default=20, ge=1, le=200)
    mark_seen: bool = Field(
        default=False,
        description="Flag fetched messages as seen (default keeps them unread).",
    )
    timeout_seconds: float = Field(default=30.0, ge=5, le=120)


class RssFeedReadTriggerParams(NativePollingTriggerParams):
    url: str = Field(
        min_length=8,
        max_length=2048,
        description="RSS 2.0 or Atom feed URL (http/https).",
    )
    limit: int = Field(default=20, ge=1, le=200)
    timeout_seconds: float = Field(default=20.0, ge=1, le=120)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        from urllib.parse import urlparse

        value = value.strip()
        parsed = urlparse(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError("Feed URL must be a valid http:// or https:// URL.")
        return value


class NativePollingTriggerNode(HttpPollTriggerNode):
    """Passive trigger base; the daemon does the actual polling."""

    category = "Triggers"
    input_handles: list[str] = []
    output_handles: list[str] = ["main"]
    native_poller_key: str = ""

    async def run(
        self,
        ctx: Any,
        params: BaseModel,
        input_items: list[dict[str, Any]],
    ) -> Any:
        # A trigger node normally has no input; if a manual run reaches it,
        # pass the existing trigger item shape through unchanged.  Provider
        # items themselves are supplied by the polling daemon, not fetched
        # here (the node must stay side-effect free during workflow execution).
        return await super().run(ctx, params, input_items)  # type: ignore[arg-type]


class GmailTriggerNode(NativePollingTriggerNode):
    node_type = "gmail_trigger"
    display_name = "Gmail Trigger"
    description = "Poll Gmail for new messages (history cursor, OAuth refresh)."
    icon = "gmail"
    credential_types = ["gmail"]
    parameters_schema = GmailTriggerParams
    native_poller_key = NATIVE_POLLER_NODE_TYPES["gmail_trigger"]


class GoogleCalendarTriggerNode(NativePollingTriggerNode):
    node_type = "google_calendar_trigger"
    display_name = "Google Calendar Trigger"
    description = "Poll Google Calendar events with a sync-token cursor."
    icon = "google_calendar"
    credential_types = ["google_calendar"]
    parameters_schema = GoogleCalendarTriggerParams
    native_poller_key = NATIVE_POLLER_NODE_TYPES["google_calendar_trigger"]


class MicrosoftOutlookTriggerNode(NativePollingTriggerNode):
    node_type = "microsoft_outlook_trigger"
    display_name = "Microsoft Outlook Trigger"
    description = "Poll Outlook mail through the Microsoft Graph delta query."
    icon = "outlook"
    credential_types = ["microsoft_graph"]
    parameters_schema = MicrosoftOutlookTriggerParams
    native_poller_key = NATIVE_POLLER_NODE_TYPES["microsoft_outlook_trigger"]


class EmailReadImapTriggerNode(NativePollingTriggerNode):
    node_type = "email_read_imap"
    display_name = "Email Trigger (IMAP)"
    description = "Poll an IMAP mailbox with a UIDVALIDITY + last-UID cursor."
    icon = "email_read"
    credential_types = ["imap"]
    parameters_schema = EmailReadImapTriggerParams
    native_poller_key = NATIVE_POLLER_NODE_TYPES["email_read_imap"]


class RssFeedReadTriggerNode(NativePollingTriggerNode):
    node_type = "rss_feed_read_trigger"
    display_name = "RSS Feed Trigger"
    description = "Poll an RSS or Atom feed with ETag/Last-Modified conditional GETs."
    icon = "rss_feed"
    credential_types = []
    parameters_schema = RssFeedReadTriggerParams
    native_poller_key = NATIVE_POLLER_NODE_TYPES["rss_feed_read_trigger"]


NATIVE_POLLING_NODE_CLASSES: tuple[type[NativePollingTriggerNode], ...] = (
    GmailTriggerNode,
    GoogleCalendarTriggerNode,
    MicrosoftOutlookTriggerNode,
    EmailReadImapTriggerNode,
    RssFeedReadTriggerNode,
)


def register_native_polling_nodes() -> tuple[str, ...]:
    """Register every native polling node and return the exact node types.

    Idempotent: calling it from the built-in loader after an earlier test
    import simply overwrites the same registry entries.
    """
    registered: list[str] = []
    for cls in NATIVE_POLLING_NODE_CLASSES:
        register(cls)
        registered.append(cls.node_type)
    return tuple(registered)


def native_polling_node_types() -> tuple[str, ...]:
    return tuple(cls.node_type for cls in NATIVE_POLLING_NODE_CLASSES)


__all__ = [
    "EmailReadImapTriggerNode",
    "GmailTriggerNode",
    "GoogleCalendarTriggerNode",
    "MicrosoftOutlookTriggerNode",
    "NATIVE_POLLING_NODE_CLASSES",
    "NativePollingTriggerNode",
    "RssFeedReadTriggerNode",
    "native_polling_node_types",
    "register_native_polling_nodes",
]
