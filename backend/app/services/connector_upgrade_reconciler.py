"""Periodic reconciler for durable connector upgrade requests.

Enqueues queued requests whose retry backoff elapsed and recovers requests
whose worker lease went stale or exceeded their timeout. Runs in the API
process and external workers, like the connector-pack reconciler.
"""

from __future__ import annotations

import asyncio
import logging

from app.config import get_settings

logger = logging.getLogger("connector_upgrades.reconciler")


class ConnectorUpgradeReconciler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None

    async def ensure_started(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                from app.services.connector_upgrades import reconcile_connector_upgrades

                await asyncio.to_thread(reconcile_connector_upgrades)
            except Exception:
                logger.exception("connector upgrade reconciliation failed")
            interval = float(
                getattr(get_settings(), "connector_upgrade_reconcile_interval_seconds", 5.0) or 5.0
            )
            await asyncio.sleep(max(1.0, interval))

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


upgrade_reconciler = ConnectorUpgradeReconciler()
