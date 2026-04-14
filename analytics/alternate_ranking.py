"""
Rule-based ranking for alternate suppliers (batch/overview metrics only).

Live financial/geo refresh is optional and applied in app.py for top-N candidates only.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CONFIG_NAME = "alternate_rank_weights.json"


def _config_path(srm_root: Path) -> Path:
    return srm_root / "analytics" / "config" / _CONFIG_NAME


def load_rank_config(srm_root: Path) -> dict[str, Any]:
    p = _config_path(srm_root)
    if not p.exists():
        return {
            "weights": {
                "lower_overall_risk": 0.38,
                "shared_material_coverage": 0.28,
                "country_diversification": 0.14,
                "lower_dependency_risk": 0.12,
                "lower_operational_risk": 0.08,
            }
        }
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _num(row: dict[str, Any] | None, key: str) -> float | None:
    if not row:
        return None
    v = row.get(key)
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(x):
        return None
    return x


def _inv_score(score: float | None, *, neutral: float = 50.0) -> float:
    """Higher is better: low risk → high term."""
    s = neutral if score is None else float(score)
    s = max(0.0, min(100.0, s))
    return (100.0 - s) / 100.0


_USER_PREF_RANK_BOOST = 0.10  # nudge score [0,1] when user saved this alternate in SQLite


def rank_alternates(
    srm_root: Path,
    focal_supplier_id: str,
    focal_row: dict[str, Any] | None,
    alternates: list[dict[str, Any]],
    suppliers_by_id: dict[str, dict[str, Any]],
    *,
    user_preferred_alternate_ids: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Mutates copies: each alternate dict gains rank_score, rank_breakdown, rank_index.
    Sorted best-first (highest rank_score).
    """
    if not alternates:
        return []

    cfg = load_rank_config(srm_root)
    wcfg = cfg.get("weights") or {}
    keys = [
        "lower_overall_risk",
        "shared_material_coverage",
        "country_diversification",
        "lower_dependency_risk",
        "lower_operational_risk",
    ]
    weights: dict[str, float] = {k: float(wcfg.get(k, 0) or 0) for k in keys}
    tw = sum(weights.values())
    if tw <= 0:
        weights = {k: 1.0 / len(keys) for k in keys}
        tw = float(len(keys))
    weights = {k: weights[k] / tw for k in keys}

    focal_country = (focal_row or {}).get("country") or ""
    max_shared = max((int(a.get("shared_material_count") or 0) for a in alternates), default=1)
    max_shared = max(max_shared, 1)

    out: list[dict[str, Any]] = []
    for a in alternates:
        sid = str(a.get("supplier_id") or "").strip()
        row = suppliers_by_id.get(sid)
        shared = int(a.get("shared_material_count") or 0)
        cov = min(1.0, shared / max_shared)
        country_term = 1.0 if (row or {}).get("country") and (row.get("country") != focal_country) else 0.25

        t_overall = _inv_score(_num(row, "overall_risk_score"))
        t_dep = _inv_score(_num(row, "dependency_risk_score"))
        t_perf = _inv_score(_num(row, "performance_risk_score"))

        breakdown = {
            "lower_overall_risk": round(t_overall, 4),
            "shared_material_coverage": round(cov, 4),
            "country_diversification": round(country_term, 4),
            "lower_dependency_risk": round(t_dep, 4),
            "lower_operational_risk": round(t_perf, 4),
        }
        score = sum(weights[k] * breakdown[k] for k in keys)
        user_pref = bool(user_preferred_alternate_ids and sid in user_preferred_alternate_ids)
        if user_pref:
            score = min(1.0, score + _USER_PREF_RANK_BOOST)
        item = dict(a)
        item["rank_breakdown"] = breakdown
        item["rank_weights_used"] = weights
        item["rank_score"] = round(score, 4)
        item["user_saved_preference"] = user_pref
        item["focal_supplier_id"] = focal_supplier_id
        out.append(item)

    out.sort(key=lambda x: (-x["rank_score"], -(x.get("shared_material_count") or 0), x.get("supplier_id") or ""))
    for i, item in enumerate(out):
        item["rank_index"] = i + 1
    return out
