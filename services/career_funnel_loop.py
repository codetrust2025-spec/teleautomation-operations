"""Background upkeep for the career funnel: gateway reconciliation (missed webhooks),
settlement matching, quote expiry, stuck-delivery detection and data-retention purge."""
from __future__ import annotations

import asyncio
import logging
import os

from core.db.connection import use_postgres
from core.job_heartbeats import beat

logger = logging.getLogger(__name__)
INTERVAL_SEC = 15 * 60
STARTUP_DELAY_SEC = 90.0
_task: asyncio.Task | None = None


async def _loop() -> None:
    from features.career_funnel import maintenance

    await asyncio.sleep(STARTUP_DELAY_SEC)
    while True:
        try:
            report = await asyncio.to_thread(maintenance)
            if report.get("reconcile_failures"):
                logger.warning("Career funnel reconciliation failures: %s", report["reconcile_failures"])
            beat("career_funnel_maintenance", interval_sec=INTERVAL_SEC)
        except Exception as exc:  # noqa: BLE001 - the next tick may succeed
            logger.exception("Career funnel maintenance failed")
            beat("career_funnel_maintenance", interval_sec=INTERVAL_SEC, ok=False, error=repr(exc))
        await asyncio.sleep(INTERVAL_SEC)


def start_career_funnel_loop() -> None:
    global _task
    if os.getenv("CAREER_FUNNEL_ENABLED") != "true" or not use_postgres():
        return
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="career-funnel-maintenance")


async def stop_career_funnel_loop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _task = None
