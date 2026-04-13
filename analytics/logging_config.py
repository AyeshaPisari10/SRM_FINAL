"""
Centralized logging configuration for the Supply Risk Management system.

Call ``setup_logging()`` once at application startup (app.py / run_analytics.py).
All modules use ``logging.getLogger(__name__)`` which flows through this config.

Log levels:
  DEBUG  — raw API responses, individual row calculations, cache hits
  INFO   — request summaries, risk scores, data source status
  WARNING — API failures, missing data, fallbacks used
  ERROR  — critical failures that prevent risk calculation
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from analytics.logging_context import CorrelationIdFilter

_CONFIGURED = False

LOG_FORMAT = (
    "%(asctime)s │ %(levelname)-7s │ corr=%(correlation_id)s │ %(name)-28s │ %(message)s"
)
LOG_DATE_FORMAT = "%H:%M:%S"

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"


def setup_logging(
    level: int = logging.DEBUG,
    log_to_file: bool = True,
    log_file: str = "srm_risk.log",
) -> None:
    """
    Configure root logger with console + optional file handler.
    Safe to call multiple times (only configures once).
    """
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True

    root = logging.getLogger()
    root.setLevel(level)

    corr_filt = CorrelationIdFilter()

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.addFilter(corr_filt)
    console.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
    root.addHandler(console)

    if log_to_file:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(LOG_DIR / log_file, mode="w", encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.addFilter(corr_filt)
        fh.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
        root.addHandler(fh)

    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("yfinance").setLevel(logging.WARNING)
    logging.getLogger("peewee").setLevel(logging.WARNING)
