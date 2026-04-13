"""
Optional APScheduler background jobs (snapshots + auto-alerts).

Enable with SRM_SCHEDULER_ENABLED=1 and set one or both interval env vars > 0.
"""

from __future__ import annotations

import logging
import os
from typing import Callable

logger = logging.getLogger(__name__)

_scheduler = None


def start_srm_scheduler(
    snapshot_fn: Callable[[], None] | None,
    snapshot_interval_minutes: int,
    autoscan_fn: Callable[[], None] | None,
    autoscan_interval_minutes: int,
) -> None:
    global _scheduler
    if _scheduler is not None:
        return
    if os.environ.get("SRM_SCHEDULER_ENABLED", "0").strip().lower() not in ("1", "true", "yes"):
        logger.info("Background scheduler disabled (SRM_SCHEDULER_ENABLED)")
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
    except ImportError:
        logger.warning("apscheduler not installed; background jobs disabled")
        return

    sched = BackgroundScheduler(timezone="UTC")
    if snapshot_fn and snapshot_interval_minutes > 0:
        sched.add_job(
            snapshot_fn,
            "interval",
            minutes=snapshot_interval_minutes,
            id="srm_snapshots",
            replace_existing=True,
        )
        logger.info("Scheduled snapshots every %s minutes", snapshot_interval_minutes)
    if autoscan_fn and autoscan_interval_minutes > 0:
        sched.add_job(
            autoscan_fn,
            "interval",
            minutes=autoscan_interval_minutes,
            id="srm_autoscan",
            replace_existing=True,
        )
        logger.info("Scheduled auto-scan every %s minutes", autoscan_interval_minutes)
    if not sched.get_jobs():
        logger.info("No scheduler jobs configured (set SRM_SNAPSHOT_INTERVAL_MINUTES / SRM_AUTOSCAN_INTERVAL_MINUTES)")
        return
    sched.start()
    _scheduler = sched
    logger.info("APScheduler started (%d job(s))", len(sched.get_jobs()))
