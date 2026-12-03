"""The node registry (spec 7: "NODE_REGISTRY = {type: class}").

Importing this module triggers registration of all built-in nodes via
the `register` decorator. Custom nodes can register themselves the same
way --- no core changes required.
"""

from __future__ import annotations

from typing import TypeVar

from app.engine.node_base import IDEMPOTENCY_LEVELS, BaseNode

_ALIASES: dict[str, str] = {
    "sub_workflow_trigger": "execute_workflow_trigger",
    "when_executed_by_another_workflow": "execute_workflow_trigger",
    "execute_sub_workflow": "sub_workflow",
    "csv": "flowsmith.data_load",
    "csv_parser": "flowsmith.data_load",
    "data_load": "flowsmith.data_load",
}


class _AliasedRegistry(dict):
    """Registry dictionary that transparently maps alias keys to canonical node classes."""

    def get(self, key, default=None):
        target = _ALIASES.get(key, key)
        return super().get(target, default)

    def __getitem__(self, key):
        target = _ALIASES.get(key, key)
        return super().__getitem__(target)

    def __contains__(self, key):
        target = _ALIASES.get(key, key)
        return super().__contains__(target)


NODE_REGISTRY: dict[str, type[BaseNode]] = _AliasedRegistry()

NodeType = TypeVar("NodeType", bound=BaseNode)


def register(cls: type[NodeType]) -> type[NodeType]:
    """Decorator that adds a node class to the registry."""
    if not cls.node_type:
        raise ValueError(f"Node class {cls.__name__} has no node_type.")
    if cls.idempotency not in IDEMPOTENCY_LEVELS:
        raise ValueError(
            f"Node {cls.node_type!r} has invalid idempotency {cls.idempotency!r}; "
            f"use one of {sorted(IDEMPOTENCY_LEVELS)} (spec 35)."
        )
    NODE_REGISTRY[cls.node_type] = cls
    return cls


def get(node_type: str) -> type[BaseNode] | None:
    target = _ALIASES.get(node_type, node_type)
    return NODE_REGISTRY.get(target)


_list_cache: list[dict] | None = None
_list_cache_ts: float = 0.0


def list_nodes() -> list[dict]:
    """Metadata for the API sidebar / docs (spec 26.1). Cached 60s."""
    global _list_cache, _list_cache_ts
    import time
    now = time.monotonic()
    if _list_cache is not None and now - _list_cache_ts < 60:
        return _list_cache
    seen_types: set[str] = set()
    items: list[dict] = []
    for cls in NODE_REGISTRY.values():
        if cls.node_type in seen_types:
            continue
        seen_types.add(cls.node_type)
        items.append({
            "type": cls.node_type,
            "version": cls.version,
            "display_name": cls.display_name,
            "description": cls.description,
            "category": cls.category,
            "icon": cls.icon,
            "credential_types": cls.credential_types,
            "input_handles": cls.input_handles,
            "output_handles": cls.output_handles,
            "idempotency": cls.idempotency,  # spec 35
            # Opt-in per-operation metadata. Nodes that do not declare any
            # keep an empty dict and render a flat form.
            "operations": getattr(cls, "operations", {}) or {},
            "parameters_schema": cls.parameters_schema.model_json_schema(),
        })
    _list_cache = items
    _list_cache_ts = now
    return _list_cache


def _load_builtin_nodes() -> None:
    from app.nodes import (  # noqa: F401
        aggregate,
        ai,
        ai_agent,
        auth_fetch,
        auth_store,
        chat_trigger,
        code,
        compare_datasets,
        compression,
        crypto_tools,
        csv_json_transform,
        csv_parser,
        dataload,
        data_table,
        database_query,
        date_time,
        embeddings,
        email_read,
        error_trigger,
        execute_workflow_trigger,
        file_io,
        filter,
        form_trigger,
        ftp,
        git,
        graphql,
        html_extract,
        http_request,
        http_poll_trigger,
        human_approval,
        if_condition,
        item_lists,
        loop,
        loop_over_items,
        loop_while,
        manual_trigger,
        markdown_text,
        memory,
        merge,
        noop,
        output_parser,
        pagination,
        provider_triggers,
        rag_pipeline,
        rename_keys,
        respond_to_webhook,
        rss_feed,
        salesforce_trigger,
        schedule,
        send_email,
        set_data,
        set_variable,
        slack,
        split,
        ssh,
        stop_and_error,
        sub_workflow,
        switch,
        telegram,
        text_splitter,
        token_fetch,
        token_manager,
        token_store,
        router,
        soap_request,
        string_tools,
        wait,
        webhook,
        websocket,
        xml_ops,
        elasticsearch,
        reranker,
        sftp_trigger,
    )
    from app.nodes.native_polling_triggers import register_native_polling_nodes
    from app.nodes.native_stream_triggers import register_native_stream_trigger_nodes
    from app.nodes.parity_ai import register_parity_ai_nodes
    from app.nodes.parity_file_db import register_parity_file_db_nodes
    from app.nodes.parity_local import register_parity_local_nodes
    from app.nodes.parity_web_crypto import register_parity_web_crypto_nodes
    from app.triggers.native_pollers_extra import (
        UNSUPPORTED_EXTRA_NATIVE_POLLERS,
        register_extra_native_pollers,
    )
    from app.triggers.native_business_profile_poller import (
        register_google_business_profile_poller,
    )
    from app.triggers.native_teams_poller import (
        TEAMS_POLLER_KEY,
        register_teams_native_pollers,
    )

    register_native_polling_nodes()
    # Phase 46 W27: add the extra provider pollers and their nodes after the
    # first-wave registration so both share one polling daemon contract.
    register_extra_native_pollers()
    # Phase 51 W34: Microsoft Teams is now a native multi-target poller, so
    # drop its former unsupported reason from the extra registry and opt the
    # poller/node into the shared polling runtime.
    UNSUPPORTED_EXTRA_NATIVE_POLLERS.pop(TEAMS_POLLER_KEY, None)
    register_teams_native_pollers()
    # Phase 50 W33: Google Business Profile reviews poller.  Registers the
    # poller, its node class and the polling/trigger type sets so
    # ``sync_webhooks`` creates the native polling row.
    register_google_business_profile_poller()
    register_native_stream_trigger_nodes()
    register_parity_local_nodes()
    register_parity_web_crypto_nodes()
    register_parity_file_db_nodes()
    register_parity_ai_nodes()


_load_builtin_nodes()

