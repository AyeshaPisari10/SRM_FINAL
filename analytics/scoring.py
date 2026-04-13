"""
Composite performance score from config expressions (aligned with risk_config performance weights).
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

from analytics.safe_eval import SafeEvalError, eval_expression

logger = logging.getLogger(__name__)


def _risk_level(score: float, levels: dict[str, dict[str, float]]) -> str:
    for name, bounds in levels.items():
        lo, hi = bounds["min"], bounds["max"]
        if lo <= score < hi:
            return name
    return "CRITICAL"


def _defaults_for_score(row: pd.Series, required: set[str]) -> dict[str, float]:
    """Conservative defaults when aggregates are NaN (no evidence = neutral/low risk contribution)."""
    ctx: dict[str, float] = {}
    for k in required:
        v = row.get(k, np.nan)
        if pd.notna(v):
            ctx[k] = float(v)
            continue
        if k == "avg_delivery_delay_days":
            ctx[k] = 0.0
        elif k == "avg_quality_score":
            ctx[k] = 89.0
        elif k == "avg_fill_rate_pct":
            ctx[k] = 89.0
        elif k == "avg_rejection_rate_pct":
            ctx[k] = 10.0
        else:
            ctx[k] = 0.0
    return ctx


def apply_performance_score(
    tables: dict[str, pd.DataFrame],
    score_cfg: dict[str, Any],
) -> dict[str, pd.DataFrame]:
    profiles = set(score_cfg.get("apply_to_profiles", []))
    components = score_cfg["components"]
    out_col = score_cfg["output_column"]
    level_cfg = score_cfg["risk_levels"]
    required_all: set[str] = set()
    for c in components:
        required_all.update(c["required_inputs"])

    updated: dict[str, pd.DataFrame] = {}
    for name, df in tables.items():
        if name not in profiles:
            updated[name] = df
            continue
        miss = [c for c in required_all if c not in df.columns]
        if miss:
            logger.warning("Profile %s missing score inputs %s; skipping score", name, miss)
            updated[name] = df
            continue
        scores = []
        levels = []
        for idx, row in df.iterrows():
            ctx = _defaults_for_score(row, required_all)
            total = 0.0
            parts_log = {}
            for comp in components:
                w = float(comp["weight"])
                sub = {k: ctx[k] for k in comp["required_inputs"]}
                try:
                    part = eval_expression(comp["expression"], sub)
                except SafeEvalError as e:
                    logger.warning("Score eval failed for %s: %s", comp["id"], e)
                    part = 0.0
                part = max(0.0, min(100.0, part))
                parts_log[comp["id"]] = round(part, 2)
                total += w * part
            final = total
            final = max(0.0, min(100.0, final))
            scores.append(round(final, 2))
            levels.append(_risk_level(final, level_cfg))
            sid = row.get("supplier_id", idx)
            logger.debug("SCORING [%s/%s] inputs=%s parts=%s → %.2f (%s)",
                          name, sid, {k: round(ctx[k], 2) for k in required_all},
                          parts_log, final, _risk_level(final, level_cfg))
        out = df.copy()
        out[out_col] = scores
        out["performance_risk_level"] = levels
        updated[name] = out
        dist = pd.Series(levels).value_counts().to_dict()
        logger.info("SCORING [%s] distribution: %s (n=%d)", name, dist, len(levels))
    return updated
