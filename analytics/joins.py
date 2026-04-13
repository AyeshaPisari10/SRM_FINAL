"""
Build enriched PO line table using supplier_master, material_master, supplier_material.

Output schema goals:
- One canonical ``material_code`` (PO ``material`` is renamed early).
- Geography / name from ``supplier_master`` (``sm_country``, ``sm_vendor_mco``); bridge name/country/MCO dropped.
- One canonical ``location_desc``: supplier-master location and bridge ``location_desc`` merged (bridge wins when non-empty).
- Material taxonomy from ``material_master`` only (``mm_*``); bridge class/subclass dropped.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)


def _prefix_columns(df: pd.DataFrame, prefix: str, exclude: set[str]) -> pd.DataFrame:
    out = df.copy()
    rename = {c: f"{prefix}{c}" for c in out.columns if c not in exclude}
    return out.rename(columns=rename)


def _unify_location_columns(merged: pd.DataFrame, join_cfg: dict[str, Any]) -> pd.DataFrame:
    """
    Replace ``sm_location_desc`` + ``br_location_desc`` with a single ``location_desc``.

    Policy (configurable): ``bridge_then_master`` — use bridge (lane/plant) text when present;
    otherwise fall back to supplier master ``location_desc``.
    """
    loc = join_cfg.get("location_unification") or {}
    if not loc.get("enabled", True):
        return merged
    sm_col, br_col = "sm_location_desc", "br_location_desc"
    out_col = loc.get("output_column", "location_desc")
    if sm_col not in merged.columns and br_col not in merged.columns:
        return merged
    sm_series = merged[sm_col] if sm_col in merged.columns else pd.Series(pd.NA, index=merged.index)
    br_series = merged[br_col] if br_col in merged.columns else pd.Series(pd.NA, index=merged.index)
    br_str = br_series.astype(str).str.strip()
    br_ok = br_series.notna() & br_str.ne("") & br_str.str.lower().ne("nan")
    merged[out_col] = br_series.where(br_ok, sm_series)
    drop_cols = [c for c in (sm_col, br_col) if c in merged.columns]
    merged = merged.drop(columns=drop_cols)
    return merged


def _normalize_po_material_column(po: pd.DataFrame) -> pd.DataFrame:
    """Use a single join key ``material_code`` (source PO files use ``material``)."""
    out = po.copy()
    if "material" in out.columns:
        out = out.rename(columns={"material": "material_code"})
    if "material_code" not in out.columns:
        raise ValueError("po_data must contain column 'material' or 'material_code'")
    return out


def build_enriched_po(sources: dict[str, pd.DataFrame], join_cfg: dict[str, Any]) -> pd.DataFrame:
    po = _normalize_po_material_column(sources["po_data"])
    sm = sources["supplier_master"].copy()
    mm = sources["material_master"].copy()
    br = sources["supplier_material"].copy()

    for d in (po, sm, mm, br):
        for c in d.columns:
            if d[c].dtype == object:
                d[c] = d[c].astype(str).str.strip()

    po["supplier_id"] = po["supplier_id"].astype(str).str.strip()
    sm["supplier_id"] = sm["supplier_id"].astype(str).str.strip()
    mm["material_code"] = mm["material_code"].astype(str).str.strip()
    po["material_code"] = po["material_code"].astype(str).str.strip()
    br["supplier_id"] = br["supplier_id"].astype(str).str.strip()
    br["material_code"] = br["material_code"].astype(str).str.strip()

    mcfg = join_cfg["merge_supplier_master"]
    sm_p = _prefix_columns(sm, mcfg["right_prefix"], {"supplier_id"})
    merged = po.merge(sm_p, on="supplier_id", how="left")
    for col in mcfg.get("drop_right_if_redundant", []):
        rc = f"{mcfg['right_prefix']}{col}"
        if rc in merged.columns and col in merged.columns:
            merged = merged.drop(columns=[rc])

    mmcfg = join_cfg["merge_material_master"]
    rk = mmcfg["right_key"]
    mm_p = _prefix_columns(mm, mmcfg["right_prefix"], {rk})
    lk = mmcfg["left_key"]
    if lk != rk:
        merged = merged.merge(mm_p, left_on=lk, right_on=rk, how="left")
        if rk in merged.columns and lk in merged.columns and lk != rk:
            merged = merged.drop(columns=[rk])
    else:
        merged = merged.merge(mm_p, on=rk, how="left")

    brcfg = join_cfg["merge_supplier_material"]
    br_p = _prefix_columns(br, brcfg["right_prefix"], set(brcfg["right_on"]))
    merged = merged.merge(
        br_p,
        left_on=brcfg["left_on"],
        right_on=brcfg["right_on"],
        how="left",
    )

    for col in join_cfg.get("drop_after_bridge_merge", []):
        if col in merged.columns:
            merged = merged.drop(columns=[col])

    merged = _unify_location_columns(merged, join_cfg)

    for c in ("material_code_x", "material_code_y"):
        if c in merged.columns:
            logger.warning("Unexpected duplicate key column %s; dropping _y, keeping _x as material_code", c)
            if c == "material_code_y":
                merged = merged.drop(columns=["material_code_y"])
                if "material_code_x" in merged.columns:
                    merged = merged.rename(columns={"material_code_x": "material_code"})

    dup = merged.duplicated(subset=["po_number"], keep=False)
    if dup.any():
        logger.warning("Duplicate po_number rows after joins: %s", int(dup.sum()))

    return merged
