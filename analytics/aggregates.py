"""
Config-driven group-by aggregates for KPI tables.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)


def _agg_metric(g: pd.DataFrame, spec: dict[str, Any], out_name: str) -> pd.Series:
    kind = spec["kind"]
    if kind == "count":
        return pd.Series({out_name: len(g)})
    field = spec.get("field")
    if field is None:
        raise ValueError(f"Metric {spec.get('id')} requires field for kind {kind}")
    s = g[field]
    if kind == "sum":
        val = pd.to_numeric(s, errors="coerce").sum()
    elif kind == "mean":
        val = pd.to_numeric(s, errors="coerce").mean()
    elif kind == "nunique":
        val = s.nunique(dropna=True)
    else:
        raise ValueError(f"Unknown metric kind: {kind}")
    scale = spec.get("scale")
    if scale is not None:
        val = float(val) * float(scale)
    return pd.Series({out_name: val})


def build_aggregate_tables(
    enriched: pd.DataFrame,
    profiles: list[dict[str, Any]],
) -> dict[str, pd.DataFrame]:
    tables: dict[str, pd.DataFrame] = {}
    for prof in profiles:
        pid = prof["id"]
        group_by = prof["group_by"]
        missing = [c for c in group_by if c not in enriched.columns]
        if missing:
            raise KeyError(f"Profile {pid}: group_by columns missing from data: {missing}")
        rows = []
        for _, g in enriched.groupby(group_by, dropna=False):
            rec = {c: g[c].iloc[0] for c in group_by}
            for m in prof["metrics"]:
                mid = m["id"]
                series = _agg_metric(g, m, mid)
                rec[mid] = series[mid]
            rows.append(rec)
        out = pd.DataFrame(rows)
        tables[pid] = out
        logger.info("Built aggregate %s: %s rows", pid, len(out))
    return tables
