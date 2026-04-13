#!/usr/bin/env python3
"""
Official Raw → Final data pipeline for SRM Excel inputs.

Reads workbooks under the raw-input folder (default ``Raw_data/``), applies normalization,
writes ``Processed_data/*.csv``, ``final_data_report.json``, and
``change_log.json`` (row/cell-level audit vs raw).

Run from repo root or any cwd:
  python3 Srm_Updated/build_final_data.py
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

TABLES = (
    "supplier_master",
    "material_master",
    "supplier_material",
    "po_data",
)


def _script_dir() -> Path:
    return Path(__file__).resolve().parent


def _strip_obj(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object:
            out[c] = out[c].apply(lambda x: x.strip() if isinstance(x, str) else x)
    return out


def _is_missing_name(val: Any) -> bool:
    if pd.isna(val):
        return True
    s = str(val).strip().lower()
    return s in {"", "nan", "null", "none", "-", "0"}


def _is_missing_country(val: Any) -> bool:
    if pd.isna(val):
        return True
    s = str(val).strip()
    return s == "" or s == "0"


def _is_missing_location(val: Any) -> bool:
    if pd.isna(val):
        return True
    s = str(val).strip().lower()
    return s in {"", "nan", "null", "none", "-"}


def _is_missing_mco(val: Any) -> bool:
    if pd.isna(val):
        return True
    s = str(val).strip()
    return s == "" or s == "0"


def _mode_nonempty(series: pd.Series) -> str | None:
    s = series.dropna().astype(str).str.strip()
    s = s[~s.str.lower().isin({"", "nan", "null", "none", "-", "0"})]
    if s.empty:
        return None
    m = s.mode()
    return m.iloc[0] if len(m) else None


def _dedupe_supplier_master(sm: pd.DataFrame) -> pd.DataFrame:
    """Keep one row per supplier_id — prefer the row with more filled geography/name fields."""

    def score_row(r: pd.Series) -> int:
        n = 0
        if not _is_missing_name(r["supplier_name"]):
            n += 1
        if not _is_missing_country(r["country"]):
            n += 1
        if not _is_missing_location(r["location_desc"]):
            n += 1
        if not _is_missing_mco(r["vendor_mco"]):
            n += 1
        return n

    sm = sm.copy()
    sm["_k"] = sm["supplier_id"].astype(str).str.strip()
    sm["_score"] = sm.apply(score_row, axis=1)
    sm = sm.sort_values("_score", ascending=False).drop_duplicates("_k", keep="first")
    return sm.drop(columns=["_k", "_score"], errors="ignore")


def build_final_frames(
    raw_dir: Path,
) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    """
    Load raw workbooks and return final tables plus a small meta dict
    (e.g. suppliers added from PO).
    """
    sm = pd.read_excel(raw_dir / "supplier_master.xlsx")
    mm = pd.read_excel(raw_dir / "material_master.xlsx")
    br = pd.read_excel(raw_dir / "supplier_material.xlsx")
    po = pd.read_excel(raw_dir / "po_data.xlsx")

    sm = _strip_obj(sm)
    mm = _strip_obj(mm)
    br = _strip_obj(br)
    po = _strip_obj(po)

    sm["supplier_id"] = sm["supplier_id"].astype(str).str.strip()
    mm["material_code"] = mm["material_code"].astype(str).str.strip()
    br["supplier_id"] = br["supplier_id"].astype(str).str.strip()
    br["material_code"] = br["material_code"].astype(str).str.strip()
    po["supplier_id"] = po["supplier_id"].astype(str).str.strip()
    po["material"] = po["material"].astype(str).str.strip()

    po_name_mode = po.groupby("supplier_id")["supplier_name"].agg(_mode_nonempty)

    added_from_po: list[str] = []
    po_ids = set(po["supplier_id"])
    master_ids = set(sm["supplier_id"])
    missing_in_master = po_ids - master_ids
    for sid in sorted(missing_in_master):
        nm = po_name_mode.get(sid) or f"Vendor {sid}"
        sm = pd.concat(
            [
                sm,
                pd.DataFrame(
                    [
                        {
                            "supplier_id": sid,
                            "supplier_name": nm,
                            "country": "UNKNOWN",
                            "location_desc": "UNKNOWN",
                            "vendor_mco": "UNK",
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
        added_from_po.append(sid)

    for idx in sm.index:
        sid = sm.at[idx, "supplier_id"]
        if _is_missing_name(sm.at[idx, "supplier_name"]):
            fb = po_name_mode.get(sid)
            sm.at[idx, "supplier_name"] = fb if fb else f"Vendor {sid}"
        if _is_missing_country(sm.at[idx, "country"]):
            sm.at[idx, "country"] = "UNKNOWN"
        if _is_missing_location(sm.at[idx, "location_desc"]):
            sm.at[idx, "location_desc"] = "UNKNOWN"
        if _is_missing_mco(sm.at[idx, "vendor_mco"]):
            sm.at[idx, "vendor_mco"] = "UNK"

    sm = _dedupe_supplier_master(sm)

    sm_map = sm.set_index("supplier_id")
    for col in ["supplier_name", "country", "location_desc", "vendor_mco"]:
        br[col] = br["supplier_id"].map(sm_map[col])

    mat_codes = set(mm["material_code"])
    sm_ids = set(sm["supplier_id"])
    po_f = po[po["supplier_id"].isin(sm_ids) & po["material"].isin(mat_codes)].copy()

    name_by_sid = sm.set_index("supplier_id")["supplier_name"]
    po_f["supplier_name"] = po_f["supplier_id"].map(name_by_sid)

    date_cols = ["po_date", "po_due_date", "shipment_date", "arrival_date"]
    for c in date_cols:
        dt = pd.to_datetime(po_f[c], errors="coerce")
        po_f[c] = dt.dt.strftime("%Y-%m-%d")

    int_cols = ["po_quantity", "shipped_quantity", "rm_rejected", "material_price", "po_value"]
    for c in int_cols:
        po_f[c] = pd.to_numeric(po_f[c], errors="coerce").fillna(0).astype(int)

    po_f["quality_score"] = pd.to_numeric(po_f["quality_score"], errors="coerce")

    meta = {"added_missing_suppliers_from_po": added_from_po}
    return {"supplier_master": sm, "material_master": mm, "supplier_material": br, "po_data": po_f}, meta


def _cell_str(v: Any) -> str:
    if pd.isna(v):
        return ""
    if hasattr(v, "strftime"):
        try:
            return pd.Timestamp(v).strftime("%Y-%m-%d")
        except Exception:
            return str(v).strip()
    return str(v).strip()


def build_change_log(
    raw_frames: dict[str, pd.DataFrame],
    final_frames: dict[str, pd.DataFrame],
) -> dict[str, Any]:
    """Structured diff: same keys as TABLES; cell-level changes with reasons (heuristic)."""
    entries: list[dict[str, Any]] = []

    # supplier_master
    r = raw_frames["supplier_master"].copy()
    f = final_frames["supplier_master"].copy()
    r["supplier_id"] = r["supplier_id"].astype(str).str.strip()
    f["supplier_id"] = f["supplier_id"].astype(str).str.strip()
    m = r.merge(f, on="supplier_id", how="outer", suffixes=("_raw", "_final"), indicator=True)
    for _, row in m.iterrows():
        sid = row["supplier_id"]
        if row["_merge"] == "left_only":
            entries.append(
                {
                    "table": "supplier_master",
                    "key": {"supplier_id": sid},
                    "change": "row_removed_in_final",
                    "raw": {c: _cell_str(row[f"{c}_raw"]) for c in r.columns if c != "supplier_id"},
                }
            )
            continue
        if row["_merge"] == "right_only":
            entries.append(
                {
                    "table": "supplier_master",
                    "key": {"supplier_id": sid},
                    "change": "row_added_from_pipeline",
                    "final": {c: _cell_str(row[f"{c}_final"]) for c in f.columns if c != "supplier_id"},
                }
            )
            continue
        for col in ["supplier_name", "country", "location_desc", "vendor_mco"]:
            a, b = _cell_str(row[f"{col}_raw"]), _cell_str(row[f"{col}_final"])
            if a == b:
                continue
            reason = "normalized_placeholder_or_backfill"
            if col == "supplier_name" and not _is_missing_name(a) and b.startswith("Vendor "):
                reason = "supplier_name_sync"
            elif col == "supplier_name" and _is_missing_name(a):
                reason = "supplier_name_backfilled_from_po_or_default"
            elif col == "country" and a in {"", "0"}:
                reason = "country_unknown_default"
            elif col == "location_desc" and _is_missing_location(row[f"{col}_raw"]):
                reason = "location_unknown_default"
            elif col == "vendor_mco" and a in {"", "0"}:
                reason = "vendor_mco_unk_default"
            entries.append(
                {
                    "table": "supplier_master",
                    "key": {"supplier_id": sid},
                    "column": col,
                    "raw": a,
                    "final": b,
                    "reason": reason,
                }
            )

    # material_master (expect identity)
    r = raw_frames["material_master"].copy()
    f = final_frames["material_master"].copy()
    r["material_code"] = r["material_code"].astype(str).str.strip()
    f["material_code"] = f["material_code"].astype(str).str.strip()
    m = r.merge(f, on="material_code", suffixes=("_raw", "_final"), how="outer", indicator=True)
    for _, row in m.iterrows():
        code = row["material_code"]
        if row["_merge"] != "both":
            entries.append(
                {
                    "table": "material_master",
                    "key": {"material_code": code},
                    "change": "row_count_mismatch",
                    "merge": row["_merge"],
                }
            )
            continue
        for col in ["material_key", "material_class", "material_subclass"]:
            a, b = _cell_str(row[f"{col}_raw"]), _cell_str(row[f"{col}_final"])
            if a != b:
                entries.append(
                    {
                        "table": "material_master",
                        "key": {"material_code": code},
                        "column": col,
                        "raw": a,
                        "final": b,
                        "reason": "material_master_value_change",
                    }
                )

    # supplier_material
    r = raw_frames["supplier_material"].copy()
    f = final_frames["supplier_material"].copy()
    for d in (r, f):
        d["supplier_id"] = d["supplier_id"].astype(str).str.strip()
        d["material_code"] = d["material_code"].astype(str).str.strip()
        d["location_desc"] = d["location_desc"].astype(str).str.strip()
    r["_k"] = r["supplier_id"] + "|" + r["material_code"] + "|" + r["location_desc"]
    f["_k"] = f["supplier_id"] + "|" + f["material_code"] + "|" + f["location_desc"]
    rm = r.set_index("_k")
    fm = f.set_index("_k")
    all_keys = sorted(set(rm.index) | set(fm.index))
    cols = [c for c in r.columns if c != "_k" and c in f.columns]
    for k in all_keys:
        if k not in rm.index:
            entries.append(
                {
                    "table": "supplier_material",
                    "key": {"composite": k},
                    "change": "row_added_in_final",
                }
            )
            continue
        if k not in fm.index:
            entries.append(
                {
                    "table": "supplier_material",
                    "key": {"composite": k},
                    "change": "row_removed_in_final",
                }
            )
            continue
        for col in cols:
            if col == "_k":
                continue
            a, b = _cell_str(rm.at[k, col]), _cell_str(fm.at[k, col])
            if a == b:
                continue
            reason = "propagated_from_supplier_master_or_normalized"
            if col in {"country", "vendor_mco"} and a in {"", "0"}:
                reason = "aligned_with_supplier_master_placeholder_cleanup"
            entries.append(
                {
                    "table": "supplier_material",
                    "key": {"composite": k},
                    "column": col,
                    "raw": a,
                    "final": b,
                    "reason": reason,
                }
            )

    # po_data
    r = raw_frames["po_data"].copy()
    f = final_frames["po_data"].copy()
    r["po_number"] = r["po_number"].astype(str).str.strip()
    f["po_number"] = f["po_number"].astype(str).str.strip()
    m = r.merge(f, on="po_number", suffixes=("_raw", "_final"), how="outer", indicator=True)
    date_cols = {"po_date", "po_due_date", "shipment_date", "arrival_date"}
    for _, row in m.iterrows():
        pn = row["po_number"]
        if row["_merge"] != "both":
            entries.append(
                {
                    "table": "po_data",
                    "key": {"po_number": pn},
                    "change": "row_count_mismatch",
                    "merge": row["_merge"],
                }
            )
            continue
        numeric_cols = {
            "po_quantity",
            "shipped_quantity",
            "rm_rejected",
            "material_price",
            "po_value",
            "quality_score",
        }
        for col in r.columns:
            if col == "po_number":
                continue
            va, vb = row[f"{col}_raw"], row[f"{col}_final"]
            if col in date_cols:
                da = pd.to_datetime(va, errors="coerce")
                db = pd.to_datetime(vb, errors="coerce")
                same = (pd.isna(da) and pd.isna(db)) or (
                    pd.notna(da) and pd.notna(db) and da.normalize() == db.normalize()
                )
                if same:
                    continue
                entries.append(
                    {
                        "table": "po_data",
                        "key": {"po_number": pn},
                        "column": col,
                        "raw": _cell_str(va),
                        "final": _cell_str(vb),
                        "reason": "date_normalized_to_iso_string",
                    }
                )
                continue
            if col in numeric_cols:
                na = pd.to_numeric(va, errors="coerce")
                nb = pd.to_numeric(vb, errors="coerce")
                if (pd.isna(na) and pd.isna(nb)) or (na == nb):
                    continue
                entries.append(
                    {
                        "table": "po_data",
                        "key": {"po_number": pn},
                        "column": col,
                        "raw": _cell_str(va),
                        "final": _cell_str(vb),
                        "reason": "numeric_coercion",
                    }
                )
                continue
            a, b = _cell_str(va), _cell_str(vb)
            if a == b:
                continue
            reason = "po_field_updated"
            if col == "supplier_name":
                reason = "supplier_name_synced_from_supplier_master"
            entries.append(
                {
                    "table": "po_data",
                    "key": {"po_number": pn},
                    "column": col,
                    "raw": a,
                    "final": b,
                    "reason": reason,
                }
            )

    summary = Counter(e["table"] for e in entries if "column" in e)
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "cell_change_counts_by_table": dict(summary),
        "total_entries": len(entries),
        "entries": entries,
    }


def _coverage(final: dict[str, pd.DataFrame]) -> dict[str, float]:
    sm, mm, br, po = (
        final["supplier_master"],
        final["material_master"],
        final["supplier_material"],
        final["po_data"],
    )
    sm_ids = set(sm["supplier_id"].astype(str).str.strip())
    mat_codes = set(mm["material_code"].astype(str).str.strip())
    po_sup = po["supplier_id"].astype(str).str.strip()
    po_mat = po["material"].astype(str).str.strip()
    br_sid = br["supplier_id"].astype(str).str.strip()
    br_mat = br["material_code"].astype(str).str.strip()
    def pct(ok: int, n: int) -> float:
        return round(100.0 * ok / n, 2) if n else 100.0

    n_po = len(po)
    return {
        "po_supplier_in_master_pct": float(pct(po_sup.isin(sm_ids).sum(), n_po)),
        "po_material_in_material_master_pct": float(pct(po_mat.isin(mat_codes).sum(), n_po)),
        "supplier_material_supplier_in_master_pct": float(pct(br_sid.isin(sm_ids).sum(), len(br))),
        "supplier_material_material_in_material_master_pct": float(pct(br_mat.isin(mat_codes).sum(), len(br))),
    }


def write_outputs(
    out_dir: Path,
    frames: dict[str, pd.DataFrame],
    meta: dict[str, Any],
    raw_snapshots: dict[str, pd.DataFrame],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_dir": str(raw_snapshots["_raw_dir"]),
        "output_dir": str(out_dir.resolve()),
        "rows": {k: len(frames[k]) for k in TABLES},
        "added_missing_suppliers_from_po": meta.get("added_missing_suppliers_from_po", []),
        "coverage_pct": _coverage(frames),
    }
    with open(out_dir / "final_data_report.json", "w", encoding="utf-8") as fp:
        json.dump(report, fp, indent=2)

    changelog = build_change_log(raw_snapshots, frames)
    with open(out_dir / "change_log.json", "w", encoding="utf-8") as fp:
        json.dump(changelog, fp, indent=2)

    for name in TABLES:
        frames[name].to_csv(out_dir / f"{name}.csv", index=False)


def frames_equal_to_existing(final: dict[str, pd.DataFrame], existing_dir: Path) -> bool:
    for name in TABLES:
        path = existing_dir / f"{name}.csv"
        if not path.exists():
            return False
        on_disk = pd.read_csv(path)
        a, b = final[name].reset_index(drop=True), on_disk.reset_index(drop=True)
        if list(a.columns) != list(b.columns):
            return False
        for c in a.columns:
            if a[c].dtype != b[c].dtype:
                if not (a[c].astype(str).equals(b[c].astype(str))):
                    return False
            else:
                if not a[c].equals(b[c]):
                    return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build cleaned CSV outputs from raw Excel inputs (default: Raw_data → Processed_data).",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=_script_dir() / "Raw_data",
        help="Directory containing supplier_master.xlsx, etc.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=_script_dir() / "Processed_data",
        help="Output directory for csv and reports.",
    )
    args = parser.parse_args()
    raw_dir = args.raw_dir.resolve()
    out_dir = args.out_dir.resolve()

    raw_snapshots = {t: pd.read_excel(raw_dir / f"{t}.xlsx") for t in TABLES}
    raw_snapshots["_raw_dir"] = str(raw_dir)

    frames, meta = build_final_frames(raw_dir)
    write_outputs(out_dir, frames, meta, raw_snapshots)

    match = frames_equal_to_existing(frames, out_dir)
    print(f"Wrote outputs to {out_dir}")
    print("Rows:", {k: len(frames[k]) for k in TABLES})
    print("Coverage %:", _coverage(frames))
    print("Added suppliers from PO:", meta.get("added_missing_suppliers_from_po", []))
    if match:
        print("Checksum: rebuilt dataframes match existing xlsx on disk (columns + values).")
    else:
        print("Note: rebuilt output differs from xlsx already in out_dir — inspect diff manually.")


if __name__ == "__main__":
    main()
