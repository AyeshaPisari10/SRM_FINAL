"""
PO-driven operational metrics, composite scores, and rule evaluation.

Configuration lives in ``analytics/config/po_analytics_rules.json``.
Run: ``PYTHONPATH=. python3 -m analytics.run_analytics`` from ``Srm_Updated`` (input paths in config).
"""

from .pipeline import run_pipeline

__all__ = ["run_pipeline"]
