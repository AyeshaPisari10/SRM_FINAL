"""
Dependency risk — derived entirely from internal PO and supplier data.

Components:
1. Spend concentration  — supplier's share of total procurement.
2. Material single-source — does this supplier provide materials with few alternatives.
3. Geographic concentration — spending clustered in the supplier's country.
4. Spend volatility — month-over-month spend variance.
5. Lead time dependency — longer lead times = harder to switch suppliers.

Weights and risk-level thresholds are read from config (po_analytics_rules.json).
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def _risk_level(score: float, levels: dict[str, dict[str, float]]) -> str:
    for name, bounds in levels.items():
        if bounds["min"] <= score < bounds["max"]:
            return name
    return "CRITICAL"


def _spend_concentration(po: pd.DataFrame) -> pd.Series:
    spend = po.groupby("supplier_id")["po_value"].sum()
    total = spend.sum()
    if total == 0:
        return spend * 0
    share_pct = (spend / total) * 100
    return (share_pct * 12).clip(0, 100)


def _material_single_source(po: pd.DataFrame, scale: float = 11.0) -> pd.Series:
    mat_col = "material" if "material" in po.columns else "material_code"
    mat_supplier_counts = po.groupby(mat_col)["supplier_id"].nunique()

    scores = {}
    for sid, group in po.groupby("supplier_id"):
        materials = group[mat_col].unique()
        if len(materials) == 0:
            scores[sid] = 0.0
            continue
        alt_counts = [mat_supplier_counts.get(m, 1) for m in materials]
        avg_alt = np.mean(alt_counts)
        scores[sid] = float(min(100, max(0, (12 - avg_alt) * scale)))
    return pd.Series(scores)


def _geographic_concentration(po: pd.DataFrame, sm: pd.DataFrame, share_scale: float = 3.4) -> pd.Series:
    merged = po.merge(
        sm[["supplier_id", "country"]],
        on="supplier_id",
        how="left",
    )
    country_spend = merged.groupby("country")["po_value"].sum()
    total = country_spend.sum()
    if total == 0:
        return pd.Series(dtype=float)

    country_share = (country_spend / total) * 100
    supplier_country = sm.set_index("supplier_id")["country"]

    scores = {}
    for sid in po["supplier_id"].unique():
        c = supplier_country.get(sid, "UNKNOWN")
        share = country_share.get(c, 0)
        scores[sid] = float(min(100, max(0, share * share_scale)))
    return pd.Series(scores)


def _spend_volatility(po: pd.DataFrame, multiplier: float = 25) -> pd.Series:
    po_copy = po.copy()
    po_copy["po_date"] = pd.to_datetime(po_copy["po_date"], errors="coerce")
    po_copy["month"] = po_copy["po_date"].dt.to_period("M")

    scores = {}
    for sid, group in po_copy.groupby("supplier_id"):
        monthly = group.groupby("month")["po_value"].sum()
        if len(monthly) < 2:
            scores[sid] = 30.0
            continue
        cv = float(monthly.std() / monthly.mean()) if monthly.mean() > 0 else 0
        scores[sid] = float(min(100, max(0, cv * multiplier)))
    return pd.Series(scores)


def _lead_time_risk(po: pd.DataFrame) -> pd.Series:
    po_copy = po.copy()
    po_copy["shipment_date"] = pd.to_datetime(po_copy["shipment_date"], errors="coerce")
    po_copy["arrival_date"] = pd.to_datetime(po_copy["arrival_date"], errors="coerce")
    po_copy["lead_time"] = (po_copy["arrival_date"] - po_copy["shipment_date"]).dt.days

    avg_lt = po_copy.groupby("supplier_id")["lead_time"].mean()
    return (avg_lt.fillna(15) * 1.5).clip(0, 100)


def calculate_dependency_risk(
    enriched_po: pd.DataFrame,
    supplier_kpis: pd.DataFrame,
    supplier_master: pd.DataFrame,
    dep_cfg: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """
    Calculate dependency risk scores for every supplier.
    Weights and risk levels are read from dep_cfg (from po_analytics_rules.json).
    """
    if dep_cfg is None:
        dep_cfg = {}

    weights = dep_cfg.get("weights", {
        "spend_concentration_risk": 0.20,
        "material_single_source_risk": 0.32,
        "geographic_concentration_risk": 0.30,
        "spend_volatility_risk": 0.10,
        "lead_time_risk": 0.08,
    })
    risk_levels = dep_cfg.get("risk_levels", {
        "LOW": {"min": 0, "max": 16},
        "MEDIUM": {"min": 16, "max": 26},
        "HIGH": {"min": 26, "max": 34},
        "CRITICAL": {"min": 34, "max": 100.001},
    })

    po = enriched_po.copy()
    sm = supplier_master.copy()

    vol_mult = dep_cfg.get("spend_volatility_multiplier", 25)
    ss_scale = float(dep_cfg.get("single_source_scale", 11))
    geo_scale = float(dep_cfg.get("geographic_concentration_scale", 3.4))
    logger.info(
        "DEP_BATCH: computing for %d suppliers, vol_mult=%.1f, ss_scale=%.1f, geo_scale=%.1f",
        len(supplier_kpis), vol_mult, ss_scale, geo_scale,
    )

    conc = _spend_concentration(po)
    single = _material_single_source(po, scale=ss_scale)
    geo_conc = _geographic_concentration(po, sm, share_scale=geo_scale)
    vol = _spend_volatility(po, multiplier=vol_mult)
    lt = _lead_time_risk(po)
    logger.debug("DEP_BATCH: spend_conc mean=%.2f, single_src mean=%.2f, geo_conc mean=%.2f, vol mean=%.2f, lt mean=%.2f",
                  conc.mean(), single.mean(), geo_conc.mean(), vol.mean(), lt.mean())

    rows = []
    for _, sup in supplier_kpis.iterrows():
        sid = str(sup["supplier_id"])
        comps = {
            "spend_concentration_risk": round(float(conc.get(sid, 0)), 2),
            "material_single_source_risk": round(float(single.get(sid, 0)), 2),
            "geographic_concentration_risk": round(float(geo_conc.get(sid, 0)), 2),
            "spend_volatility_risk": round(float(vol.get(sid, 30)), 2),
            "lead_time_risk": round(float(lt.get(sid, 15)), 2),
        }

        composite = sum(comps[k] * weights.get(k, 0) for k in comps)
        composite = round(max(0.0, min(100.0, composite)), 2)

        rows.append({
            "supplier_id": sid,
            "supplier_name": sup.get("supplier_name", ""),
            "sm_country": sup.get("sm_country", "UNKNOWN"),
            **comps,
            "dependency_risk_score": composite,
            "dependency_risk_level": _risk_level(composite, risk_levels),
        })

    df = pd.DataFrame(rows)
    logger.info(
        "Dependency risk: %s",
        df["dependency_risk_level"].value_counts().to_dict(),
    )
    return df
