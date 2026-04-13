#!/usr/bin/env python3
"""
CLI entry: config-driven PO analytics (reads CSVs from paths in po_analytics_rules.json, e.g. Processed_data).

Usage (from repository root)::

    PYTHONPATH=Srm_Updated python3 -m analytics.run_analytics --srm-root Srm_Updated

Or from ``Srm_Updated``::

    PYTHONPATH=. python3 -m analytics.run_analytics
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

_SRM_DEFAULT = Path(__file__).resolve().parent.parent


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(
        description="Build operational KPIs, composite scores, and rule firings from configured CSV inputs.",
    )
    parser.add_argument(
        "--srm-root",
        type=Path,
        default=_SRM_DEFAULT,
        help="Srm_Updated root: contains input CSV folder (see config paths) and analytics_output/ (default: parent of analytics/).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "config" / "po_analytics_rules.json",
        help="Path to po_analytics_rules.json",
    )
    args = parser.parse_args()
    srm_root = args.srm_root.resolve()
    if str(srm_root) not in sys.path:
        sys.path.insert(0, str(srm_root))

    from analytics.pipeline import run_pipeline

    out = run_pipeline(srm_root, args.config.resolve())
    logging.info("Done. Output directory: %s", out)


if __name__ == "__main__":
    main()
