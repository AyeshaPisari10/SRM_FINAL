"""
Data normalization: fix country names, MCO codes, case inconsistencies.
Adds a data_quality_flag column to supplier_master.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

COUNTRY_NORMALIZE: dict[str, str] = {
    "Indonesia": "INDONESIA",
    "Vietnam":   "VIETNAM",
    "CN":        "CHINA",
    "VN":        "VIETNAM",
    "DONGGUAN":  "CHINA",
    "SUEDE":     "SWEDEN",
    "TR1":       "JAPAN",
}

COUNTRY_TO_MCO: dict[str, str] = {
    "INDONESIA": "ID",
    "CHINA":     "CN",
    "VIETNAM":   "VN",
    "TAIWAN":    "TW",
    "KOREA":     "KR",
    "THAILAND":  "TH",
    "INDIA":     "IN",
    "BRAZIL":    "BR",
    "JAPAN":     "JP",
    "USA":       "US",
    "UK":        "UK",
    "SWEDEN":    "SE",
}


def clean_sources(
    sources: dict[str, pd.DataFrame],
    remove_incomplete: bool = True,
) -> dict[str, pd.DataFrame]:
    """
    Apply all cleaning steps to the loaded source dataframes (in-memory).

    Steps:
    1. Normalise country names and derive MCO codes where possible.
    2. Flag remaining quality issues.
    3. If remove_incomplete=True, DROP suppliers that still have UNKNOWN country
       OR UNK/blank MCO after normalisation. Also remove their PO lines and
       supplier_material rows so all downstream tables are consistent.
    """
    out = {k: v.copy() for k, v in sources.items()}
    out["supplier_master"] = _clean_supplier_master(out["supplier_master"])

    if "supplier_material" in out:
        sm_map = out["supplier_master"].set_index("supplier_id")
        br = out["supplier_material"]
        for col in ("country", "vendor_mco"):
            if col in br.columns:
                br[col] = br["supplier_id"].map(sm_map[col]).fillna(br[col])
        out["supplier_material"] = br

    if remove_incomplete:
        sm = out["supplier_master"]
        keep_mask = sm["data_quality_flag"] == "CLEAN"
        removed = sm[~keep_mask]
        removed_ids = set(removed["supplier_id"].astype(str))
        n_removed = len(removed)

        out["supplier_master"] = sm[keep_mask].reset_index(drop=True)

        if "po_data" in out:
            before = len(out["po_data"])
            out["po_data"] = out["po_data"][
                ~out["po_data"]["supplier_id"].astype(str).isin(removed_ids)
            ].reset_index(drop=True)
            logger.info(
                "Removed %d PO lines for %d incomplete suppliers (%d → %d)",
                before - len(out["po_data"]), n_removed, before, len(out["po_data"]),
            )

        if "supplier_material" in out:
            out["supplier_material"] = out["supplier_material"][
                ~out["supplier_material"]["supplier_id"].astype(str).isin(removed_ids)
            ].reset_index(drop=True)

        logger.info(
            "Removed %d incomplete suppliers: %s",
            n_removed, sorted(removed_ids),
        )

    cleaned_countries = out["supplier_master"]["country"].value_counts().to_dict()
    remaining_unknown = int((out["supplier_master"]["country"] == "UNKNOWN").sum())
    logger.info("Countries after cleaning: %s", cleaned_countries)
    logger.info("Suppliers remaining: %d, UNKNOWN countries: %d",
                len(out["supplier_master"]), remaining_unknown)
    return out


def _clean_supplier_master(sm: pd.DataFrame) -> pd.DataFrame:
    out = sm.copy()

    out["country"] = out["country"].astype(str).str.strip()
    out["country"] = out["country"].replace(COUNTRY_NORMALIZE)

    bad_mco = out["vendor_mco"].astype(str).str.strip().str.upper().isin(
        {"UNK", "0", "", "NAN"}
    )
    for idx in out[bad_mco].index:
        country = out.at[idx, "country"]
        if country in COUNTRY_TO_MCO:
            out.at[idx, "vendor_mco"] = COUNTRY_TO_MCO[country]

    flags = []
    for _, row in out.iterrows():
        issues = []
        if str(row["country"]).strip().upper() == "UNKNOWN":
            issues.append("unknown_country")
        if str(row.get("location_desc", "")).strip().upper() == "UNKNOWN":
            issues.append("unknown_location")
        mco = str(row["vendor_mco"]).strip().upper()
        if mco in ("UNK", "0", "", "NAN"):
            issues.append("unknown_mco")
        flags.append("|".join(issues) if issues else "CLEAN")
    out["data_quality_flag"] = flags

    n_fixed_country = sum(
        1 for v in sm["country"]
        if str(v).strip() in COUNTRY_NORMALIZE
    )
    n_fixed_mco = int(bad_mco.sum()) - int(
        (out["vendor_mco"].astype(str).str.strip().str.upper()).isin(
            {"UNK", "0", "", "NAN"}
        ).sum()
    )
    logger.info(
        "Cleaning: fixed %d country names, derived %d MCO codes",
        n_fixed_country, n_fixed_mco,
    )
    return out


def build_data_quality_report(sm: pd.DataFrame) -> dict[str, Any]:
    """Summary of data quality issues remaining after cleaning."""
    total = len(sm)
    unknown_country = int((sm["country"] == "UNKNOWN").sum())
    unknown_location = int(
        (sm.get("location_desc", pd.Series(dtype=str)).astype(str).str.upper() == "UNKNOWN").sum()
    )
    bad_mco = int(
        sm["vendor_mco"].astype(str).str.strip().str.upper().isin(
            {"UNK", "0", "", "NAN"}
        ).sum()
    )
    clean = int((sm["data_quality_flag"] == "CLEAN").sum())
    return {
        "total_suppliers": total,
        "clean_suppliers": clean,
        "clean_pct": round(100.0 * clean / total, 1) if total else 0,
        "remaining_issues": {
            "unknown_country": unknown_country,
            "unknown_location": unknown_location,
            "unknown_mco": bad_mco,
        },
        "country_distribution": sm["country"].value_counts().to_dict(),
    }
